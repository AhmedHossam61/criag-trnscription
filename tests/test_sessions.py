import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import importer
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.sessions import (notes_session, parse_date, parse_name, parse_number, parse_time, read_info,
                                        session_date, session_name, session_time, session_title, set_session_number,
                                        update_session)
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
    # the recording's id isn't in it: the day, and the number and name once it has them
    assert session_title(tmp_path, {"Recording": "v3ow", "Start time": "2026-11-21T17:15:12Z"}) == "Session 2026-11-21"
    assert session_title(tmp_path, {"Recording": "v3ow", "Start time": "2026-11-21T17:15:12Z", "Session": "19"})         == "Session 19 (2026-11-21)"
    assert session_title(tmp_path, {"Session": "4"}) == "Session 4"
    assert session_title(tmp_path, {"Session": "soon"}) == f"Session {tmp_path.name}"   # a bad value is ignored
    assert session_title(tmp_path, {"Session": "19", "Start time": "2026-11-21", "Title": "The siege"})         == "Session 19: The siege (2026-11-21)"
    assert session_title(tmp_path, {"Recording": "v3ow", "Start time": "2026-11-21", "Title": "The siege"})         == "Session 2026-11-21: The siege"
    assert parse_number(" 19 ") == 19 and parse_number("") is None and parse_number(None) is None
    for bad in ("0", "-3", "nineteen", "10000", "1.5"):
        with pytest.raises(ValueError):
            parse_number(bad)


def test_two_recordings_of_one_session_are_its_parts(tmp_path):
    def recording(name, start, **extra):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "transcript.json").write_text('{"segments": []}')
        (folder / "recording.json").write_text(json.dumps({"Recording": name, "Start time": start, **extra}))
        return folder

    late = recording("late", "2026-11-21T23:26:50Z")      # Craig stopped and started again
    early = recording("early", "2026-11-21T17:15:12Z")
    other = recording("other", "2026-10-24T16:58:59Z")
    assert [session_title(f) for f in (early, late, other)] \
        == ["Session 2026-11-21, part 1", "Session 2026-11-21, part 2", "Session 2026-10-24"]
    # numbered alike, they are one session wherever the day is; numbered apart, two
    set_session_number(early, 19)
    assert session_title(early) == "Session 19 (2026-11-21)" and session_title(late) == "Session 2026-11-21"
    update_session(late, number=19, date="2026-11-22", name="The siege")
    assert session_title(early) == "Session 19, part 1 (2026-11-21)"
    assert session_title(late) == "Session 19, part 2: The siege (2026-11-22)"
    # the same evening, the second part begun at 01:26 on the table's clock: still the second
    update_session(late, date="2026-11-21", time="01:26", name=None)
    assert session_title(late) == "Session 19, part 2 (2026-11-21)"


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
    assert route["focus"] == ["Session 2026-09-05"]          # the deleted file just drops out
    assert sources and all(s["doc_id"] == xyz for s in sources)
    assert "limited the search to: Session 2026-09-05" in engine.llm.prompts[-1][1]
    # every file it was kept to gone: it asks, instead of quietly searching everything
    asked = len(engine.llm.prompts)
    events = list(engine.ask("What happened at the altar?", mode="single", focus=["data/gone.md"]))
    assert [e["type"] for e in events] == ["error"] and events[0]["code"] == "focus_gone"
    assert len(engine.llm.prompts) == asked


def test_focus_options_list_sessions_documents_and_rules(engine):
    options = engine.focus_options()
    story = {g["group"]: g["items"] for g in options["story"]}
    assert [i["title"] for i in story["Sessions"]] == ["Session 2026-08-29", "Session 2026-09-05"]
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

        assert c.put("/api/sessions/XYZ789/number", json={"number": None}).json()["title"] == "Session 2026-09-05"
        assert c.put("/api/sessions/XYZ789/number", json={"number": 0}).status_code == 422
        assert c.put("/api/sessions/NOPE/number", json={"number": 3}).status_code == 404
        assert c.put("/api/sessions/..%2F..%2Fconfig/number", json={"number": 3}).status_code == 404

        r = c.post("/api/chat", json={"question": "What happened at the altar?", "mode": "single",
                                      "focus": ["data/transcripts/ABC123/transcript.json"]})
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        assert next(e for e in events if e["type"] == "route")["focus"] == ["Session 18 (2026-08-29)"]


def test_dates_times_names_and_notes_from_file_names(tmp_path):
    info = {"Recording": "v3ow", "Start time": "2026-11-21T23:26:50Z"}
    assert session_date(info) == "2026-11-21" and session_time(info) == ""
    info |= {"Session date": "2026-11-22", "Session time": "1:26", "Title": "  After  midnight "}
    assert session_date(info) == "2026-11-22" and session_time(info) == "01:26" and session_name(info) == "After midnight"
    assert session_title(tmp_path, info) == "Session 2026-11-22: After midnight"
    assert session_date({"Session date": "soon", "Start time": "2026-11-21"}) == "2026-11-21"   # a bad value is ignored
    for bad, parse in (("21/11/2026", parse_date), ("25:00", parse_time), ("7pm", parse_time), ("x" * 121, parse_name)):
        with pytest.raises(ValueError):
            parse(bad)
    assert notes_session("Notes for session 4") == (4, "")
    assert notes_session("Session 05 - 2026-03-14") == (5, "2026-03-14")
    assert notes_session("S12") == (12, "") and notes_session("2026-03-14 recap") == (None, "2026-03-14")
    assert notes_session("Mages and wizards") == (None, "") and notes_session("Lost 3 days") == (None, "")


