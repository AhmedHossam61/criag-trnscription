"""
What's new since your last visit, for Home: new sessions, NPCs, places, comics,
level-ups and accepted suggestions, each opening its page.

The site remembers, for each login, what there was when they were last here (the
ids of each kind, not times: most things carry only a day), in data/visits.json
(not in git). A visit starts after VISIT_GAP away; until then the list stays the
same, so moving around the site doesn't empty it. "Seen them" empties it at once.
The first visit has nothing new: everything is.

    {"Abdo": {"last": 1764590000.0, "seen": {"sessions": [...], ...}, "base": {...}}}
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from ..files import swap_in

VISIT_GAP = 2 * 60 * 60          # seconds away before the next look starts a new visit
KINDS = ("sessions", "npcs", "places", "items", "comics", "levels", "changes")
LABELS = {"sessions": "Sessions", "npcs": "NPCs", "places": "Places", "items": "Items", "comics": "Comics",
          "levels": "Level-ups", "changes": "Accepted suggestions"}
SHOWN = 8                        # of each kind; the rest are counted


class Visits:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        swap_in(tmp, self.path)

    def last(self) -> dict[str, float]:
        """When each login last looked at Home."""
        with self._lock:
            data = self._read()
        return {k: float(v["last"]) for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("last"), (int, float))}

    def look(self, name: str, now_ids: dict[str, list[str]], *, clear: bool = False,
             now: float | None = None) -> tuple[dict[str, set[str]], float | None]:
        """
        The ids new to them since their last visit (by kind), and when that visit was;
        remembers what they see now. `clear`: they've seen them all.
        """
        now = time.time() if now is None else now
        with self._lock:
            data = self._read()
            mine = data.get(name)
            if not isinstance(mine, dict) or clear:
                mine = {"base": now_ids, "seen": now_ids, "last": now, "before": (mine or {}).get("before")}
            elif now - mine.get("last", 0) > VISIT_GAP:    # back after a while: compare with what they'd seen
                mine = {"base": mine.get("seen", {}), "seen": now_ids, "last": now, "before": mine.get("last")}
            else:
                mine = mine | {"seen": now_ids, "last": now}
            data[name] = mine
            self._write(data)
        base = mine["base"]
        return ({k: set(now_ids.get(k, [])) - set(base.get(k, [])) for k in KINDS if k in base},
                mine.get("before"))


def whats_new(fresh: dict[str, set[str]], items: dict[str, list[dict]]) -> list[dict]:
    """The groups for Home: items[kind] is every one there is ({id, title, sub, href}), newest first."""
    groups = []
    for kind in KINDS:
        new = [i for i in items.get(kind, []) if i["id"] in fresh.get(kind, set())]
        if new:
            groups.append({"kind": kind, "label": LABELS[kind], "total": len(new), "items": new[:SHOWN]})
    return groups
