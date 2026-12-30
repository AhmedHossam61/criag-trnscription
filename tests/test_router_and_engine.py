import threading
import time

import pytest

from craig_transcriber.llm.base import RESTART, LLMUnavailable, ProviderChain
from craig_transcriber.rag.engine import RagEngine, heuristic_split
from craig_transcriber.rag.router import QueryRouter, heuristic_probability, load_examples
from craig_transcriber.paths import CONFIG_DIR

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def engine_for(archive, llm=None):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm or FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


def test_example_file_is_balanced_and_valid():
    examples = load_examples(CONFIG_DIR / "router_examples.jsonl")
    labels = [label for _, label in examples]
    assert len(examples) >= 60 and 0.3 < sum(labels) / len(labels) < 0.7


def test_heuristic_spots_comparisons():
    assert heuristic_probability("Compare the cult and the guardians") > 0.5
    assert heuristic_probability("What is a long rest?") < 0.5


def test_classifier_trains_caches_and_decides(tmp_path):
    router = QueryRouter("classifier", 0.5, CONFIG_DIR / "router_examples.jsonl", FakeEmbedder(),
                         tmp_path / "router.npz")
    route = router.decide("What is the difference between a long rest and a short rest?")
    assert route.by == "classifier" and route.mode == "multi"
    assert (tmp_path / "router.npz").exists()
    again = QueryRouter("classifier", 0.5, CONFIG_DIR / "router_examples.jsonl", FakeEmbedder(),
                        tmp_path / "router.npz")
    assert again.ensure_model() is not None and again.n_examples == router.n_examples
    result = router.evaluate()
    assert result["classifier_accuracy"] > 0.6


def test_forced_modes_skip_the_classifier(tmp_path):
    router = QueryRouter("single", 0.5, None, FakeEmbedder(), tmp_path / "r.npz")
    assert router.decide("Compare everything").mode == "single"


def test_single_step_event_flow(archive):
    engine = engine_for(archive)
    events = list(engine.ask("What does Ritual Adept do?", mode="single"))
    types = [e["type"] for e in events]
    assert types[:3] == ["route", "plan", "sources"] and types[-1] == "done"
    assert events[-1]["answer"].endswith("[1].")
    sources = events[2]["sources"]
    assert sources[0]["n"] == 1 and "Ritual Adept" in sources[0]["text"]


def test_multi_step_plans_follows_up_and_merges(archive):
    llm = FakeLLM(plan=["cult celestial shards", "guardians altar"], follow_up=["religion check altar"])
    engine = engine_for(archive, llm)
    archive.multistep.max_hops = 2
    events = list(engine.ask("Compare what the cult and the guardians want", mode="multi"))
    plans = [e for e in events if e["type"] == "plan"]
    assert plans[0]["planner"] == "llm" and len(plans[0]["queries"]) == 3  # question + 2 sub-queries
    assert plans[1]["hop"] == 2 and plans[1]["queries"] == ["religion check altar"]
    sources = next(e for e in events if e["type"] == "sources")["sources"]
    assert len({s["id"] for s in sources}) == len(sources)  # no duplicates
    kinds = {s["kind"] for s in sources}
    assert "transcript" in kinds and "md" in kinds


@pytest.mark.parametrize("stuck", ["plan", "follow_up"])
def test_a_stuck_helper_never_holds_up_the_answer(archive, stuck):
    """Google once took 288 s to say whether the search had found enough, and the answer waited for it."""
    free = threading.Event()

    class Stuck(FakeLLM):
        def quick(self, system, prompt, *, schema=None, temperature=0.2):
            if stuck == "plan" or "complete" in str(schema):
                free.wait(30)
            return self.complete(system, prompt, schema=schema, temperature=temperature)

    engine = engine_for(archive, Stuck(follow_up=["religion check altar"]))
    archive.multistep.wait_s = 0.2
    began = time.monotonic()
    try:
        events = list(engine.ask("Compare what the cult and the guardians want", mode="multi"))
    finally:
        free.set()
    assert time.monotonic() - began < 10 and events[-1]["type"] == "done"
    plans = [e for e in events if e["type"] == "plan"]
    assert [p["planner"] for p in plans] == ["rules" if stuck == "plan" else "llm"]      # and no second round
    assert next(e for e in events if e["type"] == "sources")["sources"]


def test_a_question_that_isnt_split_is_searched_once(archive):
    engine = engine_for(archive, FakeLLM(fail=True))
    searched = []
    real = engine.reranker.score
    engine.reranker.score = lambda q, passages: searched.append(q) or real(q, passages)
    events = list(engine.ask("What do the guardians protect?", mode="multi"))
    assert next(e for e in events if e["type"] == "plan")["queries"] == ["What do the guardians protect?"] == searched
    one_step = next(e for e in engine.ask("What do the guardians protect?", mode="single") if e["type"] == "sources")
    assert [s["id"] for s in next(e for e in events if e["type"] == "sources")["sources"]] == [s["id"] for s in one_step["sources"]]


def test_without_llm_sources_still_arrive(archive):
    engine = engine_for(archive, FakeLLM(fail=True))
    events = list(engine.ask("Compare the cult and the guardians and the altar", mode="multi"))
    plan = next(e for e in events if e["type"] == "plan")
    assert plan["planner"] == "rules"
    assert any(e["type"] == "sources" and e["sources"] for e in events)
    assert events[-1]["type"] == "error"


def test_follow_up_question_uses_history(archive):
    engine = engine_for(archive)
    history = [{"role": "user", "content": "Who are the guardians?"}, {"role": "assistant", "content": "..."}]
    assert engine.search_query("What do they protect?", history).startswith("Who are the guardians?")
    assert engine.search_query("What does Ritual Adept let a wizard cast from a spellbook?", history) \
        == "What does Ritual Adept let a wizard cast from a spellbook?"


