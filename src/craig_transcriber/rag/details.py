"""
Each session in detail, for the summaries to download (summaries.py): the scenes, the deals with all
their terms, the items, places and NPCs as fully as the DM described them, the promises, what was
learned, and what was won or paid. The AI reads each recording's transcript in pieces (`scribe details
read`, a step of `scribe update`), small enough that nothing has to be left out for room, unlike a recap.

    data/lore/details/<recording>.json        {recording, told, piece, total, parts: {"0": [entry, ...]}, missed, model, written}
    data/lore/details/<recording>.json.redo   the same, while one read before is read again: it takes the
                                              old one's place when it's whole

An entry: {kind, title, text, weight (1 to 3), at, clock, quote}. Its time and quote are the transcript's
own (reading.evidence), and an answer cut short by the day's quota is carried on by the next run.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from . import prompts
from .documents import fmt_clock
from .reading import ask_twice, evidence, numbered_lines, redo_path
from .recaps import told
from .rules import _read_json, _write_json

PIECE = 60_000           # characters of transcript in one call
KINDS = ("scene", "fight", "deal", "promise", "item", "place", "npc", "lore", "reward")


def pieces(segments: list[dict]) -> list[list[dict]]:
    """The recording's lines in pieces of about PIECE characters."""
    out: list[list[dict]] = []
    size = 0
    for seg in segments:
        n = len(seg.get("text", "")) + len(seg.get("speaker", "")) + 20
        if not out or size + n > PIECE:
            out.append([])
            size = 0
        out[-1].append(seg)
        size += n
    return out


def clean_entry(raw: dict, batch: list[dict]) -> dict | None:
    kind = str(raw.get("kind", "")).strip().lower()
    title, text = (" ".join(str(raw.get(k) or "").split()) for k in ("title", "text"))
    if kind not in KINDS or not text:
        return None
    said = evidence(raw, batch, 400)
    weight = re.sub(r"\D", "", str(raw.get("weight", "")))
    return {"kind": kind, "title": title[:140], "text": text[:4000], "weight": min(3, max(1, int(weight or 1))),
            "at": said["at"], "clock": fmt_clock(said["at"]), "quote": said["quote"]} | ({} if said["sure"] else {"unsure": True})


class Details:
    def __init__(self, folder: Path):
        self.dir = folder
        self._lock = threading.RLock()

    def path(self, recording: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", recording or ""):
            raise KeyError(recording)
        return self.dir / f"{recording}.json"

    def get(self, recording: str) -> dict:
        path = self.path(recording)
        return _read_json(path) if path.is_file() else {}

    def entries(self, recording: str) -> list[dict]:
        """What was read from a recording, in the order it happened."""
        parts = self.get(recording).get("parts", {})
        return sorted((e for n in sorted(parts, key=int) for e in parts[n]), key=lambda e: e.get("at") or 0)

    def whole(self, recording: str) -> bool:
        d = self.get(recording)
        return bool(d) and len(d.get("parts", {})) >= d.get("total", 1)

    def stale(self, session: dict) -> bool:
        """Whether the recording's lines changed since its details were read."""
        d = self.get(session["id"])
        return bool(d) and d.get("told") != told(session)

    def plan(self, session: dict, redo: bool = False) -> dict | None:
        """What is left to read of a recording: {path, data, batches, todo, replaces}; None when it's all in."""
        batches = pieces(session["segments"])
        if not batches:
            return None
        path, sha = self.path(session["id"]), told(session)
        fresh = {"recording": session["id"], "told": sha, "piece": PIECE, "total": len(batches), "parts": {}, "missed": []}
        now = lambda d: all(d.get(k) == fresh[k] for k in ("told", "piece", "total"))   # noqa: E731
        old = self.get(session["id"])
        staged = _read_json(redo_path(path)) if redo_path(path).is_file() else {}
        if not redo and staged and now(staged):
            data, replaces = staged, True
        elif not redo and old and now(old):
            data, replaces = old, False
        else:
            data, replaces = fresh, bool(old)
        todo = [n for n in range(len(batches)) if str(n) not in data["parts"]]
        return {"session": session, "path": path, "data": data, "batches": batches, "todo": todo, "replaces": replaces} if todo else None

    def read(self, llm, plan: dict, *, party: str = "", roster: str = "", glossary: str = "", progress=None) -> list[int]:
        """Read what's left of one recording, each piece kept as it comes. The pieces whose answer couldn't be
        read, twice (from 1), are tried again by the next run. LLMUnavailable goes through."""
        system = prompts.for_party(prompts.DETAILS_SYSTEM, party, roster, glossary)
        data, path, batches = plan["data"], plan["path"], plan["batches"]
        before = set(data["missed"])
        for n in plan["todo"]:
            if progress:
                progress(n + 1, len(batches))
            known = [f"{e['kind']}: {e['title']}" for e in data["parts"].get(str(n - 1), [])][-40:]
            prompt = prompts.details_prompt(plan["session"]["title"], n + 1, len(batches), known, numbered_lines(batches[n]))
            found = ask_twice(lambda p=prompt: llm.complete(system, p, schema=prompts.DETAILS_SCHEMA, temperature=0.2), "details")
            if found is None:
                data["missed"] = sorted({*data["missed"], n})
            else:
                data["parts"][str(n)] = [e for x in found if (e := clean_entry(x, batches[n]))]
                data["missed"] = [m for m in data["missed"] if m != n]
            data["model"] = re.sub(r"\s*\(.*\)$", "", getattr(llm, "last_used", None) or llm.describe())
            data["written"] = time.strftime("%Y-%m-%d %H:%M")
            with self._lock:
                self.dir.mkdir(parents=True, exist_ok=True)
                _write_json(redo_path(path) if plan["replaces"] else path, data)
        # read again: it takes the old one's place once it's whole, but for a piece no run can read
        if plan["replaces"] and all(str(n) in data["parts"] or n in before for n in range(len(batches))):
            with self._lock:
                redo_path(path).replace(path)
        return [n + 1 for n in data["missed"]]
