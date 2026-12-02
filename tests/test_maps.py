"""The campaign's maps: pictures in data/Maps, with a pin for each place on them."""

import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import Lore
from craig_transcriber.rag.party import Party
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def picture(width=300, height=200) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (120, 100, 60)).save(out, "PNG")
    return out.getvalue()


def place(lore_dir, note_id, title, **more):
    folder = lore_dir / "notes"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{note_id}.json").write_text(json.dumps(
        {"note": note_id, "topic": "Place", "title": title, "text": f"{title} is a town.", "by": "", "added": "2026-12-01"} | more),
        encoding="utf-8")


@pytest.fixture
def world(archive):
    """Two places, and a map dropped in data/Maps."""
    lore_dir = archive.root / "data" / "lore"
    place(lore_dir, "klifra", "Klifra")
    place(lore_dir, "solenia", "Solenia")
    maps = archive.root / "data" / "Maps"
    maps.mkdir(parents=True)
    (maps / "Klifra_and around.png").write_bytes(picture())
    return archive


def test_pictures_in_the_folder_are_maps_and_pins_follow_their_places(world):
    lore = Lore(world, Party(world))
    maps = lore.maps
    [m] = maps.all()
    assert (m["id"], m["name"], m["pins"]) == ("klifra-and-around", "Klifra and around", [])
    assert maps.size(maps.path(m["id"])) == (300, 200)

    k = maps.add_pin(m["id"], {"x": 0.25, "y": 0.6, "place": "klifra"}, "Rica")
    s = maps.add_pin(m["id"], {"x": 0.2, "y": 0.3, "place": "solenia"}, "Rica")
    with pytest.raises(ValueError):
        maps.add_pin(m["id"], {"x": 1.5, "y": 0.3, "place": "solenia"}, "Rica")       # off the map
    with pytest.raises(ValueError):
        maps.add_pin(m["id"], {"x": 0.5, "y": 0.5, "place": "atlantis"}, "Rica")     # no such place
    with pytest.raises(ValueError):
        maps.add_pin(m["id"], {"x": 0.5, "y": 0.5, "map": m["id"]}, "Rica")          # opens itself
    maps.change_pin(m["id"], k["id"], {"x": 0.3}, "Rica")
    assert {p["place"]: (p["x"], p["y"]) for p in maps.get(m["id"])["pins"]} == {"klifra": (0.3, 0.6), "solenia": (0.2, 0.3)}
    assert maps.where()["klifra"] == [{"map": m["id"], "name": "Klifra and around", "pin": k["id"]}]

    # a second map, of Solenia, with a pin back to the first
    city = maps.add("Solenia", "solenia city.png", picture(200, 200), "Rica")
    maps.change(city["id"], {"place": "solenia", "about": "The city with no crown"}, "Rica")
    back = maps.add_pin(city["id"], {"x": 0.5, "y": 0.9, "map": m["id"]}, "Rica")
    assert maps.get(city["id"])["place"] == "solenia" and back["map"] == m["id"]
    with pytest.raises(ValueError):
        maps.add("Notes", "notes.txt", b"hello", "Rica")
    with pytest.raises(ValueError):
        maps.add("Broken", "broken.png", b"not a picture", "Rica")
    assert not (world.root / "data" / "Maps" / "broken.png").exists()

    # merged into Klifra: Solenia's pin and its map now stand for Klifra; deleted: its pins go
    lore.merge_places("solenia", "klifra")
    assert {p["id"]: p["place"] for p in maps.get(m["id"])["pins"]} == {k["id"]: "klifra", s["id"]: "klifra"}
    assert maps.get(city["id"])["place"] == "klifra"
    lore.delete_note("klifra")
    assert maps.get(m["id"])["pins"] == [] and maps.get(city["id"])["place"] == ""
    assert maps.get(city["id"])["pins"] == [maps.get(city["id"])["pins"][0]]      # the pin to a map stays

    # deleting a map puts its picture aside, and the pins that opened it go
    maps.delete(m["id"])
    assert (world.root / "data" / "Maps" / "deleted" / "Klifra_and around.png").is_file()
    assert [x["id"] for x in maps.all()] == [city["id"]] and maps.get(city["id"])["pins"] == []


def test_a_pin_on_a_place_read_again_comes_back(world):
    lore = Lore(world, Party(world))
    [m] = lore.maps.all()
    lore.maps.add_pin(m["id"], {"x": 0.5, "y": 0.5, "place": "klifra"}, "")
    note = world.root / "data" / "lore" / "notes" / "klifra.json"
    kept = note.read_text(encoding="utf-8")
    note.unlink()                                       # gone for a while, as `scribe places find --redo` does
    assert lore.maps.all()[0]["pins"] == []
    note.write_text(kept, encoding="utf-8")
    assert [p["place"] for p in lore.maps.all()[0]["pins"]] == ["klifra"]


