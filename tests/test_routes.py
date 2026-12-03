"""Travel times between places: on the place cards, on the maps, and told to the chat."""

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import Lore
from craig_transcriber.rag.party import Party
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker
from test_maps import place


@pytest.fixture
def world(archive):
    lore_dir = archive.root / "data" / "lore"
    for note_id, title in (("danafor", "Danafor"), ("klifra", "Klifra"), ("solenia", "Solenia"), ("eldmer", "Eldmore")):
        place(lore_dir, note_id, title)
    return archive


def test_a_route_goes_both_ways_and_follows_its_places(world):
    lore = Lore(world, Party(world))
    routes = lore.routes
    near = routes.add({"from": "danafor", "to": "klifra", "time": "half a day"}, "Rica")
    routes.add({"from": "solenia", "to": "danafor", "time": "2 days", "how": "on horseback", "note": "the river road"}, "Rica")
    for bad in ({"from": "danafor", "to": "danafor", "time": "1 day"},          # to itself
                {"from": "danafor", "to": "atlantis", "time": "1 day"},         # no such place
                {"from": "danafor", "to": "eldmer", "time": "  "}):             # no time
        with pytest.raises(ValueError):
            routes.add(bad, "Rica")

    assert sorted((r["other"], r["time"]) for r in routes.of("danafor")) == [("klifra", "half a day"), ("solenia", "2 days")]
    assert [r["other"] for r in routes.of("klifra")] == ["danafor"]           # seen from the other end too
    assert lore.routes.describe() == ("Travel times between places (each way):\n- Danafor to Klifra: half a day\n"
                                      "- Solenia to Danafor: 2 days on horseback (the river road)")

    routes.change(near["id"], {"time": "a few hours", "how": "on foot"}, "Seif")
    assert routes.of("klifra")[0]["time"] == "a few hours"
    lore.merge_places("klifra", "eldmer")                                       # merged: the route moves
    assert [r["other"] for r in routes.of("eldmer")] == ["danafor"]
    lore.delete_note("solenia")                                                 # deleted: its route goes
    assert [r["other"] for r in routes.of("danafor")] == ["eldmer"]
    routes.delete(near["id"])
    assert routes.all() == []


def test_the_dm_and_editors_change_travel_times_and_everyone_sees_them(world):
    (world.root / "config").mkdir(exist_ok=True)
    save_users(world.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                      for n, role in (("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(world, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())

    def client(name):
        c = TestClient(create_app(engine, warm_up=False))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    seif, rica = client("Seif"), client("Rica")
    trip = {"from": "danafor", "to": "klifra", "time": "half a day"}
    assert seif.post("/api/routes", json=trip).status_code == 403
    [route] = rica.post("/api/routes", json=trip).json()["routes"]
    assert rica.post("/api/routes", json=trip | {"to": "nowhere"}).status_code == 422

    lore = seif.get("/api/lore").json()
    danafor = next(n for n in lore["notes"] if n["note"] == "danafor")
    assert [(r["other"], r["time"]) for r in danafor["routes"]] == [("klifra", "half a day")]
    assert not lore["routes"]["can_edit"] and "on foot" in lore["routes"]["how"]
    assert seif.get("/api/maps").json()["routes"][0]["id"] == route["id"]
    assert "Danafor to Klifra: half a day" in engine._system("")                # the chat knows it

    assert seif.put(f"/api/routes/{route['id']}", json={"time": "1 day"}).status_code == 403
    assert rica.put(f"/api/routes/{route['id']}", json={"time": "1 day"}).json()["routes"][0]["time"] == "1 day"
    assert rica.delete(f"/api/routes/{route['id']}").json()["routes"] == []
