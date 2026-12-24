"""A transcript line a player says is wrong: suggested, approved by the DM, and kept through later corrections."""

import json
import time
from dataclasses import asdict

from fastapi.testclient import TestClient

from craig_transcriber.correction.corrector import rewrite
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.transcription.models import Segment
from craig_transcriber.transcription.outputs import write_outputs
from craig_transcriber.transcription.pipeline import load_done

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def test_a_player_suggests_a_line_the_dm_approves_it_and_it_stays(archive):
    folder = archive.root / "data" / "transcripts" / "ABC123"
    lines = [Segment("Dungeon Master", 10.0, 14.0, "you reach falorak's gate", "en", 2, 7),
             Segment("Arnok", 15.0, 18.0, "I make a religion check", "en", 3, 1)]
    (folder / "segments.jsonl").write_text("".join(json.dumps(asdict(s)) + "\n" for s in lines), encoding="utf-8")
    write_outputs(list(load_done(folder / "segments.jsonl").values()), folder, {})
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml",
               [User("Rica", "dm", hash_password("a-long-password")), User("Seif", "member", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    app = create_app(engine, warm_up=False)
    with TestClient(app) as rica, TestClient(app) as seif:
        rica.post("/login", data={"name": "Rica", "password": "a-long-password"})
        seif.post("/login", data={"name": "Seif", "password": "a-long-password"})
        said = seif.get("/api/sessions/ABC123/lines").json()["lines"]
        assert [x["key"] for x in said] == ["2:7", "3:1"]

        send = lambda text: seif.post("/api/sessions/ABC123/fixes", json={"key": "2:7", "text": text, "why": "the glossary"})  # noqa: E731
        assert send("you reach falorak's gate").status_code == 422                 # as it reads already
        r = send("you reach Valthoraak's gate").json()
        [fix] = r["fixes"]
        assert fix["status"] == "waiting" and fix["speaker"] and fix["clock"] == "00:00:10" and not r["can_approve"]
        assert seif.post(f"/api/fixes/{fix['id']}", json={"approve": True}).status_code == 403

        assert rica.get("/api/sessions/ABC123/fixes").json()["can_approve"]
        assert rica.post(f"/api/fixes/{fix['id']}", json={"approve": True}).status_code == 200
        text = lambda: [s["text"] for s in json.loads((folder / "transcript.json").read_text(encoding="utf-8"))["segments"]]  # noqa: E731
        assert text()[0] == "you reach Valthoraak's gate"
        for _ in range(100):                                                         # re-indexed behind it
            if engine.index and any("Valthoraak" in p.text for p in engine.index.passages):
                break
            time.sleep(0.1)
        assert any("Valthoraak" in p.text for p in engine.index.passages)            # the chats read it as said
        assert rica.post(f"/api/fixes/{fix['id']}", json={"approve": False}).status_code == 409

    # the AI corrects the transcript again later (scribe correct, even --redo): the approved line stays
    (folder / "corrections.json").write_text(json.dumps({"2:7": {"text": "you reach Falorak's gate", "was": "you reach falorak's gate"},
                                                         "3:1": {"text": "I make a religion check!", "was": "I make a religion check"}}), encoding="utf-8")
    rewrite(folder, list(load_done(folder / "segments.jsonl").values()), {})
    assert text() == ["you reach Valthoraak's gate", "I make a religion check!"]
