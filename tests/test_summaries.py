"""The sessions' summaries to download: one or several in one file, as Markdown or text."""

import json
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.llm.base import Busy, LLMProvider, LLMUnavailable, ProviderChain
from craig_transcriber.rag import details as details_mod
from craig_transcriber.rag.details import Details
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import Lore
from craig_transcriber.rag.party import Party
from craig_transcriber.server.app import create_app
from craig_transcriber.sessions import set_session_number

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def moment(session, what, at=None, **more):
    return {"session": session, "session_title": session, "at": at, "clock": f"00:00:{at:02d}" if at else "", "what": what} | more


def put(archive, name, data):
    path = archive.root / "data" / "lore" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def site(archive):
    """Session 2, recorded in two parts, and Session 1, which has only notes."""
    transcripts = archive.root / "data" / "transcripts"
    for sid, start in (("ABC123", "2026-08-29T20:19:26Z"), ("DEF456", "2026-08-29T23:19:26Z")):
        (transcripts / sid).mkdir(exist_ok=True)
        (transcripts / sid / "recording.json").write_text(json.dumps({"Recording": sid, "Start time": start}))
        if sid != "ABC123":
            (transcripts / sid / "transcript.json").write_text((transcripts / "ABC123" / "transcript.json").read_text("utf-8"), "utf-8")
        set_session_number(transcripts / sid, 2)
    notes = archive.root / "data" / "documents" / "sessions"
    notes.mkdir()
    (notes / "Session 1.md").write_text("# The ship\n\nThey landed in Klifra.", encoding="utf-8")
    put(archive, "recaps/ABC123.json", {"session": "ABC123", "parts": ["ABC123", "DEF456"], "title": "Session 2",
                                        "happened": "They found the altar.", "stopped": "At the door.", "open": ["Who built it?"]})
    put(archive, "npcs/chris.json", {"npc": "chris", "id": "chris", "name": "Chris", "summary": "A knight.", "seen": [
        moment("DEF456", "Chris leaves.", 5), moment("ABC123", "Chris arrives.", 30, looks="Tall."),
        moment("XYZ", "Chris in another session.", 1)]})
    put(archive, "notes/altar.json", {"note": "altar", "topic": "Place", "title": "The Altar", "kind": "shrine", "text": "Old stone.",
                                      "seen": [moment("ABC123", "The party kneels.", 10, been=True)]})
    put(archive, "settled/ABC123.json", {"session": "ABC123", "facts": [{"id": "f1", "text": "The altar was broken."}], "compares": []})
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    return TestClient(create_app(engine, warm_up=False))


def test_one_session_with_all_that_was_found_in_it(archive):
    r = site(archive).get("/api/summaries", params={"session": "DEF456"})       # either part names the session
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert unquote(r.headers["content-disposition"]).endswith("Session 2 summary.md")
    text = r.text
    for said in ("## Session 2", "They found the altar.", "At the door.", "- Who built it?", "The altar was broken.",
                 "**Chris**: A knight. Looks: Tall.", "**The Altar (shrine; the party was there)**: Old stone."):
        assert said in text
    assert "another session" not in text and "Klifra" not in text
    # in the order it happened: by time, the first recording before the second
    order = [text.index(x) for x in ("part 1", "The party kneels.", "Chris arrives.", "part 2", "Chris leaves.")]
    assert order == sorted(order)


def test_several_in_one_text_file_oldest_first(archive):
    r = site(archive).get("/api/summaries", params={"session": ["ABC123", "notes-1", "DEF456"], "format": "txt"})
    assert r.headers["content-type"].startswith("text/plain")
    assert unquote(r.headers["content-disposition"]).endswith("2 session summaries.txt")
    assert r.text.index("They landed in Klifra.") < r.text.index("They found the altar.")
    assert r.text.count("They found the altar.") == 1 and "**" not in r.text
    assert "No recap has been written" in r.text


def test_what_cant_be_downloaded(archive):
    c = site(archive)
    assert c.get("/api/summaries").status_code == 422
    assert c.get("/api/summaries", params={"session": "ABC123", "format": "pdf"}).status_code == 422
    assert c.get("/api/summaries", params={"session": "nope"}).status_code == 404


class Reader(FakeLLM):
    """Finds one deal and one item in each piece; can run out of calls, or answer nonsense."""
    def __init__(self, calls=99, garbled=False):
        super().__init__()
        self.left, self.garbled, self.asked = calls, garbled, []

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if not self.left:
            raise LLMUnavailable("quota")
        self.left -= 1
        self.asked.append(prompt)
        if self.garbled:
            return "{"
        n = len(self.asked)
        return json.dumps({"details": [
            {"kind": "deal", "line": 1, "quote": "", "title": f"The contract {n}", "text": "500 gold, half in advance, within 10 days.", "weight": 2},
            {"kind": "item", "line": 1, "quote": "", "title": "Lantern", "text": "Dull brass.", "weight": 1},
            {"kind": "item", "line": 1, "quote": "", "title": "Sun Blade", "text": f"Fact {n} about it.", "weight": 3},
            {"kind": "gossip", "line": 1, "quote": "", "title": "x", "text": "Not a kind.", "weight": 1}]})


