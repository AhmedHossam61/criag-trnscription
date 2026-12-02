"""Classes and levels: read once from the sheets, then milestones, each in a session."""

import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.levels import Levels, clean_classes, describe_classes, read_levels
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def test_classes_are_tidied_and_described():
    classes = clean_classes([{"name": "wizard", "subclass": "Bladesinging", "level": 5}, {"name": "fighter", "level": 2},
                             {"name": "", "level": 3}, {"name": "Rogue", "level": 0}])
    assert classes == [{"name": "Wizard", "subclass": "Bladesinging", "level": 5}, {"name": "Fighter", "subclass": "", "level": 2}]
    assert describe_classes(classes) == "Wizard 5 (Bladesinging) / Fighter 2"
    with pytest.raises(ValueError):
        clean_classes([{"name": "Wizard", "level": 21}])


class Sheet(FakeLLM):
    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        assert "Kael" in prompt and "rogue" in prompt.lower()
        return json.dumps({"classes": [{"name": "rogue", "subclass": "Arcane Trickster", "level": 5}]})


def test_the_party_levels_up_together_in_a_session(tmp_path):
    levels = Levels(tmp_path / "levels.json")
    assert read_levels(Sheet(), "Kael, a level 5 Rogue (Arcane Trickster).", "Kael") == [
        {"name": "Rogue", "subclass": "Arcane Trickster", "level": 5}]
    levels.set("kael", [{"name": "Rogue", "subclass": "Arcane Trickster", "level": 5}], "Rica", source="sheet")
    levels.set("arnok", [{"name": "Fighter", "level": 4}, {"name": "Wizard", "level": 1}], "Rica")
    assert levels.party_level(["kael", "arnok", "thalion"]) == 5            # a tie goes to the higher level
    with pytest.raises(ValueError, match="which class"):
        levels.level_up(["kael", "arnok"], "s12", {}, "Rica")             # Arnok is a multiclass: which one?
    with pytest.raises(ValueError):
        levels.level_up(["kael"], "", {}, "Rica")                         # a level-up happens in a session

    step = levels.level_up(["kael", "arnok", "thalion"], "s12", {"arnok": {"name": "Fighter", "subclass": "Champion"}}, "Rica")
    assert levels.get("kael")["text"] == "Rogue 6 (Arcane Trickster)" and levels.get("arnok")["text"] == "Fighter 5 (Champion) / Wizard 1"
    assert [(c["character"], c["level"]) for c in step["changes"]] == [("kael", 6), ("arnok", 6)]   # Thalion has no level yet

    levels.level_up(["kael", "arnok"], "s13", {"kael": {"name": "Cleric"}, "arnok": {"name": "Wizard"}}, "Rica")
    assert levels.get("kael")["text"] == "Rogue 6 (Arcane Trickster) / Cleric 1" and levels.get("kael")["level"] == 7
    [last, first] = levels.history()
    with pytest.raises(ValueError):
        levels.undo(first["id"])                                          # only the last one
    levels.undo(last["id"])
    assert levels.get("kael")["level"] == 6 and [h["session"] for h in levels.history()] == ["s12"]

    class Kael:
        id, name, role = "kael", "Kael", "main"
    told = levels.describe([Kael])
    assert "Kael: Rogue 6 (Arcane Trickster) (level 6)" in told and "challenge rating" in told


def test_the_dm_levels_up_the_party_and_the_chat_knows(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "party.toml").write_text(
        '[[character]]\nname = "Kael"\nrole = "main"\n\n[[character]]\nname = "Arnok"\nrole = "main"\n', encoding="utf-8")
    save_users(archive.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                        for n, role in (("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())

    def client(name):
        c = TestClient(create_app(engine, warm_up=False))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    seif, rica = client("Seif"), client("Rica")
    assert not seif.get("/api/levels").json()["can_level"]
    assert seif.put("/api/levels/kael", json={"classes": [{"name": "Rogue", "level": 5}]}).status_code == 403
    rica.put("/api/levels/kael", json={"classes": [{"name": "Rogue", "level": 5}]})
    view = rica.put("/api/levels/arnok", json={"classes": [{"name": "Fighter", "level": 5}]}).json()
    assert view["can_level"] and view["party_level"] == 5
    assert seif.post("/api/levels/up", json={"session": "s12"}).status_code == 403
    up = rica.post("/api/levels/up", json={"session": "s12", "choices": {"arnok": {"name": "Fighter", "subclass": "Champion"}}}).json()
    assert up["party_level"] == 6 and up["history"][0]["session"] == "s12"
    assert seif.get("/api/party").json()["characters"][1]["levels"]["text"] == "Fighter 6 (Champion)"
    assert "The party is level 6" in engine._system("")
    assert rica.post(f"/api/levels/undo/{up['history'][0]['id']}").json()["party_level"] == 5
