"""
Reading rulebooks (data/Books) so each rule is its own section.

A rulebook PDF is read by its own structure, not page by page:

- with bookmarks (the PHB's 900, the Monster Manual's one per monster), every
  bookmark starts a section, cut where its title appears on the page, and the
  section is headed by the bookmark path: "Chapter 1: Playing the Game > D20
  Tests > Advantage/Disadvantage";
- without them (an OCR'd DMG), short lines in capitals are taken as headings,
  "CHAPTER 2" + "RUNNING THE GAME" as a chapter.

Either way a section never crosses a page, so a passage can cite "p. 27". The
headings go into what is embedded and searched, and the Rules page lists them
as the book's contents.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from pathlib import Path

from .documents import Section, clean_text

# Soft hyphens and words broken at a line end ("ad-\nventure") from print layouts.
_SOFT = re.compile(r"\xad\s*")
_BROKEN = re.compile(r"(?<=[a-z])-\n(?=[a-z])")
_SMALL = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to", "with"}
_ACRONYMS = {"dm", "dms", "npc", "npcs", "pc", "pcs", "xp", "ac", "hp", "dc", "cr", "d&d"}


def book_title(path: Path, titles: dict[str, str]) -> str:
    """The title set in config/books.toml, else the file name without download-site clutter."""
    if path.name in titles:
        return titles[path.name]
    stem = re.sub(r"^_*[\w-]+\.(?:com|org|net)_", "", path.stem)   # "_OceanofPDF.com_..."
    stem = re.sub(r"_-_.*$", "", stem)                             # "..._-_Wizards_of_the_Coast"
    return re.sub(r"[_-]+", " ", stem).strip() or path.name


def load_titles(path: Path | None) -> dict[str, str]:
    """config/books.toml: [titles] "file name.pdf" = "Title (edition)"."""
    if path is None or not path.is_file():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return {str(k): str(v) for k, v in data.get("titles", {}).items()}


def _clean_page(text: str) -> str:
    return clean_text(_BROKEN.sub("", _SOFT.sub("", text)))


def _running_key(line: str) -> str:
    return re.sub(r"[\W\d_]+", "", line.lower())


def _edges(lines: list[str]) -> set[int]:
    """The first and last two lines of a page, where page numbers and running heads sit."""
    n = len(lines)
    return {i for i in (0, 1, n - 2, n - 1) if 0 <= i < n}


def drop_running_lines(pages: list[str]) -> list[str]:
    """
    Page numbers and running heads ("CHAPTER 1 | THE BASICS 5"): a short line at
    the top or bottom of the page that is only a number, or that comes back on
    page after page. Only the page edges count, so the "Armor Class 15" of every
    stat block stays.
    """
    split = [page.splitlines() for page in pages]
    counts = Counter(k for lines in split
                     for k in {_running_key(lines[i]) for i in _edges(lines) if len(lines[i]) < 70})
    common = {k for k, n in counts.items() if k and n >= max(4, len(pages) // 20)}
    out = []
    for lines in split:
        edges = _edges(lines)
        out.append("\n".join(line for i, line in enumerate(lines)
                             if not (i in edges and len(line) < 70
                                     and (_running_key(line) in common or not _running_key(line)))))
    return out


def nice_title(text: str) -> str:
    """'THINGS You NEED' (small capitals read by OCR) -> 'Things You Need'; mixed case is kept."""
    text = " ".join(text.split())
    letters = [c for c in text if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) / len(letters) < 0.6:
        return text
    def word(i: int, w: str) -> str:
        core = re.sub(r"[’']s$", "", w)
        if core in _ACRONYMS:
            return core.upper() + w[len(core):]
        return w if i and w in _SMALL else w[:1].upper() + w[1:]
    return " ".join(word(i, w) for i, w in enumerate(text.lower().split()))


# -- bookmarks ----------------------------------------------------------------

def outline(reader) -> list[tuple[list[str], int]]:
    """Every bookmark as (path of titles, page index), in page order."""
    items: list[tuple[list[str], int, int]] = []

    def walk(nodes, path: list[str]) -> None:
        last = None
        for node in nodes:
            if isinstance(node, list):
                if last is not None:
                    walk(node, path + [last])
                continue
            title = " ".join(str(getattr(node, "title", "") or "").split())
            last = title
            try:
                page = reader.get_destination_page_number(node)
            except Exception:  # noqa: BLE001 -- a broken bookmark is skipped, not fatal
                page = None
            # one-letter dividers ("A", "B" in a bestiary) head nothing of their own
            if page is not None and len(title) > 1:
                items.append((path + [title], page, len(items)))

    try:
        walk(reader.outline, [])
    except Exception:  # noqa: BLE001
        return []
    items.sort(key=lambda t: (t[1], t[2]))
    # drop the one-letter dividers from the paths too: "A > Aboleth" reads as "Aboleth"
    return [([p for p in path if len(p) > 1], page) for path, page, _ in items]


def _norm_map(text: str) -> tuple[str, list[int]]:
    """Letters and digits only, lower-cased, with where each sits in the original."""
    chars, where = [], []
    for i, c in enumerate(text):
        if c.isalnum():
            chars.append(c.lower())
            where.append(i)
    return "".join(chars), where


def _find_title(text: str, title: str, start: int) -> int | None:
    """Where the title is printed on the page, at or after `start`; a line of its own wins."""
    norm, where = _norm_map(text)
    target = _norm_map(title)[0]
    if not target:
        return None
    first = None
    pos = norm.find(target, next((j for j, i in enumerate(where) if i >= start), len(norm)))
    while pos >= 0:
        at = where[pos]
        line_start = text.rfind("\n", 0, at) + 1
        if not text[line_start:at].strip(" \t-•*#:.|"):
            return line_start
        first = at if first is None else first
        pos = norm.find(target, pos + 1)
    return first


def split_by_outline(pages: list[str], marks: list[tuple[list[str], int]]) -> list[Section]:
    # Where each bookmark's section starts: (page, offset in that page's text).
    starts: list[tuple[int, int]] = []
    for path, page in marks:
        if not 0 <= page < len(pages):
            starts.append(starts[-1] if starts else (0, 0))
            continue
        floor = starts[-1][1] if starts and starts[-1][0] == page else 0
        at = _find_title(pages[page], path[-1], floor)
        starts.append((page, max(at, floor) if at is not None else floor))

    sections: list[Section] = []

    def emit(heading: str, page: int, text: str) -> None:
        if text.strip():
            sections.append(Section(text.strip(), heading, f"p. {page + 1}"))

    if marks and (starts[0][0] or starts[0][1]):       # pages before the first bookmark
        for p in range(starts[0][0]):
            emit("", p, pages[p])
        emit("", starts[0][0], pages[starts[0][0]][:starts[0][1]])
    for n, ((path, _), (page, offset)) in enumerate(zip(marks, starts)):
        end_page, end_offset = starts[n + 1] if n + 1 < len(starts) else (len(pages) - 1, None)
        heading = " > ".join(path)
        for p in range(page, end_page + 1):
            a = offset if p == page else 0
            b = end_offset if p == end_page else None
            if p == end_page and b == 0 and p != page:
                break
            emit(heading, p, pages[p][a:b])
    return sections


# -- headings in capitals -----------------------------------------------------

# "CHAPTER 2" on a line of its own, or "Chapter 2: Running the Game"; never a
# running foot like "CHAPTER 2 | RUNNING THE GAME 23", which has a bar.
_CHAPTER = re.compile(r"^chapter\s*([0-9]+|[ivxl]+)(?:\s*[:.]\s*(\D+))?$", re.I)


def _is_heading(line: str) -> bool:
    s = line.strip()
    if not 3 <= len(s) <= 48 or s[-1] in ".,;:!?" or len(s.split()) > 6:
        return False
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 4 and sum(c.isupper() for c in letters) / len(letters) >= 0.6


def split_by_headings(pages: list[str]) -> list[Section]:
    sections: list[Section] = []
    chapter, heading = "", ""
    for p, page in enumerate(pages):
        lines = page.splitlines()
        body: list[str] = []
        pending_chapter = None

        def flush() -> None:
            text = "\n".join(body).strip()
            if text:
                sections.append(Section(text, " > ".join(h for h in (chapter, heading) if h), f"p. {p + 1}"))
            body.clear()

        for line in lines:
            s = line.strip()
            if "|" in s and _is_heading(s.replace("|", " ")):    # a running foot OCR mangled
                continue
            m = _CHAPTER.match(s)
            if m and len(s) <= 48:
                flush()
                pending_chapter = f"Chapter {m.group(1).upper()}"
                chapter, heading = (f"{pending_chapter}: {nice_title(m.group(2))}" if m.group(2)
                                    else pending_chapter), ""
                continue
            if _is_heading(s):
                flush()
                if pending_chapter and chapter == pending_chapter:   # "CHAPTER 2" then "RUNNING THE GAME"
                    chapter = f"{pending_chapter}: {nice_title(s)}"
                else:
                    heading = nice_title(s)
                pending_chapter = None
                continue
            pending_chapter = None
            body.append(line)
        flush()
    return sections


def read_book_pdf(path: Path) -> list[Section]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("reading PDFs needs pypdf: uv pip install pypdf") from exc
    reader = PdfReader(str(path))
    pages = drop_running_lines([_clean_page(page.extract_text() or "") for page in reader.pages])
    marks = outline(reader)
    # A handful of bookmarks in a long book (cover, contents) doesn't describe it; headings do better.
    if len(marks) >= max(3, len(pages) // 40):
        return split_by_outline(pages, marks)
    sections = split_by_headings(pages)
    return sections if len(sections) > len(pages) // 2 else [
        Section(t, "", f"p. {i + 1}") for i, t in enumerate(pages) if t.strip()]
