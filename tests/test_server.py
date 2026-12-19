import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import STATIC, create_app, safe_name

from conftest import FakeEmbedder, FakeLLM, FakeReranker


@pytest.fixture
def client(archive):
    # a story model of its own too: the recaps and the days read with it, never a real key's
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    with TestClient(create_app(engine, warm_up=False)) as c:
        yield c


def sse(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_ui_and_status(client):
    page = client.get("/").text
    assert "{{party}}" not in page and "{{assets}}" not in page
    scripts = [s.split('"')[0] for s in page.split('<script src="')[1:]]
    assert scripts[0].startswith("/static/greeting.js?v=") and scripts[1].startswith("/static/js/core.js?v=")
    assert scripts[-1].startswith("/static/js/main.js?v=")                    # it starts everything: last
    names = {s.split("?")[0].rsplit("/", 1)[1] for s in scripts}
    assert names == {"greeting.js"} | {f.name for f in (STATIC / "js").glob("*.js")}    # every file, once
    assert "immutable" in client.get(scripts[1]).headers["cache-control"]      # the linked version is kept
    assert client.get("/static/js/core.js").headers["cache-control"] == "no-cache"
    status = client.get("/api/status").json()
    assert status["documents"] == 3 and status["passages"] > 0 and status["llm"] == "fake-llm"


def test_party_name_and_emblem(archive):
    archive.party.name = "VAKT"
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    with TestClient(create_app(engine, warm_up=False)) as c:
        page = c.get("/").text
        assert "<title>VAKT Lore</title>" in page and "<svg class=\"sigil\"" in page
        assert c.get("/emblem").status_code == 404

    (archive.root / "assets").mkdir()
    (archive.root / "assets" / "emblem.png").write_bytes(b"fake-png")
    with TestClient(create_app(engine, warm_up=False)) as c:
        page = c.get("/").text
        assert '<img class="sigil" src="/emblem?v=' in page and '<link rel="icon" href="/emblem?v=' in page
        assert "<svg class=\"sigil\"" not in page
        assert c.get("/emblem").content == b"fake-png"
        assert c.get("/emblem?w=96").content == b"fake-png"     # not an image Pillow can read: sent as is


def test_images_shrink_and_stay_cached(archive):
    from PIL import Image

    (archive.root / "assets").mkdir()
    Image.new("RGB", (1000, 1000), "teal").save(archive.root / "assets" / "emblem.png")
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    with TestClient(create_app(engine, warm_up=False)) as c:
        url = c.get("/api/status").json()["emblem"]
        small = c.get(url + "&w=90")                        # snaps to the next size up, 96
        assert small.headers["content-type"] == "image/webp" and "immutable" in small.headers["cache-control"]
        assert Image.open(io.BytesIO(small.content)).size == (96, 96)
        assert list((archive.root / "data" / ".cache" / "images").glob("*.webp"))
        again = c.get(url + "&w=96", headers={"if-none-match": small.headers["etag"]})
        assert again.status_code == 304 and not again.content
        assert c.get("/emblem?w=96&v=old").headers["cache-control"] == "no-cache"   # an out-of-date link


def test_chat_streams_events(client):
    r = client.post("/api/chat", json={"question": "What does Ritual Adept do?", "mode": "single"})
    events = sse(r)
    assert r.headers["content-type"].startswith("text/event-stream")
    assert [e["type"] for e in events][0] == "route" and events[-1]["type"] == "done"
    passage_id = next(e for e in events if e["type"] == "sources")["sources"][0]["id"]
    passage = client.get(f"/api/passages/{passage_id}").json()
    assert passage["id"] == passage_id and "text" in passage


def test_a_sessions_notes_are_changed_and_a_session_deleted(client, archive):
    root, docs = archive.root, archive.root / "data" / "documents"
    send = lambda name, data: client.post("/api/documents", files=[("files", (name, data, "text/plain"))], data={"kind": "session"})  # noqa: E731
    send("Session 6.txt", b"First draft.")
    path = "data/documents/sessions/Session 6.txt"
    r = client.get("/api/session-notes", params={"path": path}).json()
    assert r["text"].startswith("First draft.") and r["as_is"]
    assert client.put("/api/session-notes", json={"path": path, "text": "Second draft."}).json()["saved"] == path
    assert (docs / "sessions" / "Session 6.txt").read_text(encoding="utf-8") == "Second draft.\n"
    assert client.put("/api/session-notes", json={"path": path, "text": "  "}).status_code == 422
    assert client.get("/api/session-notes", params={"path": "data/documents/rules.txt"}).status_code == 404

    # a file the site can't write into: its words become a .txt by its name, the original put aside
    send("Session 7.html", b"<p>The notes of the seventh.</p>")
    html = "data/documents/sessions/Session 7.html"
    r = client.get("/api/session-notes", params={"path": html}).json()
    assert not r["as_is"] and r["becomes"] == "data/documents/sessions/Session 7.txt" and "seventh" in r["text"]
    r = client.put("/api/session-notes", json={"path": html, "text": "The seventh, changed."}).json()
    assert r["saved"] == "data/documents/sessions/Session 7.txt" and r["replaced"] == html
    assert not (root / html).exists() and (docs / ".deleted" / "sessions" / "Session 7.html").is_file()

    # session 6: what was found in it goes; its recording and notes stay
    assert client.put("/api/sessions/ABC123/number", json={"number": 6}).status_code == 200
    lore = root / "data" / "lore"
    moment = lambda s: {"session": s, "session_title": s, "at": 10.0, "clock": "00:00:10", "what": "x", "quote": "x"}  # noqa: E731
    for folder in ("npcs", "found", "recaps"):
        (lore / folder).mkdir(parents=True, exist_ok=True)
    (lore / "npcs" / "lars.json").write_text(json.dumps(
        {"npc": "lars", "id": "lars", "name": "Lars", "summary": "", "seen": [moment("ABC123")], "found": True}), encoding="utf-8")
    (lore / "npcs" / "kai.json").write_text(json.dumps(
        {"npc": "kai", "id": "kai", "name": "Kai", "summary": "", "seen": [moment("ABC123"), moment("XYZ")], "found": True}),
        encoding="utf-8")
    (lore / "found" / "ABC123.json").write_text("{}", encoding="utf-8")
    (lore / "recaps" / "ABC123.json").write_text("{}", encoding="utf-8")
    r = client.post("/api/sessions/delete", json={"recordings": ["ABC123"], "notes": [path]}).json()
    assert r["deleted"] == "Session 6" and r["pages_gone"] == {"npcs": 1, "places": 0, "items": 0}
    assert set(r["moved"]) == {"data/lore/found/ABC123.json", "data/lore/recaps/ABC123.json"}
    assert (root / "data" / "transcripts" / "ABC123" / "transcript.json").is_file() and (root / path).is_file()
    assert not (lore / "npcs" / "lars.json").exists()                         # only this session had him
    assert [s["session"] for s in json.loads((lore / "npcs" / "kai.json").read_text(encoding="utf-8"))["seen"]] == ["XYZ"]
    kept = root / r["kept"]
    assert (kept / "pages-before" / "npcs" / "lars.json").is_file() and (kept / "data" / "lore" / "found" / "ABC123.json").is_file()
    assert json.loads((kept / "deleted.json").read_text(encoding="utf-8"))["sessions"] == ["ABC123"]
    assert 6 in [s["number"] for s in client.get("/api/sessions").json()["sessions"]]      # the session is still there
    assert client.post("/api/sessions/delete", json={"recordings": ["NOPE"]}).status_code == 404
    assert client.post("/api/sessions/delete", json={}).status_code == 422


def test_a_session_reset_takes_off_what_was_found_and_reads_it_again(client, archive):
    root = archive.root
    lore = root / "data" / "lore"
    (lore / "npcs").mkdir(parents=True, exist_ok=True)
    (lore / "npcs" / "lars.json").write_text(json.dumps(
        {"npc": "lars", "id": "lars", "name": "Lars", "summary": "", "found": True,
         "seen": [{"session": "ABC123", "session_title": "x", "at": 1.0, "clock": "00:00:01", "what": "x", "quote": "x"}]}),
        encoding="utf-8")
    r = client.post("/api/sessions/reset", json={"recordings": ["ABC123"]}).json()
    assert r["pages_gone"]["npcs"] == 1 and r["reset"]["running"] and (root / r["kept"] / "deleted.json").is_file()
    until = time.time() + 60
    while (job := client.get("/api/sessions/reset").json())["running"] and time.time() < until:
        time.sleep(0.2)
    assert not job["running"] and (job["done"] or job["error"])          # each reading went in turn, for it alone
    assert job["done"][:1] in (["the NPCs"], []) and "keys" not in r
    assert client.post("/api/sessions/reset", json={"recordings": ["NOPE"]}).status_code == 404


def test_a_reset_waits_for_readings_and_says_when_its_recap_failed(archive):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=FakeLLM(fail=True))
    with TestClient(create_app(engine, warm_up=False)) as c:
        # a reading going on could write into the session: nothing is taken off until it ends
        engine.lore.place_extraction["running"] = True
        r = c.post("/api/sessions/reset", json={"recordings": ["ABC123"]})
        assert r.status_code == 409 and "places" in r.json()["detail"]
        assert c.post("/api/sessions/delete", json={"recordings": ["ABC123"]}).status_code == 409
        assert not (archive.root / "data" / ".deleted").exists()
        engine.lore.place_extraction["running"] = False
        # nothing found in it yet: still taken off, with its record
        assert c.post("/api/sessions/reset", json={"recordings": ["ABC123"]}).status_code == 200
        until = time.time() + 60
        while (job := c.get("/api/sessions/reset").json())["running"] and time.time() < until:
            time.sleep(0.2)
        # the story model out of calls: the recap isn't written, and the reset says so
        assert "the recap" not in job["done"] and job["error"].startswith("The recap")


