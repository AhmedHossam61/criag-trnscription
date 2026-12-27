"""
Bringing back one thing from a backup (backup.py), instead of unzipping everything
over today's site: a deleted NPC, a lore note or place, what the players wrote about
a character, a recap, a map's pins and roads (with its picture, if that's gone too).

Only what differs from today is offered: gone since, or changed since. What it
replaces is kept first in the backups folder, under replaced/<when>/, as it was, so bringing
something back can be undone by hand: a folder of its own for each one brought back. A map is
found by its id as well as its picture, so one whose picture was renamed since is the same map.
A recap brought back is read in the DM's voice again; its newer reading is kept aside. The lore is changed under its lock, shared
with the scribe commands, and a map under the maps' own.
"""

from __future__ import annotations

import json
import secrets
import time
import zipfile
from pathlib import Path, PurePosixPath

from ..files import swap_in
from ..rag.maps import STORE as MAPS_STORE

# the lore's one-file-each things: the folder in a backup, and what the page calls one
FOLDERS = {"data/lore/npcs": "NPC", "data/lore/notes": "Note", "data/lore/characters": "What the players wrote",
           "data/lore/recaps": "Recap", "data/lore/stories": "Story", "data/lore/settled": "Settled from the notes"}
MAPS = "data/Maps"


def _json(data: bytes) -> dict:
    try:
        out = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return out if isinstance(out, dict) else {}


def _count(n: int, what: str) -> str:
    return f"{n} {what}" + ("" if n == 1 else "s")


def _title(kind: str, path: str, data: dict) -> str:
    name = data.get("name") or data.get("title") or data.get("character") or PurePosixPath(path).stem
    if kind == "Note" and data.get("topic") == "Place":
        kind = "Place"
    return f"{kind}: {name}"


def _today(file: str, then: dict, now_maps: dict) -> str:
    """Where a map in a backup is today: its picture's name then, or the picture holding its id now (renamed since)."""
    if file in now_maps or not then.get("id"):
        return file
    return next((f for f, e in now_maps.items() if e.get("id") == then["id"]), file)


class Restore:
    def __init__(self, root: Path, backups, lore):
        self.root, self.backups, self.lore = root, backups, lore

    def _zip(self, name: str) -> zipfile.ZipFile:
        path = self.backups.path(name)          # KeyError for a name that isn't a backup's
        if not path.is_file():
            raise KeyError(name)
        return zipfile.ZipFile(path)

    def things(self, name: str) -> list[dict]:
        """What this backup holds that today's site doesn't, or holds otherwise: [{id, title, state}]."""
        out = []
        with self._zip(name) as z:
            names = set(z.namelist())
            for path in sorted(names):
                folder = str(PurePosixPath(path).parent)
                if folder not in FOLDERS or not path.endswith(".json"):
                    continue
                then, now = z.read(path), self.root / path
                if now.is_file() and _json(now.read_bytes()) == _json(then):
                    continue
                out.append({"id": f"file:{path}", "title": _title(FOLDERS[folder], path, _json(then)),
                            "state": "changed since" if now.is_file() else "gone since"})
            store = f"{MAPS}/{MAPS_STORE}"
            if store in names:
                then_maps = _json(z.read(store)).get("maps", {})
                now_maps = self.lore.maps._stored()
                for file, entry in sorted(then_maps.items(), key=lambda kv: kv[1].get("name", kv[0]).lower()):
                    here = _today(file, entry, now_maps)
                    today = now_maps.get(here)
                    picture_gone = not (self.root / MAPS / here).is_file()
                    same = today is not None and {k: v for k, v in today.items() if k != "bytes"} == \
                        {k: v for k, v in entry.items() if k != "bytes"}
                    if same and not picture_gone:
                        continue
                    if picture_gone and f"{MAPS}/{file}" not in names:
                        continue                # nothing to show it on
                    pins, roads = len(entry.get("pins", [])), len(entry.get("roads", []))
                    out.append({"id": f"map:{file}", "title": f"Map: {entry.get('name') or file} ({_count(pins, 'pin')}, {_count(roads, 'road')})",
                                "state": "gone since" if picture_gone else "changed since"})
        return out

    def _keep(self, stamp: str, rel: str, data: bytes) -> str:
        """What's replaced, kept as it was; where, for the page."""
        aside = self.backups.dir / "replaced" / stamp / rel
        aside.parent.mkdir(parents=True, exist_ok=True)
        aside.write_bytes(data)
        try:
            return aside.relative_to(self.root).as_posix()
        except ValueError:
            return aside.as_posix()

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".restoring")
        tmp.write_bytes(data)
        swap_in(tmp, path)

    def bring_back(self, name: str, thing: str) -> dict:
        """One thing from the backup, as it was then. Returns {title, kept}: where today's is kept, if any."""
        offered = {t["id"]: t for t in self.things(name)}
        if thing not in offered:
            raise KeyError(thing)
        # its own folder: two brought back in one second don't share one, nor two maps their one file
        stamp = f"{time.strftime('%Y-%m-%d_%H%M%S')}-{secrets.token_hex(3)}"
        kept = ""
        with self._zip(name) as z:
            kind, _, rel = thing.partition(":")
            if kind == "file":
                now = self.root / rel
                with self.lore._lock:
                    if now.is_file():
                        kept = self._keep(stamp, rel, now.read_bytes())
                    data = z.read(rel)
                    if str(PurePosixPath(rel).parent) == "data/lore/recaps":
                        # read again in the DM's voice: today's reading reads today's recap
                        voice = now.with_suffix(".mp3")
                        if voice.is_file():
                            self._keep(stamp, str(PurePosixPath(rel).with_suffix(".mp3")), voice.read_bytes())
                            voice.unlink()
                        recap = _json(data)
                        if recap:
                            data = json.dumps(recap | {"voiced": ""}, ensure_ascii=False, indent=2).encode("utf-8")
                    self._write(now, data)
            else:
                maps = self.lore.maps
                then = _json(z.read(f"{MAPS}/{MAPS_STORE}")).get("maps", {})[rel]
                with maps._lock:
                    entries = maps._entries()
                    here = _today(rel, then, entries)            # its picture renamed since: the same map
                    picture = self.root / MAPS / here
                    if not picture.is_file():
                        self._write(picture, z.read(f"{MAPS}/{rel}"))
                    store = maps.dir / MAPS_STORE
                    if store.is_file():
                        kept = self._keep(stamp, f"{MAPS}/{MAPS_STORE}", store.read_bytes())
                    # its id is taken back too, so links to it work; another map holding that id now keeps its own
                    entries = {f: e for f, e in entries.items() if f == here or e.get("id") != then.get("id")}
                    entries[here] = dict(then) | {"bytes": picture.stat().st_size}
                    maps._save(entries)
        return {"title": offered[thing]["title"], "kept": kept}
