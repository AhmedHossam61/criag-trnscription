"""
Who's on the site now, for the admins (and the roles given "See who's on the site").

Each page open says so when it opens, on every change of page, and every 30 seconds
(static/js/here.js): which part of the site it shows (never which plan, chat or
question), whether it's in front, and how long since anyone touched it. A page that
goes quiet for GONE_S was closed, or its phone went to sleep. Only signed-in people
are known: someone at the sign-in page, or a site with no logins, isn't.

That's kept in memory only. When each person was last here is kept in
data/presence.json (not in git), so it's still known after a restart:

    {"Rica": 1764590000.0}
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..files import swap_in

GONE_S = 100          # browsers let a page in the background speak only once a minute
USING_S = 120         # in front, and touched this recently: they're using it
SAVE_EVERY_S = 300    # how often "last here" is written while someone stays
MAX_TABS = 12         # of one person's; the quietest goes first

PAGES = {"": "Home", "home": "Home", "chat": "Chat", "companions": "Companions", "comics": "Comics", "rules": "Rules",
         "npcs": "NPCs", "places": "Places", "items": "Items", "maps": "Maps", "connections": "Connections",
         "lore": "Lore notes", "sessions": "Sessions", "recaps": "Recaps", "knowledge": "Knowledge", "library": "Library", "glossary": "Glossary",
         "plans": "Plans", "tasks": "Tasks", "suggestions": "Suggestions", "people": "People",
         "privileges": "Privileges", "art": "Pictures and voices", "voice": "Voices"}


def device_of(user_agent: str) -> str:
    if re.search(r"iPad|Tablet", user_agent) or ("Android" in user_agent and "Mobile" not in user_agent):
        return "tablet"
    return "phone" if re.search(r"iPhone|Android|Mobi", user_agent) else "computer"


@dataclass
class Tab:
    page: str           # the first part of its address: "npcs", "kael", "" for Home
    hidden: bool        # behind another tab, or the phone's screen is off
    touched: float      # when someone last clicked, typed or scrolled in it
    device: str
    seen: float         # when it last spoke


class Presence:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._tabs: dict[str, dict[str, Tab]] = {}
        self._since: dict[str, float] = {}         # when each one here now came
        self._last = self._read()
        self._saved: dict[str, float] = dict(self._last)

    def _read(self) -> dict[str, float]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(k): float(v) for k, v in data.items()}
        except (OSError, ValueError, TypeError, AttributeError):     # none yet, or broken: only "last here" is lost
            return {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._last, ensure_ascii=False, indent=1), encoding="utf-8")
            swap_in(tmp, self.path)
            self._saved = dict(self._last)
        except OSError:                            # a full disk must not stop anyone's page
            pass

    def _tidy(self, now: float) -> None:
        """Pages that went quiet are closed."""
        for name in list(self._tabs):
            tabs = {k: t for k, t in self._tabs[name].items() if now - t.seen < GONE_S}
            if tabs:
                self._tabs[name] = tabs
            else:
                del self._tabs[name]
                self._since.pop(name, None)

    def here(self, name: str, tab: str, page: str, hidden: bool, idle: float, device: str) -> None:
        """One of their pages is open."""
        now = time.time()
        with self._lock:
            self._tidy(now)
            tabs = self._tabs.setdefault(name, {})
            self._since.setdefault(name, now)
            tabs[tab] = Tab(page, hidden, now - max(0.0, idle), device, now)
            if len(tabs) > MAX_TABS:
                del tabs[min(tabs, key=lambda k: tabs[k].seen)]
            self._last[name] = now
            if now - self._saved.get(name, 0.0) > SAVE_EVERY_S:
                self._save()

    def left(self, name: str, tab: str) -> None:
        """One of their pages was closed, or loads again (and says so itself in a moment)."""
        with self._lock:
            tabs = self._tabs.get(name, {})
            if tabs.pop(tab, None) and not tabs:
                del self._tabs[name]
                self._since.pop(name, None)
                self._last[name] = time.time()
                self._save()

    def forget(self, name: str) -> None:
        """Their login was removed: the next one of that name isn't them."""
        with self._lock:
            self._tabs.pop(name, None)
            self._since.pop(name, None)
            if self._last.pop(name, None) is not None:
                self._save()

    def now(self) -> dict[str, dict]:
        """Everyone with the site open, by name: the page they're at (the one touched last of those in front),
        whether they're using it, how long nobody touched it, on what, and since when."""
        now = time.time()
        with self._lock:
            self._tidy(now)
            out = {}
            for name, tabs in self._tabs.items():
                at = max(tabs.values(), key=lambda t: (not t.hidden, t.touched))
                out[name] = {"page": at.page, "hidden": at.hidden, "idle_s": round(max(0.0, now - at.touched)),
                             "using": not at.hidden and now - at.touched < USING_S,
                             "devices": sorted({t.device for t in tabs.values()}), "since": self._since[name]}
            return out

    def last(self) -> dict[str, float]:
        """When each person was last here, for those who were."""
        with self._lock:
            return dict(self._last)