def test_a_reset_says_what_it_costs_and_takes_nothing_off(client, archive):
    days = archive.root / "data" / "lore" / "days.json"
    before = days.read_bytes() if days.is_file() else None
    r = client.post("/api/sessions/reset/cost", json={"recordings": ["ABC123"]}).json()
    assert r["calls"] == sum(r["each"].values()) and r["each"]["recap"] == 1
    assert r["each"]["npcs"] >= 1                   # read again from the start, even when read before
    assert (days.read_bytes() if days.is_file() else None) == before and not (archive.root / "data" / ".deleted").exists()
    assert client.post("/api/sessions/reset/cost", json={"recordings": ["NOPE"]}).status_code == 404


def test_the_stronger_model_writes_the_answer_when_asked(archive):
    class Strong(FakeLLM):
        def describe(self):
            return "strong-llm"
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), strong_llm=Strong())
    engine.reindex(progress=lambda _: None)
    with TestClient(create_app(engine, warm_up=False)) as c:
        ask = lambda **more: sse(c.post("/api/chat", json={"question": "What does Ritual Adept do?", "mode": "single", **more}))  # noqa: E731
        assert ask()[-1]["model"] == "fake-llm"
        assert ask(strong=True)[-1]["model"] == "strong-llm"


def test_upload_index_and_delete(client, archive):
    r = client.post("/api/documents", files=[
        ("files", ("../../evil name!.md", b"# Shards\n\nThe fifth shard is in the crypt.", "text/markdown")),
        ("files", ("virus.exe", b"MZ", "application/octet-stream")),
    ])
    body = r.json()
    assert body["saved"] == ["evil name_.md"] and "virus.exe" in body["rejected"]
    assert (archive.root / "data/documents/evil name_.md").exists()
    docs = {d["path"] for d in client.get("/api/documents").json()["documents"]}
    assert "data/documents/evil name_.md" in docs

    # the same name again, different text: not saved until they say whether it replaces the old one
    other = b"# Shards\n\nThe sixth shard is lost."
    send = lambda text, how=None: client.post("/api/documents", files=[("files", ("evil name!.md", text, "text/markdown"))],
                                              data={"same_name": how} if how else None).json()
    asked = send(other)
    assert (asked["saved"], asked["same"]) == ([], ["evil name!.md"])
    assert (archive.root / "data/documents/evil name_.md").read_bytes().startswith(b"# Shards\n\nThe fifth")
    # keep both: this one is "(2)"; the very same file again: nothing new
    assert send(other, "keep")["saved"] == ["evil name_ (2).md"]
    assert send(other, "keep")["saved"] == ["evil name_ (2).md"]
    # replace: the old one is put aside, and this one takes its name
    newer = b"# Shards\n\nThe seventh shard is ours."
    replaced = send(newer, "replace")
    assert (replaced["saved"], replaced["replaced"]) == (["evil name_.md"], ["evil name_.md"])
    assert b"seventh" in (archive.root / "data/documents/evil name_.md").read_bytes()
    assert b"fifth" in (archive.root / "data/documents/.deleted/evil name_.md").read_bytes()
    assert client.post("/api/documents", files=[("files", ("a.md", b"x", "text/markdown"))],
                       data={"same_name": "maybe"}).status_code == 422

    r = client.delete("/api/documents", params={"path": "data/documents/evil name_.md"})
    assert r.status_code == 200 and not (archive.root / "data/documents/evil name_.md").exists()
    kept = archive.root / r.json()["kept"]                         # put aside, not erased, and not indexed
    assert r.json()["kept"].startswith("data/documents/.deleted/evil name_-") and b"seventh shard" in kept.read_bytes()
    docs = {d["path"] for d in client.get("/api/documents").json()["documents"]}
    assert "data/documents/evil name_ (2).md" in docs and not any(".deleted" in d for d in docs)


