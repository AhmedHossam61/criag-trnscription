"""
Settling a session's notes. A note added for a session the site already has (its
recording and recap, or other notes) is compared with what the site says about it,
and with what was said at the table:

1. One AI call lists the points where the note adds something new, or says
   otherwise than the recap and the other notes (a conflict).
2. One call per piece of the transcript finds the lines that speak to each point,
   and whether they back the note or the site.

Those with "Settle session notes" then take each point: a new one is added or left
out; for a conflict, the note is right, the site is right, or they write their own.
What they choose becomes one of the session's settled facts. The chats search them
with more weight than the transcripts, and trust them over a transcript or recap.

    data/lore/settled/<session>.json
        {session, title, number,
         facts: [{id, text, point, note, choice, by, date}],
         compares: [{id, note, title, hash, status, error, started, model, calls,
                     points: [{id, kind, topic, note, site, heard: [{part, at, s, speaker, quote, backs}],
                               table, answer: {choice, text, by, date, fact} | null}]}]}

<session> is the recap's key (the first recording's id), or notes-<number> (or
notes-<date>) for a session that has only notes.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path

from .recaps import split_lines
from .rules import _read_json, _write_json, transcript_lines

MAX_POINTS = 20
HEARD_EACH = 3
CHOICES = ("note", "site", "own", "skip")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})")


def text_hash(text: str) -> str:
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


def _line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _seconds(clock: str) -> float | None:
    m = _CLOCK.match(clock.strip())
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def _json(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the model's answer wasn't JSON ({exc})") from exc
    return data if isinstance(data, dict) else {}


def find_points(llm, title: str, note: str, recap: dict | None, others: list[str], *, party: str = "", roster: str = "",
                glossary: str = "") -> list[dict]:
    """Step 1: what the note adds, and where it says otherwise than the site."""
    from . import prompts
    data = _json(llm.complete(prompts.for_party(prompts.SETTLE_SYSTEM, party, roster, glossary),
                              prompts.settle_prompt(title, note, recap, others),
                              schema=prompts.SETTLE_SCHEMA, temperature=0.2))
    out = []
    for p in data.get("points") or []:
        kind = p.get("kind") if p.get("kind") in ("new", "conflict") else "new"
        said, site = _line(p.get("note"), 600), _line(p.get("site"), 600)
        if not said or kind == "conflict" and not site:
            continue
        out.append({"id": f"p{len(out) + 1}", "kind": kind, "topic": _line(p.get("topic"), 120) or said[:60],
                    "note": said, "site": site if kind == "conflict" else "", "heard": [], "table": "", "answer": None})
        if len(out) == MAX_POINTS:
            break
    return out


def hear(llm, points: list[dict], parts: list[tuple[str, list[dict]]], progress=None, *, party: str = "",
         roster: str = "", glossary: str = "") -> int:
    """Step 2: the transcript's lines on each point, recording by recording, piece by piece. Returns the calls made."""
    from . import prompts
    pieces = [(part, piece) for part, segments in parts for piece in split_lines(transcript_lines(segments))
              if piece.strip()]
    for n, (part, piece) in enumerate(pieces, 1):
        data = _json(llm.complete(prompts.for_party(prompts.HEARD_SYSTEM, party, roster, glossary),
                                  prompts.heard_prompt(points, n, len(pieces), piece),
                                  schema=prompts.HEARD_SCHEMA, temperature=0.1))
        for h in data.get("heard") or []:
            i = h.get("point")
            if not isinstance(i, int) or not 1 <= i <= len(points):
                continue
            point, at = points[i - 1], _line(h.get("at"), 12)
            if len(point["heard"]) >= HEARD_EACH or f"[{at}]" not in piece:      # a time it didn't read
                continue
            point["heard"].append({"part": part, "at": at, "s": _seconds(at), "speaker": _line(h.get("speaker"), 80),
                                   "quote": _line(h.get("quote"), 400),
                                   "backs": h.get("backs") if h.get("backs") in ("note", "site", "neither") else "neither"})
        if progress:
            progress(n, len(pieces))
    for p in points:
        votes = {k: sum(h["backs"] == k for h in p["heard"]) for k in ("note", "site", "neither")}
        p["table"] = ("" if not p["heard"] else "note" if votes["note"] > votes["site"] + votes["neither"]
                      else "site" if votes["site"] > votes["note"] + votes["neither"]
                      else "neither" if votes["neither"] > votes["note"] + votes["site"] else "unclear")
    return len(pieces)


