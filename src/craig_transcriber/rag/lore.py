"""
What the players write on the site, and the NPCs the party has met.

Anyone signed in may suggest a change: details about their own character (an
admin or the DM may suggest for anyone), a lore note, or what we know about an
NPC. Nothing reaches the archive until an admin accepts it; an admin's own
changes go straight in. Accepted text is JSON in data/lore/, indexed like any
other file, so both chats answer from it:

    characters/<id>.json   a character's details as the players tell them
    notes/<id>.json        one lore note: a place, an item, a faction, an event, ...; a place or
                           an item found in the sessions keeps each moment it comes up, as an NPC does
    npcs/<id>.json         one NPC: who they are, what we know, each moment they come up

Kept beside them, not indexed:

    suggestions.json       every suggestion, waiting or decided
    history.json           every accepted change, with what it replaced (to undo it)
    marks.json             the NPCs each account starred, and the ones marked important for everyone ("*")
    found/<session>.json   how far finding the NPCs in a session has got (`scribe npcs find`): a
                           session is read from its transcript and its notes (data/documents/sessions),
                           the notes first; one with only notes is notes-<number>
    found_places/<session>.json   the same for the places (`scribe places find`)
    found_items/<session>.json    and for the items (`scribe items find`)
    found_links/<session>.json    and for the links between them (`scribe links find`, links.py)
    found_days/<session>.json     and for the days the story moves on (days.py; read from the transcript,
                           or the notes when there is none, so a night isn't counted twice)
    not_npcs.json, not_places.json, not_items.json   names taken off (not one, or one of the party), so reading
                           any session again doesn't bring them back
    links.json             the links between the party, NPCs, places and items, and those taken off (links.py)

A place or item renamed keeps its old title in "former" (an NPC renamed keeps it as another
spelling): not shown, but a session read again that says it finds the renamed page. A spelling
someone took off an NPC goes to its "not_spelled": that spelling isn't them, so a session that says
it no longer finds them, and it isn't added back.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
from typing import Callable

from ..llm.base import LLMUnavailable
from ..transcription.filters import normalize_arabic
from . import prompts
from .config import RagConfig
from .documents import fmt_clock
from .index import file_hash
from .days import Days
from .levels import Levels
from .links import Links
from .maps import Maps
from .details import Details
from .recaps import Recaps, story_sessions
from .routes import Routes
from .party import add_spellings, slug
from .sharedlock import SharedLock
from .reading import ask_twice, evidence, missed_note, numbered_lines, plan_reading, redo_path, whole
from .rules import _read_json, _write_json, batches

# What can be suggested for each kind, with the labels the archive and the pages use.
CHARACTER_FIELDS = {"title": "One line under the name", "summary": "Who they are", "appearance": "Looks",
                    "personality": "Personality", "backstory": "Backstory", "goals": "Goals",
                    "bonds": "Bonds", "notes": "Anything else"}
NOTE_FIELDS = {"title": "Title", "topic": "Topic", "text": "The note"}
NPC_FIELDS = {"name": "Name", "aliases": "Other spellings", "summary": "Who they are", "details": "What we know"}
FIELDS = {"character": CHARACTER_FIELDS, "note": NOTE_FIELDS, "npc": NPC_FIELDS}
TOPICS = ["Place", "Faction", "Person", "Creature", "Item", "Event", "History", "Other"]
SHORT = {"title": 140, "name": 80, "topic": 40, "aliases": 300}   # one line each
LONG = 8000
IMPORTANT = "*"          # marks.json: the NPCs marked important for everyone
FOUND = {"npcs": "found", "places": "found_places", "items": "found_items",   # how far reading the sessions for each has got
         "links": "found_links", "days": "found_days"}
FOUND_TOPIC = {"places": "Place", "items": "Item"}        # places and items are lore notes under these topics
NOT_FILE = {"Place": "not_places", "Item": "not_items"}
RANKS = ("boss", "mini boss")  # what an NPC can be marked besides a plain NPC: a foe the party fought as a boss
GOT = ("bought", "found")      # how the party came by an item: paid or traded for it, or found, looted or given it
# How fully the DM describes someone or somewhere in a moment, 0 to 3 (prompts.py): the more they
# take time over it, the more it matters. A 3 is "described in detail" on the pages.
DETAILED = 3


def _detail(value) -> int:
    try:
        return max(0, min(DETAILED, int(float(str(value).strip()))))
    except ValueError:
        return 0


def described(seen: list[dict]) -> dict:
    """How fully someone or somewhere has been described: the most one moment gave, and all of it."""
    details = [int(s.get("detail") or 0) for s in seen]
    return {"detail": max(details, default=0), "described": sum(details)}


def note_pieces(notes: list[dict], words: int) -> list[dict]:
    """A session's notes in parts of about `words` words, by paragraph: one LLM call each."""
    out: list[dict] = []
    for note in notes:
        current: list[str] = []
        count = 0
        for para in [p.strip() for p in re.split(r"\n\s*\n", note["text"]) if p.strip()]:
            chunks = [para] if len(para.split()) <= words else [
                " ".join(para.split()[i:i + words]) for i in range(0, len(para.split()), words)]
            for chunk in chunks:
                n = len(chunk.split())
                if current and count + n > words:
                    out.append({"note": note["title"], "text": "\n\n".join(current)})
                    current, count = [], 0
                current.append(chunk)
                count += n
        if current:
            out.append({"note": note["title"], "text": "\n\n".join(current)})
    return out


def holder(seen: list[dict]) -> dict | None:
    """Who has an item now, as the latest moment that says so has it: {who, session_title}."""
    said = [s for s in seen if s.get("holder")]
    return {"who": said[-1]["holder"], "session_title": said[-1]["session_title"]} if said else None


def _where(s: dict) -> str:
    """When a moment was: its time in the transcript, or the session's notes."""
    return s.get("clock") or "the notes"


def _norm(name: str) -> str:
    """A name to compare: no case, no punctuation, no leading "the"."""
    text = re.sub(r"[^\w\s]", " ", normalize_arabic(name).lower())
    return re.sub(r"^the\s+", "", " ".join(text.split()))


def _names(page: dict) -> set[str]:
    """Every name a page answers to: its name or title, its other spellings, and the ones it had before."""
    return {_norm(t) for t in [page.get("name") or page.get("title", ""), *page.get("aliases", []), *page.get("former", [])]} - {""}


def _now_names(page: dict) -> set[str]:
    """The names a page has now: its name or title and its other spellings, not the ones it had before."""
    return {_norm(t) for t in [page.get("name") or page.get("title", ""), *page.get("aliases", [])]} - {""}


def _first(pages: list[dict], names: tuple[str, ...]) -> dict | None:
    """The page these names are: one called that now first, then one renamed from it (an old name
    never takes a moment from the page that has that name now)."""
    wanted = {_norm(n) for n in names if n and _norm(n)}
    return (next((p for p in pages if wanted & _now_names(p)), None)
            or next((p for p in pages if wanted & _names(p)), None))


def _wrong(page: dict) -> set[str]:
    """The spellings someone took off an NPC: not them."""
    return {_norm(t) for t in page.get("not_spelled", [])}


def _spelled_off(page: dict, before: list[str]) -> None:
    """The spellings taken off an NPC's other spellings go to its not_spelled; one given back leaves it."""
    now = _now_names(page)
    off = [a for a in before if _norm(a) not in now]
    page["not_spelled"] = [a for a in split_aliases([*page.get("not_spelled", []), *off]) if _norm(a) not in now]
    if not page["not_spelled"]:
        page.pop("not_spelled")


def _taken_off(gone: list[dict], said: set[str], pages: list[dict]) -> bool:
    """One of `said` was taken off before, in any session: it stays off, unless a page on the site is
    called that now (a spelling given to another NPC after the one it was taken off with went)."""
    said = said - {t for p in pages for t in _now_names(p)}
    return any(said & {_norm(t) for t in [x["name"], *x.get("aliases", [])]} for x in gone)


SOUNDS_ALIKE = 0.8   # how close two names must sound for one to be the other misheard
GLOSSARY_WHY = "The glossary spells it"   # the reason on an NPC renamed to the glossary's spelling


def _sound(name: str) -> str:
    """A name roughly as it sounds, so a misheard one keeps its shape: Falorak ~ Valthoraak."""
    s = _norm(name).replace(" ", "")
    for a, b in (("ph", "f"), ("v", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("z", "s"), ("y", "i"), ("h", "")):
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", s)


def sounds_like(a: str, b: str) -> float:
    """0 to 1: how alike two names sound (Latin letters only; short names never match)."""
    x, y = _sound(a), _sound(b)
    if min(len(x), len(y)) < 4 or not (x.isascii() and y.isascii()):
        return 0.0
    return SequenceMatcher(None, x, y).ratio()


def _say(text: str, old: str, new: str) -> str:
    """The text, with the old name (as a whole word, any case) written the new way."""
    return re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", new, text, flags=re.IGNORECASE) if text else text


def split_aliases(value) -> list[str]:
    parts = value if isinstance(value, list) else re.split(r"[,،;\n]", str(value or ""))
    out: list[str] = []
    for p in parts:
        p = " ".join(str(p).split())
        if p and _norm(p) not in {_norm(x) for x in out}:
            out.append(p[:80])
    return out


def clean_fields(kind: str, fields: dict) -> dict:
    allowed = FIELDS[kind]
    out = {}
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"'{key}' can't be changed here")
        if key == "aliases":
            value = ", ".join(split_aliases(value))
        text = str(value or "").replace("\r\n", "\n").strip()
        if key in SHORT:
            text = " ".join(text.split())
        limit = SHORT.get(key, LONG)
        if len(text) > limit:
            raise ValueError(f"{allowed[key]} is too long: at most {limit:,} characters")
        if key == "topic" and text and text not in TOPICS:
            text = "Other"
        out[key] = text
    return out


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _listed(items: list[str]) -> str:
    """a, b and c"""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _quoted(items: list[str]) -> str:
    return _listed([f"“{x}”" for x in items])


