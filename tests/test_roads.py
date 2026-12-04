"""Roads drawn on the maps by hand: between pins, forking where a new one meets one drawn before."""

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import Lore
from craig_transcriber.rag.party import Party
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker
from test_maps import picture, place


@pytest.fixture
def world(archive):
    """Danafor, Solenia and Klifra on a 400 by 200 map."""
    lore_dir = archive.root / "data" / "lore"
    for note_id, title in (("danafor", "Danafor"), ("solenia", "Solenia"), ("klifra", "Klifra")):
        place(lore_dir, note_id, title)
    maps = archive.root / "data" / "Maps"
    maps.mkdir(parents=True)
    (maps / "Eldathor.png").write_bytes(picture(400, 200))
    return archive


def pinned(lore):
    maps = lore.maps
    [m] = maps.all()
    pins = {name: maps.add_pin(m["id"], {"x": x, "y": y, "place": name}, "Rica")["id"]
            for name, x, y in (("danafor", 0.1, 0.5), ("solenia", 0.9, 0.5), ("klifra", 0.5, 0.9))}
    return maps, m["id"], pins


def ends(m):
    """Each road by what's at its ends: a pin's id, or "fork"."""
    forks = {f["id"] for f in m["forks"]}
    return sorted(tuple(sorted("fork" if e in forks else e for e in r["ends"])) for r in m["roads"])


def joined(*pairs):
    return sorted(tuple(sorted(pair)) for pair in pairs)


def test_a_road_meeting_another_forks_it_and_they_join_again_when_it_goes(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)

    # Danafor to Solenia, bending at the middle of the map
    trunk = maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["solenia"]},
                                   "points": [[0.5, 0.5]]}, "Rica")
    [m] = maps.all()
    assert ends(m) == joined((pin["danafor"], pin["solenia"])) and m["forks"] == []

    # Klifra up to the road, met a little off it: it's cut at the nearest spot on it, the bend
    branch = maps.add_road(map_id, {"start": {"pin": pin["klifra"]}, "end": {"road": trunk["id"], "x": 0.5, "y": 0.53},
                                    "points": [[0.5, 0.7]]}, "Rica")
    [m] = maps.all()
    [fork] = m["forks"]
    assert (fork["x"], fork["y"]) == (0.5, 0.5)
    assert ends(m) == joined(("fork", pin["danafor"]), ("fork", pin["solenia"]), ("fork", pin["klifra"]))
    halves = {r["id"]: r for r in m["roads"]}
    assert halves[trunk["id"]]["ends"] == [pin["danafor"], fork["id"]] and halves[trunk["id"]]["points"] == []
    assert branch["ends"] == [pin["klifra"], fork["id"]] and branch["points"] == [[0.5, 0.7]]

    # a pin moved takes the roads' ends with it: they're its id, not a copy of where it stood
    maps.change_pin(map_id, pin["solenia"], {"x": 0.95}, "Rica")
    assert {r["id"] for r in maps.all()[0]["roads"]} == set(halves)

    # the branch taken off: Danafor to Solenia is one road again, through where the fork was
    maps.delete_road(map_id, branch["id"])
    [m] = maps.all()
    [road] = m["roads"]
    assert (road["ends"], road["points"], m["forks"]) == ([pin["danafor"], pin["solenia"]], [[0.5, 0.5]], [])

    for bad in ({"start": {"pin": pin["danafor"]}, "end": {"pin": pin["danafor"]}},                   # to itself
                {"start": {"pin": "nope"}, "end": {"pin": pin["solenia"]}},                            # no such pin
                {"start": {"road": "nope", "x": 0.5, "y": 0.5}, "end": {"pin": pin["solenia"]}},       # no such road
                {"start": {"pin": pin["danafor"]}, "end": {"x": 1.5, "y": 0.5}}):                     # off the map
        with pytest.raises(ValueError):
            maps.add_road(map_id, bad, "Rica")
    with pytest.raises(KeyError):
        maps.delete_road(map_id, "nope")


def test_a_road_can_start_and_end_on_the_same_road_and_in_the_open(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    trunk = maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["solenia"]}}, "Rica")
    # a way round: off the road at a quarter of the way, back on at three quarters
    maps.add_road(map_id, {"start": {"road": trunk["id"], "x": 0.3, "y": 0.5}, "end": {"road": trunk["id"], "x": 0.7, "y": 0.5},
                           "points": [[0.5, 0.2]]}, "Rica")
    [m] = maps.all()
    assert len(m["forks"]) == 2 and len(m["roads"]) == 4
    assert all("cut_from" not in r for r in m["roads"])
    # met on its end: that's the pin, nothing is cut
    maps.add_road(map_id, {"start": {"road": trunk["id"], "x": 0.05, "y": 0.5}, "end": {"x": 0.05, "y": 0.1}}, "Rica")
    [m] = maps.all()
    assert len(m["forks"]) == 3 and len(m["roads"]) == 5
    assert m["roads"][-1]["ends"][0] == pin["danafor"]