def test_delete_refuses_files_outside_documents(client, archive):
    r = client.delete("/api/documents", params={"path": "data/transcripts/ABC123/transcript.json"})
    assert r.status_code == 403
    r = client.delete("/api/documents", params={"path": "data/documents/../transcripts/ABC123/transcript.json"})
    assert r.status_code == 403
    assert (archive.root / "data/transcripts/ABC123/transcript.json").exists()


def test_classify_and_bad_mode(client):
    assert client.post("/api/classify", json={"question": "Compare the cult and the guardians"}).json()["mode"] \
        in ("single", "multi")
    assert client.post("/api/chat", json={"question": "x", "mode": "both"}).status_code == 400


def test_safe_name():
    assert safe_name("../../a/b/notes.md") == "notes.md"
    assert safe_name("ملاحظات الجلسة.md") == "ملاحظات الجلسة.md"
    assert safe_name("") == "upload"


def test_every_response_says_how_browsers_may_use_it(client):
    for r in (client.get("/"), client.get("/api/status"), client.get("/api/tasks/nope/email")):
        assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["x-content-type-options"] == "nosniff"
        assert "frame-ancestors 'self'" in r.headers["content-security-policy"]


def test_the_library_asks_what_a_file_is_and_puts_it_where_that_goes(client, archive):
    """A session's PDF goes in sessions/ named for its number (and so is on the Sessions page), a
    character's sheet in characters/ named for them, lore in lore/; a file there already can be moved."""
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "party.toml").write_text('[[character]]\nname = "Kael"\nrole = "main"\n', encoding="utf-8")
    docs = archive.root / "data" / "documents"
    send = lambda name, text, **form: client.post("/api/documents", files=[("files", (name, text, "text/plain"))], data=form)

    r = send("our evening.txt", b"The party met Abo El Wafa at the gate.", kind="session", session="3", date="2026-03-14")
    assert r.json()["saved"] == ["Session 3 - 2026-03-14.txt"] and (docs / "sessions" / "Session 3 - 2026-03-14.txt").is_file()
    assert send("Session 4.txt", b"Valthoraak woke.", kind="session").json()["saved"] == ["Session 4.txt"]   # its name says
    assert send("loose.txt", b"x", kind="session").status_code == 422                                      # which one?
    assert send("loose.txt", b"x", kind="session", session="2", date="soon").status_code == 422
    numbers = {s["number"] for s in client.get("/api/sessions").json()["sessions"] if s["kind"] == "notes"}
    assert {3, 4} <= numbers

    assert send("sheet.txt", b"Kael, wizard 5", kind="character", character="kael").json()["saved"] == ["Kael.txt"]
    assert send("sheet.txt", b"x", kind="character", character="nobody").status_code == 422
    # a second sheet for him: asked, as a file with the same name is
    assert send("kael v2.txt", b"Kael, wizard 6", kind="character", character="kael").json()["same"] == ["kael v2.txt"]
    replaced = send("kael v2.txt", b"Kael, wizard 6", kind="character", character="kael", same_name="replace").json()
    assert replaced["replaced"] == ["Kael.txt"] and b"wizard 6" in (docs / "characters" / "Kael.txt").read_bytes()

    assert send("Eldathor.txt", b"The kingdom of Eldathor.", kind="lore").json()["saved"] == ["Eldathor.txt"]
    assert (docs / "lore" / "Eldathor.txt").is_file()
    assert send("x.txt", b"x", kind="poem").status_code == 422

    # one put in as a book, moved to be session 1
    send("Session one.txt", b"The first night.")
    moved = client.post("/api/documents/kind", json={"path": "data/documents/Session one.txt", "kind": "session", "session": 1})
    assert moved.json()["moved"] == "data/documents/sessions/Session 1.txt" and not (docs / "Session one.txt").exists()
    # another file numbered 1: asked, then kept beside it, or put in its place
    move = lambda path, n, **more: client.post("/api/documents/kind", json={"path": path, "kind": "session", "session": n, **more}).json()
    send("first night.txt", b"Another.")
    assert move("data/documents/first night.txt", 1) == {"same": "data/documents/sessions/Session 1.txt"}
    assert (docs / "first night.txt").is_file()
    assert move("data/documents/first night.txt", 1, same_name="keep")["moved"] == "data/documents/sessions/Session 1 (2).txt"
    send("third.txt", b"The third.")
    r = move("data/documents/third.txt", 1, same_name="replace")
    assert r["replaced"] == "data/documents/sessions/Session 1.txt" and (docs / "sessions" / "Session 1.txt").read_bytes() == b"The third."
    # renumbered from the Sessions page; one with the same contents as the file there is that file
    assert move("data/documents/sessions/Session 1 (2).txt", 5)["moved"] == "data/documents/sessions/Session 5.txt"
    send("copy.txt", b"Another.")
    r = move("data/documents/copy.txt", 5)
    assert r["moved"] == "data/documents/sessions/Session 5.txt" and r["duplicate"] and not (docs / "copy.txt").exists()
    assert client.post("/api/documents/kind", json={"path": "config/party.toml", "kind": "lore"}).status_code == 404