def lines(*texts):
    return {"id": "ABC123", "title": "Session 2", "segments": [
        {"start_s": 60.0 * n, "end_s": 60.0 * n + 5, "speaker": "DM", "text": t} for n, t in enumerate(texts)]}


def test_the_details_carry_on_after_the_quota_and_when_the_lines_change(tmp_path, monkeypatch):
    monkeypatch.setattr(details_mod, "PIECE", 30)
    store, session = Details(tmp_path), lines("One long line.", "Two long line.", "Three long line.")
    assert len(store.plan(session)["todo"]) == 3
    with pytest.raises(LLMUnavailable):
        store.read(Reader(calls=1), store.plan(session))
    assert store.plan(session)["todo"] == [1, 2] and not store.whole("ABC123")      # what came is kept
    llm = Reader()
    assert store.read(llm, store.plan(session)) == [] and store.whole("ABC123") and store.plan(session) is None
    assert "deal: The contract 1" in llm.asked[0]                                   # it knows what the part before gave
    assert [e["clock"] for e in store.entries("ABC123") if e["kind"] == "deal"] == ["00:00:00", "00:01:00", "00:02:00"]

    # corrected since: the old reading stays until the new one is whole
    after = lines("One long line.", "Two, corrected.", "Three long line.")
    assert store.stale(after) and not store.stale(session)
    with pytest.raises(LLMUnavailable):
        store.read(Reader(calls=2), store.plan(after))
    assert store.stale(after) and len(store.entries("ABC123")) == 9 and store.plan(after)["todo"] == [2]
    store.read(Reader(), store.plan(after))
    assert not store.stale(after) and store.plan(after) is None

    # an answer that can't be read is asked again by the next run, not taken for nothing found
    other = lines("Something else.") | {"id": "DEF456"}
    assert store.read(Reader(garbled=True), store.plan(other)) == [1]
    assert store.plan(other)["todo"] == [0] and not store.whole("DEF456")


def test_the_details_are_in_the_summary(archive):
    c = site(archive)
    assert c.get("/api/summaries/detailed").json() == {"recordings": []}
    lore = Lore(archive, Party(archive))
    llm = Reader()
    for s in lore.party.sessions():
        lore.details.read(llm, lore.details.plan(s))
    assert set(c.get("/api/summaries/detailed").json()["recordings"]) == {"ABC123", "DEF456"}
    text = c.get("/api/summaries", params={"session": "ABC123"}).text
    assert "### Deals and trades" in text and "**[part 1, 00:00:10] The contract 1**: 500 gold, half in advance" in text
    assert text.count("Sun Blade (important)") == 1 and "Fact 1 about it. Fact 2 about it." in text     # one thing, told once
    assert text.index("Sun Blade") < text.index("Lantern") and "Not a kind." not in text                 # the weightiest first
    # taken off with the rest of what was found in the session
    r = c.post("/api/sessions/delete", json={"recordings": ["ABC123", "DEF456"]}).json()
    assert "data/lore/details/ABC123.json" in r["moved"]
    assert c.get("/api/summaries/detailed").json() == {"recordings": []}


def test_a_busy_google_is_waited_for_and_then_the_piece_is_left_for_the_next_run(tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr(details_mod, "PIECE", 30)
    monkeypatch.setattr(details_mod.time, "sleep", slept.append)

    class Model(LLMProvider):
        """Busy for the calls numbered in `busy`."""
        def __init__(self, busy):
            self.busy, self.n, self.reader = busy, 0, Reader()

        def complete(self, *args, **more):
            self.n += 1
            if self.n in self.busy:
                raise Busy("503")
            return self.reader.complete(*args, **more)

    class Out(LLMProvider):
        def complete(self, *args, **more):
            raise LLMUnavailable("out of calls")

    store, session = Details(tmp_path), lines("One long line.", "Two long line.", "Three long line.")
    # the first piece: busy twice, then in. The second: busy every time, left. The third is read all the same
    chain = ProviderChain([Model({1, 2, 4, 5, 6}), Out()])          # one busy among them is worth the wait
    assert store.read(chain, store.plan(session)) == [2]
    assert slept == [60, 240, 60, 240] and store.plan(session)["todo"] == [1]
    slept.clear()
    with pytest.raises(LLMUnavailable):                                 # out of calls: no waiting helps
        store.read(ProviderChain([Out()]), store.plan(session))
    assert slept == []
    down = Model(range(99))
    with pytest.raises(Busy):                                           # down for good: it stops, for few calls
        store.read(down, store.plan(session | {"id": "DEF456"}))
    assert down.n == 4 and slept == [60, 240]