def test_a_pin_taken_off_leaves_its_roads_ending_where_it_stood(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["klifra"]}}, "Rica")
    maps.add_road(map_id, {"start": {"pin": pin["klifra"]}, "end": {"pin": pin["solenia"]}}, "Rica")
    maps.delete_pin(map_id, pin["klifra"])                     # the two roads through it are one now
    [m] = maps.all()
    [road] = m["roads"]
    assert (road["ends"], road["points"], m["forks"]) == ([pin["danafor"], pin["solenia"]], [[0.5, 0.9]], [])
    lore.delete_note("solenia")                                # a place deleted: its pin goes, the road stays
    [m] = maps.all()
    [road] = m["roads"]
    [fork] = m["forks"]
    assert road["ends"] == [pin["danafor"], fork["id"]] and (fork["x"], fork["y"]) == (0.9, 0.5)


def test_the_dm_and_editors_draw_roads_and_everyone_sees_them(world):
    (world.root / "config").mkdir(exist_ok=True)
    save_users(world.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                      for n, role in (("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(world, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())

    def client(name):
        c = TestClient(create_app(engine, warm_up=False))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    seif, rica = client("Seif"), client("Rica")
    _, map_id, pin = pinned(engine.lore)
    road = {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["solenia"]}, "points": [[0.5, 0.4]]}
    assert seif.post(f"/api/maps/{map_id}/roads", json=road).status_code == 403
    drawn = rica.post(f"/api/maps/{map_id}/roads", json=road).json()
    assert drawn["can_routes"] and [r["id"] for r in drawn["maps"][0]["roads"]] == [drawn["road"]]
    assert rica.post(f"/api/maps/{map_id}/roads", json=road | {"points": [[2, 0]]}).status_code == 422

    seen = seif.get("/api/maps").json()
    assert not seen["can_routes"] and seen["maps"][0]["roads"][0]["points"] == [[0.5, 0.4]]

    # its bends dragged: one moved, one added; its ends stay where they were
    shape = f"/api/maps/{map_id}/roads/{drawn['road']}"
    assert seif.put(shape, json={"points": [[0.5, 0.3]]}).status_code == 403
    moved = rica.put(shape, json={"points": [[0.3, 0.45], [0.5, 0.3]]}).json()
    [r] = moved["maps"][0]["roads"]
    assert moved["road"] == r["id"] and r["points"] == [[0.3, 0.45], [0.5, 0.3]] and r["ends"] == drawn["maps"][0]["roads"][0]["ends"]
    assert rica.put(shape, json={"points": [[0.5, 1.5]]}).status_code == 422
    assert rica.put(f"/api/maps/{map_id}/roads/nope", json={"points": []}).status_code == 404
    assert rica.put(shape, json={"points": []}).json()["maps"][0]["roads"][0]["points"] == []     # straight now
    assert seif.delete(f"/api/maps/{map_id}/roads/{drawn['road']}").status_code == 403
    assert rica.delete(f"/api/maps/{map_id}/roads/{drawn['road']}").json()["maps"][0]["roads"] == []
    assert rica.delete(f"/api/maps/{map_id}/roads/{drawn['road']}").status_code == 404

    # a trip said by how far it is, not how long
    trip = rica.post("/api/routes", json={"from": "danafor", "to": "solenia", "distance": "30 miles"}).json()["routes"]
    assert (trip[0]["time"], trip[0]["distance"]) == ("", "30 miles")
    assert "Danafor to Solenia: 30 miles" in engine._system("")


def test_a_map_with_a_scale_says_how_far_by_road(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    trunk = maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["solenia"]}}, "Rica")
    maps.add_road(map_id, {"start": {"pin": pin["klifra"]}, "end": {"road": trunk["id"], "x": 0.5, "y": 0.5}}, "Rica")
    assert maps.by_road() == [] and maps.describe_roads() == ""            # no scale: no lengths

    maps.change(map_id, {"scale": {"across": 400, "unit": "miles"}}, "Rica")   # 400 pixels wide: a mile a pixel
    far = {(x["from"], x["to"]): x["length"] for x in maps.by_road()}
    # Danafor (40, 100) to the fork (200, 100) and down to Klifra (200, 180): the legs added up
    assert far == {("danafor", "klifra"): 240, ("danafor", "solenia"): 320, ("klifra", "solenia"): 240}
    assert "Danafor to Klifra: about 240 miles (on the map Eldathor)" in maps.describe_roads()

    # a road off into the open reaches no place: nothing new
    maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"x": 0.1, "y": 0.1}}, "Rica")
    assert len(maps.by_road()) == 3 and maps.all()[0]["scale"] == {"across": 400, "unit": "miles"}
    for bad in ({"across": "wide"}, {"across": -3}, {"across": 10, "unit": "parsecs"}):
        with pytest.raises(ValueError):
            maps.change(map_id, {"scale": bad}, "Rica")
    maps.change(map_id, {"scale": {}}, "Rica")                               # taken away
    assert maps.all()[0]["scale"] is None
