"""
The campaign glossary, config/glossary.txt. `scribe correct` sends it to Gemini
so names get spelled right; the archive uses it too:

- the answering model reads it as background, so it knows who an NPC is even
  when the passages found don't say, and
- its "## Other spellings" section lists names written more than one way, one
  name per line ("Hareedy / Haridy / هريدي"): a question using any of them
  also searches for the rest, as the roster's aliases do for the party, and
- the campaign's names in it (the first words of each line in sections like
  "## Campaign names") are how the players spell them: NPCs found under
  another spelling are renamed to match (`scribe npcs names`, or the site's
  Glossary page, where the DM and admins also add to it), and
- the other way round, an NPC renamed on the site renames them here too
  (rename_in_glossary), so the two never disagree for long, and
- a name with `sounds like "Val thor awk"` on its line is written that way
  for the voice clones, so they say it as the table does.

Lines starting with a single '#' are notes for whoever edits the file and are
left out; '## ' lines are section headings. The chats don't get the section of
misheard expressions either, and no more than MAX_CHARS in all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..files import swap_in
from ..transcription.filters import normalize_arabic
from .party import add_spellings

SPELLINGS_SECTION = "other spellings"
# Sections whose lines aren't campaign names: the party lives in config/party.toml
NOT_NAMES = ("player", "companion", "nickname", "game term", "expression", "spelling")
_DESCRIBES = {"the", "a", "an", "who", "that", "is", "from", "of"}
_WHOSE = ("his ", "her ", "their ", "its ")
_HEAD = re.compile(r"\s+--\s+|,\s|\s*\(|:\s")   # where the name ends: "Name -- ...", "Name, ...", "Name (..."
_SOUNDS = re.compile(r'\bsounds like "([^"]+)"', re.IGNORECASE)
MAX_CHARS = 16000  # what each question sends of it: some four pages. Anything past this is left out (left_out)


@dataclass
class Glossary:
    text: str = ""                                               # what the LLM reads
    spellings: list[list[str]] = field(default_factory=list)     # each: one name's spellings, the one to use first
    names: dict[str, str] = field(default_factory=dict)          # each campaign name -> its glossary line
    sounds: dict[str, str] = field(default_factory=dict)         # a name -> how to write it for a voice to say it
    left_out: int = 0                                            # lines at its end that didn't fit in `text`

    def expand(self, query: str) -> str:
        return add_spellings(query, self.spellings)

    def spoken(self, text: str) -> str:
        """The text as a voice clone should read it: each name with a "sounds like" written that way."""
        if not self.sounds:
            return text
        said = {name.lower(): sound for name, sound in self.sounds.items()}
        names = "|".join(re.escape(name) for name in sorted(self.sounds, key=len, reverse=True))
        return re.sub(rf"(?<!\w)(?:{names})(?!\w)", lambda m: said[m.group(0).lower()], text, flags=re.IGNORECASE)


def line_names(line: str) -> list[str]:
    """
    The name a glossary line starts with: "Valthoraak, the BBEG" -> Valthoraak,
    "Placcido (the Archmage ...)" -> Placcido, "Edgar and Otto, both ..." -> Edgar, Otto,
    "Elena the bartender from the cruiser bar" -> Elena, "his sons, Aurelias and Malachar"
    -> Aurelias, Malachar. A name also written in Arabic keeps its English letters.
    """
    s = line.strip().lstrip("-*• ").strip()
    head = _HEAD.split(s, maxsplit=1)[0].split("/")[0].strip()
    if head.lower().startswith(_WHOSE) and ", " in s:
        return line_names(s.split(", ", 1)[1])
    words = [w for w in head.split() if w.isascii()] or head.split()
    if len(words) > 4:
        words = words[:next((i for i, w in enumerate(words) if i and w.lower() in _DESCRIBES), len(words))]
    head = " ".join(words)
    both = re.split(r"\s+and\s+", head)
    names = both if len(both) > 1 and all(n[:1].isupper() for n in both) else [head]
    return [n for n in names if len(n) > 1]


def parse_glossary(raw: str) -> Glossary:
    kept: list[str] = []
    spellings: list[list[str]] = []
    names: dict[str, str] = {}
    sounds: dict[str, str] = {}
    section = ""
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("#") and not s.startswith("##"):
            continue
        sound = _SOUNDS.search(s)
        if s.startswith("##"):
            section = s.lstrip("#").strip().lower()
        elif section.startswith(SPELLINGS_SECTION):
            listed = [n.strip() for n in s.split("--")[0].split("/") if n.strip()]
            if len(listed) > 1:
                spellings.append(listed)
            if listed:
                names.setdefault(listed[0], s)
            if sound:
                sounds |= {n: sound.group(1) for n in listed}
        elif s and section and not any(k in section for k in NOT_NAMES):
            found = line_names(s)
            for n in found:
                names.setdefault(n, s)
            # 'The Nameless Beyond -- misheard as "The Nihilist Beyond"': those are spellings too
            if len(found) == 1 and "--" in s and re.search(r"misheard|transcribed", s):
                heard = re.findall(r'"([^"]+)"', _SOUNDS.sub("", s.split("--", 1)[1]))
                if heard:
                    spellings.append([found[0], *heard])
        if sound and section and not section.startswith(SPELLINGS_SECTION):
            # the party's lines too ("Kael (player ...) -- sounds like "Kyle""): only a voice reads it
            found = line_names(s)
            if len(found) == 1:
                sounds[found[0]] = sound.group(1)
        if "expression" not in section:       # words misheard in the audio: for `scribe correct`, not the chats
            kept.append(line.rstrip())
    # every way a name is written sounds the same
    for listed in spellings:
        sound = next((sounds[n] for n in listed if n in sounds), None)
        if sound:
            sounds |= {n: sound for n in listed if n not in sounds}
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    fits = text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rsplit("\n", 1)[0]     # whole lines only
    return Glossary(fits, spellings, names, sounds, len([x for x in text[len(fits):].splitlines() if x.strip()]))


def glossary_sections(raw: str) -> list[dict]:
    """
    The file as the site shows it: each '## ' section and its lines, without the
    notes ('#' lines) or blank lines. A line's head is the name it starts with.
    """
    sections = [{"title": "", "spellings": False, "lines": []}]
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("##"):
            title = s.lstrip("#").strip()
            sections.append({"title": title, "spellings": title.lower().startswith(SPELLINGS_SECTION), "lines": []})
        elif s and not s.startswith("#"):
            cut = _HEAD.search(s)
            names = line_names(s)
            head = s[:cut.start()] if cut and cut.start() else names[0] if names and s.startswith(names[0]) else ""
            sections[-1]["lines"].append({"text": s, "head": head})
    return [x for x in sections if x["title"] or x["lines"]]


def name_sections(raw: str) -> list[str]:
    """The sections whose lines are campaign names, titled as the file writes them."""
    titles = [s.strip().lstrip("#").strip() for s in raw.splitlines() if s.strip().startswith("##")]
    return [t for t in titles if not t.lower().startswith(SPELLINGS_SECTION) and not any(k in t.lower() for k in NOT_NAMES)]


def _key(name: str) -> str:
    """A name to compare, as the NPC pages compare them: no case, no punctuation, no leading "the"."""
    text = re.sub(r"[^\w\s]", " ", normalize_arabic(name).lower())
    return re.sub(r"^the\s+", "", " ".join(text.split()))


def _read_lines(path: Path) -> tuple[list[str], str]:
    raw = path.read_bytes().decode("utf-8") if path.is_file() else ""
    nl = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n").split("\n"), nl


def _write_lines(path: Path, lines: list[str], nl: str) -> None:
    while len(lines) > 1 and not lines[-1].strip() and not lines[-2].strip():
        lines.pop()
    if lines and lines[-1].strip():
        lines.append("")                     # the file ends with a line break
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(nl.join(lines).encode("utf-8"))
    swap_in(tmp, path)


def _section(lines: list[str], wanted) -> tuple[int, int] | None:
    """The section whose title `wanted` accepts: its heading's line (-1 for the top), and where it ends."""
    if wanted(""):
        start = -1
    else:
        start = next((i for i, x in enumerate(lines) if x.strip().startswith("##")
                      and wanted(x.strip().lstrip("#").strip().lower())), None)
        if start is None:
            return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("##")), len(lines))
    return start, end


