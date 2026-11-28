"""
A session's details, kept in its folder's recording.json: what Craig wrote
(recording id, start time, ...) and the campaign's session number,
"Session": "19", set with --session when transcribing (scribe craig, phone,
import) or on the site's Library tab.

recording.json is where the number lives; transcript.txt shows it in its
header. transcript.json's copy of these details is left as it was, so
numbering a session renames it in the archive without re-embedding it.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

SESSION_KEY = "Session"
INFO_FILE = "recording.json"
MAX_NUMBER = 9999
_HEADER = re.compile(r"^# [^:]+: ")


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


def session_title(folder: Path, info: dict | None = None) -> str:
    """'Session 19 (2026-11-21)' when numbered, else 'Session 2026-11-21 (v3owGZBtlLQA)'."""
    info = read_info(folder) if info is None else info
    number = session_number(info)
    date = (info.get("Start time") or "")[:10]
    if number is not None:
        return f"Session {number} ({date})" if date else f"Session {number}"
    rec = info.get("Recording") or folder.name
    return f"Session {date} ({rec})" if date else f"Session {rec}"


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
    path.write_text("\n".join(header + body), encoding="utf-8")


def set_session_number(folder: Path, number: int | None) -> dict:
    """Number a session folder (None takes the number away); returns its new details."""
    if not (folder / "transcript.json").is_file():
        raise FileNotFoundError(f"{folder} has no transcript.json")
    info = with_number(read_info(folder), number)
    tmp = folder / f"{INFO_FILE}.tmp"
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(folder / INFO_FILE)
    for name in ("transcript.txt", "transcript-uncorrected.txt"):
        if (folder / name).is_file():
            _rewrite_header(folder / name, number)
    return info
