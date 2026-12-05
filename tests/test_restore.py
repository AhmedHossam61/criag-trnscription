"""E7: one thing brought back from a backup, instead of unzipping everything over today's site."""

import json

import pytest

from craig_transcriber.rag.lore import Lore
from craig_transcriber.rag.party import Party
from craig_transcriber.server.backup import Backups
from craig_transcriber.server.restore import Restore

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