class Settled:
    def __init__(self, folder: Path):
        self.dir = folder
        self._lock = threading.RLock()
        self._running: set[str] = set()          # compares being made now: "<session>/<compare>"

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", key or ""):
            raise KeyError(key)
        return self.dir / f"{key}.json"

    def get(self, key: str) -> dict:
        data = _read_json(self._path(key)) if self._path(key).is_file() else {}
        data.setdefault("session", key)
        data.setdefault("facts", [])
        data.setdefault("compares", [])
        for c in data["compares"]:              # cut short when the site stopped
            if c.get("status") == "running" and f"{key}/{c['id']}" not in self._running:
                c["status"], c["error"] = "failed", "It stopped when the site restarted: compare it again."
        return data

    def _save(self, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        _write_json(self._path(data["session"]), data)

    def all(self) -> list[dict]:
        if not self.dir.is_dir():
            return []
        return [self.get(p.stem) for p in sorted(self.dir.glob("*.json"))]

    def waiting(self) -> int:
        """Points compared and not settled yet, on every session."""
        return sum(1 for d in self.all() for c in d["compares"] if c.get("status") == "ready"
                   for p in c["points"] if p["answer"] is None)

    def compared(self, key: str, note: str, digest: str) -> bool:
        """Whether this note, as it reads now, is compared already (or being compared)."""
        return any(c["note"] == note and c["hash"] == digest and c["status"] in ("running", "ready")
                   for c in self.get(key)["compares"])

    def start(self, key: str, title: str, number: int | None, note: str, note_title: str, digest: str) -> str:
        with self._lock:
            data = self.get(key)
            if any(c["note"] == note and c["status"] == "running" for c in data["compares"]):
                raise ValueError("that note is being compared already")
            cid = "c" + secrets.token_hex(3)
            data |= {"title": title, "number": number}
            # an earlier compare of the same note, nothing settled from it, gives way to this one
            data["compares"] = [c for c in data["compares"] if not (c["note"] == note and not any(p["answer"] for p in c["points"]))]
            data["compares"].append({"id": cid, "note": note, "title": note_title, "hash": digest, "status": "running",
                                     "error": "", "started": time.strftime("%Y-%m-%d %H:%M"), "model": "", "calls": 0,
                                     "done": 0, "of": 0, "points": []})
            self._running.add(f"{key}/{cid}")
            self._save(data)
            return cid

    def moved(self, note: str, to: str) -> None:
        """A note renamed or renumbered: what it was compared with may not be its session now, so a compare
        of it with nothing settled goes (it is compared again where it is now); one with points settled
        stays with its facts, under the note's new name."""
        with self._lock:
            for data in self.all():
                if not any(c["note"] == note for c in data["compares"]):
                    continue
                data["compares"] = [c for c in data["compares"]
                                    if c["note"] != note or any(p["answer"] for p in c["points"])]
                for c in data["compares"]:
                    if c["note"] == note:
                        c["note"], c["title"] = to, to.rsplit("/", 1)[-1]
                self._save(data)

    def _compare(self, key: str, cid: str, change) -> dict:
        with self._lock:
            data = self.get(key)
            c = next((c for c in data["compares"] if c["id"] == cid), None)
            if c is None:
                raise KeyError(cid)
            out = change(data, c)
            self._save(data)
            return out

    def progress(self, key: str, cid: str, done: int, of: int) -> None:
        self._compare(key, cid, lambda d, c: c.update(done=done, of=of))

    def finish(self, key: str, cid: str, points: list[dict], model: str, calls: int) -> None:
        self._running.discard(f"{key}/{cid}")
        self._compare(key, cid, lambda d, c: c.update(status="ready", points=points, model=model, calls=calls))

    def fail(self, key: str, cid: str, error: str) -> None:
        self._running.discard(f"{key}/{cid}")
        self._compare(key, cid, lambda d, c: c.update(status="failed", error=error))

    def answer(self, key: str, cid: str, pid: str, choice: str, text: str, by: str) -> dict:
        """One point settled: a new one added (note, or own words) or left out (skip); a conflict taken as the note,
        the site, or the group's own words. What's chosen is one of the session's facts."""
        if choice not in CHOICES:
            raise ValueError(f"a point is settled as {', '.join(CHOICES)}")

        def change(data, c):
            point = next((p for p in c["points"] if p["id"] == pid), None)
            if point is None:
                raise KeyError(pid)
            if point["answer"] is not None:
                raise ValueError("that point is settled already: undo it first")
            if choice == "site" and point["kind"] != "conflict":
                raise ValueError("the site says nothing about that point")
            said = {"note": point["note"], "site": point["site"], "own": _line(text, 600), "skip": ""}[choice]
            if choice == "own" and not said:
                raise ValueError("write what really happened")
            fact = None
            if said:
                fact = {"id": "f" + secrets.token_hex(4), "text": said, "point": f"{cid}/{pid}", "note": c["title"],
                        "topic": point["topic"], "choice": choice, "by": by, "date": time.strftime("%Y-%m-%d")}
                data["facts"].append(fact)
            point["answer"] = {"choice": choice, "text": said, "by": by, "date": time.strftime("%Y-%m-%d"),
                               "fact": fact["id"] if fact else ""}
            return point
        return self._compare(key, cid, change)

    def undo(self, key: str, cid: str, pid: str) -> dict:
        def change(data, c):
            point = next((p for p in c["points"] if p["id"] == pid), None)
            if point is None or point["answer"] is None:
                raise KeyError(pid)
            data["facts"] = [f for f in data["facts"] if f["id"] != point["answer"].get("fact")]
            point["answer"] = None
            return point
        return self._compare(key, cid, change)

    def add_fact(self, key: str, title: str, number: int | None, text: str, topic: str, by: str, source: str) -> str:
        """A fact that came from no compare (the Knowledge page's, once someone approved it). Returns its id;
        one there already, word for word, isn't added twice."""
        with self._lock:
            data = self.get(key) | {"title": title, "number": number}
            text = _line(text, 600)
            if not text:
                raise ValueError("a fact needs its text")
            if had := next((f for f in data["facts"] if text_hash(f["text"]) == text_hash(text)), None):
                return had["id"]
            fact = {"id": "f" + secrets.token_hex(4), "text": text, "point": "", "note": source, "topic": _line(topic, 120),
                    "choice": "own", "by": by, "date": time.strftime("%Y-%m-%d")}
            data["facts"].append(fact)
            self._save(data)
            return fact["id"]

    def remove_fact(self, key: str, fid: str) -> None:
        """A settled fact taken back: its point, if it came from one, is open again."""
        with self._lock:
            data = self.get(key)
            fact = next((f for f in data["facts"] if f["id"] == fid), None)
            if fact is None:
                raise KeyError(fid)
            data["facts"].remove(fact)
            for c in data["compares"]:
                for p in c["points"]:
                    if p["answer"] and p["answer"].get("fact") == fid:
                        p["answer"] = None
            self._save(data)


def settled_sections(data: dict) -> list[tuple[str, str]]:
    """For the archive: (heading, text) for each settled fact."""
    return [(f"Settled: {f.get('topic') or 'what happened'}", f["text"]) for f in data.get("facts", []) if f.get("text")]