def test_everyone_sees_the_maps_and_the_dm_pins_them(world):
    (world.root / "config").mkdir(exist_ok=True)
    save_users(world.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                      for n, role in (("Ahmed", "admin"), ("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(world, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)

    def client(name):
        c = TestClient(create_app(engine, warm_up=False))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    seif, rica = client("Seif"), client("Rica")
    view = seif.get("/api/maps").json()
    assert not view["can_edit"] and [(m["name"], m["w"], m["h"]) for m in view["maps"]] == [("Klifra and around", 300, 200)]
    m = view["maps"][0]
    assert seif.get(m["url"]).status_code == 200
    assert seif.get(m["url"] + "&w=96").headers["content-type"] == "image/webp"
    assert seif.post(f"/api/maps/{m['id']}/pins", json={"x": 0.5, "y": 0.5, "place": "klifra"}).status_code == 403
    assert seif.post("/api/maps", files={"file": ("x.png", picture(), "image/png")}).status_code == 403

    assert rica.get("/api/maps").json()["can_edit"]
    added = rica.post("/api/maps", data={"name": "The Reach"}, files={"file": ("reach.png", picture(), "image/png")}).json()
    assert added["added"] == "the-reach" and [x["name"] for x in added["maps"]] == ["Klifra and around", "The Reach"]
    pinned = rica.post(f"/api/maps/{m['id']}/pins", json={"x": 0.25, "y": 0.6, "place": "klifra"}).json()
    made = rica.post(f"/api/maps/{m['id']}/pins", json={"x": 0.8, "y": 0.8, "new_place": "Vale Watch"}).json()
    assert made["indexed"] is True                       # a new place: the chats find it at once
    to_map = rica.post(f"/api/maps/{m['id']}/pins", json={"x": 0.5, "y": 0.1, "map": "the-reach"}).json()
    pins = {p["id"]: p for p in to_map["maps"][0]["pins"]}
    assert pins[pinned["pin"]]["place"] == "klifra" and pins[made["pin"]]["place"] == "vale-watch"
    assert pins[to_map["pin"]]["map"] == "the-reach"
    assert rica.post(f"/api/maps/{m['id']}/pins", json={"x": 0.5, "y": 0.5}).status_code == 422
    assert rica.put(f"/api/maps/{m['id']}/pins/{made['pin']}", json={"x": 0.7, "y": 0.75}).status_code == 200
    assert rica.put("/api/maps/the-reach", json={"place": "vale-watch", "about": "North"}).status_code == 200

    places = {n["note"]: n for n in seif.get("/api/lore").json()["notes"]}
    assert places["vale-watch"]["title"] == "Vale Watch" and places["vale-watch"]["by"] == "Rica"
    assert places["vale-watch"]["own_map"] == "the-reach"
    assert places["klifra"]["maps"] == [{"map": m["id"], "name": "Klifra and around", "pin": pinned["pin"]}]

    assert rica.delete(f"/api/maps/{m['id']}/pins/{pinned['pin']}").status_code == 200
    assert rica.delete("/api/lore/notes/vale-watch").status_code == 403       # deleting places is the admins'
    assert client("Ahmed").delete("/api/lore/notes/vale-watch").status_code == 200    # and its pin comes off too
    left = rica.get("/api/maps").json()["maps"]
    assert [p["map"] for p in left[0]["pins"]] == ["the-reach"] and left[1]["place"] == ""
    assert rica.delete("/api/maps/the-reach").status_code == 200
    assert rica.get("/api/maps").json()["maps"][0]["pins"] == []
    assert rica.get("/api/maps/the-reach/image").status_code == 404


def test_the_maps_keep_the_order_and_names_set_for_them(world):
    lore = Lore(world, Party(world))
    maps = lore.maps
    first = maps.all()[0]["id"]
    reach = maps.add("The Reach", "reach.png", picture(), "Rica")["id"]
    city = maps.add("Arda", "arda.png", picture(), "Rica")["id"]
    assert [m["id"] for m in maps.all()] == [city, first, reach]          # by name, before any order is set

    maps.arrange([{"id": reach, "name": "The Frozen Reach"}, {"id": first}], "Rica")
    assert [(m["id"], m["name"]) for m in maps.all()] == [
        (reach, "The Frozen Reach"), (first, "Klifra and around"), (city, "Arda")]  # the one left out comes after
    (world.root / "data" / "Maps" / "aaa.png").write_bytes(picture())       # new to the folder: last, whatever its name
    assert maps.all()[-1]["id"] == "aaa"
    with pytest.raises(ValueError):
        maps.arrange([{"id": reach}, {"id": reach}], "Rica")
    with pytest.raises(ValueError):
        maps.arrange([{"id": "atlantis"}], "Rica")
