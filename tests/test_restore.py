"""E7: one thing brought back from a backup, instead of unzipping everything over today's site."""

import json

import pytest

from craig_transcriber.rag.lore import Lore
from craig_transcriber.rag.party import Party
from craig_transcriber.server.backup import Backups
from craig_transcriber.server.restore import Restore

from test_maps import picture
from test_roads import pinned, world  # noqa: F401 -- the fixture


def test_a_deleted_npc_and_a_maps_pins_come_back_and_todays_are_kept(world):  # noqa: F811
    root = world.root
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    npc = root / "data" / "lore" / "npcs" / "abo-el-wafa.json"
    npc.parent.mkdir(parents=True, exist_ok=True)
    npc.write_text(json.dumps({"name": "Abo El Wafa", "about": "Sells maps."}), encoding="utf-8")
    backups = Backups(root, root / "data" / "backups")
    name = backups.make("Ahmed")["name"]
    restore = Restore(root, backups, lore)
    assert restore.things(name) == []                         # nothing differs from today yet

    # since then: the NPC deleted, a pin taken off the map
    npc.unlink()
    maps.delete_pin(map_id, pin["klifra"])
    things = {t["id"]: t for t in restore.things(name)}
    assert things["file:data/lore/npcs/abo-el-wafa.json"] == {
        "id": "file:data/lore/npcs/abo-el-wafa.json", "title": "NPC: Abo El Wafa", "state": "gone since"}
    [m] = [t for t in things.values() if t["id"].startswith("map:")]
    assert m["state"] == "changed since" and "3 pins" in m["title"]

    got = restore.bring_back(name, "file:data/lore/npcs/abo-el-wafa.json")
    assert got["kept"] == "" and json.loads(npc.read_text(encoding="utf-8"))["about"] == "Sells maps."
    got = restore.bring_back(name, m["id"])
    assert got["kept"].startswith("data/backups/replaced/") and (root / got["kept"]).is_file()
    assert len(maps.all()[0]["pins"]) == 3 and maps.all()[0]["id"] == map_id
    assert restore.things(name) == []

    with pytest.raises(KeyError):
        restore.bring_back(name, "file:config/rag.toml")          # only what's offered


def test_each_thing_brought_back_keeps_its_own_copy_and_a_renamed_map_is_the_same_map(world, monkeypatch):  # noqa: F811
    root = world.root
    lore = Lore(world, Party(world))
    maps, map_id, pin = pinned(lore)
    city = maps.add("Danafor city", "Danafor city.png", picture(200, 200), "Rica")
    maps.add_pin(city["id"], {"x": 0.5, "y": 0.5, "place": "danafor"}, "Rica")
    backups = Backups(root, root / "data" / "backups")
    name = backups.make("Ahmed")["name"]
    restore = Restore(root, backups, lore)

    # both maps lose a pin since; brought back in the same second, each keeps the state before its own
    maps.delete_pin(map_id, pin["klifra"])
    [city_pin] = maps.get(city["id"])["pins"]
    maps.delete_pin(city["id"], city_pin["id"])
    monkeypatch.setattr("time.strftime", lambda fmt, *a: "2026-12-15_120000")
    by_name = {t["title"].split(" (")[0]: t["id"] for t in restore.things(name)}
    first = restore.bring_back(name, by_name["Map: Eldathor.png"])
    second = restore.bring_back(name, by_name["Map: Danafor city"])
    assert first["kept"] != second["kept"]
    before_first = json.loads((root / first["kept"]).read_text(encoding="utf-8"))["maps"]
    before_second = json.loads((root / second["kept"]).read_text(encoding="utf-8"))["maps"]
    assert len(before_first["Eldathor.png"]["pins"]) == 2 and before_first["danafor-city.png"]["pins"] == []
    assert len(before_second["Eldathor.png"]["pins"]) == 3 and before_second["danafor-city.png"]["pins"] == []

    # the city's picture renamed by hand, and a pin taken off: bringing it back finds it under its new name
    (root / "data" / "Maps" / "danafor-city.png").rename(root / "data" / "Maps" / "Danafor.png")
    [moved] = [m for m in maps.all() if m["id"] == city["id"]]
    maps.delete_pin(city["id"], moved["pins"][0]["id"])
    maps.add_pin(map_id, {"x": 0.2, "y": 0.2, "place": "solenia"}, "Rica")       # Eldathor's own, today's
    [thing] = [t for t in restore.things(name) if "Danafor city" in t["title"]]
    assert thing["state"] == "changed since"
    restore.bring_back(name, thing["id"])
    stored = maps._stored()
    assert "danafor-city.png" not in stored and len(stored["Danafor.png"]["pins"]) == 1
    assert len(stored["Eldathor.png"]["pins"]) == 4                              # the other map untouched


def test_a_recap_brought_back_is_read_again_in_the_dms_voice(world):  # noqa: F811
    root = world.root
    lore = Lore(world, Party(world))
    recaps = root / "data" / "lore" / "recaps"
    recaps.mkdir(parents=True, exist_ok=True)
    (recaps / "s5.json").write_text(json.dumps({"key": "s5", "title": "Session 5", "text": "They met Valthoraak.", "voiced": "old"}), encoding="utf-8")
    backups = Backups(root, root / "data" / "backups")
    name = backups.make("Ahmed")["name"]
    restore = Restore(root, backups, lore)
    (recaps / "s5.json").write_text(json.dumps({"key": "s5", "title": "Session 5", "text": "They fled.", "voiced": "new"}), encoding="utf-8")
    (recaps / "s5.mp3").write_bytes(b"ID3 the newer reading")

    got = restore.bring_back(name, "file:data/lore/recaps/s5.json")
    back = json.loads((recaps / "s5.json").read_text(encoding="utf-8"))
    assert back["text"] == "They met Valthoraak." and back["voiced"] == ""
    assert not (recaps / "s5.mp3").exists()
    assert (root / got["kept"]).with_suffix(".mp3").read_bytes() == b"ID3 the newer reading"
