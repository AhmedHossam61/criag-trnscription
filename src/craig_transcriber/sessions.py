"""
A session's details, kept in its folder's recording.json: what Craig wrote
(recording id, start time, ...) and the campaign's session number,
"Session": "19", set with --session when transcribing (scribe craig, phone,
import) or on the site's Sessions page.

The site can also set when it was played ("Session date": "2026-11-21",
"Session time": "19:15", the table's own clock) and a name for it ("Title":
"The siege of Dawn"). Craig's "Start time" is never changed: the date set
here only takes its place.

recording.json is where the number lives; transcript.txt shows it in its
header. transcript.json's copy of these details is left as it was, so
numbering a session renames it in the archive without re-embedding it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path

from .files import swap_in

SESSION_KEY = "Session"
DATE_KEY = "Session date"
TIME_KEY = "Session time"
NAME_KEY = "Title"
INFO_FILE = "recording.json"
MAX_NUMBER = 9999
MAX_NAME = 120
_HEADER = re.compile(r"^# [^:]+: ")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_KEEP = object()


def read_info(folder: Path) -> dict:
    """The folder's recording.json, or {} when it is missing or broken."""
    try:
        data = json.loads((folder / INFO_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def parse_number(value) -> int | None:
    """'19' or 19 -> 19; '' or None -> None (no number). Anything else is a ValueError."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ValueError(f"a session number is a whole number, not {value!r}") from None
    if not 1 <= number <= MAX_NUMBER:
        raise ValueError(f"a session number is between 1 and {MAX_NUMBER}")
    return number


def session_number(info: dict) -> int | None:
    try:
        return parse_number(info.get(SESSION_KEY))
    except ValueError:
        return None


def parse_date(value) -> str | None:
    """'2026-11-21' -> '2026-11-21'; '' or None -> None (no date of its own). Anything else is a ValueError."""
    if value is None or not str(value).strip():
        return None
    try:
        return dt.date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise ValueError(f"a session date looks like 2026-11-21, not {value!r}") from None


def parse_time(value) -> str | None:
    """'19:15' or '9:05' -> '19:15' / '09:05'; '' or None -> None. Anything else is a ValueError."""
    if value is None or not str(value).strip():
        return None
    m = _TIME.match(str(value).strip())
    if not m:
        raise ValueError(f"a session time looks like 19:15, not {value!r}")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def parse_name(value) -> str | None:
    """A session's name on one line, or None for no name."""
    name = " ".join(str(value or "").split())
    if len(name) > MAX_NAME:
        raise ValueError(f"a session's name is at most {MAX_NAME} characters")
    return name or None


def session_date(info: dict) -> str:
    """The date it was played: the one set on the site, else the day Craig started recording."""
    try:
        return parse_date(info.get(DATE_KEY)) or (info.get("Start time") or "")[:10]
    except ValueError:
        return (info.get("Start time") or "")[:10]


def session_time(info: dict) -> str:
    """The time set on the site ('19:15'), or ''. Craig's own start time is in UTC, so the page converts that."""
    try:
        return parse_time(info.get(TIME_KEY)) or ""
    except ValueError:
        return ""


def session_name(info: dict) -> str:
    try:
        return parse_name(info.get(NAME_KEY)) or ""
    except ValueError:
        return ""


def _which(folder: Path, info: dict) -> tuple:
    """What makes recordings one session: the same number, or with none, the same day and name."""
    number = session_number(info)
    return ("n", number) if number is not None else ("d", session_date(info) or folder.name, session_name(info))


def started(folder: Path, info: dict) -> tuple:
    """
    Where a session goes among the others: by the day it was played, then by when Craig started
    recording, which says which part came first even when one began after midnight ("01:26").
    """
    start = info.get("Start time") or ""
    return session_date(info), start if "T" in start else session_time(info), folder.name


def in_order(sessions: list[dict]) -> list[dict]:
    """
    Sessions ({order: started(), number, date}) in the order they were played. One with a number and no
    day (imported from text) goes by its number: before the dated recordings of that session (_part calls
    it the earlier part), or before the next session. By its day alone it would come before every other.
    """
    lost = [s for s in sessions if s.get("number") and not s.get("date")]
    out = sorted((s for s in sessions if s not in lost), key=lambda s: s["order"])
    for s in sorted(lost, key=lambda s: (s["number"], s["order"])):
        n = s["number"]
        at = next((i for i, r in enumerate(out) if r.get("number") and (r["number"] > n or (r["number"] == n and r.get("date")))),
                  len(out))
        out.insert(at, s)
    return out


def _part(folder: Path, info: dict) -> int | None:
    """Which part of its session this recording is (1, 2, ...), when the session has more than one."""
    try:
        others = [p for p in folder.parent.iterdir() if p != folder and (p / "transcript.json").is_file()]
    except OSError:
        return None
    key = _which(folder, info)
    same = [started(p, i) for p in others if _which(p, i := read_info(p)) == key]
    if not same:
        return None
    return 1 + sum(other < started(folder, info) for other in same)


def session_title(folder: Path, info: dict | None = None) -> str:
    """
    'Session 19 (2026-11-21)' when numbered, else 'Session 2026-11-21', with its name when
    it has one: 'Session 19: The siege (2026-11-21)', 'Session 2026-11-21: The siege'. Two
    recordings of one session (the same number; with none, the same day) are its parts:
    'Session 19, part 2 (2026-11-21)'.
    """
    info = read_info(folder) if info is None else info
    number, date, name = session_number(info), session_date(info), session_name(info)
    part = _part(folder, info)
    head = f"Session {number}" if number is not None else f"Session {date or folder.name}"
    head += f", part {part}" if part else ""
    head += f": {name}" if name else ""
    return f"{head} ({date})" if number is not None and date else head


_NOTES_NUMBER = re.compile(r"(?:^|[^a-z])(?:session|sess|s)[\s_.#-]*0*(\d{1,4})(?!\d)", re.IGNORECASE)
_NOTES_DATE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")


def notes_session(name: str) -> tuple[int | None, str]:
    """
    Which session a notes file is about, from its name: 'Notes for session 4.txt'
    -> (4, ''), 'Session 05 - 2026-03-14.md' -> (5, '2026-03-14'), 'S12.docx' -> (12, '').
    """
    m = _NOTES_NUMBER.search(name)
    number = int(m.group(1)) if m and 1 <= int(m.group(1)) <= MAX_NUMBER else None
    d = _NOTES_DATE.search(name)
    try:
        date = parse_date(d.group(1)) if d else None
    except ValueError:
        date = None
    return number, date or ""


def number_arg(text: str) -> int:
    """argparse type for --session."""
    try:
        number = parse_number(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    if number is None:
        raise argparse.ArgumentTypeError("give the session's number, e.g. --session 19")
    return number


def with_number(info: dict, number: int | None) -> dict:
    """The details with the number set (None takes it away), the number last like Craig's own keys."""
    out = {k: v for k, v in info.items() if k != SESSION_KEY}
    if number is not None:
        out[SESSION_KEY] = str(number)
    return out


def _rewrite_header(path: Path, number: int | None) -> None:
    """Set or drop the '# Session: N' line in a transcript.txt header, leaving the rest as it is."""
    lines = path.read_text(encoding="utf-8").split("\n")
    end = 0
    while end < len(lines) and _HEADER.match(lines[end]):
        end += 1
    header = [line for line in lines[:end] if not line.startswith(f"# {SESSION_KEY}: ")]
    if number is not None:
        header.append(f"# {SESSION_KEY}: {number}")
    body = lines[end:]
    if header and not end:                      # no header before: a blank line after the new one
        body = [""] + body
    elif end and not header and body[:1] == [""]:   # the header was only the number: back as it was
        body = body[1:]
    tmp = path.with_suffix(".tmp")        # written whole, then swapped in: the transcript is never cut short
    tmp.write_text("\n".join(header + body), encoding="utf-8")
    swap_in(tmp, path)


def set_session_number(folder: Path, number: int | None) -> dict:
    """Number a session folder (None takes the number away); returns its new details."""
    return update_session(folder, number=number)


def update_session(folder: Path, number=_KEEP, date=_KEEP, time=_KEEP, name=_KEEP) -> dict:
    """
    Change what is given (None takes it away) and leave the rest; returns the new details.
    The values are the parsed ones (parse_number, parse_date, ...).
    """
    if not (folder / "transcript.json").is_file():
        raise FileNotFoundError(f"{folder} has no transcript.json")
    info = read_info(folder)
    if number is not _KEEP:
        info = with_number(info, number)
    for key, value in ((DATE_KEY, date), (TIME_KEY, time), (NAME_KEY, name)):
        if value is _KEEP:
            continue
        info.pop(key, None)
        if value is not None:
            info[key] = value
    tmp = folder / f"{INFO_FILE}.tmp"
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(folder / INFO_FILE)
    if number is not _KEEP:
        for file in ("transcript.txt", "transcript-uncorrected.txt"):
            if (folder / file).is_file():
                _rewrite_header(folder / file, number)
    return info