def test_changing_a_session_on_the_site(engine, two_sessions):
    notes = two_sessions.root / "data" / "documents" / "sessions"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "Session 19.md").write_text("# Recap\n\nThe dragon landed on the altar.", encoding="utf-8")
    (notes / "Session 4 notes.txt").write_text("We met the old man.", encoding="utf-8")
    with TestClient(create_app(engine, warm_up=False)) as c:
        r = c.put("/api/sessions/XYZ789", json={"number": 19, "date": "2026-09-06", "time": "19:15", "name": "The altar"})
        assert r.status_code == 200 and r.json()["indexed"]
        assert {k: r.json()[k] for k in ("number", "date", "time", "name", "title")} == {
            "number": 19, "date": "2026-09-06", "time": "19:15", "name": "The altar", "title": "Session 19: The altar (2026-09-06)"}
        titles = {p.title for p in engine.index.passages if p.kind == "transcript"}
        assert "Session 19: The altar (2026-09-06)" in titles         # the new date and name reached the chats too
        assert read_info(two_sessions.root / "data" / "transcripts" / "XYZ789")["Start time"] == "2026-09-05T19:00:00Z"
        assert c.put("/api/sessions/XYZ789", json={"name": ""}).json()["number"] == 19    # only what's sent changes
        assert c.put("/api/sessions/XYZ789", json={"time": "25:99"}).status_code == 422
        assert c.put("/api/sessions/NOPE", json={"name": "x"}).status_code == 404

        sessions = c.get("/api/sessions").json()["sessions"]
        xyz = next(s for s in sessions if s["session"] == "XYZ789")
        assert (xyz["number"], xyz["date"], xyz["time"], xyz["name"]) == (19, "2026-09-06", "19:15", "")
        assert xyz["indexed"] and xyz["path"] == "data/transcripts/XYZ789/transcript.json"
        assert xyz["speakers"] == ["Dungeon Master", "Kael"] and xyz["length_s"] == 15
        assert [n["title"] for n in xyz["notes"]] == ["Session 19"] and "altar" in xyz["notes"][0]["text"]
        abc = next(s for s in sessions if s["session"] == "ABC123")
        assert abc["rulings"] == 1 and abc["notes"] == []
        alone = [s for s in sessions if s["kind"] == "notes"]           # notes for a session nobody recorded
        assert [(s["number"], s["title"]) for s in alone] == [(4, "Session 4")]


def test_what_a_session_was_about_and_its_transcript(engine, two_sessions, monkeypatch):
    from craig_transcriber.server.api import sessions as app_module
    speakers = two_sessions.root / "speaker_map.txt"
    speakers.write_text("venom* = Lord Riven\nbot* = SKIP\n", encoding="utf-8")
    monkeypatch.setattr(app_module, "default_speaker_map", lambda: speakers)       # where the sessions read it
    folder = two_sessions.root / "data" / "transcripts" / "XYZ789"
    data = json.loads((folder / "transcript.json").read_text(encoding="utf-8"))
    data["segments"] += [{"speaker": "venom6469", "start_s": 700.0, "end_s": 703.0, "text": "The dragon is back, Ember!"},
                         {"speaker": "bot123", "start_s": 710.0, "end_s": 711.0, "text": "now playing"}]
    (folder / "transcript.json").write_text(json.dumps(data), encoding="utf-8")
    npcs = two_sessions.root / "data" / "lore" / "npcs"
    npcs.mkdir(parents=True)
    (npcs / "ember.json").write_text(json.dumps({"id": "ember", "npc": "ember", "name": "Ember", "aliases": ["dragon"]}))
    with TestClient(create_app(engine, warm_up=False)) as c:
        sessions = {s["session"]: s for s in c.get("/api/sessions").json()["sessions"] if s["kind"] == "recording"}
        # a player's old Discord name is shown as the map calls them now; a skipped track isn't anyone
        assert sessions["XYZ789"]["speakers"] == ["Dungeon Master", "Kael", "Lord Riven"]
        # "the dragon lands", "The dragon is back, Ember!": two lines name her, however they spell her
        assert sessions["XYZ789"]["talked_about"] == [{"name": "Ember", "npc": "ember", "lines": 2}]
        assert sessions["ABC123"]["talked_about"] == []

        r = c.get("/api/sessions/XYZ789/lines", params={"at": 0, "span": 600}).json()
        assert [x["text"] for x in r["lines"]] == ["the dragon lands on the altar", "I hide behind the altar"]
        assert (r["until"], r["length_s"]) == (600, 711)
        later = c.get("/api/sessions/XYZ789/lines", params={"at": 600}).json()["lines"]
        assert [(x["clock"], x["speaker"]) for x in later] == [("00:11:40", "Lord Riven")]
        assert c.get("/api/sessions/NOPE/lines").status_code == 404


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
        assert detail == "your role can't number the sessions; an admin can allow it on the Privileges page"
