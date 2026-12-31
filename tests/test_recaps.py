""""Previously on...": each session's recap, written by the AI, corrected by the DM, read in the DM's voice."""

import json
import time

from fastapi.testclient import TestClient

from craig_transcriber.rag import recaps as recaps_mod
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.recaps import Recaps, plan_recaps, previous, story_sessions, voiced_text, write_recap
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker
from test_art import MP3, WAV, FakeVoices


def session(sid, number=None, date="2026-11-21", name="", lines=("We reach Klifra.",), order=0):
    return {"id": sid, "title": f"Session {date}", "number": number, "date": date, "name": name, "order": order,
            "segments": [{"start_s": 60.0 * n, "speaker": "DM", "text": t} for n, t in enumerate(lines)]}


class Writer(FakeLLM):
    """Answers a recap, and keeps what it was asked."""
    def __init__(self):
        super().__init__()
        self.asked = []

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        self.asked.append((prompt, bool(schema)))
        if not schema:
            return "- they reach Klifra"
        return json.dumps({"happened": "The party reached Klifra.", "stopped": "They rest at the tavern.",
                           "open": ["Who sent the letter?", ""]})


def test_two_recordings_of_one_session_are_one_recap(tmp_path, monkeypatch):
    sessions = [session("a", 4, order=1), session("b", 4, order=2), session("c", None, "2026-11-28", order=3)]
    groups = story_sessions(sessions)
    assert [(g["key"], g["parts"], g["title"]) for g in groups] == [("a", ["a", "b"], "Session 4"), ("c", ["c"], "Session 2026-11-28")]

    store, llm = Recaps(tmp_path / "recaps"), Writer()
    recap = write_recap(llm, groups[0], party="VAKT")
    assert recap["open"] == ["Who sent the letter?"] and recap["parts"] == ["a", "b"] and len(llm.asked) == 1
    store.save(recap)
    assert [s["key"] for s in plan_recaps(store, sessions)] == ["c"]
    assert previous(store, sessions, "c")["session"] == "a"
    assert voiced_text(recap, "VAKT") == ("Previously, on VAKT. The party reached Klifra. They rest at the tavern. "
                                          "Still open: Who sent the letter?.")

    # a long session is read in pieces, then written from what each holds
    monkeypatch.setattr(recaps_mod, "PIECE", 40)
    long = story_sessions([session("d", 5, lines=["word " * 20, "more " * 20])])[0]
    llm = Writer()
    write_recap(llm, long, before=recap)
    assert [bool(schema) for _, schema in llm.asked] == [False, False, True]          # two pieces, then the recap
    assert "The party reached Klifra." in llm.asked[-1][0]                # the session before goes with it

    edited = store.edit("a", {"happened": "The party reached Klifra at dusk."}, "Rica")
    assert edited["edited_by"] == "Rica" and edited["stopped"] == "They rest at the tavern."
    assert not store.voiced("a", "VAKT")
    store.keep_audio("a", b"ID3sound", voiced_text(edited, "VAKT"))
    assert store.voiced("a", "VAKT")
    store.edit("a", {"open": []}, "Rica")
    assert not store.voiced("a", "VAKT") and not store.audio("a").exists()   # read again after an edit


