"""
The party's characters: the roster in config/party.toml, and what the lore
site shows on each character's page -- their sheet, how much they spoke in
each session, and where the others mention them.

The roster also helps the archive: questions that name a character search
for all of their spellings (Raddis finds the transcript lines saying رادش),
and the LLM is told who is who.
"""

from __future__ import annotations

import json
import re
import threading
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from ..sessions import (notes_session, read_info, session_date, session_name, session_number, session_time,
                        session_title, started)
from ..transcription.filters import normalize_arabic
from .art import Art
from .config import RagConfig
from .documents import DOCUMENT_TYPES, SourceFile, fmt_clock, read_sections

ROLES = ("main", "companion")


def image_version(path: Path) -> str:
    """Changes whenever the file does; goes into image URLs so browsers can keep a copy."""
    st = path.stat()
    return format(st.st_mtime_ns ^ st.st_size, "x")


PORTRAIT_TYPES = (".png", ".jpg", ".jpeg", ".webp")
# A full-body picture may move: an animated GIF or WebP, or a short video.
VIDEO_TYPES = (".mp4", ".webm")
PICTURE_TYPES = (*PORTRAIT_TYPES, ".gif", *VIDEO_TYPES)
VOICE_TYPES = (".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac")
MAX_MENTIONS_PER_SESSION = 120


def pick_picture(folder: Path | None, still: bool = False, skip: Path | None = None) -> Path | None:
    """
    A folder's big picture: full.* (a video before a still, so a moving one can
    sit next to the old picture), or else any video or GIF, or else its one
    picture besides `skip` (the portrait). `still` leaves out videos and GIFs.
    """
    if folder is None or not folder.is_dir():
        return None
    types = PORTRAIT_TYPES if still else PICTURE_TYPES
    pictures = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in types and p != skip),
                      key=lambda p: (p.suffix.lower() not in VIDEO_TYPES, p.suffix.lower() != ".gif", p.name))
    named = next((p for p in pictures if p.stem.lower() == "full"), None)
    moving = next((p for p in pictures if p.suffix.lower() in (*VIDEO_TYPES, ".gif")), None)
    stills = [p for p in pictures if p.suffix.lower() in PORTRAIT_TYPES]
    return named or moving or (stills[0] if len(stills) == 1 else None)


def pick_voice(folder: Path | None) -> Path | None:
    """A folder's voice.*: what is said when someone signs in."""
    if folder is None or not folder.is_dir():
        return None
    return next((p for p in sorted(folder.iterdir())
                 if p.is_file() and p.stem.lower() == "voice" and p.suffix.lower() in VOICE_TYPES), None)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "character"


@dataclass
class Character:
    name: str
    role: str = "main"
    full_name: str = ""
    player: str = ""
    title: str = ""
    summary: str = ""
    sheet: str = ""
    portrait: str = ""
    full: str = ""            # a full-body picture; default assets/<character>/full.*
    aliases: list[str] = field(default_factory=list)
    banner_x: float | None = None   # where they stand in the party picture: percent from its left
    banner_y: float = 50.0          # and from its top
    id: str = ""

    @property
    def terms(self) -> list[str]:
        """Every way the character is written, longest first."""
        seen, out = set(), []
        for t in [self.full_name, self.name, *self.aliases]:
            t = t.strip()
            if t and t.lower() not in seen:
                seen.add(t.lower())
                out.append(t)
        return sorted(out, key=len, reverse=True)


def load_roster(path: Path | None) -> list[Character]:
    if path is None or not path.exists():
        return []
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    known = {f.name for f in fields(Character)} - {"id"}
    characters: list[Character] = []
    for n, entry in enumerate(data.get("character", []), start=1):
        unknown = set(entry) - known
        if unknown:
            raise ValueError(f"{path.name}: character {n}: unknown setting(s) {', '.join(sorted(unknown))}")
        if not str(entry.get("name", "")).strip():
            raise ValueError(f"{path.name}: character {n} has no name")
        ch = Character(**entry)
        if ch.role not in ROLES:
            raise ValueError(f"{path.name}: {ch.name}: role must be one of {', '.join(ROLES)}")
        ch.id = slug(ch.name)
        if any(c.id == ch.id for c in characters):
            raise ValueError(f"{path.name}: two characters are called {ch.name}")
        characters.append(ch)
    return characters


