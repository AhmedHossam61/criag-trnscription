"""
A line of a transcript a player says is wrong ("Suggest a correction" beside it on the Sessions
page), with what they heard instead. Whoever may approve them (Privileges: "Approve corrections to
the transcripts", the DM's) approves or declines each one. An approved one goes into the transcript's
folder, corrections.players.json, which `scribe correct` never touches: it's laid over the AI's
corrections every time the transcript is written (transcription/outputs.py), so it stays.

    data/lore/line_fixes.json
    {"fixes": [{"id": "a1b2c3", "session": "EeZwrf8bdsTA", "key": "3:41", "at": 5400.2, "clock": "01:30:00",
                "speaker": "Thalion", "was": "...", "text": "...", "why": "", "by": "Seif",
                "when": "2026-12-15 21:04", "status": "waiting"}]}

A status is "waiting", "approved" or "declined", with who decided and when.
"""

from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path

from ..rag.rules import _read_json, _write_json

STORE = "line_fixes.json"
_LOCKS: dict[Path, threading.RLock] = {}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


class LineFixes:
    def __init__(self, folder: Path):
        self.path = folder / STORE
        self._lock = _LOCKS.setdefault(self.path.resolve(), threading.RLock())

    def _stored(self) -> list[dict]:
        with self._lock:
            return _read_json(self.path).get("fixes", [])

    def _save(self, fixes: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.path, {"fixes": fixes})

    def of(self, session_id: str) -> list[dict]:
        """A session's, in the order its lines are said."""
        return sorted((f for f in self._stored() if f["session"] == session_id), key=lambda f: f["at"])

    def waiting(self) -> list[dict]:
        return [f for f in self._stored() if f["status"] == "waiting"]

    def suggest(self, line: dict, text: str, why: str, by: str) -> dict:
        """`line`: the session's line as the page has it ({session, key, at, clock, speaker, text})."""
        text, why = " ".join(str(text or "").split())[:1000], " ".join(str(why or "").split())[:500]
        if not text:
            raise ValueError("write the line as it was said")
        if text == line["text"].strip():
            raise ValueError("that's how the line reads already")
        with self._lock:
            fixes = self._stored()
            # their own waiting one for this line is changed, not added again
            mine = next((f for f in fixes if f["session"] == line["session"] and f["key"] == line["key"]
                         and f["by"] == by and f["status"] == "waiting"), None)
            if mine is None:
                mine = {"id": secrets.token_hex(3), "status": "waiting"}
                fixes.append(mine)
            mine |= {k: line[k] for k in ("session", "key", "at", "clock", "speaker")} | {
                "was": line["text"], "text": text, "why": why, "by": by, "when": _now()}
            self._save(fixes)
            return dict(mine)

    def decide(self, fix_id: str, approve: bool, by: str) -> dict:
        with self._lock:
            fixes = self._stored()
            fix = next((f for f in fixes if f["id"] == fix_id), None)
            if fix is None:
                raise KeyError(fix_id)
            if fix["status"] != "waiting":
                raise ValueError(f"it was {fix['status']} already")
            fix |= {"status": "approved" if approve else "declined", "decided_by": by, "decided": _now()}
            if approve:          # another waiting for the same line is answered by this one
                for other in fixes:
                    if other is not fix and other["status"] == "waiting" and \
                            (other["session"], other["key"]) == (fix["session"], fix["key"]):
                        other |= {"status": "declined", "decided_by": by, "decided": _now(), "instead": fix["id"]}
            self._save(fixes)
            return dict(fix)
