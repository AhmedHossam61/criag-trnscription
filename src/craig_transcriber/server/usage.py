"""
Each player's share of the day's AI calls, so one long chat can't use up the party's
day. Each question asked in the chat counts against the asker's share for Google's
day (llm/keys.py quota_day: it turns at midnight Pacific time, when the keys' calls
come back). A question takes one to four calls, so the share is in questions, which
a player can keep track of.

Admins set the share on People, in How the site is doing (0: no limit), and see who
asked how many today. Who may ask beyond it is a switch on Privileges (Ask beyond the
daily share); admins always may. Kept in data/usage.json:

    {"share": 25, "day": "2026-12-04", "asked": {"Seif": 12, "Rica": 3}}
"""

from __future__ import annotations

import threading
from pathlib import Path

from ..llm.keys import quota_day
from ..rag.rules import _read_json, _write_json

DEFAULT_SHARE = 25
MAX_SHARE = 1000


class ShareUsed(Exception):
    pass


class Usage:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> dict:
        data = _read_json(self.path)
        if data.get("day") != quota_day():        # a new day: everyone's share is whole again
            data["day"], data["asked"] = quota_day(), {}
        data.setdefault("share", DEFAULT_SHARE)
        data.setdefault("asked", {})
        return data

    def today(self) -> dict:
        """{"day", "share", "asked": {name: questions}}, the most first."""
        with self._lock:
            data = self._load()
        return {"day": data["day"], "share": data["share"],
                "asked": dict(sorted(data["asked"].items(), key=lambda kv: (-kv[1], kv[0])))}

    def mine(self, name: str, unlimited: bool) -> dict:
        """What the page says to them: how many they asked today, and how many are left (None: no limit)."""
        with self._lock:
            data = self._load()
        asked = data["asked"].get(name, 0)
        left = None if unlimited or not data["share"] else max(0, data["share"] - asked)
        return {"asked": asked, "share": data["share"], "left": left}

    def set_share(self, share: int) -> int:
        if not 0 <= share <= MAX_SHARE:
            raise ValueError(f"a share is 0 (no limit) to {MAX_SHARE} questions a day")
        with self._lock:
            data = self._load()
            data["share"] = share
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _write_json(self.path, data)
        return share

    def take(self, name: str, unlimited: bool = False) -> None:
        """One question asked by `name`. ShareUsed when their share for today is used up."""
        with self._lock:
            data = self._load()
            asked = data["asked"].get(name, 0)
            if not unlimited and data["share"] and asked >= data["share"]:
                raise ShareUsed(f"You've asked your {data['share']} questions for today. They come back when "
                                "Google's day turns (midnight Pacific time), with the AI's daily calls.")
            data["asked"][name] = asked + 1
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _write_json(self.path, data)
