"""
The campaign's maps. Every picture in data/Maps is a map: drop one in the
folder, or upload it on the Maps page. Beside them, maps.json keeps what the
site adds to each picture, under its file name:

    {"maps": {"Klifra.png": {"id": "klifra", "name": "Klifra and around", "about": "...",
                             "place": "klifra",           # the place this map shows, if one
                             "parent": "eldathor",        # the map it's a sub-map of, if one
                             "pins": [{"id": "a1b2c3d4", "x": 0.25, "y": 0.6, "place": "klifra"}],
                             "roads": [{"id": "r1b2c3d4", "ends": ["a1b2c3d4", "f9e8d7c6"], "points": [[0.3, 0.55]],
                                        "name": "the King's Road", "kind": "road"}],   # name and kind if given
                             "forks": [{"id": "f9e8d7c6", "x": 0.4, "y": 0.5}],
                             "scale": {"across": 300, "unit": "miles"}}}}   # how wide the picture is, if said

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

Roads are drawn by hand: each runs between two ends, a pin or a fork, through
the bends drawn between them. Where a new road starts or ends on one already
drawn, that road is cut in two at a fork there, so the road from Danafor to
Solenia and the one to Klifra are one road as far as the fork. Moving a pin moves
the roads' ends with it. A road's end in the open (off toward another map) is a
fork of its own. Taking a road off joins the two left at a fork, if two are left;
taking a pin off leaves its roads ending where it stood.

A map can say how wide it is ("300 miles across"): its roads then have lengths,
and how far it is by road between two places (the legs through the forks added
up) shows on the map and is told to the chat.
"""

from __future__ import annotations

import heapq
import io
import json
import math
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


def _share(value, what: str = "a pin") -> float:
    """Where on the picture, from 0 (left or top) to 1 (right or bottom)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} needs a place on the map") from None
    if not 0 <= v <= 1:
        raise ValueError(f"{what} must be on the map")
    return round(v, 5)


MAX_BENDS = 400


def _bends(value) -> list[list[float]]:
    """A road's bends, in order: [[x, y], ...] as shares of the picture's width and height."""
    if not isinstance(value, (list, tuple)) or len(value) > MAX_BENDS:
        raise ValueError(f"a road has at most {MAX_BENDS} bends")
    out = []
    for point in value:
        try:
            x, y = point
        except (TypeError, ValueError):
            raise ValueError("a road's bends are each an x and a y") from None
        out.append([_share(x, "a road"), _share(y, "a road")])
    return out


UNITS = ("miles", "km", "leagues", "feet")
# what a line drawn on a map is; each is drawn its own way
KINDS = {"road": "road", "track": "track", "river": "river", "sea": "sea lane", "pass": "mountain pass"}


def _road_fields(fields: dict) -> dict:
    """A road's name and kind, as given: "" takes the name away, and the kind back to a road."""
    out = {}
    if "name" in fields:
        out["name"] = " ".join(str(fields["name"] or "").split())[:80]
    if "kind" in fields:
        kind = str(fields["kind"] or "road").strip().lower()
        if kind not in KINDS:
            raise ValueError(f"a road is a {', '.join(KINDS.values())}")
        out["kind"] = kind
    return out


def _scale_of(value) -> dict | None:
    """How wide the picture is, left edge to right: {"across": 300, "unit": "miles"}; None for no scale."""
    value = value or {}
    if not value.get("across"):
        return None
    try:
        across = float(value["across"])
    except (TypeError, ValueError):
        raise ValueError("say how wide the map is as a number: 300") from None
    if not 0 < across <= 1_000_000:
        raise ValueError("a map is more than 0 and at most 1,000,000 across")
    unit = value.get("unit") or "miles"
    if unit not in UNITS:
        raise ValueError(f"the width is in {', '.join(UNITS[:-1])} or {UNITS[-1]}")
    return {"across": round(across, 3), "unit": unit}


