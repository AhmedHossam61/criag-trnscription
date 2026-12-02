"""
Each player's sound settings, under Sound (the menu at the top right of the site). They're kept
on the server, so they follow the player to their phone:

    volume     0 to 100, for every sound the site plays
    mute       nothing plays at all
    greeting   how their character greets them: "voice" (the default), "full"
               (picture and voice, over the page) or "off"
    answers    the Listen button under the chat's answers (listen.py)
    recaps     the play button on "Previously on..." (the DM's voice reading the last session)
    lines      their character saying a line when they open a page (NPCs, Places, ...)
    voice      who reads the answers: "own" (their character's clone), a ready-made
               ElevenLabs voice's id, or "" for their account's first ready-made one

    data/sound.json   {"seif": {"volume": 80, "greeting": "full"}, ...}

Only what differs from the defaults is kept. Without logins, the one person at this
computer has them, under "".
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

GREETINGS = ("voice", "full", "off")
DEFAULTS = {"volume": 100, "mute": False, "greeting": "voice", "answers": True, "recaps": True, "lines": True,
            "voice": "", "voice_name": ""}


def _checked(key: str, value):
    """A setting as it's kept, or ValueError saying what's wrong with it."""
    if key == "volume":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            raise ValueError("the volume goes from 0 to 100")
        return round(value)
    if key in ("mute", "answers", "recaps", "lines"):
        if not isinstance(value, bool):
            raise ValueError(f"{key} is on or off")
        return value
    if key == "greeting":
        if value not in GREETINGS:
            raise ValueError(f"the greeting is one of {', '.join(GREETINGS)}")
        return value
    if key == "voice":
        if not isinstance(value, str) or not re.fullmatch(r"(own|[A-Za-z0-9]{1,64})?", value):
            raise ValueError("that isn't a voice")
        return value
    if key == "voice_name":
        if not isinstance(value, str):
            raise ValueError("a voice's name is words")
        return " ".join(value.split())[:80]
    raise KeyError(key)


class Sound:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, name: str) -> dict:
        """Their settings, the defaults where they changed nothing (or kept something odd)."""
        saved = self._read().get(name.lower(), {})
        out = dict(DEFAULTS)
        for key, value in (saved.items() if isinstance(saved, dict) else ()):
            try:
                out[key] = _checked(key, value)
            except (KeyError, ValueError):
                pass
        return out

    def set(self, name: str, changes: dict) -> dict:
        """Change some of their settings. ValueError (or KeyError for one there's no such) leaves them all as they were."""
        checked = {key: _checked(key, value) for key, value in changes.items()}
        with self._lock:
            data = self._read()
            now = self.get(name) | checked
            kept = {k: v for k, v in now.items() if v != DEFAULTS[k]}
            if kept:
                data[name.lower()] = kept
            else:
                data.pop(name.lower(), None)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            tmp.replace(self.path)
        return now