def lore_sections(data: dict) -> list[tuple[str, str]]:
    """(heading, text) for one data/lore file, as the chats read it."""
    if "npc" in data:
        aliases = data.get("aliases") or []
        rank = {"boss": ", a boss the party faced.", "mini boss": ", a mini boss the party faced."}.get(data.get("rank", ""), ", an NPC.")
        lines = [data["name"] + (f" (also written {', '.join(aliases)})" if aliases else "") + rank]
        if data.get("summary"):
            lines.append(f"Who they are: {data['summary']}")
        if data.get("details"):
            lines.append(f"What we know: {data['details']}")
        looks = [s for s in data.get("seen", []) if s.get("looks")]
        if looks:
            lines.append("How they look, as described:")
            lines += [f"- {s['session_title']}, {_where(s)}: {s['looks']}" for s in looks]
        if described(data.get("seen", []))["detail"] >= DETAILED:
            lines.append("The DM has described them in detail.")
        if data.get("seen"):
            lines.append("In the sessions:")
            lines += [f"- {s['session_title']}, {_where(s)}: {s.get('what') or s.get('who', '')}".rstrip(": ")
                      for s in data["seen"]]
        return [(f"NPCs > {data['name']}", "\n".join(lines))]
    if "character" in data:
        name = data.get("name", "")
        return [(f"{name} > {CHARACTER_FIELDS[k]}", f"{name}, {CHARACTER_FIELDS[k].lower()}: {v}")
                for k, v in data.get("fields", {}).items() if k in CHARACTER_FIELDS and v]
    if "note" in data:
        lines = [data.get("text", "")] if data.get("text") else []
        if data.get("aliases"):
            lines.append(f"Also written {', '.join(data['aliases'])}.")
        if data.get("topic") == "Item" and data.get("kind"):
            lines.append(f"What kind: {data['kind']}.")
        if data.get("topic") == "Item" and data.get("got") in GOT:
            lines.append(f"The party {data['got']} it.")
        if data.get("topic") == "Item" and (has := holder(data.get("seen", []))):
            lines.append(f"Who has it: {has['who']} (as of {has['session_title']}).")
        looks = [s for s in data.get("seen", []) if s.get("looks")]
        if looks:
            lines.append("How it looks, as described:")
            lines += [f"- {s['session_title']}, {_where(s)}: {s['looks']}" for s in looks]
        if described(data.get("seen", []))["detail"] >= DETAILED:
            lines.append("The DM has described it in detail.")
        if data.get("seen"):
            lines.append("In the sessions:")
            lines += [f"- {s['session_title']}, {_where(s)}" + (" (the party was there)" if s.get("been") else "")
                      + (f": {s['what']}" if s.get("what") else "")
                      + (f" ({s['holder']} has it)" if s.get("holder") else "") for s in data["seen"]]
        return [(" > ".join(x for x in (data.get("topic", ""), data.get("title", "")) if x), "\n".join(lines))]
    return []


