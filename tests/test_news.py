"""What's new since your last visit, on Home."""

import json

from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server import news as news_mod
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.news import VISIT_GAP, Visits, whats_new

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def test_a_visit_compares_with_what_they_had_seen(tmp_path):
    v = Visits(tmp_path / "visits.json")
    fresh, before = v.look("Abdo", {"npcs": ["a"]}, now=1000)
    assert fresh == {"npcs": set()} and before is None                 # the first visit: nothing new
    fresh, _ = v.look("Abdo", {"npcs": ["a", "b"]}, now=1000 + 60)
    assert fresh == {"npcs": {"b"}}                                      # added while they're here
    fresh, before = v.look("Abdo", {"npcs": ["a", "b", "c"]}, now=1060 + VISIT_GAP + 1)
    assert fresh == {"npcs": {"c"}} and before == 1060                  # back later: since they were last here
    fresh, _ = v.look("Abdo", {"npcs": ["a", "b", "c"]}, now=1060 + VISIT_GAP + 100)
    assert fresh == {"npcs": {"c"}}                                      # moving around doesn't empty it
    fresh, _ = v.look("Abdo", {"npcs": ["a", "b", "c"]}, clear=True, now=1060 + VISIT_GAP + 200)
    assert fresh == {"npcs": set()}                                      # Seen them
    assert v.look("Seif", {"npcs": ["a", "b", "c"]}, now=5)[0] == {"npcs": set()}   # each login its own

    groups = whats_new({"npcs": {"b"}}, {"npcs": [{"id": "b", "title": "B"}, {"id": "a", "title": "A"}]})
    assert groups == [{"kind": "npcs", "label": "NPCs", "total": 1, "items": [{"id": "b", "title": "B"}]}]


def test_home_lists_the_new_npcs_and_accepted_changes(archive, monkeypatch):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml", [User("Abdo", "member", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    c = TestClient(create_app(engine, warm_up=False))
    c.post("/login", data={"name": "Abdo", "password": "a-long-password"})
    assert c.get("/api/news").json()["groups"] == []

    npcs = archive.root / "data" / "lore" / "npcs"
    npcs.mkdir(parents=True, exist_ok=True)
    (npcs / "hareedy.json").write_text(json.dumps({"npc": "hareedy", "id": "hareedy", "name": "Hareedy",
                                                    "summary": "A merchant.", "added": "2026-12-01"}), encoding="utf-8")
    history = archive.root / "data" / "lore" / "history.json"
    history.write_text(json.dumps({"changes": [{"id": "h-1", "suggestion": "s-1", "kind": "npc", "target": "hareedy",
                                                "target_name": "Hareedy", "fields": {"summary": {}}, "by": "Seif"},
                                               {"id": "h-2", "kind": "npc", "target": "hareedy", "target_name": "Hareedy",
                                                "fields": {"name": {}}, "by": "the glossary"}]}), encoding="utf-8")
    monkeypatch.setattr(news_mod, "VISIT_GAP", -1)                       # every look a new visit
    groups = {g["kind"]: g for g in c.get("/api/news").json()["groups"]}
    assert groups["npcs"]["items"][0] == {"id": "hareedy", "title": "Hareedy", "sub": "A merchant.", "href": "#npcs/hareedy"}
    assert [i["id"] for i in groups["changes"]["items"]] == ["h-1"]     # a suggestion accepted, not the glossary's
    assert c.get("/api/news").json()["groups"] == []                     # seen on that visit
