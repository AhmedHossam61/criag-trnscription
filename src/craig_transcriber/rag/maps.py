"""
The campaign's maps. Every picture in data/Maps is a map: drop one in the
folder, or upload it on the Maps page. Beside them, maps.json keeps what the
site adds to each picture, under its file name:

    {"maps": {"Klifra.png": {"id": "klifra", "name": "Klifra and around", "about": "...",
                             "place": "klifra",           # the place this map shows, if one
                             "parent": "eldathor",        # the map it's a sub-map of, if one
                             "pins": [{"id": "a1b2c3d4", "x": 0.25, "y": 0.6, "place": "klifra"}]}}}

A map can sit inside another, as a town's map inside its region's and that inside
the kingdom's: the Maps page shows the top ones, and each map its sub-maps.
Deleting a map moves its sub-maps up to its own parent.

A picture renamed in the folder keeps its name, pins and links: each entry
remembers its picture's size in bytes, and a picture new to the folder with the
very size of one gone from it takes that one's entry. An entry whose picture is
gone stays in maps.json, so a picture moved out and back comes back as it was.

A pin stands on a place (a lore note under Place) or opens another map. Where
it stands is a share of the picture's width and height, so it stays put on a
bigger or smaller copy. A pin whose place is gone (read again with --redo, say)
isn't shown, and shows again if the place comes back; deleting a place on the
site takes its pins off for good.
"""

from __future__ import annotations

import io
import json
import re
import secrets
import shutil
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path

from .party import slug
from .rules import _read_json, _write_json