def _after_last(lines: list[str], start: int, end: int) -> int:
    """Where a line added to the end of a section goes: after its last one, before the blank lines."""
    return max((i for i in range(start + 1, end) if lines[i].strip()), default=start) + 1


def add_line(path: Path, section: str, line: str) -> None:
    """One more line at the end of a section; a section not there yet is added at the end of the file."""
    lines, nl = _read_lines(path)
    at = _section(lines, lambda title: title == section.strip().lower())
    if at is None:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += [*([""] if lines else []), f"## {section.strip()}", line]
    else:
        lines.insert(_after_last(lines, *at), line)
    _write_lines(path, lines, nl)


def add_spelling(path: Path, name: str, spelling: str) -> None:
    """Write down that `spelling` is `name` misheard: on name's "Other spellings" line, or a new one."""
    lines, nl = _read_lines(path)
    at = _section(lines, lambda title: title.startswith(SPELLINGS_SECTION))
    if at is None:
        add_line(path, "Other spellings", f"{name} / {spelling}")
        return
    start, end = at
    mine = next((i for i in range(start + 1, end) if not lines[i].strip().startswith("#")
                 and lines[i].split("--")[0].split("/")[0].strip().lower() == name.lower()), None)
    if mine is not None:
        lines[mine] = f"{lines[mine].rstrip()} / {spelling}"
    else:
        lines.insert(_after_last(lines, start, end), f"{name} / {spelling}")
    _write_lines(path, lines, nl)