_AR = "ء-ي"
# Arabic glues words onto the front of a name: و / ف / ب / ل / ك, the article, يا.
_AR_PREFIX = rf"(?<![{_AR}])(?:[وفبلك]?ال|[وفبلك]|يا)?"


def add_spellings(query: str, groups) -> str:
    """Add the other spellings of any name the query uses; each group is one name's spellings."""
    text = normalize_arabic(query)
    extra = []
    for terms in groups:
        m = _matcher(terms)
        if m and m.search(text):
            # whole words here too: "Raddish" in the question doesn't make "Raddis" redundant
            extra += [t for t in terms if not _matcher([t]).search(text)]
    return f"{query} {' '.join(extra)}" if extra else query


def _matcher(terms: list[str]) -> re.Pattern | None:
    """
    Whole words: a Latin name between non-letters; an Arabic one with at most a
    prefix and nothing after it, so the nickname نوب finds "يا نوب" and "ونوب"
    but not نوبة (a watch shift) or جنوب (south).
    """
    parts = []
    for term in terms:
        t = re.escape(normalize_arabic(term))
        parts.append(rf"(?<![^\W\d_]){t}(?![^\W\d_])" if term.isascii() else rf"{_AR_PREFIX}{t}(?![{_AR}])")
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


def _count_names(sessions: list[dict], names: dict[str, list[str]]) -> dict[str, dict[str, int]]:
    """
    Every name in one pattern, so each line is read once: as _matcher, whole words, an
    Arabic one with its prefix. The longest spelling first, so "Lord Riven" wins over "Riven".
    """
    owner: dict[str, str] = {}
    for key, terms in names.items():
        for term in terms:
            t = normalize_arabic(term).lower()
            if len(t) > 2:
                owner.setdefault(t, key)
    latin = sorted((t for t in owner if t.isascii()), key=len, reverse=True)
    arabic = sorted((t for t in owner if not t.isascii()), key=len, reverse=True)
    parts = []
    if latin:
        parts.append(rf"(?<![^\W\d_])(?:{'|'.join(map(re.escape, latin))})(?![^\W\d_])")
    if arabic:
        parts.append(rf"{_AR_PREFIX}({'|'.join(map(re.escape, arabic))})(?![{_AR}])")
    if not parts:
        return {}
    pattern = re.compile("|".join(parts))
    out = {}
    for session in sessions:
        counts: dict[str, int] = {}
        for norm in session["norm"]:
            for key in {owner[m.group(1) if m.lastindex else m.group(0)] for m in pattern.finditer(norm.lower())}:
                counts[key] = counts.get(key, 0) + 1
        out[session["id"]] = counts
    return out


