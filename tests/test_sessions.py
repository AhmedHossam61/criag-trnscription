import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import importer
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.sessions import parse_number, read_info, session_title, set_session_number
from craig_transcriber.transcription.pipeline import check_recording_match

from conftest import FakeEmbedder, FakeLLM, FakeReranker


@pytest.fixture
def two_sessions(archive):
    """The tiny archive plus a second session, and the rules found in the first."""
    other = archive.root / "data" / "transcripts" / "XYZ789"
    other.mkdir()
    (other / "recording.json").write_text(json.dumps({"Recording": "XYZ789", "Start time": "2026-09-05T19:00:00Z"}))
    (other / "transcript.json").write_text(json.dumps({"segments": [
        {"speaker": "Dungeon Master", "start_s": 5.0, "end_s": 9.0, "text": "the dragon lands on the altar"},
        {"speaker": "Kael", "start_s": 12.0, "end_s": 15.0, "text": "I hide behind the altar"},
    ]}), encoding="utf-8")
    found = archive.root / "data" / "rules" / "sessions"
    found.mkdir(parents=True)
    (found / "ABC123.json").write_text(json.dumps({"title": "Rules from Session 2026-08-29 (ABC123)", "rules": [
        {"id": "s-1", "page": "sessions", "kind": "ruling", "text": "Religion checks on altars use Wisdom.",
         "session": "ABC123", "session_title": "Session 2026-08-29 (ABC123)", "at": 15.0, "clock": "00:00:15"}]}))
    return archive