class Lore:
    def __init__(self, config: RagConfig, party):
        self.config = config
        self.party = party
        self.dir = config.path(config.lore.store) or config.root / "data" / "lore"
        # shared with the scribe commands (`scribe update` finds NPCs while players edit them on the site)
        self._lock = SharedLock(self.dir / ".lock")
        self._npc_files: dict[Path, tuple[tuple[int, int], dict]] = {}
        self.extraction: dict = {"running": False}
        self.place_extraction: dict = {"running": False}
        self.item_extraction: dict = {"running": False}
        self.glossary = None      # the GlossaryFile, so a waiting rename can say what it does to it
        # (old, new, by): called when an NPC is renamed; the site has the glossary follow
        self.on_rename: Callable[[str, str, str], None] | None = None
        self.maps = Maps(config.path(config.lore.maps) or config.root / "data" / "Maps", self)
        self.routes = Routes(self.maps.dir, self)       # how far apart the places are, beside the maps
        self.links = Links(self.dir, self)              # who carries, guards, serves what (links.py)
        self.link_extraction: dict = {"running": False}
        self.days = Days(self.dir / "days.json", self)  # the days the story covers (days.py)
        self.day_extraction: dict = {"running": False}
        self.levels = Levels(self.dir / "levels.json")
        self.recaps = Recaps(self.dir / "recaps")
        self.details = Details(self.dir / "details")    # each recording in detail, for the summaries (details.py)

    # -- files ----------------------------------------------------------------

    def _path(self, folder: str, item_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", item_id or ""):
            raise KeyError(item_id)
        return self.dir / folder / f"{item_id}.json"

    def _new_id(self, folder: str, name: str) -> str:
        base = slug(name)[:60]
        n, found = 1, base
        while (self.dir / folder / f"{found}.json").exists():
            n += 1
            found = f"{base}-{n}"
        return found

    # -- characters -------------------------------------------------------------

    def character(self, character_id: str) -> dict:
        """What the players wrote about a character: {fields, by, updated}."""
        try:
            data = _read_json(self._path("characters", character_id))
        except KeyError:
            return {"fields": {}, "by": {}}
        return {"fields": data.get("fields", {}), "by": data.get("by", {}), "updated": data.get("updated", "")}

    def _character_now(self, character_id: str) -> dict:
        """What the page shows now: the players' details over the roster's title and summary."""
        c = self.party.get(character_id)
        if c is None:
            raise KeyError(character_id)
        return {"title": c.title, "summary": c.summary} | self.character(character_id)["fields"]

    # -- notes ------------------------------------------------------------------

    def notes(self) -> list[dict]:
        folder = self.dir / "notes"
        notes = [n for p in sorted(folder.glob("*.json")) if (n := _read_json(p))] if folder.is_dir() else []
        return sorted(notes, key=lambda n: n.get("added", ""), reverse=True)

    def note(self, note_id: str) -> dict:
        data = _read_json(self._path("notes", note_id))
        if not data:
            raise KeyError(note_id)
        return data

    def delete_note(self, note_id: str, by: str = "") -> dict:
        """Take a note off. A place (or an item) is remembered as not one, so reading any session again
        doesn't bring it back (removed(), allow_again())."""
        with self._lock:
            note = self.note(note_id)
            if note.get("topic") in NOT_FILE:
                sessions = list(dict.fromkeys(s["session"] for s in note.get("seen", []) if s.get("session")))
                name = NOT_FILE[note["topic"]]
                gone = _read_json(self.dir / f"{name}.json").get(name, [])
                gone.append({"name": note.get("title", ""), "aliases": [*note.get("aliases", []), *note.get("former", [])],
                             "sessions": sessions, "date": _today(), "by": by})
                _write_json(self.dir / f"{name}.json", {name: gone})
            self._path("notes", note_id).unlink()
            self.maps.place_gone(note_id)                # its pins come off the maps
            self.routes.place_gone(note_id)              # and its routes go
            self.links.gone(f"{'item' if note.get('topic') == 'Item' else 'place'}:{note_id}")
            return note

    # -- places: lore notes under Place, some found in the sessions -----------------

    def places(self) -> list[dict]:
        return [n for n in self.notes() if n.get("topic") == "Place"]

    def find_place(self, *names: str) -> str | None:
        place = _first(self.places(), names)
        return place["note"] if place else None

    def not_places(self) -> list[dict]:
        """Names found in sessions that were not places there (deleted on the Places page)."""
        return _read_json(self.dir / "not_places.json").get("not_places", [])

    def merge_places(self, note_id: str, into: str) -> dict:
        """One place (or item) found under two names: its spellings, moments and what was written go to `into`."""
        if note_id == into:
            raise ValueError("a place or an item can't be merged into itself")
        with self._lock:
            gone, keep = self.note(note_id), self.note(into)
            if gone.get("topic") not in FOUND_TOPIC.values() or gone.get("topic") != keep.get("topic"):
                raise ValueError("only two places, or two items, can be merged")
            keep["aliases"] = [a for a in split_aliases([*keep.get("aliases", []), gone["title"], *gone.get("aliases", [])])
                               if _norm(a) != _norm(keep["title"]) and _norm(a) not in {_norm(f) for f in keep.get("former", [])}]
            if gone.get("former"):
                keep["former"] = split_aliases([*keep.get("former", []), *gone["former"]])
            keep["seen"] = sorted([*keep.get("seen", []), *gone.get("seen", [])], key=self._order())
            texts = [t for t in (keep.get("text", ""), gone.get("text", "")) if t]
            keep["text"] = "\n\n".join(dict.fromkeys(texts))
            keep["kind"] = keep.get("kind") or gone.get("kind", "")
            keep["found"] = bool(keep.get("found") and gone.get("found"))     # someone wrote it: reading again keeps it
            keep["by"] = keep.get("by") or gone.get("by", "")
            _write_json(self._path("notes", into), keep)
            self._path("notes", note_id).unlink()
            self.maps.place_gone(note_id, into)          # its pins now stand for the place kept
            self.routes.place_gone(note_id, into)        # its routes too
            kind = "item" if keep["topic"] == "Item" else "place"
            self.links.gone(f"{kind}:{note_id}", f"{kind}:{into}")
            return keep

    def new_place(self, name: str, by: str) -> str:
        """A place named while pinning it on a map: the one already called that, else a new note."""
        name = " ".join(name.split())[:SHORT["title"]]
        if not name:
            raise ValueError("give the new place a name")
        with self._lock:
            found = self.find_place(name)
            if found:
                return found
            note_id = self._new_id("notes", name)
            _write_json(self._path("notes", note_id), {"note": note_id, "topic": "Place", "title": name, "text": "",
                                                       "aliases": [], "kind": "", "by": by, "added": _today()})
            return note_id

    # -- items: lore notes under Item, some found in the sessions -----------------

    def items(self) -> list[dict]:
        return [n for n in self.notes() if n.get("topic") == "Item"]

    def find_item(self, *names: str) -> str | None:
        item = _first(self.items(), names)
        return item["note"] if item else None

    def set_got(self, note_id: str, got: str, by: str) -> dict:
        """Say how the party came by an item: bought or found ("" when nobody knows)."""
        if got not in (*GOT, ""):
            raise ValueError("an item is bought or found")
        with self._lock:
            item = self.note(note_id)
            if item.get("topic") != "Item":
                raise ValueError("only an item is bought or found")
            item["got"], item["got_by"] = got, by
            _write_json(self._path("notes", note_id), item)
            return item

    def not_items(self) -> list[dict]:
        """Names found in sessions that were not items there (taken off the Items page)."""
        return _read_json(self.dir / "not_items.json").get("not_items", [])

    # -- NPCs -------------------------------------------------------------------

    def npcs(self) -> list[dict]:
        """Every NPC, read again only when its file changes. Don't change what comes back."""
        folder = self.dir / "npcs"
        if not folder.is_dir():
            return []
        with self._lock:
            live = {}
            for p in sorted(folder.glob("*.json")):
                st = p.stat()
                stamp = (st.st_mtime_ns, st.st_size)
                hit = self._npc_files.get(p)
                live[p] = hit if hit and hit[0] == stamp else (stamp, _read_json(p))
            self._npc_files = live
            return [v[1] for v in live.values() if v[1]]        # a broken file is left out (rules.BROKEN)

    def npc(self, npc_id: str) -> dict:
        data = _read_json(self._path("npcs", npc_id))
        if not data:
            raise KeyError(npc_id)
        return data

    def set_rank(self, npc_id: str, rank: str, by: str) -> dict:
        """Mark an NPC a boss or a mini boss ("" makes them a plain NPC again)."""
        rank = " ".join(rank.lower().replace("-", " ").split())
        if rank not in (*RANKS, ""):
            raise ValueError("an NPC is a boss, a mini boss, or neither")
        with self._lock:
            npc = self.npc(npc_id)
            if rank:
                npc["rank"] = rank
            else:
                npc.pop("rank", None)
            npc["rank_by"] = by
            self._save_npc(npc)
            return npc

    def _save_npc(self, npc: dict) -> None:
        npc["title"] = f"NPC: {npc['name']}"
        _write_json(self._path("npcs", npc["id"]), npc)

    def find_npc(self, *names: str) -> str | None:
        npc = _first(self.npcs(), names)
        return npc["id"] if npc else None

    # -- names as the glossary spells them ----------------------------------------

    def _named(self) -> dict[str, dict]:
        """Who named each NPC on the site, from the accepted changes: {id: {by, when, before}}."""
        out: dict[str, dict] = {}
        for c in self.changes():
            if c["kind"] != "npc" or "name" not in c.get("fields", {}):
                continue
            if c.get("why", "").startswith(GLOSSARY_WHY):
                out.pop(c["target"], None)                       # the glossary named them after all
            else:
                out[c["target"]] = {"by": c["by"], "when": c["when"], "before": c["fields"]["name"]["before"]}
        return out

    def glossary_names(self, glossary) -> list[dict]:
        """
        NPCs not called what config/glossary.txt calls them: {npc, name, to, line, sure, into,
        named_by, named_when, advice}.
        Sure: its "Other spellings" lists the NPC's name as another way of writing `to`.
        Not sure: the name sounds like one of its names (Falorak, Valthoraak), so
        someone should look first. `into`: the NPC already called `to`, to merge with.
        named_by: who gave the page its name on the site ("" when the sessions did).
        advice, which side to believe:
          "page"      someone renamed the page away from the glossary's name: the glossary is behind
          "glossary"  the name came from the transcripts, and the glossary says how it's spelled
          "conflict"  someone named the page one way, and the glossary says another
          "check"     the names only sound alike
        """
        listed = {_norm(v): g[0] for g in glossary.spellings for v in g[1:]}
        names = list(glossary.names)
        exact = {_norm(n) for n in names}
        named = self._named()
        out = []
        for npc in self.npcs():
            if _norm(npc["name"]) in exact:
                continue
            terms = [npc["name"], *npc.get("aliases", [])]
            to = next((listed[_norm(x)] for x in terms if _norm(x) in listed), None)
            to = to or next((n for x in npc.get("aliases", []) for n in names if _norm(n) == _norm(x)), None)
            sure = to is not None
            if not sure:
                score, best = max(((sounds_like(x, n), n) for x in terms for n in names), default=(0.0, ""))
                to = best if score >= SOUNDS_ALIKE else None
            if to is None or _norm(to) == _norm(npc["name"]):
                continue
            into = self.find_npc(to)
            who = named.get(npc["id"]) or ({"by": npc["by"], "when": npc.get("added", ""), "before": ""}
                                           if npc.get("by") and not npc.get("found") else None)
            misheard = _norm(listed.get(_norm(npc["name"]), "")) == _norm(to)   # the glossary says this name is `to` misheard
            advice = ("page" if who and _norm(who["before"]) == _norm(to) and not misheard
                      else "conflict" if who else "glossary" if sure else "check")
            out.append({"npc": npc["id"], "name": npc["name"], "to": to, "line": glossary.names.get(to, ""),
                        "sure": sure, "into": into if into != npc["id"] else None,
                        "named_by": who["by"] if who else "", "named_when": who["when"] if who else "", "advice": advice})
        return out

    def not_in_glossary(self, glossary, skip: set[str] | None = None) -> list[dict]:
        """NPCs the glossary doesn't name in any spelling: the important ones first, then the most seen."""
        known = {_norm(n) for n in glossary.names} | {_norm(v) for g in glossary.spellings for v in g}
        important = set(self.important())
        out = []
        for npc in self.npcs():
            if npc["id"] in (skip or set()) or any(_norm(t) in known for t in [npc["name"], *npc.get("aliases", [])]):
                continue
            out.append({"npc": npc["id"], "name": npc["name"], "summary": npc.get("summary", ""),
                        "aliases": npc.get("aliases", []), "important": npc["id"] in important,
                        "sessions": len({s.get("session") for s in npc.get("seen", [])})})
        return sorted(out, key=lambda x: (not x["important"], -x["sessions"], x["name"].lower()))

    def rename_to_glossary(self, change: dict, by: str) -> str:
        """
        One of glossary_names(): the NPC takes the glossary's name (the old one stays
        as another spelling, so searches still find the transcripts), or joins the
        NPC already called that. What the other NPCs' pages say uses the new name too.
        Each change is recorded, so it can be undone from the page's history.
        """
        old, to = change["name"], change["to"]
        why = f"{GLOSSARY_WHY} {to}"
        with self._lock:
            if change.get("into"):
                target = self.merge_npcs(change["npc"], change["into"])["id"]
            else:
                npc = self.npc(change["npc"])
                fields = {"name": to} | {k: _say(npc.get(k, ""), old, to) for k in ("summary", "details")
                                         if _say(npc.get(k, ""), old, to) != npc.get(k, "")}
                self.accept(self.suggest("npc", npc["id"], fields, by, why)["id"], by)
                target = npc["id"]
            for other in self.npcs():
                fields = {k: _say(other.get(k, ""), old, to) for k in ("summary", "details")}
                fields = {k: v for k, v in fields.items() if v != other.get(k, "")}
                if fields:
                    self.accept(self.suggest("npc", other["id"], fields, by, why)["id"], by)
                moments = [m | {k: _say(m.get(k, ""), old, to) for k in ("who", "what")} for m in other.get("seen", [])]
                if moments != other.get("seen", []):      # the words quoted from the transcript stay as said
                    npc = self.npc(other["id"])
                    npc["seen"] = moments
                    self._save_npc(npc)
            return target

    def delete_npc(self, npc_id: str, character_id: str = "") -> dict:
        """
        Not an NPC, or one of the party called something else ("the goliath" for
        Arnok, a race and not a name, so it doesn't become one of his). Reading
        any session again won't bring it back.
        """
        c = self.party.get(character_id) if character_id else None
        if character_id and c is None:
            raise KeyError(character_id)
        with self._lock:
            npc = self.npc(npc_id)
            sessions = sorted({s["session"] for s in npc.get("seen", [])})
            gone = self.not_npcs()
            gone.append({"name": npc["name"], "aliases": [*npc.get("aliases", []), *npc.get("former", [])],
                         "character": c.id if c else "", "sessions": sessions, "date": _today()})
            _write_json(self.dir / "not_npcs.json", {"not_npcs": gone})
            self._path("npcs", npc_id).unlink()
            self._drop_marks(npc_id)
            self.links.gone(f"npc:{npc_id}", f"pc:{c.id}" if c else "")      # one of the party: their links are theirs
            return npc

    def not_npcs(self) -> list[dict]:
        """Names found in sessions that were not NPCs (deleted, or one of the party)."""
        return _read_json(self.dir / "not_npcs.json").get("not_npcs", [])

    def removed(self, what: str) -> list[dict]:
        """The names taken off the NPCs, places or items, newest first, each with its place in the list (`n`)."""
        name = {"npcs": "not_npcs", "places": "not_places", "items": "not_items"}[what]
        gone = _read_json(self.dir / f"{name}.json").get(name, [])
        return [x | {"n": n} for n, x in enumerate(gone)][::-1]

    def allow_again(self, what: str, n: int, name: str) -> dict:
        """A name taken off may be found again (the next time its sessions are read). `name` must still be the
        n-th's, so two people at once can't let the wrong one back."""
        file = {"npcs": "not_npcs", "places": "not_places", "items": "not_items"}[what]
        with self._lock:
            gone = _read_json(self.dir / f"{file}.json").get(file, [])
            if not 0 <= n < len(gone) or gone[n]["name"] != name:
                raise KeyError(name)
            back = gone.pop(n)
            _write_json(self.dir / f"{file}.json", {file: gone})
            return back

    def merge_npcs(self, npc_id: str, into: str) -> dict:
        """One NPC found under two names: the moments, spellings and stars go to `into`."""
        if npc_id == into:
            raise ValueError("an NPC can't be merged into itself")
        with self._lock:
            gone, keep = self.npc(npc_id), self.npc(into)
            keep["aliases"] = split_aliases([*keep.get("aliases", []), gone["name"], *gone.get("aliases", [])])
            keep["aliases"] = [a for a in keep["aliases"] if _norm(a) != _norm(keep["name"])
                               and _norm(a) not in _wrong(keep) - {_norm(gone["name"])}]
            if gone.get("former"):
                keep["former"] = split_aliases([*keep.get("former", []), *gone["former"]])
            _spelled_off(keep, gone.get("not_spelled", []))
            keep["seen"] = sorted([*keep.get("seen", []), *gone.get("seen", [])], key=self._order())
            keep["summary"] = keep.get("summary") or gone.get("summary", "")
            keep["details"] = "\n\n".join(x for x in (keep.get("details", ""), gone.get("details", "")) if x)
            self._save_npc(keep)
            self._path("npcs", npc_id).unlink()
            marks = self._marks()
            for who, ids in marks.items():
                if npc_id in ids:
                    marks[who] = list(dict.fromkeys(into if i == npc_id else i for i in ids))
            _write_json(self.dir / "marks.json", marks)
            self.links.gone(f"npc:{npc_id}", f"npc:{into}")
            return keep

    def titles(self) -> dict[str, str]:
        """The one-line titles the players wrote for their characters ("Goliath barbarian")."""
        out = {}
        for path in sorted((self.dir / "characters").glob("*.json")):
            title = _read_json(path).get("fields", {}).get("title")
            if title:
                out[path.stem] = title
        return out

    def _order(self) -> Callable[[dict], tuple]:
        """Sorts an NPC's moments: by session, oldest first, then by time."""
        order = {s["id"]: n for n, s in enumerate(self.reading_sessions())}
        return lambda seen: (order.get(seen.get("session"), len(order)), seen.get("at") or 0)

    def reading_sessions(self) -> list[dict]:
        """
        What the sessions are read from for NPCs and places, in the order they were played: each
        recording with its lines, and a session's notes (data/documents/sessions) with the first
        recording of that session, read before its lines: they spell the names right and keep what
        the transcript missed. A session that has only notes is read from them alone, as
        notes-<number> (or notes-<date>), the key the Sessions page knows it by.
        """
        recordings = self.party.sessions()
        out = [s | {"notes": [], "recording": True} for s in recordings]
        at = {s["id"]: s for s in out}
        groups = story_sessions(recordings)
        alone: dict[str, dict] = {}
        for note in self.party.session_notes():
            number, date = note["number"], note["date"]
            group = next((g for g in groups if number is not None and g["number"] == number), None) or next(
                (g for g in groups if number is None and date and any(at[p]["date"] == date for p in g["parts"])), None)
            if group:
                at[group["key"]]["notes"].append(note)
                continue
            key = f"notes-{number if number is not None else date}"
            alone.setdefault(key, {"id": key, "title": f"Session {number}" if number is not None else f"The session of {date}",
                                   "number": number, "date": date or "", "segments": [], "notes": [],
                                   "recording": False})["notes"].append(note)

        def place(s: dict) -> int:
            """Before the first recording of a later session (by number, or by day)."""
            for i, r in enumerate(out):
                if (s["number"] is not None and r.get("number") and r["number"] > s["number"]) or (
                        s["date"] and r.get("date") and r["date"] > s["date"]):
                    return i
            return len(out)
        spots = sorted(((place(s), s["number"] or 0, s["date"], s) for s in alone.values()), key=lambda x: x[:3])
        merged = []
        for i, r in enumerate([*out, None]):
            merged += [s for spot, _n, _d, s in spots if spot == i]
            if r is not None:
                merged.append(r)
        return merged

    def last_night_before(self, session_id: str) -> str:
        """The last day-end before this session, which may open on the morning after it: the part or the session
        before it, or the one before those when no day ended in them. "" past a session nobody recorded."""
        played = self.reading_sessions()
        i = next((i for i, s in enumerate(played) if s["id"] == session_id), 0)
        for before, s in zip(reversed(played[:i]), reversed(played[1:i + 1])):
            if before.get("number") and s.get("number") and s["number"] - before["number"] > 1:
                break
            nights = [m for m in self.days.view([before], set())["sessions"][0]["moments"] if not m["not"]]
            if nights:
                return nights[-1]["what"]
        return ""

    def describe(self) -> str:
        """
        For the LLM: the important NPCs, who they are and how the transcripts spell
        them; and what party members have been called that isn't a name ("the
        goliath" for Arnok), a hint to read in context, not another name.
        """
        important = set(self._marks().get(IMPORTANT, []))
        rich = sorted((n for n in self.npcs() if n["id"] not in important and described(n.get("seen", []))["detail"] >= DETAILED),
                      key=lambda n: -described(n.get("seen", []))["described"])
        important |= {n["id"] for n in rich[:10]}       # the DM took time over them
        people = []
        for npc in self.npcs():
            if npc["id"] in important:
                bits = [f"also written {', '.join(npc['aliases'])}"] if npc.get("aliases") else []
                if npc.get("summary"):
                    bits.append(npc["summary"][:160])
                people.append(npc["name"] + (f" ({'; '.join(bits)})" if bits else ""))
        called: dict[str, list[str]] = {}
        for x in self.not_npcs():
            if x.get("character") and self.party.get(x["character"]):
                called.setdefault(x["character"], []).extend([x["name"], *x.get("aliases", [])])
        lines = [f"Important NPCs: {'; '.join(people)}."] if people else []
        if called:
            lines.append("Party members the table has also called by a race or a description, not a name (it means "
                         "them only when the context shows it): " + "; ".join(
                             f"{self.party.get(cid).name}: {', '.join(split_aliases(names))}" for cid, names in called.items()) + ".")
        return "\n".join(lines)

    def expand_query(self, query: str) -> str:
        """Add an NPC's other spellings to a keyword search that names them."""
        return add_spellings(query, ([n["name"], *n.get("aliases", []), *n.get("former", [])] for n in self.npcs()
                                     if n.get("aliases") or n.get("former")))

    # -- stars ------------------------------------------------------------------

    def _marks(self) -> dict[str, list[str]]:
        return _read_json(self.dir / "marks.json")

    def starred(self, who: str) -> list[str]:
        return self._marks().get(who.lower(), [])

    def important(self) -> list[str]:
        return self._marks().get(IMPORTANT, [])

    def mark(self, npc_id: str, on: bool, who: str = IMPORTANT) -> None:
        """Star an NPC for one account (who: the login's name), or mark it important for everyone."""
        with self._lock:
            self.npc(npc_id)
            marks = self._marks()
            ids = [i for i in marks.get(who.lower(), []) if i != npc_id] + ([npc_id] if on else [])
            marks[who.lower()] = ids
            _write_json(self.dir / "marks.json", marks)

    def _drop_marks(self, npc_id: str) -> None:
        marks = self._marks()
        _write_json(self.dir / "marks.json", {who: [i for i in ids if i != npc_id] for who, ids in marks.items()})

    # -- suggestions ------------------------------------------------------------

    def suggestions(self) -> list[dict]:
        return _read_json(self.dir / "suggestions.json").get("suggestions", [])

    def _save_suggestions(self, items: list[dict]) -> None:
        _write_json(self.dir / "suggestions.json", {"suggestions": items})

    def current(self, kind: str, target: str) -> dict:
        """The text a suggestion would change, as it is now ({} for something new)."""
        if kind == "character":
            return self._character_now(target)
        if not target:
            return {}
        if kind == "note":
            return {k: v for k, v in self.note(target).items() if k in NOTE_FIELDS}
        npc = self.npc(target)
        return {k: v for k, v in npc.items() if k in NPC_FIELDS} | {"aliases": ", ".join(npc.get("aliases", []))}

    def _target_name(self, kind: str, target: str, fields: dict) -> str:
        if kind == "character":
            return self.party.get(target).name
        now = self.current(kind, target)
        return now.get("name") or now.get("title") or fields.get("name") or fields.get("title") or ""

    def suggest(self, kind: str, target: str, fields: dict, by: str, source: str = "") -> dict:
        if kind not in FIELDS:
            raise ValueError(f"kind must be one of {', '.join(FIELDS)}")
        if kind == "character" and not target:
            raise ValueError("say which character")
        with self._lock:
            now, changed = self._changes(kind, target, fields)
            item = {"id": "s-" + secrets.token_hex(4), "kind": kind, "target": target,
                    "target_name": self._target_name(kind, target, changed), "fields": changed,
                    "before": {k: now.get(k, "") for k in changed}, "source": " ".join(source.split())[:300],
                    "by": by, "created": time.strftime("%Y-%m-%d %H:%M"), "status": "pending"}
            items = self.suggestions()
            items.append(item)
            self._save_suggestions(items)
            return item

    def _changes(self, kind: str, target: str, fields: dict) -> tuple[dict, dict]:
        """What is there now, and what of `fields` differs from it; ValueError when that makes no sense."""
        fields = clean_fields(kind, fields)
        now = self.current(kind, target)          # KeyError: no such character, note or NPC
        changed = {k: v for k, v in fields.items() if v != now.get(k, "")}
        if not changed:
            raise ValueError("nothing changed")
        if not target:
            after = now | changed
            if kind == "note" and not (after.get("title") and after.get("text")):
                raise ValueError("a note needs a title and its text")
            if kind == "npc" and not after.get("name"):
                raise ValueError("an NPC needs a name")
            if kind == "npc" and self.find_npc(after["name"]):
                raise ValueError(f"{after['name']} is already on the NPC page: suggest a change to them there")
        elif kind in ("note", "npc") and changed.get(next(iter(FIELDS[kind]))) == "":
            raise ValueError(f"the {next(iter(FIELDS[kind]))} can't be empty")
        return now, changed

    def revise(self, suggestion_id: str, by: str, fields: dict, source: str | None = None) -> dict:
        """Whoever sent a suggestion changes it while it waits; the admin then sees the new version."""
        with self._lock:
            items, s = self._locate(suggestion_id)
            if s["by"].lower() != by.lower():
                raise PermissionError("only who sent it can change it")
            if s["status"] != "pending":
                raise ValueError(f"already {s['status']}: send a new one instead")
            now, changed = self._changes(s["kind"], s["target"], fields)
            s.update(fields=changed, before={k: now.get(k, "") for k in changed},
                     target_name=self._target_name(s["kind"], s["target"], changed),
                     revised=time.strftime("%Y-%m-%d %H:%M"))
            if source is not None:
                s["source"] = " ".join(source.split())[:300]
            self._save_suggestions(items)
            return s

    def _locate(self, suggestion_id: str) -> tuple[list[dict], dict]:
        items = self.suggestions()
        found = next((s for s in items if s["id"] == suggestion_id), None)
        if found is None:
            raise KeyError(suggestion_id)
        return items, found

    def accept(self, suggestion_id: str, by: str, fields: dict | None = None, reply: str = "",
               merge: str = "") -> dict:
        """
        Put a suggestion in: as written, as the admin edited it, or only some of
        its parts. With `merge` (another waiting suggestion that changes the same
        thing), `fields` is one text made of both, and both are accepted.
        """
        with self._lock:
            items, s = self._locate(suggestion_id)
            if s["status"] != "pending":
                raise ValueError(f"already {s['status']}")
            other = None
            if merge:
                other = next((o for o in self.overlaps(s, items) if o["id"] == merge), None)
                if other is None:
                    raise ValueError("that suggestion can't be merged with this one: it's decided, gone, "
                                     "or changes something else")
                if fields is None:
                    raise ValueError("send the merged text")
            allowed = set(s["fields"]) | set(other["fields"] if other else ())
            final = s["fields"] if fields is None else clean_fields(s["kind"], {k: v for k, v in fields.items()
                                                                               if k in allowed})
            if not final:
                raise ValueError("keep at least one part, or decline it")
            if not s["target"] and not set(s["fields"]) <= set(final):
                raise ValueError("something new goes in whole: change its wording instead of leaving parts out")
            now = self.current(s["kind"], s["target"])
            was_new = not s["target"]
            s["target"] = self._apply(s, final, by, other)
            s["change"], s["new"] = self._record(s, final, now, by, other, was_new), was_new
            decided = {"status": "accepted", "decided_by": by, "decided": time.strftime("%Y-%m-%d %H:%M"),
                       "reply": " ".join(reply.split())[:500]}
            before = {k: now.get(k, "") for k in final}          # what accepting replaced
            if final != s["fields"]:
                s["accepted_fields"] = final
            s.update(decided, before=before, seen=s["by"].lower() == by.lower())
            if other:
                s["merged_with"] = {"id": other["id"], "by": other["by"]}
                other.update(decided, target=s["target"], before=before, accepted_fields=final, change=s["change"], new=was_new,
                             merged_with={"id": s["id"], "by": s["by"]}, seen=other["by"].lower() == by.lower())
            self._save_suggestions(items)
            return s

    # -- history: every accepted change, and undoing one --------------------------

    def changes(self) -> list[dict]:
        return _read_json(self.dir / "history.json").get("changes", [])

    def history(self, kind: str, target: str, limit: int = 50) -> list[dict]:
        """The accepted changes to one character, NPC or note, newest first."""
        return [c for c in self.changes() if c["kind"] == kind and c["target"] == target][::-1][:limit]

    def last_changes(self, kind: str) -> dict[str, dict]:
        """Each page's latest accepted change, by its id."""
        return {c["target"]: c for c in self.changes() if c["kind"] == kind}

    def _record(self, s: dict, final: dict, now: dict, by: str, other: dict | None, new: bool) -> str:
        after = self.current(s["kind"], s["target"])
        names = s["by"] if not other or other["by"].lower() == s["by"].lower() else f"{s['by']} and {other['by']}"
        change = {"id": "h-" + secrets.token_hex(4), "suggestion": s["id"], "kind": s["kind"], "target": s["target"],
                  "target_name": self._target_name(s["kind"], s["target"], final),
                  "fields": {k: {"before": now.get(k, ""), "after": after.get(k, "")} for k in final
                             if now.get(k, "") != after.get(k, "")},
                  "by": names, "accepted_by": by, "when": time.strftime("%Y-%m-%d %H:%M"), "new": new,
                  "why": s.get("source", "")}
        changes = self.changes()
        changes.append(change)
        _write_json(self.dir / "history.json", {"changes": changes[-3000:]})
        return change["id"]

    def undo(self, change_id: str, by: str) -> dict:
        """
        Put back what an accepted change replaced, as a change of its own (so it can
        be undone too). Refused when those parts changed again since, as undoing
        would lose that as well, and for something new (delete it instead).
        """
        with self._lock:
            change = next((c for c in self.changes() if c["id"] == change_id), None)
            if change is None:
                raise KeyError(change_id)
            if change.get("undone"):
                raise ValueError(f"already undone by {change['undone_by']}")
            if change["new"]:
                raise ValueError("it was new, so there is nothing to go back to: delete it from its page instead")
            if not change["fields"]:
                raise ValueError("it changed nothing")
            now = self.current(change["kind"], change["target"])
            moved = [k for k, v in change["fields"].items() if now.get(k, "") != v["after"]]
            if moved:
                raise ValueError(f"{_quoted([FIELDS[change['kind']][k] for k in moved])} changed after this, so "
                                 "undoing it would lose that too. Change it by hand instead")
            item = self.suggest(change["kind"], change["target"], {k: v["before"] for k, v in change["fields"].items()},
                                by, f"Undoing the change of {change['when'][:10]} by {change['by'] or 'someone'}")
            item = self.accept(item["id"], by)
            stamp = {"by": by, "when": time.strftime("%Y-%m-%d %H:%M")}
            changes = self.changes()
            for c in changes:
                if c["id"] == change_id:
                    c.update(undone=stamp["when"], undone_by=by)
            _write_json(self.dir / "history.json", {"changes": changes})
            items = self.suggestions()
            for s in items:
                if s.get("change") == change_id:
                    s["undone"] = stamp
                if s["id"] == item["id"]:
                    s["undo_of"] = change_id
                    item = s
            self._save_suggestions(items)
            return item

    # -- what the others think, and taking a player's lot at once -----------------

    def react(self, suggestion_id: str, who: str, agree: bool | None, note: str = "") -> dict:
        """Someone else says they remember it the same way (agree) or differently; None takes that back."""
        with self._lock:
            items, s = self._locate(suggestion_id)
            if s["status"] != "pending":
                raise ValueError(f"already {s['status']}")
            if s["by"].lower() == who.lower():
                raise PermissionError("it's yours: change it instead")
            reactions = s.setdefault("reactions", {})
            if agree is None:
                reactions.pop(who.lower(), None)
            else:
                reactions[who.lower()] = {"by": who, "agree": bool(agree), "note": " ".join(note.split())[:300],
                                          "when": time.strftime("%Y-%m-%d %H:%M")}
            self._save_suggestions(items)
            return s

    def needs_a_look(self, s: dict, items: list[dict]) -> str:
        """Why a waiting suggestion shouldn't go in unread ("" when nothing stands out)."""
        try:
            now = self.current(s["kind"], s["target"])
        except KeyError:
            return "what it changes is gone"
        if self.overlaps(s, items):
            return "someone else changes the same thing"
        if s["target"] and any(s["before"].get(k, "") != now.get(k, "") for k in s["fields"]):
            return "it changed after this was sent"
        if any(not r["agree"] for r in s.get("reactions", {}).values()):
            return "someone remembers it differently"
        return ""

    def accept_all(self, author: str, by: str, reply: str = "") -> dict:
        """Accept every waiting suggestion of one person that needs no second look; the rest stay."""
        accepted, skipped = [], []
        with self._lock:
            mine = [s["id"] for s in self.suggestions() if s["status"] == "pending" and s["by"].lower() == author.lower()]
            for sid in mine:
                items = self.suggestions()            # again each time: accepting one changes the rest
                s = next(x for x in items if x["id"] == sid)
                if self.needs_a_look(s, items):
                    skipped.append(sid)
                    continue
                try:
                    self.accept(sid, by, reply=reply)
                    accepted.append(sid)
                except (KeyError, ValueError):
                    skipped.append(sid)
        return {"accepted": accepted, "skipped": skipped}

    def overlaps(self, s: dict, items: list[dict]) -> list[dict]:
        """The other waiting suggestions that change the same parts of the same thing, or add the same new one."""
        found = []
        for o in items:
            if o["id"] == s["id"] or o["status"] != "pending" or o["kind"] != s["kind"]:
                continue
            if s["target"]:
                if o["target"] == s["target"] and set(o["fields"]) & set(s["fields"]):
                    found.append(o)
            elif not o["target"] and _norm(o.get("target_name", "")) == _norm(s.get("target_name", "")):
                found.append(o)
        return found

    def _apply(self, s: dict, fields: dict, by: str, other: dict | None = None) -> str:
        kind, target, author = s["kind"], s["target"], s["by"]
        if other and other["by"].lower() != author.lower():
            author = f"{author} and {other['by']}" if author and other["by"] else author or other["by"]

        def wrote(key: str) -> str:
            """Who a part comes from, when two suggestions were merged."""
            if other and key not in s["fields"]:
                return other["by"]
            return author if other and key in other["fields"] else s["by"]

        if kind == "character":
            c = self.party.get(target)
            if c is None:
                raise KeyError(target)
            path = self._path("characters", target)
            data = _read_json(path) or {"character": target, "fields": {}, "by": {}}
            for key, value in fields.items():
                data["fields"][key] = value
                data["by"][key] = wrote(key)
            data["fields"] = {k: v for k, v in data["fields"].items() if v}
            data |= {"name": c.name, "title": f"{c.name}, as the players tell it", "updated": _today()}
            _write_json(path, data)
            return target
        if kind == "note":
            if target:
                was = self.note(target)
                note = was | fields | {"edited_by": author, "edited": _today()}
                if was.get("topic") in NOT_FILE and _norm(note["title"]) != _norm(was.get("title", "")):
                    # the old title still finds it when the sessions are read again, and isn't shown
                    note["former"] = [f for f in split_aliases([*was.get("former", []), was["title"]])
                                      if _norm(f) != _norm(note["title"])]
                    note["aliases"] = [a for a in note.get("aliases", []) if _norm(a) != _norm(note["title"])]
            else:
                target = self._new_id("notes", fields["title"])
                note = {"note": target, "topic": "Other"} | fields | {"by": author, "added": _today()}
            note["accepted_by"] = by
            _write_json(self._path("notes", target), note)
            return target
        if target:
            npc = self.npc(target)
        else:
            target = self._new_id("npcs", fields["name"])
            npc = {"npc": target, "id": target, "name": fields["name"], "aliases": [], "summary": "", "details": "",
                   "seen": [], "by": author, "added": _today()}
        old_name, old_aliases = npc["name"], list(npc.get("aliases", []))
        for key, value in fields.items():
            npc[key] = split_aliases(value) if key == "aliases" else value
        if npc["name"] != old_name and _norm(old_name) != _norm(npc["name"]):
            npc["aliases"] = split_aliases([*npc.get("aliases", []), old_name])   # the old name still finds them
        npc["aliases"] = [a for a in npc.get("aliases", []) if _norm(a) != _norm(npc["name"])]
        if npc.get("former"):                         # a name given back is no longer a former one
            npc["former"] = [f for f in npc["former"] if _norm(f) not in _now_names(npc)]
        if target and ("aliases" in fields or npc.get("not_spelled")):
            # spellings taken off: not this NPC, so a session read again neither finds them here nor adds them back
            _spelled_off(npc, old_aliases if "aliases" in fields else [])
        npc |= {"edited_by": author, "edited": _today()}
        self._save_npc(npc)
        if npc["name"] != old_name and self.on_rename:
            self.on_rename(old_name, npc["name"], by)
        return target

    def effects(self, s: dict, others: list[dict] | None = None) -> list[dict]:
        """
        What accepting a waiting suggestion would change, in words: where it shows,
        and what to look out for ({"text", "warn"}). `others`: every suggestion,
        to point out the ones changing the same thing (only reviewers see those).
        """
        kind, target, fields, by = s["kind"], s["target"], s["fields"], s["by"] or "Someone"
        labels = FIELDS[kind]
        out: list[dict] = []

        def say(text: str, warn: bool = False) -> None:
            out.append({"text": text, "warn": warn})

        try:
            now = self.current(kind, target)
        except KeyError:
            return [{"text": "What it changes isn't on the site any more, so it can only be declined.", "warn": True}]
        name = s["target_name"] or fields.get("name") or fields.get("title") or ""
        parts = lambda keys: _quoted([labels[k] for k in keys])   # noqa: E731

        if kind == "character":
            if "title" in fields:
                say(f"The line under {name}'s name: on the character page, in the party on Home, "
                    "and in the greeting their player sees")
            if "summary" in fields:
                say(f"Who they are, at the top of {name}'s page")
            details = [k for k in fields if k not in ("title", "summary")]
            if details:
                say(f"{_listed([labels[k] for k in details])} under “From the players” on {name}'s page")
            wrote = self.character(target)["by"]
            for k in fields:
                if now.get(k) and wrote.get(k) and wrote[k].lower() != (s["by"] or "").lower():
                    say(f"Replaces “{labels[k]}”, which {wrote[k]} wrote", warn=True)
        elif kind == "npc":
            if not target:
                say(f"A new page on the NPC list: {fields.get('name', name)}")
            else:
                npc = self.npc(target)
                sessions = len({x.get("session") for x in npc.get("seen", [])})
                stars = sum(target in ids for who, ids in self._marks().items() if who != IMPORTANT)
                facts = [f"met in {sessions} session{'s' * (sessions != 1)}"] if sessions else []
                if stars:
                    facts.append(f"starred by {stars} {'person' if stars == 1 else 'people'}")
                if target in self.important():
                    facts.append("marked important, so on everyone's Home")
                say(f"{name}'s page" + (f" ({', '.join(facts)})" if facts else ""))
                if "name" in fields and _norm(fields["name"]) != _norm(npc["name"]):
                    say(f"Renames {npc['name']} to {fields['name']} everywhere on the site. "
                        f"“{npc['name']}” stays as another spelling, so the chats and the transcripts still find them")
                    if self.glossary is not None and _norm(npc["name"]) in {_norm(n) for n in self.glossary.current.names}:
                        say(f"The glossary calls them {npc['name']}: it will call them {fields['name']} too, "
                            f"and keep “{npc['name']}” under Other spellings")
            if "aliases" in fields:
                before, after = split_aliases(now.get("aliases", "")), split_aliases(fields["aliases"])
                added = [a for a in after if _norm(a) not in {_norm(x) for x in before}]
                dropped = [a for a in before if _norm(a) not in {_norm(x) for x in after}]
                if added:
                    say(f"The chats and the search also find them as {_quoted(added)}")
                if dropped:
                    say(f"They stop finding them as {_quoted(dropped)}, and reading the sessions again "
                        "won't link those spellings to this page", warn=True)
        else:
            if not target:
                topic = fields.get("topic") or "Other"
                say("A new place on the Places page" if topic == "Place" else f"A new note in Lore notes, under {topic}")
            elif now.get("topic") == "Place":
                say(f"The place “{now.get('title', name)}” on the Places page")
            else:
                say(f"The note “{now.get('title', name)}” in Lore notes")
                if "topic" in fields:
                    say(f"Moves it from {now.get('topic') or 'Other'} to {fields['topic'] or 'Other'}")

        for k in fields:
            if not fields[k] and now.get(k):
                say(f"Takes “{labels[k]}” off the page", warn=True)
        say(f"What both chats answer about {name}: they read the new text as soon as it's accepted")

        stale = [k for k in fields if s["before"].get(k, "") != now.get(k, "")]
        if stale and target:
            say(f"{parts(stale)} changed after this was sent. “Before” shows the text as it is now, "
                "so check this doesn't undo that change", warn=True)

        if others is None:
            return out
        clashing = self.overlaps(s, others)
        for o in clashing:
            when = o["created"][:10]
            if target:
                say(f"{o['by'] or 'Someone'} also suggests a change to {parts([k for k in o['fields'] if k in fields])} "
                    f"({when}). Accepting one makes the other's “Before” out of date: merge them instead", warn=True)
            else:
                say(f"{o['by'] or 'Someone'} also suggests adding {name} ({when}): merge them, or accept one "
                    "and decline the other", warn=True)
        for o in others:
            if (target and o["target"] == target and o["status"] == "pending" and o["kind"] == kind
                    and o["id"] != s["id"] and o not in clashing):
                say(f"{o['by'] or 'Someone'} has another suggestion waiting about {name} ({o['created'][:10]}), "
                    "about other parts")
        return out

    def decline(self, suggestion_id: str, by: str, reply: str = "") -> dict:
        with self._lock:
            items, s = self._locate(suggestion_id)
            if s["status"] != "pending":
                raise ValueError(f"already {s['status']}")
            s.update(status="declined", decided_by=by, decided=time.strftime("%Y-%m-%d %H:%M"),
                     reply=" ".join(reply.split())[:500], seen=False)
            self._save_suggestions(items)
            return s

    def withdraw(self, suggestion_id: str, by: str) -> dict:
        """Someone takes back a suggestion of theirs that's still waiting."""
        with self._lock:
            items, s = self._locate(suggestion_id)
            if s["by"].lower() != by.lower():
                raise PermissionError("only who wrote it can take it back")
            if s["status"] != "pending":
                raise ValueError(f"already {s['status']}")
            items.remove(s)
            self._save_suggestions(items)
            return s

    def mark_seen(self, by: str) -> int:
        """Their decided suggestions have been read; returns how many were new."""
        with self._lock:
            items = self.suggestions()
            new = [s for s in items if s["by"].lower() == by.lower() and s["status"] != "pending" and not s.get("seen")]
            for s in new:
                s["seen"] = True
            if new:
                self._save_suggestions(items)
            return len(new)

    def counts(self, who: str) -> dict:
        items = self.suggestions()
        mine = [s for s in items if s["by"].lower() == who.lower()]
        return {"pending": sum(s["status"] == "pending" for s in items),
                "mine_pending": sum(s["status"] == "pending" for s in mine),
                "news": sum(s["status"] != "pending" and not s.get("seen") for s in mine)}

    # -- finding NPCs in the sessions -----------------------------------------

    def forget_session(self, session_id: str) -> None:
        """Before a session is read again: its moments go; NPCs only it had, that nobody edited, too."""
        with self._lock:
            for npc in self.npcs():
                if not any(s.get("session") == session_id for s in npc.get("seen", [])):
                    continue
                gone = self.only_found_in(npc, session_id)
                npc = self.npc(npc["id"])
                npc["seen"] = [s for s in npc["seen"] if s.get("session") != session_id]
                if gone:
                    self._path("npcs", npc["id"]).unlink()
                    self._drop_marks(npc["id"])
                else:
                    self._save_npc(npc)

    def only_found_in(self, page: dict, session_id: str) -> bool:
        """Whether an NPC, place or item is there only because a reading of this session found it: nobody edited,
        ranked or starred it, or said how an item was come by, and no other session has it."""
        if not page.get("found") or any(s.get("session") != session_id for s in page.get("seen", [])):
            return False
        touched = page.get("edited_by") or page.get("rank_by") or page.get("got_by")
        return not touched and page.get("id") not in {i for ids in self._marks().values() for i in ids}

    def add_sighting(self, raw: dict, session: dict, batch: list[dict]) -> str | None:
        """One NPC the LLM found in a batch: a new page, or one more moment on theirs. Returns "new"/"seen"."""
        name = " ".join(str(raw.get("name", "")).split())[:80]
        spelled = " ".join(str(raw.get("spelled", "")).split())[:80]
        if not name:
            return None
        party_names = {_norm(t) for c in self.party.characters for t in c.terms}
        if {_norm(name), _norm(spelled)} & party_names:
            return None                      # a player character or a companion
        said = {_norm(name), _norm(spelled)} - {""}
        if _taken_off(self.not_npcs(), said, self.npcs()):
            return None                      # someone said it isn't an NPC
        moment = _moment(raw, session, batch) | {"who": " ".join(str(raw.get("who", "")).split())[:600]}
        with self._lock:
            npc_id = self.find_npc(name, spelled)
            if npc_id is None:
                npc_id = self._new_id("npcs", name)
                self._save_npc({"npc": npc_id, "id": npc_id, "name": name,
                                "aliases": split_aliases([spelled]) if spelled and _norm(spelled) != _norm(name) else [],
                                "summary": moment["who"], "details": "", "seen": [moment], "found": True,
                                "added": _today()})
                return "new"
            npc = self.npc(npc_id)
            if spelled and _norm(spelled) not in _names(npc) | _wrong(npc):
                npc["aliases"] = split_aliases([*npc.get("aliases", []), spelled])
            if not npc.get("summary"):
                npc["summary"] = moment["who"]
            npc["seen"] = sorted([*npc.get("seen", []), moment], key=self._order())
            self._save_npc(npc)
            return "seen"

    def forget_places(self, session_id: str, topic: str = "Place") -> None:
        """Before a session is read again for places (or items): its moments go; those only it had, that
        nobody edited, too."""
        with self._lock:
            for place in (self.places() if topic == "Place" else self.items()):
                if not any(s.get("session") == session_id for s in place.get("seen", [])):
                    continue
                gone = self.only_found_in(place, session_id)
                place["seen"] = [s for s in place["seen"] if s.get("session") != session_id]
                if gone:
                    self._path("notes", place["note"]).unlink()
                else:
                    _write_json(self._path("notes", place["note"]), place)

    def add_place(self, raw: dict, session: dict, batch: list[dict]) -> str | None:
        """One place the LLM found in a batch: a new place, or one more moment on its card. Returns "new"/"seen"."""
        name = " ".join(str(raw.get("name", "")).split())[:80]
        spelled = " ".join(str(raw.get("spelled", "")).split())[:80]
        if not name:
            return None
        said = {_norm(name), _norm(spelled)} - {""}
        if said & {_norm(t) for c in self.party.characters for t in c.terms}:
            return None                      # one of the party, not a place
        if _taken_off(self.not_places(), said, self.places()):
            return None                      # someone said it isn't a place
        moment = _moment(raw, session, batch) | {"been": str(raw.get("been", "")).strip().lower() in ("yes", "true")}
        about = " ".join(str(raw.get("about", "")).split())[:600]
        kind = " ".join(str(raw.get("kind", "")).split())[:40].lower()
        with self._lock:
            note_id = self.find_place(name, spelled)
            if note_id is None:
                note_id = self._new_id("notes", name)
                _write_json(self._path("notes", note_id), {
                    "note": note_id, "topic": "Place", "title": name, "text": about or moment["what"],
                    "aliases": [spelled] if spelled and _norm(spelled) != _norm(name) else [], "kind": kind,
                    "seen": [moment], "found": True, "by": "", "added": _today()})
                return "new"
            place = self.note(note_id)
            if spelled and _norm(spelled) not in _names(place):
                place["aliases"] = split_aliases([*place.get("aliases", []), spelled])
            place["text"] = place.get("text") or about
            place["kind"] = place.get("kind") or kind
            place["seen"] = sorted([*place.get("seen", []), moment], key=self._order())
            _write_json(self._path("notes", note_id), place)
            return "seen"

    def add_item(self, raw: dict, session: dict, batch: list[dict]) -> str | None:
        """One item the LLM found in a batch: a new item, or one more moment on its card. Returns "new"/"seen"."""
        name = " ".join(str(raw.get("name", "")).split())[:80]
        spelled = " ".join(str(raw.get("spelled", "")).split())[:80]
        if not name or raw.get("portable") is False:
            return None                      # a creature, furniture, part of a room: nothing anyone carries
        said = {_norm(name), _norm(spelled)} - {""}
        if said & {_norm(t) for c in self.party.characters for t in c.terms}:
            return None                      # one of the party, not an item
        if _taken_off(self.not_items(), said, self.items()):
            return None                      # someone said it isn't an item
        got = str(raw.get("got", "")).strip().lower()
        moment = _moment(raw, session, batch) | {"holder": " ".join(str(raw.get("holder", "")).split())[:80],
                                                 "got": got if got in GOT else ""}
        about = " ".join(str(raw.get("about", "")).split())[:600]
        kind = " ".join(str(raw.get("kind", "")).split())[:40].lower()
        with self._lock:
            note_id = self.find_item(name, spelled)
            if note_id is None:
                note_id = self._new_id("notes", name)
                _write_json(self._path("notes", note_id), {
                    "note": note_id, "topic": "Item", "title": name, "text": about or moment["what"],
                    "aliases": [spelled] if spelled and _norm(spelled) != _norm(name) else [], "kind": kind,
                    "got": moment["got"], "seen": [moment], "found": True, "by": "", "added": _today()})
                return "new"
            item = self.note(note_id)
            item["got"] = item.get("got") or moment["got"]      # the first time it's said; a person's word stays
            if spelled and _norm(spelled) not in _names(item):
                item["aliases"] = split_aliases([*item.get("aliases", []), spelled])
            item["text"] = item.get("text") or about
            item["kind"] = item.get("kind") or kind
            item["seen"] = sorted([*item.get("seen", []), moment], key=self._order())
            _write_json(self._path("notes", note_id), item)
            return "seen"

    def add_link(self, raw: dict, session: dict, batch) -> str | None:
        """One link the LLM found in a batch, between two things already known. Returns "new"/"seen"."""
        return self.links.add_found(raw, _moment(raw, session, batch))

    def sessions_read(self, what: str = "npcs") -> list[dict]:
        """Every session read for NPCs (or places), with how far that has got: its transcript (path None
        for a session with only notes) and how many notes it has."""
        out = []
        for s in self.reading_sessions():
            found = _read_json(self.dir / FOUND[what] / f"{s['id']}.json")
            out.append({"id": s["id"], "title": s["title"], "date": s["date"], "notes": len(s["notes"]),
                        "path": self.config.path(self.config.sources.transcripts) / s["id"] / "transcript.json"
                        if s["recording"] else None,
                        "done": found.get("batches_done", 0), "total": found.get("batches_total", 0),
                        "batch_words": found.get("batch_words"), "sha": found.get("transcript_sha256"),
                        "extracted": found.get("extracted"), "model": found.get("model"),
                        "missed": found.get("missed", [])})
        return out


def _moment(raw: dict, session: dict, batch) -> dict:
    """One moment someone or somewhere comes up: when (none in the notes), what happens, how it looks."""
    line = lambda key, limit: " ".join(str(raw.get(key, "")).split())[:limit]   # noqa: E731
    if isinstance(batch, dict):          # the session's notes: no time to it
        when, quote = {"at": None, "clock": "", "notes": batch["note"]}, line("quote", 400)
    else:                                # the time and the words are the transcript's (reading.py)
        said = evidence(raw, batch, 400)
        when, quote = {"at": said["at"], "clock": fmt_clock(said["at"])}, said["quote"]
        if not said["sure"]:
            when["unsure"] = True
    return {"session": session["id"], "session_title": session["title"], **when,
            "what": line("what", 600), "quote": quote, "looks": line("looks", 800),
            "detail": _detail(raw.get("detail"))}


def plan_npc_search(lore: Lore, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Which sessions need reading for NPCs, and how many LLM calls each will take."""
    return plan_search(lore, "npcs", session_ids, redo)


def plan_place_search(lore: Lore, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Which sessions need reading for places, and how many LLM calls each will take."""
    return plan_search(lore, "places", session_ids, redo)


def reading_hash(session: dict, path: Path | None, hashed: Callable[[Path], str] = file_hash) -> str:
    """What a session is read from, as one hash: its transcript's, changed when its notes are added or change.
    `hashed`: how to get the transcript's own hash (the site keeps them)."""
    sha = hashed(path) if path else ""
    if session["notes"]:
        sha = hashlib.sha256((sha + "".join(n["path"] + "\n" + n["text"] for n in session["notes"])).encode()).hexdigest()
    return sha


def plan_item_search(lore: Lore, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Which sessions need reading for items, and how many LLM calls each will take."""
    return plan_search(lore, "items", session_ids, redo)


def plan_search(lore: Lore, what: str, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Each session to read, with its parts (a batch of transcript lines, or a piece of its notes, as a
    dict {note, text}) and which of them are left ("todo"; plan_reading has the rest)."""
    words = lore.config.lore.session_words
    full = {s["id"]: s for s in lore.reading_sessions()}
    plan = []
    for s in lore.sessions_read(what):
        if session_ids and s["id"] not in session_ids:
            continue
        notes, lines = note_pieces(full[s["id"]]["notes"], words), batches(full[s["id"]]["segments"], words)
        # the days: the transcript or the notes, not both, which tell of the same nights
        parts = (lines or notes) if what == "days" else notes + lines
        if not parts:
            continue
        sha = reading_hash(full[s["id"]], s["path"])
        found = {"transcript_sha256": s["sha"], "batch_words": s["batch_words"], "batches_done": s["done"],
                 "batches_total": s["total"], "missed": s.get("missed", [])}
        left = plan_reading(found, _read_json(redo_path(lore.dir / FOUND[what] / f"{s['id']}.json")), sha, words,
                            len(parts), redo)
        if left:
            plan.append({"session": full[s["id"]], "sha": sha, "batches": parts} | left)
    return plan


VERDICTS = ("supported", "contradicted", "not found")


def check_suggestion(engine, suggestion_id: str) -> dict:
    """
    What the session transcripts say about a waiting suggestion, by the language
    model: each claim in it supported, contradicted or not found, with the moment.
    Kept on the suggestion, so it isn't asked again. LLMUnavailable when no model
    can answer; ValueError with nothing to check against.
    """
    lore: Lore = engine.lore
    s = next((x for x in lore.suggestions() if x["id"] == suggestion_id and x["status"] == "pending"), None)
    if s is None:
        raise KeyError(suggestion_id)
    labels = FIELDS[s["kind"]]
    texts = [(labels[k], v) for k, v in s["fields"].items() if v and k not in ("aliases", "topic")]
    if not texts:
        raise ValueError("there is nothing in it to check")
    index = engine.index
    sessions = [d for d, info in index.docs.items() if info["kind"] == "transcript"]
    if not sessions:
        raise ValueError("no session transcripts are indexed yet")
    retriever = engine.retriever(focus=sessions)
    found, seen = [], set()
    for _label, text in texts:
        for hit in retriever.search(f"{s['target_name']} {text}"[:600], k=6, scope="story"):
            p = hit.passage
            if p.kind == "transcript" and p.id not in seen:
                seen.add(p.id)
                found.append(p)
    found = found[:14]
    where = lambda p: f"{p.title}, {p.location or fmt_clock(p.start_s or 0)}"   # noqa: E731
    what = {"character": "the player character", "npc": "the NPC", "note": "the lore note"}[s["kind"]]
    if found:
        raw = engine.llm.complete(engine._system(prompts.CHECK_SYSTEM),
                                  prompts.check_prompt(f"{what} {s['target_name']}".strip(), texts,
                                                       [(where(p), p.text) for p in found]),
                                  schema=prompts.CHECK_SCHEMA, temperature=0.1)
        try:
            data = json.loads(raw)
            claims = [c for c in data.get("claims", []) if isinstance(c, dict)]
        except (json.JSONDecodeError, AttributeError) as exc:
            raise LLMUnavailable("its answer couldn't be read") from exc
    else:
        data, claims = {"summary": "Nothing in the sessions comes close to it, so none of it can be checked there."}, []
    out = []
    for c in claims[:12]:
        n = int(re.sub(r"\D", "", str(c.get("source", ""))) or 0)
        p = found[n - 1] if 1 <= n <= len(found) else None
        verdict = str(c.get("verdict", "")).strip().lower()
        out.append({"claim": str(c.get("claim", ""))[:300], "verdict": verdict if verdict in VERDICTS else "not found",
                    "why": str(c.get("why", ""))[:400],
                    "moment": {"session": PurePosixPath(p.doc_id).parent.name, "title": p.title, "at": p.start_s or 0,
                               "where": where(p)} if p else None})
    result = {"summary": " ".join(str(data.get("summary", "")).split())[:600], "claims": out,
              "model": (getattr(engine.llm, "last_used", None) or engine.llm.describe()) if found else "",
              "when": time.strftime("%Y-%m-%d %H:%M"), "fields": s["fields"]}
    with lore._lock:
        items, kept = lore._locate(suggestion_id)
        kept["check"] = result
        lore._save_suggestions(items)
    return result


def draft_merge(engine, suggestion_id: str, other_id: str = "") -> dict:
    """
    One text made of two waiting suggestions that change the same thing (or of
    one, and the change made on the site after it was sent), written by the
    language model for a reviewer to check before accepting it. Nothing is saved.
    LLMUnavailable when no model can answer.
    """
    lore: Lore = engine.lore
    items = lore.suggestions()
    s = next((x for x in items if x["id"] == suggestion_id and x["status"] == "pending"), None)
    if s is None:
        raise KeyError(suggestion_id)
    now = lore.current(s["kind"], s["target"])
    group = [s]
    if other_id:
        other = next((o for o in lore.overlaps(s, items) if o["id"] == other_id), None)
        if other is None:
            raise ValueError("that suggestion can't be merged with this one")
        group = sorted([s, other], key=lambda x: x["created"])
    elif all(s["before"].get(k, "") == now.get(k, "") for k in s["fields"]):
        raise ValueError("nothing changed since it was sent: there is nothing to merge")
    labels = FIELDS[s["kind"]]
    keys = [k for k in labels if any(k in g["fields"] for g in group)]
    parts = [{"field": k, "label": labels[k], "now": now.get(k, ""),
              "versions": [{"who": g["by"] or "someone", "started_from": g["before"].get(k, ""), "text": g["fields"][k]}
                           for g in group if k in g["fields"]]} for k in keys]
    # only what two people changed, or what changed since, needs the model; the rest stays as written
    parts = [p for p in parts if len(p["versions"]) > 1 or p["versions"][0]["started_from"] != p["now"]]
    what = {"character": "the player character", "npc": "the NPC", "note": "the lore note"}[s["kind"]]
    raw = engine.llm.complete(engine._system(prompts.MERGE_SYSTEM),
                              prompts.merge_prompt(f"{what} {s['target_name']}".strip(), parts),
                              schema=prompts.MERGE_SCHEMA, temperature=0.1)
    try:
        data = json.loads(raw)
        got = {str(f.get("field")): str(f.get("text", "")) for f in data.get("fields", []) if isinstance(f, dict)}
    except (json.JSONDecodeError, AttributeError) as exc:
        raise LLMUnavailable("its answer couldn't be read") from exc
    latest = {k: [g["fields"][k] for g in group if k in g["fields"]][-1] for k in keys}
    return {"fields": {k: got[k].strip()[:SHORT.get(k, LONG)] if k in got else latest[k] for k in keys},
            "note": " ".join(str(data.get("note", "")).split())[:600],
            "model": getattr(engine.llm, "last_used", None) or engine.llm.describe(), "with": other_id}


def find_npcs(engine, session_ids: list[str] | None = None, redo: bool = False,
              progress: Callable[[dict], None] = lambda _: None) -> dict:
    """
    Ask the LLM for the NPCs in each session not read yet (or changed since), a
    batch of lines per call, saving as it goes: a run cut short by the daily quota
    carries on where it stopped. What people wrote about an NPC is kept when a
    session is read again.
    """
    return _find_in_sessions(engine, "npcs", session_ids, redo, progress)


def find_places(engine, session_ids: list[str] | None = None, redo: bool = False,
                progress: Callable[[dict], None] = lambda _: None) -> dict:
    """
    The same for the places the party goes to or hears of: each a place on the
    Places page, with the moments it comes up. What people wrote about a place,
    or wrote by hand, is kept when a session is read again.
    """
    return _find_in_sessions(engine, "places", session_ids, redo, progress)


def plan_link_search(lore: Lore, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Which sessions need reading for links, and how many LLM calls each will take."""
    return plan_search(lore, "links", session_ids, redo)


def find_links(engine, session_ids: list[str] | None = None, redo: bool = False,
               progress: Callable[[dict], None] = lambda _: None) -> dict:
    """
    The same for the links between the party, the NPCs, the places and the items
    already found: read last, so the things they join are there. Links someone
    kept, changed or added stay when a session is read again; those taken off
    don't come back.
    """
    return _find_in_sessions(engine, "links", session_ids, redo, progress)


def plan_day_search(lore: Lore, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Which sessions need reading for the days, and how many LLM calls each will take."""
    return plan_search(lore, "days", session_ids, redo)


def find_days(engine, session_ids: list[str] | None = None, redo: bool = False,
              progress: Callable[[dict], None] = lambda _: None) -> dict:
    """
    The same for the days the story moves on (days.py): each night slept, next morning or skip
    ahead, with its moment. A count the DM set by hand stays when a session is read again.
    """
    return _find_in_sessions(engine, "days", session_ids, redo, progress)


def find_items(engine, session_ids: list[str] | None = None, redo: bool = False,
               progress: Callable[[dict], None] = lambda _: None) -> dict:
    """
    The same for the items the party finds, buys, is given, uses or loses: each an item on the
    Items page, with how it looks, who has it, and the moments it comes up. What people wrote
    about an item, or wrote by hand, is kept when a session is read again.
    """
    return _find_in_sessions(engine, "items", session_ids, redo, progress)


def _find_in_sessions(engine, what: str, session_ids, redo, progress) -> dict:
    lore: Lore = engine.lore
    system = engine._system({"npcs": prompts.SESSION_NPCS_SYSTEM, "places": prompts.SESSION_PLACES_SYSTEM,
                             "items": prompts.SESSION_ITEMS_SYSTEM, "links": prompts.SESSION_LINKS_SYSTEM,
                             "days": prompts.SESSION_DAYS_SYSTEM}[what])
    schema = {"npcs": prompts.SESSION_NPCS_SCHEMA, "places": prompts.SESSION_PLACES_SCHEMA,
              "items": prompts.SESSION_ITEMS_SCHEMA, "links": prompts.SESSION_LINKS_SCHEMA,
              "days": prompts.SESSION_DAYS_SCHEMA}[what]
    add = {"npcs": lore.add_sighting, "places": lore.add_place, "items": lore.add_item, "links": lore.add_link,
           "days": lore.days.add}[what]
    forget = {"npcs": lore.forget_session, "links": lore.links.forget_session, "days": lore.days.forget_session}.get(
        what, lambda session_id: lore.forget_places(session_id, FOUND_TOPIC[what]))
    try:   # a name the glossary lists as another spelling becomes the one to use
        listed = {_norm(v): g[0] for g in engine.glossary.current.spellings for v in g[1:]}
    except (OSError, ValueError):
        listed = {}
    plan = plan_search(lore, what, session_ids, redo)
    status = {"sessions": len(plan), "session_n": 0, "calls": sum(len(p["todo"]) for p in plan),
              "calls_done": 0, "found": 0, "new": 0, "session": "", "error": None, "missed": ""}
    unread: list[tuple[str, int]] = []

    def ask(prompt: str) -> str:
        nonlocal llm
        if what == "days":      # where a day ends takes judgment: the stronger story models, a few calls a session
            try:
                raw = engine.story_llm.complete(system, prompt, schema=schema, temperature=0.1)
                llm = engine.story_llm
                return raw
            except LLMUnavailable:
                pass
        llm = engine.llm
        return llm.complete(system, prompt, schema=schema, temperature=0.1)

    def spelled(item: dict) -> dict:
        name = _norm(str(item.get("name") or ""))
        return item | {"name": listed[name], "spelled": item.get("spelled") or item["name"]} if name in listed else item

    for p in plan:
        session, path, total = p["session"], lore.dir / FOUND[what] / f"{p['session']['id']}.json", len(p["batches"])
        status.update(session_n=status["session_n"] + 1, session=session["title"])
        done, missed, parts, llm = p["start"], set(p["missed"]), dict(p["parts"]), engine.llm
        if not p["start"] and not p["replaces"]:
            forget(session["id"])

        def save(to: Path, **more) -> None:
            _write_json(to, {
                "session": session["id"], "transcript_sha256": p["sha"],
                "batch_words": engine.config.lore.session_words, "batches_done": done, "batches_total": total,
                "missed": sorted(missed), "model": getattr(llm, "last_used", None) or llm.describe(),
                "extracted": time.strftime("%Y-%m-%d %H:%M")} | more)

        def take(items: list[dict], batch, count: bool = True) -> None:
            for item in items:
                got = add(spelled(item), session, batch)
                status["found"] += bool(got) and count
                status["new"] += got == "new"

        for b in p["todo"]:
            progress(status | {"batch": b + 1, "batches": total})
            batch = p["batches"][b]            # a piece of the session's notes, or a batch of its lines
            prompt = _finding_prompt(lore, what, session, batch, p, parts)
            try:
                items = ask_twice(lambda: ask(prompt), what)
            except LLMUnavailable as exc:
                status["error"] = f"stopped: no language model could answer ({exc}). Run it again to carry on."
                status["missed"] = missed_note(unread) if unread else ""
                return status
            if items is None:
                missed.add(b)
                unread.append((session["title"], b + 1))
            else:
                missed.discard(b)
                done += 1
            status["calls_done"] += 1
            if p["replaces"]:                  # read again: what was found before stays until every part is in
                if items is not None:
                    parts[str(b)] = items
                    status["found"] += len(items)
                save(redo_path(path), parts=parts)
            else:
                take(items or [], batch)
                save(path)
        if p["replaces"] and whole(parts, total, p["missed"]):
            with lore._lock:
                forget(session["id"])
                for b in sorted(int(b) for b in parts):
                    take(parts[str(b)], p["batches"][b], count=False)
                save(path)
                redo_path(path).unlink(missing_ok=True)
    status["missed"] = missed_note(unread) if unread else ""
    progress(status | {"batch": 0, "batches": 0})
    return status


def _finding_prompt(lore: Lore, what: str, session: dict, batch, p: dict, parts: dict) -> str:
    """What the finders ask of one part: what is known already, then the part. While a session is read again,
    what only its old reading had isn't "known" (a name it got wrong would be found again), and what the new
    one found in its other parts is."""
    text = batch if isinstance(batch, dict) else numbered_lines(batch)
    with_also = lambda name, also: name + (f" ({', '.join(also)})" if also else "")   # noqa: E731
    if what == "days":
        moments = lore.days.moments(session["id"])
        if p["replaces"]:
            moments = [m for b in sorted(int(b) for b in parts) for raw in parts[str(b)]
                       if (m := lore.days.moment(raw, session, p["batches"][b]))]
        return prompts.day_prompt(text, [f"[{m['clock']}] {m['what']}" if m.get("clock") else m["what"] for m in moments],
                                  before=lore.last_night_before(session["id"]) if batch is p["batches"][0] else "")
    if what == "links":
        return prompts.link_prompt({
            "party": [with_also(c.name, [t for t in c.terms if t != c.name]) for c in lore.party.characters],
            "npcs": [with_also(n["name"], n.get("aliases", [])) for n in lore.npcs()],
            "places": [with_also(n["title"], n.get("aliases", [])) for n in lore.places()],
            "items": [with_also(n["title"], n.get("aliases", [])) for n in lore.items()]}, text)
    pages = {"npcs": lore.npcs, "places": lore.places, "items": lore.items}[what]()
    if p["replaces"]:
        pages = [n for n in pages if not lore.only_found_in(n, session["id"])]
    known = {_norm(n.get("name") or n["title"]): with_also(n.get("name") or n["title"], n.get("aliases", [])) for n in pages}
    for b in sorted(int(b) for b in parts):
        for raw in parts[str(b)]:
            if name := " ".join(str(raw.get("name", "")).split())[:80]:
                known.setdefault(_norm(name), with_also(name, [raw["spelled"]] if raw.get("spelled") else []))
    ask = {"npcs": prompts.npc_prompt, "places": prompts.place_prompt, "items": prompts.item_prompt}[what]
    return ask(list(known.values()), text)