MAP_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".jfif")
STORE = "maps.json"
DELETED = "deleted"        # a deleted map's picture goes here, to bring back by hand


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _share(value) -> float:
    """Where on the picture, from 0 (left or top) to 1 (right or bottom)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("a pin needs a place on the map") from None
    if not 0 <= v <= 1:
        raise ValueError("a pin must be on the map")
    return round(v, 5)


def _key(text: str) -> str:
    return re.sub(r"\W+", "", text.lower())


SMALL_WORDS = {"of", "the", "and", "a", "an", "in", "on", "at", "to"}


def _label(text) -> str:
    """A name as written on a map, as a name: "village-of-lakewood" -> "Village of Lakewood"."""
    text = _line(text, 140)
    if " " not in text and re.search(r"\w[-_]\w", text):
        words = re.split(r"[-_]+", text)
        text = " ".join(w if w.lower() in SMALL_WORDS and n else w[:1].upper() + w[1:] for n, w in enumerate(words))
    return text


def _alike(text: str, names: list[str]) -> bool:
    """Whether a name read on a map can be one of these: one holds the other ("Village of Danafor"
    and Danafor), or they're spelled nearly alike. Another script is the AI's to judge."""
    if not re.search(r"[A-Za-z]", text):
        return True
    a = _key(text)
    for name in names:
        b = _key(name)
        if b and (b in a or a in b or SequenceMatcher(None, a, b).ratio() >= 0.7):
            return True
    return False


def name_from_file(stem: str) -> str:
    """A first name for a picture dropped in the folder: its file name, tidied."""
    name = re.sub(r"[_]+", " ", stem).strip()
    return (name[:1].upper() + name[1:])[:80] or "A map"


class Maps:
    def __init__(self, folder: Path, lore):
        self.dir = folder
        self.lore = lore
        self._lock = threading.RLock()
        self._sizes: dict[Path, tuple[tuple[int, int], tuple[int, int] | None]] = {}

    # -- files ----------------------------------------------------------------

    def _pictures(self) -> list[Path]:
        if not self.dir.is_dir():
            return []
        return sorted((p for p in self.dir.iterdir() if p.is_file() and p.suffix.lower() in MAP_TYPES),
                      key=lambda p: p.name.lower())

    def _stored(self) -> dict:
        return _read_json(self.dir / STORE).get("maps", {})

    def _entries(self) -> dict[str, dict]:
        """Every picture's entry, by file name. A picture new to the folder takes the entry of the one
        gone from it with the same size in bytes (renamed by hand), else gets one with an id of its own."""
        stored, pictures = self._stored(), self._pictures()
        here = {p.name for p in pictures}
        gone = [e for f, e in stored.items() if f not in here]
        taken = {e["id"] for e in stored.values() if e.get("id")}
        out, changed = {}, False
        for p in pictures:
            size = p.stat().st_size
            entry = dict(stored.get(p.name, {}))
            if not entry:
                same = [e for e in gone if e.get("bytes") == size]
                if len(same) == 1:                     # two gone with that size: can't tell which
                    entry, changed = dict(same[0]), True
                    gone.remove(same[0])
            if not entry.get("id"):
                base = slug(p.stem)[:60] or "map"
                entry["id"], n = base, 1
                while entry["id"] in taken:
                    n += 1
                    entry["id"] = f"{base}-{n}"
                taken.add(entry["id"])
            if entry.get("bytes") != size:
                entry["bytes"], changed = size, True
            out[p.name] = entry
        if changed:                                    # so a rename later finds it
            self._save(out)
        return out

    def _save(self, entries: dict[str, dict]) -> None:
        """The entries given, and those kept for pictures gone from the folder (moved out, or renamed:
        the next look finds them)."""
        self.dir.mkdir(parents=True, exist_ok=True)
        here, ids = {p.name for p in self._pictures()}, {e["id"] for e in entries.values()}
        kept = {f: e for f, e in self._stored().items() if f not in here and f not in entries and e.get("id") not in ids}
        _write_json(self.dir / STORE, {"maps": entries | kept})

    def size(self, path: Path) -> tuple[int, int] | None:
        """The picture's width and height, so the page lays the map out before it arrives."""
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        hit = self._sizes.get(path)
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            from PIL import Image
            with Image.open(path) as im:
                found = im.size
        except (ImportError, OSError):
            found = None
        self._sizes[path] = (stamp, found)
        return found

    # -- reading --------------------------------------------------------------

    def all(self) -> list[dict]:
        """Every map, with its pins on places that are still there."""
        places = {p["note"]: p for p in self.lore.places()}
        with self._lock:
            entries = self._entries()
        ids = {e["id"] for e in entries.values()}
        parents = self._parents(entries)
        maps = []
        for file, e in entries.items():
            pins = [p for p in e.get("pins", [])
                    if (p.get("place") in places) or (not p.get("place") and p.get("map") in ids)]
            maps.append({"id": e["id"], "file": file, "name": e.get("name") or name_from_file(Path(file).stem),
                         "about": e.get("about", ""), "place": e.get("place") if e.get("place") in places else "",
                         "parent": parents[e["id"]],
                         "pins": pins, "by": e.get("by", ""), "added": e.get("added", ""), "order": e.get("order")})
        # in the order set on the Maps page; a map new to the folder comes after those, by name
        return sorted(maps, key=lambda m: (m["order"] is None, m["order"] or 0, m["name"].lower()))

    @staticmethod
    def _parents(entries: dict) -> dict[str, str]:
        """Each map's parent: one still there, and never a loop (a map hand-edited into its own sub-map)."""
        ids = {e["id"] for e in entries.values()}
        up = {e["id"]: e.get("parent") if e.get("parent") in ids else "" for e in entries.values()}
        out = {}
        for map_id, parent in up.items():
            seen, at = {map_id}, parent
            while at and at not in seen:
                seen.add(at)
                at = up[at]
            out[map_id] = "" if at else parent
        return out

    def _check_parent(self, map_id: str, parent: str, entries: dict) -> str:
        """A map to put this one inside: there, not itself, and not one of its own sub-maps."""
        parent = parent or ""
        if not parent:
            return ""
        up = self._parents(entries)
        if parent not in up:
            raise ValueError("there's no such map")
        at = parent
        while at:
            if at == map_id:
                raise ValueError("a map can't go inside itself or one of its own sub-maps")
            at = up[at]
        return parent

    def get(self, map_id: str) -> dict:
        for m in self.all():
            if m["id"] == map_id:
                return m
        raise KeyError(map_id)

    def path(self, map_id: str) -> Path:
        return self.dir / self.get(map_id)["file"]

    def where(self) -> dict[str, list[dict]]:
        """Each place's pins: {note id: [{map, name, pin}]}, for the place cards."""
        out: dict[str, list[dict]] = {}
        for m in self.all():
            for pin in m["pins"]:
                if pin.get("place"):
                    out.setdefault(pin["place"], []).append({"map": m["id"], "name": m["name"], "pin": pin["id"]})
        return out

    # -- changing -------------------------------------------------------------

    def _change(self, map_id: str, change) -> dict:
        """Run change(entry, entries) on one map's entry and keep it."""
        with self._lock:
            entries = self._entries()
            entry = next((e for e in entries.values() if e["id"] == map_id), None)
            if entry is None:
                raise KeyError(map_id)
            out = change(entry, entries)
            self._save(entries)
            return out

    def _check_place(self, place: str) -> str:
        place = place or ""
        if place and place not in {p["note"] for p in self.lore.places()}:
            raise ValueError("there's no such place")
        return place

    def add(self, name: str, file_name: str, content: bytes, by: str, parent: str = "") -> dict:
        """A new map from an uploaded picture, inside `parent` if given."""
        suffix = Path(file_name).suffix.lower()
        if suffix not in MAP_TYPES:
            raise ValueError(f"a map must be a picture: {', '.join(t.lstrip('.') for t in MAP_TYPES)}")
        name = _line(name, 80) or name_from_file(Path(file_name).stem)
        with self._lock:
            parent = self._check_parent("", parent, self._entries())
            self.dir.mkdir(parents=True, exist_ok=True)
            base, n = slug(name)[:60] or "map", 1
            path = self.dir / f"{base}{suffix}"
            while path.exists():
                n += 1
                path = self.dir / f"{base}-{n}{suffix}"
            path.write_bytes(content)
            if self.size(path) is None:
                path.unlink()
                raise ValueError("that file isn't a picture this PC can read")
            entries = self._entries()
            entries[path.name].update({"name": name, "by": by, "added": _today()} | ({"parent": parent} if parent else {}))
            self._save(entries)
            return self.get(entries[path.name]["id"])

    def change(self, map_id: str, fields: dict, by: str) -> dict:
        """A map's name, the line under it, the place it shows, or the map it's inside."""
        def apply(entry, entries):
            if "name" in fields:
                entry["name"] = _line(fields["name"], 80) or entry.get("name", "")
            if "about" in fields:
                entry["about"] = _line(fields["about"], 300)
            if "place" in fields:
                entry["place"] = self._check_place(fields["place"])
            if "parent" in fields:
                entry["parent"] = self._check_parent(map_id, fields["parent"], entries)
            entry["edited_by"], entry["edited"] = by, _today()
        self._change(map_id, apply)
        return self.get(map_id)

    def arrange(self, items: list[dict], by: str) -> None:
        """The maps in this order, each [{id, name}] with its name; maps left out keep theirs, after these."""
        with self._lock:
            entries = self._entries()
            by_id = {e["id"]: e for e in entries.values()}
            ids = [i.get("id") for i in items]
            if len(set(ids)) != len(ids) or any(i not in by_id for i in ids):
                raise ValueError("those aren't the maps here")
            for n, item in enumerate(items):
                entry = by_id[item["id"]]
                entry["order"] = n
                name = _line(item.get("name"), 80)
                if name and name != entry.get("name"):
                    entry["name"], entry["edited_by"], entry["edited"] = name, by, _today()
            rest = sorted((e for e in entries.values() if e["id"] not in ids), key=lambda e: e.get("order", 10**6))
            for n, entry in enumerate(rest, start=len(ids)):
                entry["order"] = n
            self._save(entries)

    def delete(self, map_id: str) -> dict:
        """Take a map off. Its picture moves to data/Maps/deleted, pins that opened it go,
        and its sub-maps move up to its own parent. Brought back by hand, it has its own pins again."""
        with self._lock:
            entries = self._entries()
            file = next((f for f, e in entries.items() if e["id"] == map_id), None)
            if file is None:
                raise KeyError(map_id)
            up = self._parents(entries)[map_id]
            gone = entries.pop(file)
            for e in entries.values():
                e["pins"] = [p for p in e.get("pins", []) if p.get("map") != map_id]
                if e.get("parent") == map_id:
                    e["parent"] = up
            (self.dir / DELETED).mkdir(exist_ok=True)
            target = self.dir / DELETED / file
            if target.exists():
                target = target.with_name(f"{target.stem}-{secrets.token_hex(3)}{target.suffix}")
            shutil.move(str(self.dir / file), target)
            self._save(entries)
            return gone

    def _pin_fields(self, fields: dict, entries: dict, map_id: str) -> dict:
        out = {}
        if "x" in fields:
            out["x"] = _share(fields["x"])
        if "y" in fields:
            out["y"] = _share(fields["y"])
        if "place" in fields or "map" in fields:
            place = self._check_place(fields.get("place", ""))
            other = "" if place else fields.get("map", "") or ""
            if other and (other == map_id or other not in {e["id"] for e in entries.values()}):
                raise ValueError("a pin can open another map only")
            if not place and not other:
                raise ValueError("choose the place this pin is on, or the map it opens")
            out["place"], out["map"] = place, other
        return out

    def add_pin(self, map_id: str, fields: dict, by: str) -> dict:
        def apply(entry, entries):
            pin = {"id": secrets.token_hex(4), "x": None, "y": None, "place": "", "map": ""}
            pin |= self._pin_fields({"place": "", "map": ""} | fields, entries, map_id)
            if pin["x"] is None or pin["y"] is None:
                raise ValueError("a pin needs a place on the map")
            pin |= {"by": by, "added": _today()}
            entry.setdefault("pins", []).append(pin)
            return pin
        return self._change(map_id, apply)

    def change_pin(self, map_id: str, pin_id: str, fields: dict, by: str) -> dict:
        def apply(entry, entries):
            pin = next((p for p in entry.get("pins", []) if p["id"] == pin_id), None)
            if pin is None:
                raise KeyError(pin_id)
            pin |= self._pin_fields(fields, entries, map_id) | {"edited_by": by}
            return pin
        return self._change(map_id, apply)

    def delete_pin(self, map_id: str, pin_id: str) -> dict:
        def apply(entry, _entries):
            pin = next((p for p in entry.get("pins", []) if p["id"] == pin_id), None)
            if pin is None:
                raise KeyError(pin_id)
            entry["pins"].remove(pin)
            return pin
        return self._change(map_id, apply)

    # -- what's written on it: pins to suggest ----------------------------------

    def _for_model(self, m: dict) -> tuple[bytes, str]:
        """The picture, at most 1600 pixels across, as a JPEG: enough to read the names on it."""
        from PIL import Image
        with Image.open(self.dir / m["file"]) as im:
            im = im.convert("RGB")
            im.thumbnail((1600, 1600))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=85)
        return out.getvalue(), "image/jpeg"

    def read(self, map_id: str, llm) -> dict:
        """Ask a model that sees pictures where the places' names are written on this map. Nothing is
        saved: {"found": [{place or map, name, text, x, y}], the places (and sub-maps) not pinned here
        yet; "new": [{text, x, y}], names that aren't on the Places page}."""
        from .prompts import MAP_SCHEMA, MAP_SYSTEM, map_prompt
        m = self.get(map_id)
        places = self.lore.places()
        known = {f"P{n}": p for n, p in enumerate(places, 1)}
        # its sub-maps that aren't the map of a place: a place's pin opens its map already
        parts = {f"M{n}": x for n, x in enumerate((x for x in self.all() if x["parent"] == map_id and not x["place"]), 1)}
        prompt = map_prompt(m["name"], [(k, p["title"], p.get("aliases", [])) for k, p in known.items()],
                            [(k, x["name"]) for k, x in parts.items()])
        raw = llm.complete(MAP_SYSTEM, prompt, schema=MAP_SCHEMA, temperature=0.1, images=[self._for_model(m)])
        try:
            labels = json.loads(raw).get("labels", [])
        except (json.JSONDecodeError, AttributeError):
            raise ValueError("the AI's answer made no sense; try again") from None

        here = {p["place"] for p in m["pins"] if p.get("place")} | {m["place"]}     # its own place is its title
        opened = {p["map"] for p in m["pins"] if p.get("map")}
        titles = {p["note"]: p["title"] for p in places}
        found, new, seen = [], [], {_key(m["name"])} | {_key(x["name"]) for x in parts.values()}
        for label in labels if isinstance(labels, list) else []:
            text = _label(label.get("text")) if isinstance(label, dict) else ""
            try:
                at = {k: round(min(1000, max(0, float(label[k]))) / 1000, 5) for k in ("x", "y")}
            except (KeyError, TypeError, ValueError):
                continue
            ref = str(label.get("match") or "").strip().upper()
            if ref in known and not _alike(text, [known[ref]["title"], *known[ref].get("aliases", [])]):
                ref = ""                                  # a different place whose name only sounds alike
            place = known[ref]["note"] if ref in known else self.lore.find_place(text) if text else None
            if ref in parts:
                target = parts[ref]
                if target["id"] not in opened:
                    opened.add(target["id"])
                    found.append({"map": target["id"], "name": target["name"], "text": text} | at)
            elif place:
                if place not in here:
                    here.add(place)
                    found.append({"place": place, "name": titles[place], "text": text} | at)
            elif text and _key(text) and _key(text) not in seen:
                seen.add(_key(text))
                new.append({"text": text} | at)
        return {"found": found, "new": new}

    # -- when a place goes -----------------------------------------------------

    def place_gone(self, note_id: str, into: str = "") -> None:
        """A place deleted (its pins go) or merged into another (its pins move there)."""
        with self._lock:
            entries = self._entries()
            changed = False
            for e in entries.values():
                pins = e.get("pins", [])
                for pin in pins:
                    if pin.get("place") == note_id:
                        pin["place"], changed = into, True
                e["pins"] = [p for p in pins if p.get("place") or p.get("map")]
                if e.get("place") == note_id:
                    e["place"], changed = into, True
            if changed:
                self._save(entries)
