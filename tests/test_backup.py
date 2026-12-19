"""The nightly backup of what the site changes."""

import threading
import zipfile
from datetime import datetime

from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.backup import Backups, next_run

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def site(root):
    for path, data in [("config/glossary.txt", "Valthoraak"), ("data/lore/notes/a.json", "{}"),
                       ("data/art/kael/voice.mp3", "ID3"), ("data/sound.json", "{}"),
                       ("data/Books/Monster Manual.pdf", "big"), ("data/index/passages.npy", "x"),
                       ("data/recordings/s1.flac", "loud"), ("data/lore/notes/half.tmp", "")]:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(data, encoding="utf-8")


def test_a_backup_holds_what_the_site_changes(tmp_path):
    site(tmp_path)
    backups = Backups(tmp_path, tmp_path / "data" / "backups", keep=2)
    assert backups.due() and backups.list() == []
    made = backups.make("Ahmed")
    assert made["by"] == "Backed up by Ahmed" and made["files"] == 4 and not backups.due()
    with zipfile.ZipFile(tmp_path / "data" / "backups" / made["name"]) as z:
        assert sorted(z.namelist()) == ["config/glossary.txt", "data/art/kael/voice.mp3", "data/lore/notes/a.json",
                                        "data/sound.json"]
        assert z.read("config/glossary.txt") == b"Valthoraak"
    # the newest `keep` stay
    second, third = backups.make(), backups.make()
    assert second["by"] == "The nightly backup"
    assert [b["name"] for b in backups.list()] == [third["name"], second["name"]]
    assert not (tmp_path / "data" / "backups" / made["name"]).exists()


def test_when_it_runs():
    assert next_run(datetime(2026, 12, 1, 2, 30), 3) == datetime(2026, 12, 1, 3, 0)
    assert next_run(datetime(2026, 12, 1, 3, 0), 3) == datetime(2026, 12, 2, 3, 0)
    assert next_run(datetime(2026, 12, 1, 23, 59), 3) == datetime(2026, 12, 2, 3, 0)


def test_one_when_the_server_starts_and_the_last_is_old(tmp_path):
    site(tmp_path)
    backups, stop = Backups(tmp_path, tmp_path / "backups"), threading.Event()
    worker = threading.Thread(target=backups.run, args=(stop,), kwargs={"first": 0.05})
    worker.start()
    for _ in range(100):
        if backups.list():
            break
        stop.wait(0.05)
    stop.set()
    worker.join(5)
    assert len(backups.list()) == 1 and not worker.is_alive()


def test_admins_back_up_on_the_site(archive):
    site(archive.root)
    save_users(archive.root / "config" / "users.toml",
               [User("Ahmed", "admin", hash_password("a-long-password")),
                User("Seif", "member", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    with TestClient(create_app(engine, warm_up=False)) as admin, TestClient(create_app(engine, warm_up=False)) as seif:
        admin.post("/login", data={"name": "Ahmed", "password": "a-long-password"})
        seif.post("/login", data={"name": "Seif", "password": "a-long-password"})
        assert seif.get("/api/backups").status_code == seif.post("/api/backups").status_code == 403
        view = admin.get("/api/backups").json()
        assert view["on"] and view["backups"] == [] and view["hour"] == 3 and view["kept"] == 14
        made = admin.post("/api/backups").json()
        name = made["made"]["name"]
        assert made["backups"][0]["name"] == name and made["made"]["by"] == "Backed up by Ahmed"
        r = admin.get(f"/api/backups/{name}")
        assert r.headers["content-type"] == "application/zip" and r.content[:2] == b"PK"
        assert seif.get(f"/api/backups/{name}").status_code == 403
        assert admin.get("/api/backups/..%2Fconfig%2Fusers.toml").status_code == 404
        assert admin.get("/api/backups/lore-2026-01-01_0300.zip").status_code == 404


def test_copies_of_pictures_nobody_asks_for_are_cleared(tmp_path):
    import os
    import time

    from craig_transcriber.server.images import prune
    cache = tmp_path / "images"
    cache.mkdir()
    long_ago = time.time() - 40 * 86400
    for name in ("old.webp", "still-shown.webp", "new.webp"):
        (cache / name).write_bytes(b"x")
    os.utime(cache / "old.webp", (long_ago, long_ago))
    os.utime(cache / "still-shown.webp", (time.time() - 3 * 86400,) * 2)
    assert prune(cache) == 1
    assert sorted(p.name for p in cache.iterdir()) == ["new.webp", "still-shown.webp"]


def test_the_voice_prints_and_visits_are_backed_up():
    from craig_transcriber.server.backup import INCLUDE
    assert {"data/voices.npz", "data/visits.json"} <= set(INCLUDE)
    assert "data/.deleted" in INCLUDE           # what Delete and Reset took off a session



def test_only_admins_bring_things_back_from_a_backup(archive):
    """E7 over the API: what differs from today, and bringing one back; players can't."""
    site(archive.root)
    save_users(archive.root / "config" / "users.toml",
               [User("Ahmed", "admin", hash_password("a-long-password")),
                User("Seif", "member", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    app = create_app(engine, warm_up=False)
    indexed, reindex = [], engine.reindex
    engine.reindex = lambda **kw: indexed.append(1) or reindex(**kw)
    with TestClient(app) as admin, TestClient(app) as seif:
        admin.post("/login", data={"name": "Ahmed", "password": "a-long-password"})
        seif.post("/login", data={"name": "Seif", "password": "a-long-password"})
        name = admin.post("/api/backups").json()["made"]["name"]
        note = archive.root / "data" / "lore" / "notes" / "a.json"
        note.unlink()
        assert seif.get(f"/api/backups/{name}/things").status_code == 403
        [thing] = admin.get(f"/api/backups/{name}/things").json()["things"]
        assert thing["id"] == "file:data/lore/notes/a.json" and thing["state"] == "gone since"
        indexed.clear()
        assert admin.post(f"/api/backups/{name}/things", json={"thing": thing["id"]}).json()["kept"] == ""
        assert indexed                                  # the chats search what's back
        assert note.is_file() and admin.get(f"/api/backups/{name}/things").json()["things"] == []
        assert admin.get("/api/backups/nope.zip/things").status_code == 404
