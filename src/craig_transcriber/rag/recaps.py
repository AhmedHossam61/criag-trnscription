"""
"Previously on...": a short recap of each session, for Home, read in the DM's voice.

The AI writes one for each session once its transcript is on the site (`scribe
recaps write`, a step of `scribe update`): what happened, where the party
stopped, and what's still open. It goes up without review; those with "Edit the
recaps" correct it on the site. Each session keeps its own, so read in order
they are the story so far. The recap before it goes with each call, so the
story carries on from one to the next.

    data/lore/recaps/<session>.json   {session, parts, title, happened, stopped, open: [...], model, written, ...}
    data/lore/recaps/<session>.mp3    the DM's voice reading it, made the first time someone presses play

A session recorded in two parts is one session: its recap is kept under its
first part's id. A long session is read in pieces first, then written from
what each piece holds.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

from .rules import _read_json, _write_json, transcript_lines

PIECE = 150_000          # characters of transcript in one call; a longer session is read in pieces first


def _line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def story_sessions(sessions: list[dict]) -> list[dict]:
    """
    The sessions as the table played them, in order: recordings with the same number (or, unnumbered,
    the same date and name) are one. Each: {key, parts: [ids], title, number, segments}.
    """
    groups: dict[tuple, dict] = {}
    for s in sessions:
        key = ("n", s["number"]) if s.get("number") else ("d", s.get("date") or s["id"], s.get("name") or "")
        g = groups.get(key)
        if g is None:
            title = ((f"Session {s['number']}" + (f": {s['name']}" if s.get("name") else "")) if s.get("number")
                     else re.sub(r",? part \d+$", "", s["title"]))      # one session, whichever part comes first
            g = groups[key] = {"key": s["id"], "parts": [], "title": title, "number": s.get("number"),
                               "order": s.get("order"), "segments": []}
        g["parts"].append(s["id"])
        g["segments"] += s["segments"]
    return list(groups.values())


def voiced_text(recap: dict, party: str) -> str:
    """What the DM's voice reads."""
    bits = [f"Previously, on {party}." if party else "Previously.", recap.get("happened", ""), recap.get("stopped", "")]
    if recap.get("open"):
        bits.append("Still open: " + "; ".join(x.rstrip(".") for x in recap["open"]) + ".")
    return " ".join(b.strip() for b in bits if b and b.strip())


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def clean_recap(data: dict) -> dict:
    happened, stopped = _line(data.get("happened"), 1500), _line(data.get("stopped"), 500)
    opened = [x for x in (_line(o, 200) for o in (data.get("open") or [])) if x][:6]
    if not happened:
        raise ValueError("the model wrote no recap")
    return {"happened": happened, "stopped": stopped, "open": opened}


def split_lines(text: str) -> list[str]:
    """The transcript in pieces of about PIECE characters, cut between lines."""
    pieces, now = [], []
    size = 0
    for line in text.splitlines():
        if now and size + len(line) > PIECE:
            pieces.append("\n".join(now))
            now, size = [], 0
        now.append(line)
        size += len(line) + 1
    return pieces + ["\n".join(now)] if now else pieces


def write_recap(llm, session: dict, *, party: str = "", roster: str = "", glossary: str = "",
                before: dict | None = None) -> dict:
    """The recap of one story session (story_sessions), by the LLM: one call, or one per piece and one more."""
    from . import prompts
    system = prompts.for_party(prompts.RECAP_SYSTEM, party, roster, glossary)
    text = transcript_lines(session["segments"])
    if not text.strip():
        raise ValueError(f"{session['title']} has no lines to recap")
    pieces = split_lines(text)
    if len(pieces) > 1:          # a long one: what happened in each piece first, then the recap from those
        notes = []
        for n, piece in enumerate(pieces, 1):
            raw = llm.complete(system, prompts.recap_notes_prompt(n, len(pieces), piece), temperature=0.2)
            notes.append(f"[Part {n} of {len(pieces)}]\n{raw.strip()}")
        text = "\n\n".join(notes)
    raw = llm.complete(system, prompts.recap_prompt(session["title"], text, before, notes=len(pieces) > 1),
                       schema=prompts.RECAP_SCHEMA, temperature=0.3)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the model's answer wasn't JSON ({exc})") from exc
    model = re.sub(r"\s*\(.*\)$", "", getattr(llm, "last_used", None) or llm.describe())
    return clean_recap(data) | {"session": session["key"], "parts": session["parts"], "title": session["title"],
                                "model": model, "written": time.strftime("%Y-%m-%d %H:%M"), "calls": len(pieces) + (len(pieces) > 1),
                                "told": told(session)}