@pytest.fixture
def engine(two_sessions):
    engine = RagEngine(two_sessions, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


# -- the number, in the files ---------------------------------------------------

def test_titles_and_numbers(tmp_path):
    assert session_title(tmp_path, {"Recording": "v3ow", "Start time": "2026-11-21T17:15:12Z"}) == "Session 2026-11-21 (v3ow)"
    assert session_title(tmp_path, {"Recording": "v3ow", "Start time": "2026-11-21T17:15:12Z", "Session": "19"}) \
        == "Session 19 (2026-11-21)"
    assert session_title(tmp_path, {"Session": "4"}) == "Session 4"
    assert session_title(tmp_path, {"Session": "soon"}) == f"Session {tmp_path.name}"   # a bad value is ignored
    assert parse_number(" 19 ") == 19 and parse_number("") is None and parse_number(None) is None
    for bad in ("0", "-3", "nineteen", "10000", "1.5"):
        with pytest.raises(ValueError):
            parse_number(bad)


def test_numbering_a_folder_writes_recording_json_and_the_header(tmp_path):
    folder = tmp_path / "v3ow"
    folder.mkdir()
    with pytest.raises(FileNotFoundError):
        set_session_number(folder, 19)
    (folder / "transcript.json").write_text('{"segments": []}')
    (folder / "recording.json").write_text(json.dumps({"Recording": "v3ow", "Min gap s": "1.5"}))
    txt = "# Recording: v3ow\n# Start time: 2026-11-21\n\n\n[00:00:01] Dungeon Master:\n  hi\n"
    (folder / "transcript.txt").write_text(txt, encoding="utf-8")
    (folder / "transcript-uncorrected.txt").write_text("\n[00:00:01] Dungeon Master:\n  hi\n", encoding="utf-8")

    set_session_number(folder, 19)
    assert read_info(folder) == {"Recording": "v3ow", "Min gap s": "1.5", "Session": "19"}
    assert (folder / "transcript.txt").read_text(encoding="utf-8").startswith(
        "# Recording: v3ow\n# Start time: 2026-11-21\n# Session: 19\n\n\n[00:00:01]")
    assert (folder / "transcript-uncorrected.txt").read_text(encoding="utf-8").startswith("# Session: 19\n\n\n[00:00:01]")
    set_session_number(folder, 20)
    assert (folder / "transcript.txt").read_text(encoding="utf-8").count("# Session:") == 1
    set_session_number(folder, None)                 # taking it away leaves the files as they were
    assert "Session" not in read_info(folder)
    assert (folder / "transcript.txt").read_text(encoding="utf-8") == txt
    assert (folder / "transcript-uncorrected.txt").read_text(encoding="utf-8") == "\n[00:00:01] Dungeon Master:\n  hi\n"


def test_a_resumed_transcription_keeps_the_number(tmp_path):
    (tmp_path / "recording.json").write_text(json.dumps({"Recording": "v3ow", "Min gap s": "1.5", "Session": "19"}))
    info = {"Recording": "v3ow"}                      # Craig's info.txt never has one
    check_recording_match(tmp_path, info, 1.5)
    assert info["Session"] == "19" and read_info(tmp_path)["Session"] == "19"
    info = {"Recording": "v3ow", "Session": "20"}     # --session on this run wins
    check_recording_match(tmp_path, info, 1.5)
    assert read_info(tmp_path)["Session"] == "20"


def test_import_with_a_session_number(tmp_path):
    old = tmp_path / "old.txt"
    old.write_text("# Recording: OLD1\n# Start time: 2026-03-14\n\n[00:00:06] Dungeon Master: welcome back\n",
                   encoding="utf-8")
    names = tmp_path / "names.txt"
    names.write_text("", encoding="utf-8")
    root = tmp_path / "transcripts"
    importer.main([str(old), "--session", "5", "--output-root", str(root), "--speaker-map", str(names)])
    assert read_info(root / "OLD1")["Session"] == "5"
    assert session_title(root / "OLD1") == "Session 5 (2026-03-14)"
    with pytest.raises(SystemExit):
        importer.main([str(old), str(old), "--session", "5", "--output-root", str(root)])
    with pytest.raises(SystemExit):
        importer.main([str(old), "--session", "0", "--output-root", str(root)])


# -- focusing a chat ------------------------------------------------------------

def test_the_story_chat_can_search_one_session(engine):
    abc, xyz = "data/transcripts/ABC123/transcript.json", "data/transcripts/XYZ789/transcript.json"
    everything = engine.retriever().search("the altar", 6, scope="story")
    assert {h.passage.doc_id for h in everything} >= {abc, xyz}
    only = engine.retriever(focus=[xyz]).search("the altar", 6, scope="story")
    assert only and {h.passage.doc_id for h in only} == {xyz}
    # a focus that names nothing in this chat leaves it searching everything
    rules_only = engine.retriever(focus=["data/rules/sessions/ABC123.json"]).search("the altar", 6, scope="story")
    assert {h.passage.doc_id for h in rules_only} == {h.passage.doc_id for h in everything}


def test_asking_with_a_focus(engine):
    xyz = "data/transcripts/XYZ789/transcript.json"
    events = list(engine.ask("What happened at the altar?", mode="single", focus=[xyz, "data/gone.md"]))
    route = next(e for e in events if e["type"] == "route")
    sources = next(e for e in events if e["type"] == "sources")["sources"]
    assert route["focus"] == ["Session 2026-09-05 (XYZ789)"]          # the deleted file just drops out
    assert sources and all(s["doc_id"] == xyz for s in sources)
    assert "limited the search to: Session 2026-09-05 (XYZ789)" in engine.llm.prompts[-1][1]
    events = list(engine.ask("What happened at the altar?", mode="single", focus=["data/gone.md"]))
    assert next(e for e in events if e["type"] == "route")["focus"] == []
    assert "limited the search" not in engine.llm.prompts[-1][1]


def test_focus_options_list_sessions_documents_and_rules(engine):
    options = engine.focus_options()
    story = {g["group"]: g["items"] for g in options["story"]}
    assert [i["title"] for i in story["Sessions"]] == ["Session 2026-08-29 (ABC123)", "Session 2026-09-05 (XYZ789)"]
    assert {i["title"] for i in story["Documents"]} == {"campaign notes", "rules"}
    rules = {g["group"]: g["items"] for g in options["rules"]}
    assert rules["Your rules"] == [{"ids": ["data/rules/sessions/ABC123.json"], "title": "Rules found in the sessions",
                                    "detail": "1 session"}]


# -- numbering on the site ------------------------------------------------------

def test_numbering_a_session_on_the_site_renames_it_everywhere(engine, two_sessions):
    engine.embedder.texts_encoded = 0
    with TestClient(create_app(engine, warm_up=False)) as c:
        r = c.put("/api/sessions/XYZ789/number", json={"number": 19})
        assert r.status_code == 200 and r.json()["title"] == "Session 19 (2026-09-05)" and r.json()["indexed"]
        c.put("/api/sessions/ABC123/number", json={"number": 18})

        assert engine.embedder.texts_encoded == 0          # renamed, not embedded again
        titles = {p.title for p in engine.index.passages if p.kind == "transcript"}
        assert titles == {"Session 18 (2026-08-29)", "Session 19 (2026-09-05)"}
        assert any(p.title == "Rules from Session 18 (2026-08-29)" for p in engine.index.passages)
        hits = engine.retriever().search("session 19", 3, scope="story")
        assert hits[0].passage.title == "Session 19 (2026-09-05)"     # the keyword search knows the number

        sessions = [d for d in c.get("/api/documents").json()["documents"] if d["kind"] == "transcript"]
        assert {(d["session"], d["number"]) for d in sessions} == {("ABC123", 18), ("XYZ789", 19)}
        story = {g["group"]: g["items"] for g in c.get("/api/focus").json()["story"]}
        assert [i["title"] for i in story["Sessions"]] == ["Session 18 (2026-08-29)", "Session 19 (2026-09-05)"]
        groups = c.get("/api/rules/sessions").json()["sessions"]
        assert groups[0]["title"] == "Session 18 (2026-08-29)"
        assert groups[0]["rules"][0]["session_title"] == "Session 18 (2026-08-29)"   # not the copy saved with it

        assert c.put("/api/sessions/XYZ789/number", json={"number": None}).json()["title"] == "Session 2026-09-05 (XYZ789)"
        assert c.put("/api/sessions/XYZ789/number", json={"number": 0}).status_code == 422
        assert c.put("/api/sessions/NOPE/number", json={"number": 3}).status_code == 404
        assert c.put("/api/sessions/..%2F..%2Fconfig/number", json={"number": 3}).status_code == 404

        r = c.post("/api/chat", json={"question": "What happened at the altar?", "mode": "single",
                                      "focus": ["data/transcripts/ABC123/transcript.json"]})
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        assert next(e for e in events if e["type"] == "route")["focus"] == ["Session 18 (2026-08-29)"]


def test_only_admins_and_dms_number_sessions(engine, two_sessions):
    save_users(two_sessions.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password")) for n, role in
                (("Ahmed", "admin"), ("Hazem", "dm"), ("Seif", "member"))])
    with TestClient(create_app(engine, warm_up=False)) as c:
        for name, allowed in (("Seif", False), ("Hazem", True), ("Ahmed", True)):
            c.post("/login", data={"name": name, "password": "a-long-password"})
            r = c.put("/api/sessions/ABC123/number", json={"number": 7})
            assert r.status_code == (200 if allowed else 403)
        c.post("/login", data={"name": "Seif", "password": "a-long-password"})
        detail = c.put("/api/sessions/ABC123/number", json={"number": 7}).json()["detail"]
        assert detail == "only the DM or an admin can number the sessions"
