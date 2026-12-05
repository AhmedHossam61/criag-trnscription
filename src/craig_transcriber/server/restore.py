"""
Bringing back one thing from a backup (backup.py), instead of unzipping everything
over today's site: a deleted NPC, a lore note or place, what the players wrote about
a character, a recap, a map's pins and roads (with its picture, if that's gone too).

Only what differs from today is offered: gone since, or changed since. What it
replaces is kept first in the backups folder, under replaced/<when>/, as it was, so bringing
something back can be undone by hand. The lore is changed under its lock, shared
with the scribe commands, and a map under the maps' own.
"""

from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path, PurePosixPath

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
                    today = now_maps.get(file)
                    picture_gone = not (self.root / MAPS / file).is_file()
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
        tmp.replace(path)

    def bring_back(self, name: str, thing: str) -> dict:
        """One thing from the backup, as it was then. Returns {title, kept}: where today's is kept, if any."""
        offered = {t["id"]: t for t in self.things(name)}
        if thing not in offered:
            raise KeyError(thing)
        stamp = time.strftime("%Y-%m-%d_%H%M%S")
        kept = ""
        with self._zip(name) as z:
            kind, _, rel = thing.partition(":")
            if kind == "file":
                now = self.root / rel
                with self.lore._lock:
                    if now.is_file():
                        kept = self._keep(stamp, rel, now.read_bytes())
                    self._write(now, z.read(rel))
            else:
                maps = self.lore.maps
                then = _json(z.read(f"{MAPS}/{MAPS_STORE}")).get("maps", {})[rel]
                with maps._lock:
                    picture = self.root / MAPS / rel
                    if not picture.is_file():
                        self._write(picture, z.read(f"{MAPS}/{rel}"))
                    store = maps.dir / MAPS_STORE
                    if store.is_file():
                        kept = self._keep(stamp, f"{MAPS}/{MAPS_STORE}", store.read_bytes())
                    entries = maps._entries()
                    # its id is taken back too, so links to it work; another map holding that id now keeps its own
                    entries = {f: e for f, e in entries.items() if f == rel or e.get("id") != then.get("id")}
                    entries[rel] = dict(then) | {"bytes": picture.stat().st_size}
                    maps._save(entries)
        return {"title": offered[thing]["title"], "kept": kept}
