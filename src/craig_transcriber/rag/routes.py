"""
How far apart the places are: travel routes between two places (lore notes under
Place), each with how long the trip takes, said the way the table says it ("half
a day", "2 days"), or how far ("30 miles"), or both; how they travel if it
matters, and a note.

    data/Maps/routes.json
    {"routes": [{"id": "a1b2c3", "from": "danafor", "to": "klifra", "time": "half a day",
                 "distance": "", "how": "on foot", "note": "", "by": "Rica", "added": "2026-12-02"}]}

A route goes both ways. Two places can have more than one (on foot, by boat). A
place deleted on the site takes its routes with it; merged into another, its
routes move there. The place cards list them, a map draws each one whose two
places are both pinned on it (along the roads drawn there, when they join the two),
and the chat is told them all.
"""

from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path

from .rules import _read_json, _write_json

STORE = "routes.json"
HOW = ("", "on foot", "on horseback", "by cart", "by boat", "by ship", "flying", "by magic")


def _line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


class Routes:
    def __init__(self, folder: Path, lore):
        self.path = folder / STORE
        self.lore = lore
        self._lock = threading.RLock()

    def _stored(self) -> list[dict]:
        return _read_json(self.path).get("routes", [])

    def _save(self, routes: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.path, {"routes": routes})

    def all(self) -> list[dict]:
        """Every route between two places that are still there."""
        places = {p["note"] for p in self.lore.places()}
        return [r for r in self._stored() if r["from"] in places and r["to"] in places]

    def by_place(self) -> dict[str, list[dict]]:
        """Every place's routes, each seen from it ({.., other}), as they're written: the places read once
        for them all, so a page listing every place doesn't read them again for each."""
        out: dict[str, list[dict]] = {}
        for r in self.all():
            out.setdefault(r["from"], []).append(r | {"other": r["to"]})
            out.setdefault(r["to"], []).append(r | {"other": r["from"]})
        return out

    def of(self, place: str) -> list[dict]:
        """A place's routes, each seen from it: {.., other}, as they're written."""
        return self.by_place().get(place, [])

    def _fields(self, fields: dict, places: set[str]) -> dict:
        out = {}
        for end in ("from", "to"):
            if end in fields:
                if fields[end] not in places:
                    raise ValueError("choose two places from the Places page")
                out[end] = fields[end]
        if "time" in fields:
            out["time"] = _line(fields["time"], 60)
        if "distance" in fields:
            out["distance"] = _line(fields["distance"], 60)
        if "how" in fields:
            out["how"] = _line(fields["how"], 40)
        if "note" in fields:
            out["note"] = _line(fields["note"], 300)
        return out

    def add(self, fields: dict, by: str) -> dict:
        places = {p["note"] for p in self.lore.places()}
        route = {"id": secrets.token_hex(3), "from": "", "to": "", "time": "", "distance": "", "how": "", "note": ""}
        route |= self._fields(fields, places)
        self._check(route)
        route |= {"by": by, "added": time.strftime("%Y-%m-%d")}
        with self._lock:
            routes = self._stored()
            routes.append(route)
            self._save(routes)
        return route

    def change(self, route_id: str, fields: dict, by: str) -> dict:
        places = {p["note"] for p in self.lore.places()}
        with self._lock:
            routes = self._stored()
            route = next((r for r in routes if r["id"] == route_id), None)
            if route is None:
                raise KeyError(route_id)
            changed = route | self._fields(fields, places)
            self._check(changed)
            route |= changed | {"edited_by": by, "edited": time.strftime("%Y-%m-%d")}
            self._save(routes)
            return route

    @staticmethod
    def _check(route: dict) -> None:
        if not route["from"] or not route["to"]:
            raise ValueError("choose two places from the Places page")
        if route["from"] == route["to"]:
            raise ValueError("a route goes between two different places")
        if not route["time"] and not route.get("distance"):
            raise ValueError('say how long the trip takes or how far it is: "half a day", "2 days", "30 miles"')

    def delete(self, route_id: str) -> dict:
        with self._lock:
            routes = self._stored()
            route = next((r for r in routes if r["id"] == route_id), None)
            if route is None:
                raise KeyError(route_id)
            routes.remove(route)
            self._save(routes)
            return route

    def place_gone(self, note_id: str, into: str = "") -> None:
        """A place deleted (its routes go) or merged into another (its routes move there)."""
        with self._lock:
            routes, changed = self._stored(), False
            for r in routes:
                for end in ("from", "to"):
                    if r[end] == note_id:
                        r[end], changed = into, True
            kept = [r for r in routes if r["from"] and r["to"] and r["from"] != r["to"]]
            if changed:
                self._save(kept)

    def describe(self) -> str:
        """For the chat: every route, by the places' names."""
        names = {p["note"]: p.get("title", p["note"]) for p in self.lore.places()}
        lines = []
        for r in self.all():
            far = ", ".join(x for x in (r.get("time"), r.get("distance")) if x)
            how = f" {r['how']}" if r.get("how") else ""
            note = f" ({r['note']})" if r.get("note") else ""
            lines.append(f"- {names[r['from']]} to {names[r['to']]}: {far}{how}{note}")
        return ("Travel times between places (each way):\n" + "\n".join(lines)) if lines else ""
