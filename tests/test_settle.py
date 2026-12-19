"""A session's note compared with what the site has, and what the group settles from it."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.llm.base import LLMProvider
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.prompts import format_sources
from craig_transcriber.rag.settle import Settled, find_points, hear
from craig_transcriber.server.app import create_app

from conftest import FakeEmbedder, FakeLLM, FakeReranker

POINTS = {"points": [
    {"kind": "conflict", "topic": "Who checked the altar", "note": "Kael made the religion check on the altar.",
     "site": "Arnok made the religion check on the altar."},
    {"kind": "new", "topic": "The long rest", "note": "The party took a long rest by the altar.", "site": ""},
    {"kind": "conflict", "topic": "Nothing said", "note": "", "site": "a point with no note is dropped"},
]}
HEARD = {"heard": [
    {"point": 1, "at": "00:00:15", "speaker": "Arnok", "quote": "I make a religion check on the altar", "backs": "site"},
    {"point": 2, "at": "00:06:40", "speaker": "Kael", "quote": "يلا نعمل long rest", "backs": "note"},
    {"point": 2, "at": "09:99:99", "speaker": "Kael", "quote": "a time it never read", "backs": "note"},
    {"point": 7, "at": "00:00:10", "speaker": "DM", "quote": "no such point", "backs": "note"},
]}


class Scripted(LLMProvider):
    """The AI's answers, by which of the two questions it's asked."""
    name = "scripted"

    def __init__(self):
        self.asked = []

    def describe(self):
        return "scripted"

    def complete(self, system, prompt, *, schema=None, temperature=0.2, images=None):
        self.asked.append((system, prompt))
        return json.dumps(POINTS if "points" in json.dumps(schema) else HEARD, ensure_ascii=False)

    def stream(self, system, prompt, *, temperature=0.2):
        yield ""


SEGMENTS = [{"speaker": "Dungeon Master", "start_s": 10.0, "end_s": 14.0, "text": "انت شايف الـ altar قدامك"},
            {"speaker": "Arnok", "start_s": 15.0, "end_s": 18.0, "text": "I make a religion check on the altar"},
            {"speaker": "Kael", "start_s": 400.0, "end_s": 404.0, "text": "يلا نعمل long rest"}]


def test_the_points_and_what_was_said_about_them():
    llm = Scripted()
    recap = {"happened": "Arnok checked the altar.", "stopped": "", "open": []}
    points = find_points(llm, "Session 3", "Kael checked the altar, then they rested.", recap, ["An older note."],
                         party="VAKT", glossary="Valthoraak")
    assert [(p["id"], p["kind"]) for p in points] == [("p1", "conflict"), ("p2", "new")]
    system, prompt = llm.asked[0]
    assert "VAKT" in system and "Valthoraak" in system
    assert "Arnok checked the altar." in prompt and "An older note." in prompt and "THE NEW NOTE" in prompt
    calls = hear(llm, points, [("ABC123", SEGMENTS)])
    assert calls == 1 and "[00:00:15] Arnok:" in llm.asked[1][1]
    assert points[0]["heard"] == [{"part": "ABC123", "at": "00:00:15", "s": 15, "speaker": "Arnok",
                                   "quote": "I make a religion check on the altar", "backs": "site"}]
    assert len(points[1]["heard"]) == 1                     # the line at a time it never read is left out
    assert (points[0]["table"], points[1]["table"]) == ("site", "note")


def test_settling_the_points(tmp_path):
    settled = Settled(tmp_path / "settled")
    cid = settled.start("ABC123", "Session 3", 3, "data/documents/sessions/Session 3.txt", "Session 3", "h1")
    assert settled.compared("ABC123", "data/documents/sessions/Session 3.txt", "h1")
    points = find_points(Scripted(), "Session 3", "note", None, [])
    settled.finish("ABC123", cid, points, "scripted", 2)
    assert settled.waiting() == 2
    with pytest.raises(ValueError):
        settled.answer("ABC123", cid, "p2", "site", "", "Hazem")           # nothing on the site to take
    with pytest.raises(ValueError):
        settled.answer("ABC123", cid, "p1", "own", "  ", "Hazem")          # their own words, empty
    settled.answer("ABC123", cid, "p1", "own", "Kael and Arnok both checked the altar.", "Hazem")
    settled.answer("ABC123", cid, "p2", "skip", "", "Hazem")
    data = settled.get("ABC123")
    assert [f["text"] for f in data["facts"]] == ["Kael and Arnok both checked the altar."] and settled.waiting() == 0
    with pytest.raises(ValueError):
        settled.answer("ABC123", cid, "p1", "note", "", "Hazem")           # settled already
    settled.undo("ABC123", cid, "p1")
    assert settled.get("ABC123")["facts"] == [] and settled.waiting() == 1
    settled.answer("ABC123", cid, "p1", "note", "", "Hazem")
    [fact] = settled.get("ABC123")["facts"]
    assert fact["text"] == "Kael made the religion check on the altar." and fact["choice"] == "note"
    settled.remove_fact("ABC123", fact["id"])                               # taken back: the point is open again
    assert settled.waiting() == 1
    # a compare cut short by a restart says so
    again = settled.start("ABC123", "Session 3", 3, "data/documents/sessions/Other.txt", "Other", "h2")
    fresh = Settled(tmp_path / "settled")
    [c] = [c for c in fresh.get("ABC123")["compares"] if c["id"] == again]
    assert c["status"] == "failed" and "restarted" in c["error"]


def test_a_note_renumbered_leaves_its_compares_with_nothing_settled(tmp_path):
    settled = Settled(tmp_path / "settled")
    old, new = "data/documents/sessions/Session 4.pdf", "data/documents/sessions/Session 5.pdf"
    open_one = settled.start("notes-4", "Session 4", 4, old, "Session 4.pdf", "h1")
    settled.finish("notes-4", open_one, find_points(Scripted(), "Session 4", "note", None, []), "scripted", 1)
    kept = settled.start("ABC123", "Session 3", 3, old, "Session 4.pdf", "h1")
    settled.finish("ABC123", kept, find_points(Scripted(), "Session 3", "note", None, []), "scripted", 1)
    settled.answer("ABC123", kept, "p2", "note", "", "Hazem")
    settled.moved(old, new)
    assert settled.get("notes-4")["compares"] == []
    [c] = settled.get("ABC123")["compares"]
    assert (c["note"], c["title"]) == (new, "Session 5.pdf") and len(settled.get("ABC123")["facts"]) == 1


def test_settled_facts_are_marked_for_the_chats():
    text = format_sources([{"n": 1, "title": "Session 3: settled from the notes", "heading": "Settled: who", "location": "",
                            "text": "Kael checked the altar.", "kind": "settled"}])
    assert "final word" in text


def wait(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if (got := check()):
            return got
        time.sleep(0.05)
    raise AssertionError("waited too long")


def test_a_note_for_a_session_already_there_is_compared_and_settled(archive):
    llm = Scripted()
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=llm)
    with TestClient(create_app(engine, warm_up=False)) as c:
        assert c.put("/api/sessions/ABC123/number", json={"number": 3}).status_code == 200
        # the first word on session 4: nothing to compare it with
        first = c.post("/api/documents", files=[("files", ("Session 4.txt", b"They met Valthoraak.", "text/plain"))],
                       data={"kind": "session"}).json()
        assert first["compared"][0]["started"] is False and "first word" in first["compared"][0]["why"]
        # a note for session 3, which has a recording: compared at once
        r = c.post("/api/documents", files=[("files", ("our evening.txt", b"Kael checked the altar, then they rested.", "text/plain"))],
                   data={"kind": "session", "session": "3"}).json()
        [started] = r["compared"]
        assert started["started"] and started["session"] == "ABC123" and started["calls"] == 2
        view = wait(lambda: (v := c.get("/api/settled").json())["waiting"] == 2 and v)
        [s] = view["sessions"]
        assert s["parts"] == ["ABC123"] and s["title"].startswith("Session 3")
        [cmp] = s["compares"]
        assert cmp["status"] == "ready" and cmp["calls"] == 2 and cmp["points"][0]["table"] == "site"
        assert c.get("/api/status").json()["settle"] == 2
        # the conflict: their own words; the new one: as the note says
        url = f"/api/settled/ABC123/{cmp['id']}"
        assert c.post(f"{url}/p1", json={"choice": "own", "text": "Arnok checked the altar; Kael watched."}).status_code == 200
        view = c.post(f"{url}/p2", json={"choice": "note"}).json()
        assert [f["text"] for f in view["sessions"][0]["facts"]] == ["Arnok checked the altar; Kael watched.",
                                                                      "The party took a long rest by the altar."]
        assert view["waiting"] == 0 and c.post(f"{url}/p2", json={"choice": "maybe"}).status_code == 422
        # in the archive soon after, for the chats
        docs = wait(lambda: [d for d in engine.documents() if d["kind"] == "settled"])
        assert docs[0]["title"] == "Session 3: settled from the notes" and docs[0]["passages"] >= 1
        assert c.delete(f"{url}/p2").json()["waiting"] == 1
        # a fact taken back at its own address, which the undo's /{cid}/{pid} would otherwise catch
        [fact] = c.get("/api/settled").json()["sessions"][0]["facts"]
        view = c.delete(f"/api/settled/ABC123/facts/{fact['id']}").json()
        assert view["sessions"][0]["facts"] == [] and view["waiting"] == 2
        # compared again on purpose, by hand
        assert c.post("/api/settled/compare", json={"note": "data/documents/sessions/Session 3.txt"}).json()["started"]
        assert c.post("/api/settled/compare", json={"note": "data/documents/nothing.txt"}).status_code == 404