class Party:
    def __init__(self, config: RagConfig):
        self.config = config
        self.roster_path = config.path(config.party.roster)
        self.art = Art(config.root / "data" / "art")      # pictures and voices put up on the site
        self._roster: tuple[float, list[Character]] = (-1.0, [])
        self._files: dict[Path, tuple[float, object]] = {}
        # Scanning every session for a character takes a while, so results are
        # kept until a transcript (or the passage list) changes.
        self._sessions_cache: tuple[tuple, list[dict]] = ((), [])
        self._appearances: dict[tuple, list[dict]] = {}
        self._talked: tuple[tuple, dict[str, dict[str, int]]] = ((), {})
        self._documents: tuple[object, dict[tuple, list[dict]]] = (None, {})
        self._lock = threading.RLock()   # the start-up warm-up and page requests share these

    # -- roster -------------------------------------------------------------

    @property
    def characters(self) -> list[Character]:
        """The roster, re-read whenever the file changes."""
        path = self.roster_path
        mtime = path.stat().st_mtime if path and path.exists() else 0.0
        if mtime != self._roster[0]:
            self._roster = (mtime, load_roster(path))
        return self._roster[1]

    def get(self, character_id: str) -> Character | None:
        return next((c for c in self.characters if c.id == character_id), None)

    def describe(self, titles: dict[str, str] | None = None) -> str:
        """Who is who, for the LLM; `titles`: one-line titles the players wrote, over the roster's."""
        lines = []
        for role, label in (("main", "Player characters"), ("companion", "Companions")):
            people = []
            for c in self.characters:
                if c.role != role:
                    continue
                bits = [b for b in (c.full_name if c.full_name != c.name else "", (titles or {}).get(c.id) or c.title,
                                    f"played by {c.player}" if c.player else "") if b]
                other = [t for t in c.terms if t not in (c.name, c.full_name)]
                if other:
                    bits.append("also written " + ", ".join(other))
                people.append(c.name + (f" ({'; '.join(bits)})" if bits else ""))
            if people:
                lines.append(f"{label}: " + "; ".join(people) + ".")
        return "\n".join(lines)

    def expand_query(self, query: str) -> str:
        """Add a character's other spellings to a keyword search that names them."""
        return add_spellings(query, (c.terms for c in self.characters))

    # -- files --------------------------------------------------------------

    def _cached(self, path: Path, load):
        mtime = path.stat().st_mtime
        hit = self._files.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
        value = load(path)
        self._files[path] = (mtime, value)
        return value

    def asset_folder(self, c: Character) -> Path | None:
        """assets/<character>/: a folder named after them (any case, or one of their Latin aliases)."""
        assets = self.config.root / "assets"
        if not assets.is_dir():
            return None
        names = {slug(t) for t in c.terms if t.isascii()} | {c.id}
        return next((d for d in sorted(assets.iterdir()) if d.is_dir() and slug(d.name) in names), None)

    def portrait(self, c: Character) -> Path | None:
        """The `portrait` setting, or else assets/<character>/portrait.*, or else its first image."""
        if c.portrait:
            p = self.config.path(c.portrait)
            return p if p and p.is_file() else None
        folder = self.asset_folder(c)
        if folder is None:
            return None
        images = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in PORTRAIT_TYPES)
        return next((p for p in images if p.stem.lower() == "portrait"), images[0] if images else None)

    def full_picture(self, c: Character, still: bool = False, uploaded: bool = True) -> Path | None:
        """
        The picture chosen on their Picture and voice page, or else the `full`
        setting, or else the big picture in assets/<character>/ (pick_picture).
        """
        if uploaded and (up := self.art.chosen(c.id, "picture")):
            return None if still and up.suffix.lower() not in PORTRAIT_TYPES else up   # nothing still beside it
        if c.full:
            p = self.config.path(c.full)
            if p and p.is_file() and p.suffix.lower() in (PORTRAIT_TYPES if still else PICTURE_TYPES):
                return p
        return pick_picture(self.asset_folder(c), still, skip=self.portrait(c))

    def voice(self, c: Character, uploaded: bool = True) -> Path | None:
        """
        What they say when their player signs in: the voice chosen on their
        Picture and voice page, or else assets/<character>/voice.*.
        """
        return (uploaded and self.art.chosen(c.id, "voice")) or pick_voice(self.asset_folder(c))

    def sheet_path(self, c: Character) -> Path | None:
        """The `sheet` setting, or else a file in data/documents/characters named after them."""
        if c.sheet:
            p = self.config.path(c.sheet)
            return p if p and p.is_file() else None
        docs = self.config.path(self.config.sources.documents)
        folder = docs / "characters" if docs else None
        if folder is None or not folder.is_dir():
            return None
        names = {slug(t) for t in c.terms if t.isascii()} | {c.id}
        return next((p for p in sorted(folder.iterdir())
                     if p.is_file() and p.suffix.lower() in DOCUMENT_TYPES and slug(p.stem) in names), None)

    def sheet(self, c: Character) -> dict | None:
        path = self.sheet_path(c)
        if path is None:
            return None
        try:
            label = path.resolve().relative_to(self.config.root.resolve()).as_posix()
        except ValueError:
            label = path.name
        kind = DOCUMENT_TYPES.get(path.suffix.lower())
        if kind is None:
            return {"path": label, "error": f"{path.suffix} files can't be read"}

        def load(p: Path):
            return [{"heading": s.heading, "location": s.location, "text": s.text.strip()}
                    for s in read_sections(SourceFile(label, p, kind, p.stem))]
        try:
            with self._lock:
                sections = self._cached(path, load)
        except Exception as exc:  # noqa: BLE001 -- show the problem on the page instead of failing it
            return {"path": label, "error": f"{type(exc).__name__}: {exc}"}
        return {"path": label, "title": path.stem, "sections": sections}

    def _sessions(self) -> list[dict]:
        """Every session's lines, read once; read again only when a transcript changes."""
        folder = self.config.path(self.config.sources.transcripts)
        if folder is None or not folder.exists():
            return []
        paths = sorted(folder.glob("*/transcript.json"))
        stamp = tuple((p, p.stat().st_mtime_ns, (p.parent / "recording.json").stat().st_mtime_ns
                       if (p.parent / "recording.json").exists() else 0) for p in paths)
        if stamp == self._sessions_cache[0]:
            return self._sessions_cache[1]
        sessions = []
        for path in paths:
            data = json.loads(path.read_text(encoding="utf-8"))
            segments = [s for s in data.get("segments", []) if not s.get("dropped")]
            info = read_info(path.parent)
            sessions.append({"id": path.parent.name, "title": session_title(path.parent, info),
                             "number": session_number(info), "date": session_date(info),
                             "time": session_time(info), "name": session_name(info),
                             "start": info.get("Start time") or "", "order": started(path.parent, info), "segments": segments,
                             # normalized once here, not once per character per page view
                             "norm": [normalize_arabic(s.get("text", "")) for s in segments]})
        sessions.sort(key=lambda s: s["order"])
        self._sessions_cache = (stamp, sessions)
        self._appearances.clear()
        return sessions

    def sessions(self) -> list[dict]:
        """Every session: id, title, date and its spoken lines."""
        with self._lock:
            return self._sessions()

    def session_notes(self) -> list[dict]:
        """
        The notes in data/documents/sessions, each with the session its name says
        it is about ('Session 20.md' is session 20; a date in the name works too).
        """
        docs = self.config.path(self.config.sources.documents)
        folder = docs / "sessions" if docs else None
        if folder is None or not folder.is_dir():
            return []
        out = []
        for path in sorted(folder.iterdir()):
            kind = DOCUMENT_TYPES.get(path.suffix.lower())
            if not path.is_file() or kind is None:
                continue
            number, date = notes_session(path.stem)
            if number is None and not date:
                continue
            label = path.resolve().relative_to(self.config.root.resolve()).as_posix()

            def load(p: Path, label=label, kind=kind):
                return "\n\n".join(s.text.strip() for s in read_sections(SourceFile(label, p, kind, p.stem)) if s.text.strip())
            try:
                with self._lock:
                    text = self._cached(path, load)
            except Exception:  # noqa: BLE001 -- a file that can't be read just isn't shown as notes
                continue
            out.append({"path": label, "title": path.stem, "number": number, "date": date, "text": text})
        return out

    def talked_about(self, names: dict[str, list[str]]) -> dict[str, dict[str, int]]:
        """
        How many lines of each session name each of `names` ({key: its spellings}):
        {"v3owGZBtlLQA": {"npc:hareedy": 33, ...}}. Kept until a transcript or the names change.
        """
        with self._lock:
            sessions = self._sessions()
            key = (self._sessions_cache[0], tuple(sorted((k, tuple(v)) for k, v in names.items())))
            if self._talked[0] != key:
                self._talked = (key, _count_names(sessions, names))
            return self._talked[1]

    # -- what a page shows --------------------------------------------------

    def appearances(self, c: Character) -> list[dict]:
        """Per session: how much they spoke, and the lines where others name them."""
        with self._lock:
            sessions = self._sessions()
            key = tuple(c.terms)
            if key not in self._appearances:
                self._appearances[key] = self._scan(c, sessions)
            return self._appearances[key]

    def _scan(self, c: Character, sessions: list[dict]) -> list[dict]:
        match = _matcher(c.terms)
        own = {t.lower() for t in c.terms}   # speaker labels, e.g. "Vaylor" from before a rename
        out = []
        for session in sessions:
            spoken, seconds, mentions = 0, 0.0, []
            for seg, norm in zip(session["segments"], session["norm"]):
                speaker = seg.get("speaker", "")
                if speaker.lower() in own:
                    spoken += 1
                    seconds += max(0.0, float(seg["end_s"]) - float(seg["start_s"]))
                elif match and match.search(norm):
                    mentions.append({"start_s": float(seg["start_s"]), "clock": fmt_clock(float(seg["start_s"])),
                                     "speaker": speaker, "text": seg.get("text", "")})
            if spoken or mentions:
                out.append({"id": session["id"], "title": session["title"], "date": session["date"],
                            "spoken_lines": spoken, "spoken_minutes": round(seconds / 60, 1),
                            "mention_count": len(mentions), "mentions": mentions[:MAX_MENTIONS_PER_SESSION]})
        return out

    def in_documents(self, c: Character, passages) -> list[dict]:
        """Documents (not their own sheet, not transcripts) that name them."""
        with self._lock:
            if self._documents[0] is not passages:      # a re-index swaps in a new passage list
                self._documents = (passages, {})
            sheet = self.sheet_path(c)
            key = (tuple(c.terms), sheet)
            if key not in self._documents[1]:
                self._documents[1][key] = self._find_in_documents(c, passages, sheet)
            return self._documents[1][key]

    def _find_in_documents(self, c: Character, passages, sheet: Path | None) -> list[dict]:
        match = _matcher(c.terms)
        sheet_id = sheet.resolve().relative_to(self.config.root.resolve()).as_posix() \
            if sheet and sheet.resolve().is_relative_to(self.config.root.resolve()) else None
        own = f"/lore/characters/{c.id}.json"     # what the players wrote about them is on the page already
        docs: dict[str, dict] = {}
        for p in passages:
            # rulebooks name everyone sometime ("Kael"), and they aren't the party's documents
            if p.kind == "transcript" or p.collection == "rules" or p.doc_id == sheet_id or match is None \
                    or p.doc_id.endswith(own):
                continue
            text = normalize_arabic(p.text)
            m = match.search(text)
            if not m:
                continue
            doc = docs.setdefault(p.doc_id, {"path": p.doc_id, "title": p.title, "count": 0, "snippets": []})
            doc["count"] += 1
            if len(doc["snippets"]) < 3:
                a, b = max(0, m.start() - 140), min(len(text), m.end() + 180)
                doc["snippets"].append({"passage_id": p.id, "where": " · ".join(x for x in (p.heading, p.location) if x),
                                        "text": ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")})
        return sorted(docs.values(), key=lambda d: -d["count"])

    def warm(self, passages) -> None:
        """Read every transcript and sheet now, so the first page views are quick."""
        for c in self.characters:
            self.page(c, passages)

    def card(self, c: Character) -> dict:
        sessions = self.appearances(c)
        portrait, picture, voice = self.portrait(c), self.full_picture(c), self.voice(c)
        return {
            "id": c.id, "name": c.name, "full_name": c.full_name, "role": c.role, "player": c.player,
            "title": c.title, "summary": c.summary, "aliases": c.aliases,
            # The version changes with the file, so browsers may keep the image.
            "portrait": f"/api/party/{c.id}/portrait?v={image_version(portrait)}" if portrait else None,
            "picture": f"/api/party/{c.id}/picture?v={image_version(picture)}" if picture else None,
            "picture_video": bool(picture and picture.suffix.lower() in VIDEO_TYPES),
            "picture_still": f"/api/party/{c.id}/picture?still=1&v={image_version(still)}"
                             if (still := self.full_picture(c, still=True)) and still != picture else None,
            "voice": f"/api/party/{c.id}/voice?v={image_version(voice)}" if voice else None,
            "banner_at": [c.banner_x, c.banner_y] if c.banner_x is not None else None,
            "has_sheet": self.sheet_path(c) is not None,
            "sessions": len(sessions), "mentions": sum(s["mention_count"] for s in sessions),
            "spoken_lines": sum(s["spoken_lines"] for s in sessions),
        }

    def page(self, c: Character, passages) -> dict:
        return self.card(c) | {"sheet": self.sheet(c), "appearances": self.appearances(c),
                               "documents": self.in_documents(c, passages)}
