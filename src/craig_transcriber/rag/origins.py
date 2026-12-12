"""
Names the campaign may have borrowed. A name made up at the table can turn out
to be a character's from an anime, a game or a film, or close to one: the
players like to know, and the DM to decide whether to keep it.

The search agent asks Gemini, with Google Search, about the campaign's names a
few at a time: the party, the NPCs, the places and items, and the glossary's
names. Each name it checked is kept in data/lore/origins.json, with what it is
like and the pages that say so, so a name is searched once until someone asks
again; a name renamed on its page is a new name, searched on the next run:

    {"names": {"valthoraak": {"name": "Valthoraak", "kind": "npc", "checked": "2026-12-11", "by": "gemini-2.5-flash",
                              "similar": [{"name": "Valthorak", "work": "...", "medium": "game", "how": "close",
                                           "note": "a dragon lord in ..."}],
                              "pages": [{"title": "fandom.com", "url": "https://..."}]}}}

A note someone says is wrong keeps its place, dismissed, so asking again doesn't bring it back.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from ..llm.base import LLMUnavailable, SearchRefused
from .rules import _read_json, _write_json

BATCH = 5             # names to a search: Gemini searches for each, and one call costs one of the day's
PAGES = 4             # pages kept for each name
MEDIUMS = ("anime", "manga", "game", "film", "tv", "book", "comic", "tabletop", "myth", "other")

SYSTEM = """You check the names in a Dungeons & Dragons campaign against what already exists.
For each name, search the web, then say whether it is the same as, or very close to (a letter or
two off, or said the same way), a name in an existing work: anime, manga, video games, films, TV,
books, comics, tabletop games (D&D's own settings and adventures too), or myth and legend; or
the name of a famous real person.

Count only real, distinctive matches: a character, place, item, creature, group or spell that
fans of that work would know. Plain words and ordinary first names (Elena, Marcus, Ashen Peaks)
don't count, unless the name and what it is in the campaign both match a well-known one. D&D's
standard rules don't count either: its usual spells, magic items and monsters (a Bag of Holding,
a scroll of Slow) are just the game the campaign plays. Say nothing the search results don't back.

Answer with JSON only, no other text:
{"names": [{"name": "<the name as given>", "similar": [{"name": "<the name in that work>",
  "work": "<the work's title>", "medium": "anime|manga|game|film|tv|book|comic|tabletop|myth|other",
  "how": "same|close", "note": "<one short sentence: who or what it is there>"}]}]}