def rename_in_glossary(path: Path, old: str, new: str) -> list[dict]:
    """
    A name changed on the NPC pages, and the glossary follows: a line that starts
    with `old` starts with `new` instead, and the "Other spellings" line puts `new`
    first and keeps `old` after it, so `scribe correct` writes the new one and a
    question using the old one still finds them. A glossary that doesn't name
    `old` stays as it is. Returns each line it changed: {"before", "after"}
    ("before" is "" for a line it added).
    """
    lines, nl = _read_lines(path)
    was, now = _key(old), _key(new)
    if not was or old == new:
        return []
    changed: list[dict] = []
    section, headed, spelled = "", False, False
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("##"):
            section = s.lstrip("#").strip().lower()
            continue
        if not s or s.startswith("#"):
            continue
        after = line
        if section.startswith(SPELLINGS_SECTION):
            head, sep, tail = s.partition("--")
            listed = [n.strip() for n in head.split("/") if n.strip()]
            if listed and _key(listed[0]) == was:            # old's own line: new goes first, old stays
                spelled = True
                after = " / ".join([new, *(n for n in listed if _key(n) != now)]) + (f" --{tail}" if sep else "")
            elif listed and _key(listed[0]) == now:          # new has a line already: old joins it
                spelled = True
                if was != now and not any(_key(n) == was for n in listed):
                    after = " / ".join([*listed, old]) + (f" --{tail}" if sep else "")
        elif section and not any(k in section for k in NOT_NAMES):
            named = next((n for n in line_names(s) if _key(n) == was and n in line), None)
            if named:
                headed = True
                after = line.replace(named, new, 1)
        if after != line:
            changed.append({"before": s, "after": after.strip()})
            lines[i] = after
    if headed and not spelled and was != now:                # no spellings line for them yet
        added = f"{new} / {old}"
        at = _section(lines, lambda title: title.startswith(SPELLINGS_SECTION))
        if at is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", "## Other spellings", added]
        else:
            lines.insert(_after_last(lines, *at), added)
        changed.append({"before": "", "after": added})
    if changed:
        _write_lines(path, lines, nl)
    return changed


def write_glossary(path: Path, text: str) -> None:
    """The whole file, as someone wrote it on the site, with the line breaks it had."""
    _, nl = _read_lines(path)
    _write_lines(path, text.replace("\r\n", "\n").replace("\r", "\n").rstrip().split("\n"), nl)


class GlossaryFile:
    """The glossary, re-read whenever the file changes; empty when there is none."""

    def __init__(self, path: Path | None):
        self.path = path
        self._cache: tuple[float, Glossary] = (-1.0, Glossary())

    @property
    def current(self) -> Glossary:
        path = self.path
        mtime = path.stat().st_mtime if path and path.is_file() else 0.0
        if mtime != self._cache[0]:
            glossary = parse_glossary(path.read_text(encoding="utf-8")) if path and mtime else Glossary()
            self._cache = (mtime, glossary)
        return self._cache[1]
