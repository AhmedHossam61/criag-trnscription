"""Names found elsewhere: the web search, and what happens when Google turns it away."""

import json

import pytest

from craig_transcriber.llm.base import LLMProvider, ProviderChain, SearchRefused
from craig_transcriber.llm.gemini import GeminiProvider
from craig_transcriber.llm.keys import KeyPool
from craig_transcriber.rag.origins import KNOWN, SYSTEM, Origins, name_key


class Refused(Exception):
    code = 429


class Models:
    def __init__(self, log):
        self.log = log

    def generate_content(self, **kw):
        self.log.append(bool(kw["config"].tools))
        raise Refused("429 RESOURCE_EXHAUSTED")


class Client:
    def __init__(self, log):
        self.models = Models(log)


def test_a_search_every_key_turns_away_gives_up_at_once_and_leaves_the_keys_for_the_chat(tmp_path):
    log = []
    gemini = GeminiProvider("gemini-test")
    gemini.pool = KeyPool(["k1", "k2", "k3"], 20, "gemini-test", make_client=lambda key: Client(log),
                          usage_file=tmp_path / "usage.json")
    with pytest.raises(SearchRefused):
        gemini.search("system", "prompt")
    assert log == [True, True, True]                       # each key once, with the search tool
    assert gemini.pool.current() is not None and gemini.pool.left_today() == 60   # none resting, none counted


class KnowsOnly(LLMProvider):
    """A model whose web search is turned away, and which answers plainly from what it knows."""
    name = "knows"

    def __init__(self):
        self.asked = []

    def describe(self):
        return "knows"

    def search(self, system, prompt, *, temperature=0.2):
        self.asked.append("search")
        raise SearchRefused("no search on this plan")

    def complete(self, system, prompt, *, schema=None, temperature=0.2, images=None):
        self.asked.append(system)
        return json.dumps({"names": [
            {"name": "Gale", "similar": [{"name": "Gale", "work": "Baldur's Gate 3", "medium": "game", "how": "same",
                                          "note": "A wizard companion."}]},
            {"name": "Valthoraak", "similar": []}]})

    def stream(self, system, prompt, *, temperature=0.2):
        yield ""


def test_without_web_search_the_names_are_checked_from_what_the_model_knows(tmp_path):
    llm = KnowsOnly()
    origins = Origins(tmp_path / "origins.json")
    names = [{"name": n, "key": name_key(n), "kind": "npc", "about": ""} for n in ("Gale", "Valthoraak")]
    seen = []
    result = origins.check(ProviderChain([llm]), names, seen.append)
    assert result == {"done": 2, "found": 1, "stopped": False, "web": False}
    assert llm.asked == ["search", KNOWN] and KNOWN != SYSTEM and "can't search the web" in KNOWN
    assert {"web": False} in seen                          # the page says so while it runs
    gale = origins.all()[name_key("Gale")]
    assert gale["web"] is False and gale["pages"] == [] and gale["similar"][0]["work"] == "Baldur's Gate 3"


def test_a_check_stopped_ends_before_its_next_batch_and_keeps_what_it_checked(tmp_path):
    llm = KnowsOnly()
    origins = Origins(tmp_path / "origins.json")
    names = [{"name": n, "key": name_key(n), "kind": "npc", "about": ""}
             for n in ("Gale", "Valthoraak", "Arnok", "Kael", "Thalion", "Vaelor", "Hareedy")]   # two batches
    asked = []
    result = origins.check(ProviderChain([llm]), names, stop=lambda: asked.append(1) or len(asked) > 1)
    assert result["cancelled"] and result["done"] == 2 and len(llm.asked) == 2      # one batch, then it stopped
    assert set(origins.all()) == {name_key("Gale"), name_key("Valthoraak")}
