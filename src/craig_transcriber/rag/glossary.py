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
  Glossary page, where the DM and admins also add to it).

Lines starting with a single '#' are notes for whoever edits the file and are
left out; '## ' lines are section headings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .party import add_spellings

SPELLINGS_SECTION = "other spellings"
# Sections whose lines aren't campaign names: the party lives in config/party.toml
NOT_NAMES = ("player", "companion", "nickname", "game term", "expression", "spelling")
_DESCRIBES = {"the", "a", "an", "who", "that", "is", "from", "of"}
_WHOSE = ("his ", "her ", "their ", "its ")
_HEAD = re.compile(r"\s+--\s+|,\s|\s*\(|:\s")   # where the name ends: "Name -- ...", "Name, ...", "Name (..."
MAX_CHARS = 8000   # a glossary is meant to be a page or two; anything past this is cut


@dataclass
class Glossary:
    text: str = ""                                               # what the LLM reads
    spellings: list[list[str]] = field(default_factory=list)     # each: one name's spellings, the one to use first
    names: dict[str, str] = field(default_factory=dict)          # each campaign name -> its glossary line

    def expand(self, query: str) -> str:
        return add_spellings(query, self.spellings)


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
    section = ""
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("#") and not s.startswith("##"):
            continue
        if s.startswith("##"):
            section = s.lstrip("#").strip().lower()
        elif section.startswith(SPELLINGS_SECTION):
            listed = [n.strip() for n in s.split("--")[0].split("/") if n.strip()]
            if len(listed) > 1:
                spellings.append(listed)
            if listed:
                names.setdefault(listed[0], s)
        elif s and section and not any(k in section for k in NOT_NAMES):
            found = line_names(s)
            for n in found:
                names.setdefault(n, s)
            # 'The Nameless Beyond -- misheard as "The Nihilist Beyond"': those are spellings too
            if len(found) == 1 and "--" in s and re.search(r"misheard|transcribed", s):
                heard = re.findall(r'"([^"]+)"', s.split("--", 1)[1])
                if heard:
                    spellings.append([found[0], *heard])
        kept.append(line.rstrip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return Glossary(text[:MAX_CHARS], spellings, names)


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
    tmp.replace(path)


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
