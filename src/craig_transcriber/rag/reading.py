"""
Reading a session with the language model, part by part: what the finders of the NPCs, places,
items, links and days (lore.py) and of the rulings (rules.py) share.

- Each line is sent with a number, and the answer points to a line by it. The time, the speaker and
  the words quoted are then taken from the transcript (evidence), not from the model's memory of it.
- An answer that can't be read isn't "nothing found": it's asked once more, and then the part is left
  for the next run ("missed"), which reads just that part.
- A session read again is read into a file of its own, <session>.json.redo, and what was found before
  stays until every part is in. Then the new set takes the old one's place in one step.

    found/<session>.json        {transcript_sha256, batch_words, batches_done, batches_total, missed: [2]}
    found/<session>.json.redo   the same, with "parts": {"0": [what the model found in part 0], ...}
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from ..llm.base import LLMUnavailable
from ..transcription.filters import normalize_arabic
from .documents import fmt_clock

REDO = ".redo"
NEAR = 3                 # lines either side of the one pointed to that may hold the words quoted
LIKE = 0.8               # how much of a quote must be in a line for it to be that line's


# -- the lines, and what an answer points to ---------------------------------------

def numbered_lines(segments: list[dict]) -> str:
    """A part of a transcript as the model reads it, each line with its number: "[01:02:03] #12 Kael: ..."."""
    return "\n".join(f"[{fmt_clock(float(s['start_s']))}] #{n} {s.get('speaker', '')}: {s.get('text', '').strip()}"
                     for n, s in enumerate(segments, start=1))


def parse_clock(value) -> float | None:
    """'01:23:45', '23:45' or seconds -> seconds."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    parts = str(value).strip().strip("[]").split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    seconds = 0.0
    for n in nums:
        seconds = seconds * 60 + n
    return seconds if len(nums) <= 3 else None


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", normalize_arabic(str(text)).lower()).split())


def _held(quote: str, line: str) -> float:
    """How much of a quote (plain) is in a line (plain), in order: 1 is all of it, word for word."""
    if not quote or not line:
        return 0.0
    if f" {quote} " in f" {line} ":
        return 1.0
    a, b = quote.split(), line.split()
    return sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()) / len(a)


def pointed_to(raw: dict, batch: list[dict]) -> int | None:
    """Which line of the part an answer points to: by its number, else by its time (an older way of asking)."""
    number = re.sub(r"\D", "", str(raw.get("line") if raw.get("line") is not None else ""))
    if number and 1 <= int(number) <= len(batch):
        return int(number) - 1
    at = parse_clock(raw.get("at"))
    return None if at is None else min(range(len(batch)), key=lambda i: abs(float(batch[i]["start_s"]) - at))


def _words_of(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def evidence(raw: dict, batch: list[dict], limit: int = 400) -> dict:
    """
    Where in the part an answer's words are: {line (its place in the part), at, speaker, quote, sure}.
    The line pointed to, or one just around it, when it holds the words quoted; else whichever line of the part
    does, so a wrong number still lands on the moment. Words that are in no line aren't kept: the quote is then
    the line itself. `sure` is False when nothing in the answer points to a line of this part: it's somewhere
    after the part's first line, whose time stands in.
    """
    n = pointed_to(raw, batch)
    said = " ".join(str(raw.get("quote") or "").split())
    quote = _plain(said)
    best, held = None, 0.0
    if quote:
        lines = [_plain(s.get("text", "")) for s in batch]
        near = [] if n is None else sorted(range(max(0, n - NEAR), min(len(batch), n + NEAR + 1)), key=lambda i: abs(i - n))
        for among in (near, range(len(batch))):
            for i in among:
                if (h := _held(quote, lines[i])) > held:
                    best, held = i, h
            if held >= LIKE:
                break
        # one word is everywhere: it says nothing about where, away from the line pointed to
        if held < LIKE or (len(quote.split()) < 2 and n is not None and best not in near):
            best = None
    at = best if best is not None else n
    if at is None:
        return {"line": 0, "at": float(batch[0]["start_s"]), "speaker": "", "quote": "", "sure": False}
    seg = batch[at]
    words = said if best is not None and held == 1.0 else seg.get("text", "") if said else ""
    return {"line": at, "at": float(seg["start_s"]), "speaker": seg.get("speaker", ""),
            "quote": _words_of(words, limit), "sure": True}


# -- the answers -------------------------------------------------------------------

class Garbled(ValueError):
    """The model answered, but not with the list asked for."""


def read_list(raw: str, key: str) -> list[dict]:
    """The list in an answer, which may be empty; Garbled when there is none to read."""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise Garbled(str(exc)) from exc
    items = data.get(key) if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise Garbled(f"no list of {key}")
    return items


def ask_twice(ask, key: str) -> list[dict] | None:
    """`ask()` once, and once more when its answer can't be read. None: neither could. LLMUnavailable goes through."""
    for _ in range(2):
        try:
            return read_list(ask(), key)
        except Garbled:
            continue
    return None


# -- how far a reading has got -----------------------------------------------------

def redo_path(path: Path) -> Path:
    return path.with_name(path.name + REDO)


def parts_left(found: dict, total: int) -> list[int]:
    """The parts a reading still has to do: those it couldn't read, then those it hasn't reached."""
    missed = [b for b in found.get("missed", []) if 0 <= b < total]
    reached = min(found.get("batches_done", 0) + len(missed), total)
    return sorted({*missed, *range(reached, total)})


def plan_reading(found: dict, staged: dict, sha: str, words: int, total: int, redo: bool) -> dict | None:
    """
    What is left to read of one session, or None when it's read as it is now. {todo: the parts to ask about,
    start: how many are in already, missed: those an earlier run couldn't read, replaces: whether something was
    found in the session before, which stays until the new reading is whole, parts: that reading so far}.
    """
    current = lambda d: bool(d) and d.get("transcript_sha256") == sha and d.get("batch_words") == words \
        and d.get("batches_total") in (None, total)   # noqa: E731
    if not redo and current(staged):
        left = [b for b in range(total) if str(b) not in staged.get("parts", {})]
        return {"todo": left, "start": total - len(left), "replaces": True, "missed": staged.get("missed", []),
                "parts": staged.get("parts", {})}
    if not redo and current(found) and found.get("batches_total"):
        left = parts_left(found, total)
        return {"todo": left, "start": total - len(left), "replaces": False, "missed": found.get("missed", []),
                "parts": {}} if left else None
    return {"todo": list(range(total)), "start": 0, "replaces": bool(found.get("batches_done")), "missed": [], "parts": {}}


def whole(parts: dict, total: int, missed_before) -> bool:
    """Whether a session read again can take the old reading's place: every part is in, but for those that
    couldn't be read in an earlier run either (one the model never answers mustn't hold the rest back)."""
    return all(str(b) in parts or b in missed_before for b in range(total))


def missed_note(missed: list[tuple[str, int]]) -> str:
    """What to say when some parts couldn't be read: [(the session's title, the part, from 1)]."""
    which = ", ".join(f"part {n} of {title}" for title, n in missed[:4]) + (f" and {len(missed) - 4} more" if len(missed) > 4 else "")
    return (f"The AI's answer for {which} couldn't be read, twice. Nothing was lost: run it again, and only "
            f"{'that part is' if len(missed) == 1 else 'those parts are'} read.")


__all__ = ["Garbled", "LLMUnavailable", "ask_twice", "evidence", "missed_note", "numbered_lines", "parse_clock",
           "parts_left", "plan_reading", "pointed_to", "read_list", "redo_path", "whole"]