Give every name asked, with "similar": [] when nothing matches; at most three matches a name,
the best known first."""

# With the web search turned away (a free Gemini plan may have none of it): the model says what it knows
KNOWN = (SYSTEM.replace("For each name, search the web, then say", "You can't search the web now: for each name, say,\n"
                        "from what you know,")
         .replace("Say nothing the search results don't back.", "Say only what you're sure of: when you're not, \"similar\": []."))

KIND = {"character": "one of the party", "npc": "an NPC", "place": "a place", "item": "an item",
        "glossary": "a name in the campaign"}


def name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _named(name: str) -> bool:
    """A proper name somewhere in it ("scroll of Rope Trick", "Klifra", an Arabic name), not a plain thing."""
    return any(w[:1].isupper() or not w.isascii() for w in name.split())


def campaign_names(lore, glossary) -> list[dict]:
    """Every name to check, once each: {"key", "name", "kind", "id", "about"}. A name that is
    a page and a glossary line too is the page's; the glossary's own are the names no page has.
    The party's and the glossary's are names whoever wrote them; an NPC, place or item found in
    the sessions is only when a word of it is capitalised."""
    found: dict[str, dict] = {}

    def add(name: str, kind: str, ident: str = "", about: str = "") -> None:
        name = " ".join(name.split())
        if name.isupper() and len(name) > 3:          # "ASHEN PEAKS", as a place found in notes is written
            name = name.title()
        if kind in ("npc", "place", "item") and not _named(name):    # "rope", "the watchtower": nobody's
            return
        key = name_key(name)
        if key and key not in found:
            found[key] = {"key": key, "name": name, "kind": kind, "id": ident, "about": " ".join(about.split())[:200]}

    for c in lore.party.characters:
        add(c.name, "character", c.id, c.title or c.summary)
    for n in lore.npcs():
        add(n["name"], "npc", n["id"], n.get("summary", ""))
    for n in lore.places():
        add(n["title"], "place", n["note"], n.get("kind") or n.get("text", ""))
    for n in lore.items():
        add(n["title"], "item", n["note"], n.get("kind") or n.get("text", ""))
    if glossary is not None:
        for name, line in glossary.names.items():
            add(name, "glossary", "", line[len(name):].lstrip(" ,-:("))
    return list(found.values())


def _prompt(batch: list[dict]) -> str:
    lines = [f"- {n['name']} ({KIND[n['kind']]}){': ' + n['about'] if n['about'] else ''}" for n in batch]
    return "The names, each with what it is in the campaign:\n" + "\n".join(lines)


def _answer(text: str) -> list[dict]:
    """The JSON in the answer, even with ``` fences or a word around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON in the answer")
    data = json.loads(text[start:end + 1])
    names = data.get("names") if isinstance(data, dict) else None
    if not isinstance(names, list):
        raise ValueError("the answer has no list of names")
    return [n for n in names if isinstance(n, dict)]


def _similar(found) -> list[dict]:
    out = []
    for s in found if isinstance(found, list) else []:
        if not isinstance(s, dict) or not str(s.get("name", "")).strip() or not str(s.get("work", "")).strip():
            continue
        medium = str(s.get("medium", "")).lower()
        out.append({"name": str(s["name"]).strip()[:120], "work": str(s["work"]).strip()[:160],
                    "medium": medium if medium in MEDIUMS else "other",
                    "how": "same" if str(s.get("how", "")).lower() == "same" else "close",
                    "note": " ".join(str(s.get("note", "")).split())[:300]})
    return out[:3]


def _pages_by_name(text: str, names: list[str], pages: list[dict]) -> dict[str, list[dict]]:
    """The pages that back each name's part of the answer: Google says which bytes each page backs."""
    raw = text.encode("utf-8")
    starts = []
    for name in names:
        m = re.search(rb'"name"\s*:\s*' + re.escape(json.dumps(name, ensure_ascii=False).encode("utf-8")), raw)
        starts.append(m.start() if m else -1)
    out: dict[str, list[dict]] = {}
    for i, name in enumerate(names):
        if starts[i] < 0:
            continue
        end = min((s for s in starts if s > starts[i]), default=len(raw))
        for p in pages:
            if starts[i] <= p["start"] < end:
                out.setdefault(name, []).append(p)
    return out


def _unique(pages: list[dict]) -> list[dict]:
    seen, out = set(), []
    for p in pages:
        if p["url"] not in seen:
            seen.add(p["url"])
            out.append({"title": p["title"], "url": p["url"]})
    return out[:PAGES]


class Origins:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.status: dict = {"running": False}

    def all(self) -> dict[str, dict]:
        return _read_json(self.path).get("names", {})

    def _save(self, entries: dict[str, dict]) -> None:
        with self._lock:
            data = _read_json(self.path)
            names = data.setdefault("names", {})
            for key, entry in entries.items():
                if names.get(key, {}).get("dismissed"):     # a person said it isn't so: that stays
                    entry["dismissed"] = names[key]["dismissed"]
                names[key] = entry
            _write_json(self.path, data)

    def dismiss(self, key: str, on: bool, by: str) -> dict:
        with self._lock:
            data = _read_json(self.path)
            entry = data.get("names", {}).get(key)
            if not entry:
                raise KeyError(key)
            if on:
                entry["dismissed"] = {"by": by, "when": time.strftime("%Y-%m-%d")}
            else:
                entry.pop("dismissed", None)
            _write_json(self.path, data)
            return entry

    def to_check(self, names: list[dict], redo: bool = False, only: list[str] | None = None) -> list[dict]:
        """The names a run would search: those not checked yet, or with `redo` every one (of `only`)."""
        kept = self.all()
        wanted = {name_key(n) for n in only} if only else None
        return [n for n in names if (wanted is None or n["key"] in wanted) and (redo or n["key"] not in kept)]

    def check(self, llm, names: list[dict], progress=lambda status: None, stop=lambda: False) -> dict:
        """Search the names, BATCH to a call, keeping each batch as it comes. Out of calls for the
        day, it stops: what it checked is kept, and the next run starts where it stopped. With the web
        search turned away on every key, the model answers from what it knows (KNOWN), for the rest of
        the run: those names have no pages, and say so (web: False). `stop` says it was cancelled: it
        ends before the next batch, keeping what it checked."""
        done = found = 0
        web = True
        for i in range(0, len(names), BATCH):
            if stop():
                return {"done": done, "found": found, "stopped": False, "cancelled": True, "web": web}
            batch = names[i:i + BATCH]
            progress({"name": batch[0]["name"], "done": done})
            try:
                if web:
                    try:
                        text, pages = llm.search(SYSTEM, _prompt(batch), temperature=0.1)
                    except SearchRefused:
                        web = False
                        progress({"web": False})
                if not web:
                    text, pages = llm.complete(KNOWN, _prompt(batch), temperature=0.1), []
                answers = _answer(text)
            except LLMUnavailable:
                if done:
                    return {"done": done, "found": found, "stopped": True, "web": web}
                raise
            except (ValueError, json.JSONDecodeError):          # one garbled answer: try the next names
                progress({"done": done, "skipped": batch[0]["name"]})
                continue
            by_key = {name_key(str(a.get("name", ""))): a for a in answers}
            backing = _pages_by_name(text, [str(a.get("name", "")) for a in answers], pages)
            matched = [n for n in batch if _similar(by_key.get(n["key"], {}).get("similar"))]
            entries = {}
            for n in batch:
                a = by_key.get(n["key"])
                if a is None:                     # left out of the answer: asked again next run
                    continue
                similar = _similar(a.get("similar"))
                own = backing.get(str(a.get("name", "")), [])
                if similar and not own and len(matched) == 1:    # the batch's pages back the one name it found
                    own = pages
                entries[n["key"]] = {"name": n["name"], "kind": n["kind"], "checked": time.strftime("%Y-%m-%d"),
                                     "by": getattr(llm, "last_used", "") or "", "similar": similar,
                                     "pages": _unique(own) if similar else [], "web": web}
                found += bool(similar)
            self._save(entries)
            done += len(entries)
            progress({"done": done, "found": found})
        return {"done": done, "found": found, "stopped": False, "web": web}