def how_far(value: float, unit: str) -> str:
    """A length measured on a map, said roughly: "about 42 miles", "about 3.5 km"."""
    return f"about {value:.1f} {unit}" if value < 10 else f"about {round(value):,} {unit}"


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
            forks = e.get("forks", [])
            # a road to a pin that isn't shown isn't either, until the pin is again
            ends = {p["id"] for p in pins} | {f["id"] for f in forks}
            roads = [r for r in e.get("roads", []) if all(end in ends for end in r["ends"])]
            maps.append({"id": e["id"], "file": file, "name": e.get("name") or name_from_file(Path(file).stem),
                         "about": e.get("about", ""), "place": e.get("place") if e.get("place") in places else "",
                         "parent": parents[e["id"]], "pins": pins, "roads": roads, "forks": forks,
                         "scale": e.get("scale"),
                         "by": e.get("by", ""), "added": e.get("added", ""), "order": e.get("order")})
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

    def where(self, maps: list[dict] | None = None) -> dict[str, list[dict]]:
        """Each place's pins: {note id: [{map, name, pin}]}, for the place cards. `maps`: all() if read already."""
        out: dict[str, list[dict]] = {}
        for m in self.all() if maps is None else maps:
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
        """A map's name, the line under it, the place it shows, the map it's inside, or how wide it is."""
        def apply(entry, entries):
            if "scale" in fields:
                if scale := _scale_of(fields["scale"]):
                    entry["scale"] = scale
                else:
                    entry.pop("scale", None)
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
                for pin in [p for p in e.get("pins", []) if p.get("map") == map_id]:
                    e["pins"].remove(pin)
                    self._unpin_roads(e, pin)          # as a pin taken off by hand: its roads end where it stood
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
            self._unpin_roads(entry, pin)
            return pin
        return self._change(map_id, apply)

    # -- roads ----------------------------------------------------------------

    def _scale(self, entry: dict, entries: dict) -> tuple[int, int]:
        """The picture's width and height, so "nearest" on a wide map means what it looks like."""
        file = next((f for f, e in entries.items() if e is entry), None)
        found = self.size(self.dir / file) if file and (self.dir / file).exists() else None
        return found or (1, 1)

    @staticmethod
    def _spot(entry: dict, end_id: str) -> list[float]:
        node = next((n for n in entry.get("pins", []) + entry.get("forks", []) if n["id"] == end_id), None)
        if node is None:
            raise KeyError(end_id)
        return [node["x"], node["y"]]

    def _road_line(self, entry: dict, road: dict) -> list[list[float]]:
        """The road from one end to the other, through its bends."""
        return [self._spot(entry, road["ends"][0]), *road["points"], self._spot(entry, road["ends"][1])]

    def _cut(self, entry: dict, roads: list[dict], x: float, y: float, scale: tuple[int, int]) -> str:
        """The spot on these roads nearest (x, y): the pin or fork at an end if it's there, else a new
        fork, the road it's on cut in two there (the first half keeps its id)."""
        w, h = scale
        best = None
        for road in roads:
            line = self._road_line(entry, road)
            for i, ((ax, ay), (bx, by)) in enumerate(zip(line, line[1:])):
                dx, dy = (bx - ax) * w, (by - ay) * h
                full = dx * dx + dy * dy
                t = max(0.0, min(1.0, ((x - ax) * w * dx + (y - ay) * h * dy) / full)) if full else 0.0
                at = [round(ax + (bx - ax) * t, 5), round(ay + (by - ay) * t, 5)]
                d = ((at[0] - x) * w) ** 2 + ((at[1] - y) * h) ** 2
                if best is None or d < best[0]:
                    best = (d, road, i, t, at)
        _, road, i, t, at = best
        last = len(road["points"])
        if (i == 0 and t == 0) or (i == last and t == 1):       # on one of its ends: that's the spot
            return road["ends"][0 if i == 0 and t == 0 else 1]
        fork = {"id": "f" + secrets.token_hex(4), "x": at[0], "y": at[1]}
        entry.setdefault("forks", []).append(fork)
        before, after = road["points"][:i], road["points"][i:]
        if before and before[-1] == at:             # cut on a bend: the bend is the fork now
            before = before[:-1]
        if after and after[0] == at:
            after = after[1:]
        rest = {"id": "r" + secrets.token_hex(4), "ends": [fork["id"], road["ends"][1]], "points": after,
                "by": road.get("by", ""), "added": road.get("added", ""), "cut_from": road["id"]}
        rest |= {k: road[k] for k in ("name", "kind") if road.get(k)}
        road["ends"], road["points"] = [road["ends"][0], fork["id"]], before
        entry["roads"].insert(entry["roads"].index(road) + 1, rest)
        return fork["id"]

    def _road_end(self, entry: dict, spec: dict, scale: tuple[int, int]) -> str:
        """One end of a new road: a pin, a fork, a spot on a road (cut there), or a spot in the open."""
        spec = spec or {}
        for kind in ("pin", "fork"):
            if spec.get(kind):
                if not any(n["id"] == spec[kind] for n in entry.get(f"{kind}s", [])):
                    raise ValueError(f"there's no such {kind} on this map")
                return spec[kind]
        x, y = _share(spec.get("x"), "a road"), _share(spec.get("y"), "a road")
        if spec.get("road"):
            # the road asked for, or both its halves when the other end of this one cut it already
            on = [r for r in entry.get("roads", []) if spec["road"] in (r["id"], r.get("cut_from"))]
            if not on:
                raise ValueError("there's no such road on this map")
            return self._cut(entry, on, x, y, scale)
        fork = {"id": "f" + secrets.token_hex(4), "x": x, "y": y}
        entry.setdefault("forks", []).append(fork)
        return fork["id"]

    def add_road(self, map_id: str, fields: dict, by: str) -> dict:
        """A road drawn from `start` to `end` through `points`. Each end is {"pin": id}, {"fork": id},
        {"road": id, "x", "y"} (where it meets a road drawn before: cut in two there) or {"x", "y"}
        (in the open)."""
        def apply(entry, entries):
            bends = _bends(fields.get("points") or [])
            scale = self._scale(entry, entries)
            entry.setdefault("roads", [])
            ends = [self._road_end(entry, fields.get(k), scale) for k in ("start", "end")]
            for r in entry["roads"]:
                r.pop("cut_from", None)
            if ends[0] == ends[1] and len(bends) < 2:
                raise ValueError("a road goes from one spot to another")
            road = {"id": "r" + secrets.token_hex(4), "ends": ends, "points": bends, "by": by, "added": _today()}
            road |= {k: v for k, v in _road_fields(fields).items() if v and v != "road"}
            entry["roads"].append(road)
            return road
        return self._change(map_id, apply)

    def change_road(self, map_id: str, road_id: str, fields: dict, by: str) -> dict:
        """The road's bends moved, added or taken off (`points`), its `name` or its `kind`. It keeps its
        ends, so what it joins stays joined."""
        def apply(entry, _entries):
            road = next((r for r in entry.get("roads", []) if r["id"] == road_id), None)
            if road is None:
                raise KeyError(road_id)
            if "points" in fields:
                bends = _bends(fields["points"] or [])
                if road["ends"][0] == road["ends"][1] and len(bends) < 2:
                    raise ValueError("a road out and back to the same spot needs two bends at least")
                road["points"] = bends
            for key, value in _road_fields(fields).items():
                if value and value != "road":           # a plain road is the kind none is said for
                    road[key] = value
                else:
                    road.pop(key, None)
            road["edited_by"], road["edited"] = by, _today()
            return road
        return self._change(map_id, apply)

    def delete_road(self, map_id: str, road_id: str) -> dict:
        def apply(entry, _entries):
            road = next((r for r in entry.get("roads", []) if r["id"] == road_id), None)
            if road is None:
                raise KeyError(road_id)
            entry["roads"].remove(road)
            self._tidy(entry)
            return road
        return self._change(map_id, apply)

    def cut_road(self, map_id: str, road_id: str, start: list, end: list) -> dict:
        """Part of a road taken off: the stretch between two spots on it (an end of it is a spot too).
        What's left stays, each piece ending where it was cut; a branch that met the stretch keeps
        its end there."""
        def apply(entry, entries):
            road = next((r for r in entry.get("roads", []) if r["id"] == road_id), None)
            if road is None:
                raise KeyError(road_id)
            spots = [(_share(p[0], "a cut"), _share(p[1], "a cut")) for p in (start, end)]
            scale = self._scale(entry, entries)
            pieces = [road]
            ends = []
            for x, y in spots:
                before = {r["id"] for r in entry["roads"]}
                ends.append(self._cut(entry, pieces, x, y, scale))
                pieces += [r for r in entry["roads"] if r["id"] not in before]
            for r in entry["roads"]:
                r.pop("cut_from", None)
            if ends[0] == ends[1]:
                raise ValueError("click two different spots on the road")
            gone = next((r for r in pieces if sorted(r["ends"]) == sorted(ends)), None)
            if gone is None:
                raise ValueError("that part of the road couldn't be found: try again")
            entry["roads"].remove(gone)
            self._tidy(entry)
            return gone
        return self._change(map_id, apply)

    def _unpin_roads(self, entry: dict, pin: dict) -> None:
        """A pin taken off: its roads end where it stood."""
        fork = None
        for road in entry.get("roads", []):
            for n, end in enumerate(road["ends"]):
                if end == pin["id"]:
                    if fork is None:
                        fork = {"id": "f" + secrets.token_hex(4), "x": pin["x"], "y": pin["y"]}
                        entry.setdefault("forks", []).append(fork)
                    road["ends"][n] = fork["id"]
        if fork:
            self._tidy(entry)

    @staticmethod
    def _tidy(entry: dict) -> None:
        """Forks no road meets go; where just two roads meet at one, they're one road through it."""
        roads, forks = entry.setdefault("roads", []), entry.setdefault("forks", [])
        for fork in list(forks):
            at = [r for r in roads if fork["id"] in r["ends"]]
            if not at:
                forks.remove(fork)
            elif len(at) == 2 and all(r["ends"].count(fork["id"]) == 1 for r in at):
                a, b = at
                if a["ends"][0] == fork["id"]:          # a runs to the fork, b on from it
                    a["ends"], a["points"] = a["ends"][::-1], a["points"][::-1]
                if b["ends"][1] == fork["id"]:
                    b["ends"], b["points"] = b["ends"][::-1], b["points"][::-1]
                if a["ends"][0] == b["ends"][1]:        # one loop out and back: the fork stays
                    continue
                a["ends"] = [a["ends"][0], b["ends"][1]]
                a["points"] = a["points"] + [[fork["x"], fork["y"]]] + b["points"]
                roads.remove(b)
                forks.remove(fork)

    # -- how far by road, on a map with a scale ----------------------------------

    def by_road(self) -> list[dict]:
        """On each map with a scale, how far it is by road between two places with no other place
        between them (forks are passed through: the legs add up): [{map, from, to, length, unit}]."""
        out = []
        maps = self.all()
        place_of_map = {m["id"]: m["place"] for m in maps}
        for m in maps:
            scale, size = m.get("scale"), self.size(self.dir / m["file"]) if m["roads"] else None
            if not scale or not size:
                continue
            w, h = size
            spots = {n["id"]: (n["x"], n["y"]) for n in m["pins"] + m["forks"]}
            place = {p["id"]: p.get("place") or place_of_map.get(p.get("map"), "") for p in m["pins"]}
            links: dict[str, list[tuple[str, float]]] = {}
            for r in m["roads"]:
                line = [spots[r["ends"][0]], *r["points"], spots[r["ends"][1]]]
                pixels = sum(math.hypot((bx - ax) * w, (by - ay) * h) for (ax, ay), (bx, by) in zip(line, line[1:]))
                length = pixels / w * scale["across"]
                a, b = r["ends"]
                links.setdefault(a, []).append((b, length))
                links.setdefault(b, []).append((a, length))
            best: dict[tuple[str, str], float] = {}
            for start, here_place in place.items():
                if not here_place:
                    continue
                # the shortest way to each spot, stopping at the first place met on each way
                dist, todo = {start: 0.0}, [(0.0, start)]
                while todo:
                    d, at = heapq.heappop(todo)
                    if d > dist.get(at, float("inf")):
                        continue
                    if at != start and place.get(at):
                        if place[at] != here_place:
                            pair = tuple(sorted((here_place, place[at])))
                            best[pair] = min(best.get(pair, float("inf")), d)
                        continue
                    for nxt, length in links.get(at, []):
                        if d + length < dist.get(nxt, float("inf")):
                            dist[nxt] = d + length
                            heapq.heappush(todo, (d + length, nxt))
            out += [{"map": m["id"], "map_name": m["name"], "from": a, "to": b, "length": round(d, 2), "unit": scale["unit"]}
                    for (a, b), d in sorted(best.items())]
        return out

    def describe_roads(self) -> str:
        """For the chat: the roads given a name or a kind (a river, a pass) and the places they join,
        and how far by road, measured on the maps."""
        names = {p["note"]: p.get("title", p["note"]) for p in self.lore.places()}
        maps = self.all()
        place_of_map = {x["id"]: x["place"] for x in maps}
        named = []
        for m in maps:
            ends = {p["id"]: names.get(p.get("place") or place_of_map.get(p.get("map"), ""), "") for p in m["pins"]}
            for r in m["roads"]:
                if not (r.get("name") or r.get("kind")):
                    continue
                what = KINDS[r.get("kind", "road")]
                joins = [ends[e] for e in r["ends"] if ends.get(e)]
                named.append(f"- {r.get('name') or 'A ' + what}" + (f" ({what})" if r.get("name") else "")
                             + (f": between {' and '.join(joins)}" if len(joins) == 2 else f": from {joins[0]}" if joins else "")
                             + f" (on the map {m['name']})")
        far = [f"- {names.get(x['from'], x['from'])} to {names.get(x['to'], x['to'])}: {how_far(x['length'], x['unit'])} "
               f"(on the map {x['map_name']})" for x in self.by_road()]
        parts = []
        if named:
            parts.append("Roads, rivers and passes drawn on the maps:\n" + "\n".join(named))
        if far:
            parts.append("Distances by road, measured on the maps (each way; a longer trip is the legs added up):\n"
                         + "\n".join(far))
        return "\n\n".join(parts)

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
                for pin in pins:
                    if not (pin.get("place") or pin.get("map")):
                        self._unpin_roads(e, pin)       # its roads end where it stood
                if e.get("place") == note_id:
                    e["place"], changed = into, True
            if changed:
                self._save(entries)
