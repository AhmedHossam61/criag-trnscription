"""
What a character's story says about their life: a timeline, and the people in it.

Each character's sheet (the story their player wrote, as PDF, Markdown or Word)
is read whole, in one call, by the models under [stories] in rag.toml, the
strongest first. The answer is checked against the story before it is kept: a
person whose name the story never writes is left out (and listed as left out),
and every event and person names the parts of the story it comes from, so the
page can link to them.

    data/lore/stories/<character>.json    the last reading: timeline, people, which model, when

One call per character (`scribe stories read`, or the button on their page). A
sheet changed since it was read is marked on the page, to read again. None of
this is indexed: the chats read the sheet itself.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from ..llm.base import LLMProvider
from . import prompts
from .party import Character, Party, image_version
from .rules import _read_json, _write_json

GROUPS = ("family", "mentor", "friend", "love", "enemy", "rival", "other")
FEELINGS = ("loves", "trusts", "respects", "grateful", "misses", "complicated",
            "distrusts", "resents", "fears", "hates", "unknown")
STATUSES = ("alive", "dead", "missing", "unknown")
KINDS = ("birth", "family", "training", "meeting", "love", "loss", "conflict", "journey",
         "achievement", "secret", "turning_point", "other")

# Words too common to tell whether the story names someone ("the white dragon" -> white, dragon)
_SMALL = {"the", "of", "and", "a", "an", "von", "van", "de", "del", "la", "le", "al", "el"}


def story_parts(party: Party, c: Character) -> list[dict] | None:
    """The sheet's sections, numbered as the page shows them; None without a readable sheet."""
    sheet = party.sheet(c)
    if not sheet or sheet.get("error"):
        return None
    return [{"n": n, "where": s["location"], "heading": s["heading"], "text": s["text"]}
            for n, s in enumerate(sheet["sections"], 1)]


def story_status(party: Party, c: Character, saved: dict | None) -> str:
    """'none' (no sheet), 'unread', 'changed' (the sheet changed since) or 'read'."""
    path = party.sheet_path(c)
    if path is None:
        return "none"
    if not saved:
        return "unread"
    return "read" if saved.get("version") == image_version(path) else "changed"


def _text(value) -> str:
    return " ".join(str(value or "").split())


def _pick(value, allowed: tuple[str, ...], default: str) -> str:
    v = _text(value).lower().replace(" ", "_").replace("-", "_")
    return v if v in allowed else default


def _mentioned(name: str, story: str) -> bool:
    """Every telling word of the name is in the story (as the start of a word: Veyron's counts)."""
    words = [w for w in re.findall(r"\w+", name.lower()) if len(w) > 2 and w not in _SMALL]
    return bool(words) and all(re.search(rf"(?<!\w){re.escape(w)}", story) for w in words)


def clean_story(data: dict, parts: list[dict], c: Character) -> dict:
    """Keep what the story backs: known part numbers, allowed labels, people it names."""
    known = {p["n"] for p in parts}
    story = " ".join(p["text"] for p in parts).lower()
    themselves = {t.lower() for t in c.terms}

    def cites(value) -> list[int]:
        return sorted({n for n in value or [] if isinstance(n, int) and n in known})

    people, dropped, canonical = [], [], {}
    for p in data.get("people") or []:
        name = _text(p.get("name"))
        if not name or name.lower() in canonical or name.lower() in themselves:
            continue
        aliases = list(dict.fromkeys(a for a in map(_text, p.get("aliases") or [])
                                     if a and a.lower() != name.lower()))
        if not any(_mentioned(n, story) for n in [name, *aliases]):
            dropped.append(name)
            continue
        canonical[name.lower()] = name
        for a in aliases:
            canonical.setdefault(a.lower(), name)
        people.append({
            "name": name, "aliases": aliases,
            "group": _pick(p.get("group"), GROUPS, "other"),
            "role": _text(p.get("role")), "taught": _text(p.get("taught")),
            "feeling": _pick(p.get("feeling"), FEELINGS, "unknown"), "why": _text(p.get("why")),
            "status": _pick(p.get("status"), STATUSES, "unknown"),
            "era": _text(p.get("era")), "summary": _text(p.get("summary")), "parts": cites(p.get("parts")),
        })

    events = []
    for e in data.get("events") or []:
        title, text = _text(e.get("title")), _text(e.get("text"))
        if not (title or text):
            continue
        who = [canonical[n.lower()] for n in map(_text, e.get("people") or []) if n.lower() in canonical]
        events.append({
            "era": _text(e.get("era")), "when": _text(e.get("when")), "title": title or text, "text": text if title else "",
            "people": list(dict.fromkeys(who)), "place": _text(e.get("place")),
            "kind": _pick(e.get("kind"), KINDS, "other"), "parts": cites(e.get("parts")),
        })
    return {"events": events, "people": people, "dropped": dropped}


def read_story(llm: LLMProvider, party: Party, c: Character, by: str = "", glossary: str = "") -> dict:
    """Read one character's story with the LLM: their timeline and the people in it."""
    parts = story_parts(party, c)
    if not parts or not any(p["text"].strip() for p in parts):
        raise ValueError(f"{c.name} has no story to read: add their sheet to data/documents/characters")
    path = party.sheet_path(c)
    who = ", ".join(x for x in (c.full_name if c.full_name != c.name else "", c.title) if x)
    system = prompts.for_party(prompts.STORY_SYSTEM, party.config.party.name, glossary=glossary)
    raw = llm.complete(system, prompts.story_prompt(c.name + (f" ({who})" if who else ""), parts),
                       schema=prompts.STORY_SCHEMA, temperature=0.2)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the model's answer wasn't JSON ({exc})") from exc
    model = re.sub(r"\s*\(.*\)$", "", getattr(llm, "last_used", None) or llm.describe())
    try:
        source = path.resolve().relative_to(party.config.root.resolve()).as_posix()
    except ValueError:
        source = path.name
    return clean_story(data, parts, c) | {
        "character": c.id, "source": source, "version": image_version(path),
        "parts": {str(p["n"]): p["where"] or f"part {p['n']}" for p in parts},
        "model": model, "read": time.strftime("%Y-%m-%d %H:%M"), "by": by,
    }


class Stories:
    """The readings, one file per character."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._lock = threading.Lock()

    def _path(self, character_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", character_id or ""):
            raise KeyError(character_id)
        return self.folder / f"{character_id}.json"

    def get(self, character_id: str) -> dict | None:
        with self._lock:   # on Windows a file being read can't be replaced, nor read while it is
            return _read_json(self._path(character_id)) or None

    def save(self, character_id: str, story: dict) -> None:
        with self._lock:
            _write_json(self._path(character_id), story)


def with_links(story: dict, party: Party, npcs: list[dict]) -> dict:
    """Each person who is also one of the party, or an NPC the party has met, links to their page."""
    pages: dict[str, dict] = {}
    for ch in party.characters:
        for t in (ch.name, ch.full_name, *ch.aliases):
            if t:
                pages[t.lower()] = {"kind": "character", "id": ch.id}
    for n in npcs:
        for t in (n["name"], *n.get("aliases", [])):
            if t:
                pages.setdefault(t.lower(), {"kind": "npc", "id": n["id"]})
    people = [p | {"link": next((pages[t.lower()] for t in (p["name"], *p["aliases"]) if t.lower() in pages), None)}
              for p in story.get("people", [])]
    return story | {"people": people}