def test_empty_archive_says_so(tmp_path):
    from craig_transcriber.rag.config import RagConfig
    engine = RagEngine(RagConfig(root=tmp_path, index_dir=tmp_path / "index"), embedder=FakeEmbedder(),
                       reranker=None, llm=FakeLLM(), use_reranker=False)
    events = list(engine.ask("anything"))
    assert events == [{"type": "error", "message": events[0]["message"]}]
    assert "empty" in events[0]["message"]


def test_provider_chain_falls_back():
    class Down(FakeLLM):
        name = "down"

        def stream(self, *a, **k):
            raise LLMUnavailable("no key")
            yield

    chain = ProviderChain([Down(), FakeLLM()])
    answer = chain.stream("s", "p")
    assert "".join(answer).startswith("The cult")
    assert answer.used == chain.last_used == "fake-llm"


def test_two_answers_at_once_each_name_their_model():
    """Two players asking at once: each answer says which model gave it, not the other's."""
    class Named(FakeLLM):
        def __init__(self, name):
            super().__init__()
            self.name = name

        def describe(self):
            return self.name

    class Down(FakeLLM):
        def stream(self, *a, **k):
            raise LLMUnavailable("no key")
            yield

    first = ProviderChain([Named("gemini"), Named("ollama")])
    seif = first.stream("s", "p")
    next(seif)
    first.providers[0] = Down()                  # Gemini runs out between the two
    rica = first.stream("s", "p")
    next(rica)
    assert (seif.used, rica.used) == ("gemini", "ollama")


def test_chain_starts_over_when_an_answer_breaks_off():
    class BreaksOff(FakeLLM):
        name = "flaky"
        model = "gemini-flash-lite-latest"

        def stream(self, *a, **k):
            yield "The cult wa"
            raise LLMUnavailable("503 UNAVAILABLE")

    pieces = list(ProviderChain([BreaksOff(), FakeLLM()]).stream("s", "p"))
    assert pieces[:2] == ["The cult wa", RESTART] and "".join(pieces[2:]).startswith("The cult wants")

    with pytest.raises(LLMUnavailable, match="gemini-flash-lite-latest: 503"):
        list(ProviderChain([BreaksOff(), FakeLLM(fail=True)]).stream("s", "p"))


class Slow(FakeLLM):
    """Each call of `stream` does the next of `calls`: "silent" until freed, an exception, or its text."""
    ask_again = True

    def __init__(self, *calls):
        super().__init__()
        self.calls, self.asked, self.free = list(calls), 0, threading.Event()

    def stream(self, *a, **k):
        what = self.calls[self.asked]
        self.asked += 1
        if what == "silent":
            self.free.wait(30)
            what = "too late"
        if isinstance(what, Exception):
            raise what
        yield from what.split("|")


def test_an_answer_that_doesnt_start_is_asked_for_again():
    slow = Slow("silent", "The cult |wants |the shards")
    assert list(ProviderChain([slow], 0.1).stream("s", "p")) == ["The cult ", "wants ", "the shards"]
    slow.free.set()

    quick = Slow("At once")
    assert list(ProviderChain([quick], 5).stream("s", "p")) == ["At once"] and quick.asked == 1

    down = Slow(LLMUnavailable("503"))                   # says no: the next model at once, not the same again
    answer = ProviderChain([down, FakeLLM()], 5).stream("s", "p")
    assert "".join(answer).startswith("The cult") and down.asked == 1 and answer.used == "fake-llm"


def test_the_first_call_may_still_answer_when_the_second_fails():
    slow = Slow("silent", LLMUnavailable("503"))
    threading.Timer(0.25, slow.free.set).start()
    assert list(ProviderChain([slow], 0.1).stream("s", "p")) == ["too late"]


def test_a_model_silent_twice_is_left_for_the_next():
    slow = Slow("silent", "silent")
    answer = ProviderChain([slow, FakeLLM()], 0.1).stream("s", "p")
    assert "".join(answer).startswith("The cult") and slow.asked == 2
    slow.free.set()

    here = Slow("silent")                                # a model on this PC is waited for, never asked twice
    here.ask_again = False
    threading.Timer(0.3, here.free.set).start()
    assert list(ProviderChain([here], 0.1).stream("s", "p")) == ["too late"] and here.asked == 1


def test_gemini_retries_when_google_is_overloaded(monkeypatch):
    from craig_transcriber.llm import gemini

    class Busy(Exception):
        code = 503

    calls = []

    class Models:
        def generate_content(self, **kw):
            calls.append(kw["model"])
            if len(calls) < 3:
                raise Busy("503 UNAVAILABLE. This model is currently experiencing high demand.")
            return type("R", (), {"text": "answer", "candidates": []})()

    class Pool:
        keys = ["k"]
        def current(self): return "key 1", type("C", (), {"models": Models()})()
        def count_call(self, label): pass
        def refresh(self): pass
        def known_as(self, name): pass
        def mark_exhausted(self, label): raise AssertionError("a busy server is not a used-up quota")

    monkeypatch.setattr(gemini, "RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(gemini.GeminiProvider, "_config", lambda *a: None)
    provider = gemini.GeminiProvider.__new__(gemini.GeminiProvider)
    provider.model, provider.thinking_budget, provider.pool = "m", None, Pool()  # type: ignore[assignment]
    assert provider.complete("s", "p") == "answer" and len(calls) == 3

    calls.clear()
    monkeypatch.setattr(gemini, "RETRY_DELAYS", (0,))
    with pytest.raises(LLMUnavailable, match="high demand"):
        provider.complete("s", "p")


def test_heuristic_split():
    parts = heuristic_split("Who leads the cult? And what do the guardians want?", 4)
    assert len(parts) == 2