def test_a_sessions_days_are_shown_and_set_by_hand(client, archive):
    v = client.get("/api/days").json()
    assert "ABC123" in [s["id"] for s in v["sessions"]] and v["can_count"] and v["left"] >= 1
    v = client.put("/api/days/ABC123", json={"days": 3}).json()
    abc = next(s for s in v["sessions"] if s["id"] == "ABC123")
    assert abc["days"] == 3 and abc["counted"] and abc["set"]
    assert client.put("/api/days/ABC123", json={"days": 0}).status_code == 422
    assert client.put("/api/days/NOPE", json={"days": 2}).status_code == 404
    assert client.post("/api/days/find", json={"dry_run": True}).json()["started"] is False


def test_a_corrected_transcript_says_what_was_read_from_its_older_lines(archive):
    from craig_transcriber.rag.lore import find_days, find_npcs
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    with TestClient(create_app(engine, warm_up=False)) as c:
        find_npcs(engine)
        find_days(engine)
        assert c.get("/api/sessions/stale").json() == {"stale": {}, "can_read": True}
        # a line corrected since: the NPCs and the days were read from what it said before
        transcript = archive.root / "data" / "transcripts" / "ABC123" / "transcript.json"
        data = json.loads(transcript.read_text(encoding="utf-8"))
        data["segments"][1]["text"] = "I make a religion check on the shrine"
        transcript.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        assert c.get("/api/sessions/stale").json()["stale"] == {"ABC123": ["the NPCs", "the days"]}

        r = c.post("/api/sessions/reread", json={"recordings": ["ABC123"]})
        assert r.status_code == 200 and r.json()["reread"] == ["the NPCs", "the days"]
        until = time.time() + 60
        while (job := c.get("/api/sessions/reset").json())["running"] and time.time() < until:
            time.sleep(0.2)
        assert job["done"] == ["the NPCs", "the days"] and not job["error"]
        assert c.get("/api/sessions/stale").json()["stale"] == {}
        assert c.post("/api/sessions/reread", json={"recordings": ["ABC123"]}).status_code == 422


def test_a_recap_knows_when_its_lines_changed():
    from craig_transcriber.rag.recaps import retold, told
    session = {"segments": [{"start_s": 0.0, "speaker": "DM", "text": "You reach Klifra."}]}
    recap = {"told": told(session)}
    assert not retold(recap, session) and not retold({}, session)            # one from before: not known
    session["segments"][0]["text"] = "You reach Valthoraak's keep."
    assert retold(recap, session)
