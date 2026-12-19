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


def test_a_road_has_a_name_and_a_kind_and_the_chat_hears_of_it(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    road = maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["solenia"]}}, "Rica")
    river = maps.add_road(map_id, {"start": {"pin": pin["klifra"]}, "end": {"x": 0.9, "y": 0.95}}, "Rica")
    maps.change_road(map_id, road["id"], {"name": "  the King's   Road ", "kind": "road"}, "Rica")
    maps.change_road(map_id, river["id"], {"kind": "river"}, "Rica")
    [m] = maps.all()
    by_id = {r["id"]: r for r in m["roads"]}
    assert by_id[road["id"]]["name"] == "the King's Road" and "kind" not in by_id[road["id"]]     # a road needs no kind said
    assert by_id[river["id"]]["kind"] == "river" and by_id[river["id"]]["points"] == []
    told = maps.describe_roads()
    assert "- the King's Road (road): between Danafor and Solenia" in told and "- A river: from Klifra" in told
    with pytest.raises(ValueError):
        maps.change_road(map_id, river["id"], {"kind": "canal"}, "Rica")
    maps.change_road(map_id, road["id"], {"name": ""}, "Rica")                  # the name taken away
    assert "name" not in next(r for r in maps.all()[0]["roads"] if r["id"] == road["id"])


def test_part_of_a_road_is_taken_off_and_the_rest_stays(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    trunk = maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": pin["solenia"]},
                                   "points": [[0.5, 0.5]], "name": "The King's Road"}, "Rica")

    # the middle cut out: two pieces, each ending in the open where it was cut, both still the King's Road
    gone = maps.cut_road(map_id, trunk["id"], [0.3, 0.52], [0.7, 0.5])
    [m] = maps.all()
    assert ends(m) == joined(("fork", pin["danafor"]), ("fork", pin["solenia"])) and len(m["forks"]) == 2
    assert gone["points"] == [[0.5, 0.5]]                                          # the bend went with it
    assert sorted((f["x"], f["y"]) for f in m["forks"]) == [(0.3, 0.5), (0.7, 0.5)]
    assert all(r.get("name") == "The King's Road" and "cut_from" not in r for r in m["roads"])

    # from a spot to its end: the Danafor piece is trimmed, its end pin keeps nothing
    near = next(r for r in m["roads"] if pin["danafor"] in r["ends"])
    maps.cut_road(map_id, near["id"], [0.2, 0.5], [0.1, 0.5])
    [m] = maps.all()
    assert not any(pin["danafor"] in r["ends"] for r in m["roads"]) and len(m["roads"]) == 2

    # a branch that met the stretch keeps its end where it was
    branch = maps.add_road(map_id, {"start": {"pin": pin["klifra"]}, "end": {"road": m["roads"][-1]["id"], "x": 0.8, "y": 0.5}}, "Rica")
    on = next(r for r in maps.all()[0]["roads"] if pin["solenia"] in r["ends"])
    maps.cut_road(map_id, on["id"], [0.85, 0.5], [0.9, 0.5])
    [m] = maps.all()
    assert any(r["id"] == branch["id"] for r in m["roads"]) and not any(pin["solenia"] in r["ends"] for r in m["roads"])

    with pytest.raises(ValueError):
        maps.cut_road(map_id, branch["id"], [0.5, 0.9], [0.5, 0.9])                  # one spot isn't a stretch
    with pytest.raises(KeyError):
        maps.cut_road(map_id, "nope", [0.1, 0.1], [0.2, 0.2])


def test_a_map_deleted_leaves_the_roads_to_the_pin_that_opened_it(world):
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    city = maps.add("Danafor city", "Danafor city.png", picture(200, 200), "Rica")
    gate = maps.add_pin(map_id, {"x": 0.3, "y": 0.2, "map": city["id"]}, "Rica")
    road = maps.add_road(map_id, {"start": {"pin": pin["danafor"]}, "end": {"pin": gate["id"]}}, "Rica")
    maps.delete(city["id"])
    [m] = maps.all()
    assert gate["id"] not in {p["id"] for p in m["pins"]}
    [kept] = m["roads"]                                  # still there, ending where the pin stood
    [fork] = m["forks"]
    assert kept["id"] == road["id"] and kept["ends"] == [pin["danafor"], fork["id"]] and (fork["x"], fork["y"]) == (0.3, 0.2)