def told(session: dict) -> str:
    """What a recap is written from, as one hash: the session's lines as they are (a correction changes it)."""
    return hashlib.sha256(transcript_lines(session["segments"]).encode("utf-8")).hexdigest()


def retold(recap: dict, session: dict) -> bool:
    """Whether the session's lines changed since its recap was written (one written before this: not known)."""
    return bool(recap.get("told")) and recap["told"] != told(session)


class Recaps:
    def __init__(self, folder: Path):
        self.dir = folder
        self._lock = threading.RLock()

    def _path(self, key: str, suffix: str = ".json") -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", key or ""):
            raise KeyError(key)
        return self.dir / f"{key}{suffix}"

    def get(self, key: str) -> dict | None:
        try:
            path = self._path(key)
        except KeyError:
            return None
        return _read_json(path) or None if path.is_file() else None

    def all(self) -> list[dict]:
        if not self.dir.is_dir():
            return []
        return [r for p in sorted(self.dir.glob("*.json")) if (r := _read_json(p))]

    def save(self, recap: dict) -> None:
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            _write_json(self._path(recap["session"]), recap)
            self.audio(recap["session"]).unlink(missing_ok=True)     # said again when next played

    def edit(self, key: str, fields: dict, by: str) -> dict:
        """The DM's correction; the voice reads it again the next time someone presses play."""
        with self._lock:
            recap = self.get(key)
            if recap is None:
                raise KeyError(key)
            recap |= clean_recap({k: fields.get(k, recap.get(k)) for k in ("happened", "stopped", "open")})
            recap |= {"edited_by": by, "edited": time.strftime("%Y-%m-%d %H:%M"), "voiced": ""}
            self.save(recap)
            return recap

    def audio(self, key: str) -> Path:
        return self._path(key, ".mp3")

    def voiced(self, key: str, party: str) -> bool:
        """Whether the DM's reading there is reads the recap as it is now."""
        recap = self.get(key)
        return bool(recap and recap.get("voiced") == text_hash(voiced_text(recap, party)) and self.audio(key).is_file())

    def keep_audio(self, key: str, audio: bytes, text: str) -> None:
        with self._lock:
            recap = self.get(key)
            if recap is None:
                raise KeyError(key)
            self.audio(key).write_bytes(audio)
            recap["voiced"] = text_hash(text)
            _write_json(self._path(key), recap)


def plan_recaps(recaps: Recaps, sessions: list[dict], only: list[str] | None = None, redo: bool = False,
                changed: bool = False) -> list[dict]:
    """The story sessions that need a recap, oldest first; only: their recordings' ids. `changed`: those whose
    lines changed since theirs was written too (a correction finished, or a clip came in later)."""
    out = []
    for s in story_sessions(sessions):
        if only is not None and not set(s["parts"]) & set(only):
            continue
        old = recaps.get(s["key"])
        # a session whose recordings changed since its recap was written (one more, or one moved to another
        # session) is written again; one the DM wrote over by hand is left to them (moved(), on its page)
        if old and not redo and (old.get("edited_by") or (set(old.get("parts", [])) == set(s["parts"])
                                                          and not (changed and retold(old, s)))):
            continue
        if s["segments"]:
            out.append(s)
    return out


def moved(recap: dict, sessions: list[dict]) -> bool:
    """Whether the session's recordings are others than the recap was written from."""
    now = next((s["parts"] for s in story_sessions(sessions) if s["key"] == recap.get("session")), None)
    return now is not None and set(recap.get("parts", [])) != set(now)


def previous(recaps: Recaps, sessions: list[dict], key: str) -> dict | None:
    """The recap of the session before this one, for the story to carry on."""
    order = [s["key"] for s in story_sessions(sessions)]
    if key not in order:
        return None
    for k in reversed(order[:order.index(key)]):
        if (r := recaps.get(k)):
            return r
    return None