def test_the_dm_corrects_a_recap_and_the_dms_voice_reads_it(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                        for n, role in (("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=Writer())
    voice = FakeVoices("this-pc")

    def client(name):
        c = TestClient(create_app(engine, warm_up=False, voice_maker=lambda names: [voice]))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    seif, rica = client("Seif"), client("Rica")
    view = seif.get("/api/recaps").json()
    assert view["recaps"] == [] and view["missing"] >= 1 and not view["can_edit"]
    assert seif.post("/api/recaps/write").status_code == 403
    assert rica.post("/api/recaps/write").status_code == 200
    for _ in range(100):
        view = rica.get("/api/recaps").json()
        if not view["writing"]["running"]:
            break
        time.sleep(0.05)
    assert view["missing"] == 0 and view["recaps"][0]["happened"] == "The party reached Klifra."
    key = view["recaps"][0]["session"]

    assert seif.put(f"/api/recaps/{key}", json={"happened": "Nope."}).status_code == 403
    assert rica.put(f"/api/recaps/{key}", json={"happened": "They reached Klifra."}).json()["happened"] == "They reached Klifra."

    assert seif.post(f"/api/recaps/{key}/voice").status_code == 422          # the DM's voice isn't made yet
    rica.post("/api/art/dm/voices", files=[("files", ("one.mp3", MP3, "audio/mpeg"))], data={"texts": json.dumps(["Hail."])})
    assert rica.post("/api/art/dm/clone").status_code == 200
    assert seif.post(f"/api/recaps/{key}/voice").status_code == 200          # anyone's first play makes it
    for _ in range(100):
        now = seif.get(f"/api/recaps/{key}").json()
        if not now["voicing"]:
            break
        time.sleep(0.05)
    assert now["audio"] and seif.get(now["audio"]).content.startswith(b"ID3Previously")
    assert voice.said[-1][1].startswith("Previously") and "They reached Klifra." in voice.said[-1][1]
    said = len(voice.said)
    seif.post(f"/api/recaps/{key}/voice")
    assert len(voice.said) == said                                           # kept: not said again


def test_a_session_nobody_recorded_shows_its_recap(archive):
    """Sessions 1 to 5 have only the players' notes: their recaps come first, not left out."""
    notes = archive.root / "data" / "documents" / "sessions"
    notes.mkdir(parents=True, exist_ok=True)
    for n in (1, 2):
        (notes / f"Session {n}.txt").write_text(f"We sailed on the Atlantic Titan, day {n}.", encoding="utf-8")
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=Writer())
    with TestClient(create_app(engine, warm_up=False)) as c:
        recorded = [r["session"] for r in c.get("/api/recaps").json()["recaps"]]
        for n in (2, 1, 9):         # nothing on the site is Session 9: its recap has no place
            engine.lore.recaps.save({"session": f"notes-{n}", "parts": [], "title": f"Session {n}", "happened": f"Day {n}.",
                                     "stopped": "", "open": [], "written": "2026-12-31 13:58"})
        view = c.get("/api/recaps").json()
        shown = [r["session"] for r in view["recaps"]]
        assert [s for s in shown if s.startswith("notes-")] == ["notes-1", "notes-2"] and len(shown) == len(recorded) + 2
        assert not any(r["recordings_changed"] for r in view["recaps"])
        assert c.put("/api/recaps/notes-1", json={"happened": "They sailed."}).json()["happened"] == "They sailed."


def test_a_recording_moved_to_another_session_has_its_recap_written_again(tmp_path):
    from craig_transcriber.rag.recaps import moved
    store = Recaps(tmp_path / "recaps")
    both = [session("a", 4, order=1), session("b", 4, order=2)]
    store.save(write_recap(Writer(), story_sessions(both)[0]))
    assert plan_recaps(store, both) == []
    # "b" was Session 5 all along: Session 4's recap still tells both
    apart = [session("a", 4, order=1), session("b", 5, order=2)]
    assert [s["key"] for s in plan_recaps(store, apart)] == ["a", "b"]
    assert moved(store.get("a"), apart)
    # corrected by the DM: their words aren't written over; the page asks them instead
    store.edit("a", {"happened": "Only Klifra."}, "Rica")
    assert [s["key"] for s in plan_recaps(store, apart)] == ["b"] and moved(store.get("a"), apart)
    assert not moved(store.get("a"), both)


def test_a_recap_is_written_again_when_its_lines_changed(tmp_path):
    store, llm = Recaps(tmp_path / "recaps"), Writer()
    before, after = [session("a", 4)], [session("a", 4, lines=("We reach Danafor.",))]
    store.save(write_recap(llm, story_sessions(before)[0], party="VAKT"))
    assert plan_recaps(store, before, changed=True) == []
    assert plan_recaps(store, after) == []                                 # `scribe recaps` asks for it: changed=True
    assert [s["key"] for s in plan_recaps(store, after, changed=True)] == ["a"]
    store.edit("a", {"happened": "The party reached Danafor."}, "Rica")    # the DM's own words are left alone
    assert plan_recaps(store, after, changed=True) == []
