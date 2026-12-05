"""
Finding and reading the archive's files.

Every file becomes a list of Sections: a run of text with the heading it sits
under and where it is (a page, a timestamp), so an answer can cite "PHB p. 211"
or "session v3owGZBtlLQA 02:14:33" rather than just a file name.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from ..sessions import session_title
from .config import RagConfig

DOCUMENT_TYPES = {".md": "md", ".markdown": "md", ".txt": "txt", ".pdf": "pdf",
                  ".docx": "docx", ".html": "html", ".htm": "html"}


@dataclass
class SourceFile:
    doc_id: str        # path relative to the project root, with forward slashes
    path: Path
    kind: str          # md | txt | pdf | docx | html | transcript | rules (data/rules/*.json) | lore (data/lore)
    title: str
    collection: str = "story"   # story: what the story chat searches; rules: rulebooks and rules


@dataclass
class Section:
    text: str
    heading: str = ""                # "Chapter 10 > Spellcasting"
    location: str = ""               # "p. 12", "00:14:03"
    start_s: float | None = None     # transcripts only
    end_s: float | None = None
    speaker: str = ""


def _doc_id(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _title_from_name(path: Path) -> str:
    return re.sub(r"[_-]+", " ", path.stem).strip() or path.name


def _readable(folder: Path | None) -> list[tuple[Path, str]]:
    if folder is None or not folder.exists():
        return []
    # a file or folder whose name starts with "." is left out: .deleted holds the files deleted on the site
    return [(p, DOCUMENT_TYPES[p.suffix.lower()]) for p in sorted(folder.rglob("*"))
            if p.suffix.lower() in DOCUMENT_TYPES and p.is_file() and not p.name.startswith("~$")
            and not any(part.startswith(".") for part in p.relative_to(folder).parts)]


def rule_store_title(path: Path) -> str:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("title") or _title_from_name(path)
    except (OSError, json.JSONDecodeError):
        return _title_from_name(path)


def scan_sources(config: RagConfig) -> list[SourceFile]:
    """Every file the index should contain, in a stable order."""
    from .books import book_title, load_titles

    found: list[SourceFile] = []
    rules_dirs = [d.resolve() for d in config.rules_folders()]
    seen: set[str] = set()

    def add(src: SourceFile) -> None:
        if src.doc_id not in seen:
            seen.add(src.doc_id)
            found.append(src)

    for path, kind in _readable(config.path(config.sources.documents)):
        if not any(path.resolve().is_relative_to(d) for d in rules_dirs):   # a rules folder inside it
            add(SourceFile(_doc_id(path, config.root), path, kind, _title_from_name(path)))
    titles = load_titles(config.path(config.rules.titles))
    for folder in config.rules_folders():
        for path, kind in _readable(folder):
            add(SourceFile(_doc_id(path, config.root), path, kind, book_title(path, titles), "rules"))
    store = config.path(config.rules.store)
    transcripts_dir = config.path(config.sources.transcripts)
    if store and store.exists():
        for path in sorted(store.rglob("*.json")):
            title = rule_store_title(path)
            # rules found in a session follow its current name, number included
            if path.parent.name == "sessions" and transcripts_dir and (transcripts_dir / path.stem).is_dir():
                title = f"Rules from {session_title(transcripts_dir / path.stem)}"
            add(SourceFile(_doc_id(path, config.root), path, "rules", title, "rules"))
    lore = config.path(config.lore.store)
    for folder in ("characters", "notes", "npcs") if lore else ():
        # only what an admin accepted; suggestions and stars stay out of the index
        for path in sorted((lore / folder).glob("*.json")):
            add(SourceFile(_doc_id(path, config.root), path, "lore", rule_store_title(path)))
    # what the group settled from a session's notes (settle.py): searched with more weight than the transcripts
    for path in sorted((lore / "settled").glob("*.json")) if lore else ():
        add(SourceFile(_doc_id(path, config.root), path, "settled", settled_title(path)))
    if transcripts_dir and transcripts_dir.exists():
        for path in sorted(transcripts_dir.glob("*/transcript.json")):
            found.append(SourceFile(_doc_id(path, config.root), path, "transcript",
                                    transcript_title(path)))
    return found


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------

def read_sections(src: SourceFile) -> list[Section]:
    reader = {
        "md": read_markdown, "txt": read_text, "pdf": read_pdf, "docx": read_docx,
        "html": read_html, "transcript": read_transcript, "rules": read_rule_store, "lore": read_lore_store,
        "settled": read_settled,
    }[src.kind]
    if src.collection == "rules" and src.kind == "pdf":
        from .books import read_book_pdf     # a rulebook: one section per rule, not per page
        reader = read_book_pdf
    sections = reader(src.path)
    if src.kind != "transcript":
        for s in sections:
            s.text = clean_text(s.text)
    return [s for s in sections if s.text.strip()]


# Bumped whenever reading or cleaning changes what text a file gives, so
# `scribe rag ingest` re-reads everything once instead of keeping stale text.
READER_VERSION = 2

# Word and PDF exports write list bullets in symbol fonts, which come out as
# private-use characters ("" U+F0B7, "" U+F0A7, ...) that show as boxes, or
# as control characters (U+007F in Google Docs / Word exports).
_JUNK = "-\x00-\x08\x0b\x0c\x0e-\x1f\x7f"
_BULLET_LINE = re.compile(rf"^[ \t]*(?:[{_JUNK}]|[•▪◦●‣⁃∙·](?=[ \t]))[ \t]*", re.M)


def clean_text(text: str) -> str:
    """Normal "- " bullets in place of symbol-font ones; other stray glyphs dropped."""
    text = _BULLET_LINE.sub("- ", text)
    return re.sub(f"[{_JUNK}]", "", text)


def read_text(path: Path) -> list[Section]:
    return [Section(path.read_text(encoding="utf-8", errors="replace"))]


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def read_markdown(path: Path) -> list[Section]:
    """One section per heading, carrying the path of headings above it."""
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []
    in_code = False

    def flush() -> None:
        if lines:
            sections.append(Section("\n".join(lines).strip(), " > ".join(t for _, t in stack)))
            lines.clear()

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        m = None if in_code else _MD_HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            stack = [(lv, t) for lv, t in stack if lv < level] + [(level, m.group(2))]
        else:
            lines.append(line)
    flush()
    return sections


def read_pdf(path: Path) -> list[Section]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("reading PDFs needs pypdf: uv pip install pypdf") from exc
    reader = PdfReader(str(path))
    sections = []
    for i, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        fields = _pdf_form_fields(page)
        if fields:
            text = f"{text}\n\n{fields}" if text.strip() else fields
        sections.append(Section(text, location=f"p. {i}"))
    return sections


def _pdf_inherited(obj, key: str):
    """A field attribute, looked up through the widget's parents."""
    for _ in range(8):
        if obj is None:
            return None
        if key in obj:
            return obj[key]
        parent = obj.get("/Parent")
        obj = parent.get_object() if parent is not None else None
    return None


def _pdf_form_fields(page) -> str:
    """
    What was typed into a fillable PDF's form fields on this page. Character
    sheets (the official 5e sheet, D&D Beyond exports) keep everything the
    player wrote there, where extract_text() can't see it.
    """
    lines: list[str] = []
    seen: set[tuple[str, str]] = set()
    for annot in page.get("/Annots") or []:
        widget = annot.get_object()
        if widget.get("/Subtype") != "/Widget":
            continue
        name, value = _pdf_inherited(widget, "/T"), _pdf_inherited(widget, "/V")
        if name is None or value is None:
            continue
        value = str(value).strip()
        if value.startswith("/"):                  # checkbox / radio: /Off, /Yes, /On, ...
            if value == "/Off":
                continue
            value = "yes"
        if not value:
            continue
        label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(name)).replace("_", " ").strip()
        if (label, value) in seen:
            continue
        seen.add((label, value))
        lines.append(f"{label}:\n{value}" if "\n" in value or "\r" in value else f"{label}: {value}")
    return "\n".join(lines).replace("\r\n", "\n").replace("\r", "\n")


def read_docx(path: Path) -> list[Section]:
    try:
        import docx
    except ImportError as exc:
        raise RuntimeError("reading .docx needs python-docx: uv pip install python-docx") from exc
    document = docx.Document(str(path))
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []

    def flush() -> None:
        if lines:
            sections.append(Section("\n".join(lines), " > ".join(t for _, t in stack)))
            lines.clear()

    for para in document.paragraphs:
        style = (para.style.name if para.style is not None else "") or ""
        m = re.match(r"Heading (\d)", style)
        if m and para.text.strip():
            flush()
            level = int(m.group(1))
            stack = [(lv, t) for lv, t in stack if lv < level] + [(level, para.text.strip())]
        elif para.text.strip():
            lines.append(para.text)
    flush()
    for table in document.tables:
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        sections.append(Section("\n".join(rows), "Table"))
    return sections


class _HTMLText(HTMLParser):
    BLOCK = {"p", "div", "li", "tr", "br", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[Section] = []
        self.heading = ""
        self.buf: list[str] = []
        self.skip = 0
        self.in_heading = False
        self.heading_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer"):
            self.skip += 1
        elif tag in ("h1", "h2", "h3"):
            self._flush()
            self.in_heading, self.heading_buf = True, []
        elif tag in self.BLOCK:
            self.buf.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("h1", "h2", "h3") and self.in_heading:
            self.in_heading = False
            self.heading = " ".join("".join(self.heading_buf).split())

    def handle_data(self, data):
        if self.skip:
            return
        (self.heading_buf if self.in_heading else self.buf).append(data)

    def _flush(self):
        text = re.sub(r"\n\s*\n+", "\n\n", "".join(self.buf)).strip()
        if text:
            self.sections.append(Section(text, self.heading))
        self.buf = []

    def close(self):
        super().close()
        self._flush()


def read_html(path: Path) -> list[Section]:
    parser = _HTMLText()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    parser.close()
    return parser.sections


def fmt_clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def transcript_title(path: Path) -> str:
    """'Session 19 (2026-11-21)', or 'Session 2026-11-21 (v3owGZBtlLQA)' before it has a number."""
    return session_title(path.parent)


def rule_text(rule: dict) -> str:
    """A rule as the archive embeds it and the LLM reads it."""
    quote = rule.get("quote", "").strip()
    said = f'Said at the table{" by " + rule["speaker"] if rule.get("speaker") else ""}: "{quote}"' if quote else ""
    return "\n".join(x for x in (rule.get("title", "").strip(), rule.get("text", "").strip(), said) if x)


def read_rule_store(path: Path) -> list[Section]:
    """data/rules/*.json: rules added on the site or found in a session, one section each."""
    data = json.loads(path.read_text(encoding="utf-8"))
    sections = []
    for rule in data.get("rules", []):
        heading = " > ".join(x for x in (rule.get("kind", "").capitalize(), rule.get("category", "")) if x)
        location = " · ".join(x for x in (rule.get("clock", ""), rule.get("where", "")) if x)
        sections.append(Section(rule_text(rule), heading, location))
    return sections


def read_lore_store(path: Path) -> list[Section]:
    """data/lore/*/<id>.json: a character's details, a lore note or an NPC, as the archive reads them."""
    from .lore import lore_sections     # lore.py reads files with this module's helpers
    return [Section(text, heading) for heading, text in lore_sections(json.loads(path.read_text(encoding="utf-8")))]


def settled_title(path: Path) -> str:
    try:
        title = json.loads(path.read_text(encoding="utf-8")).get("title") or path.stem
    except (OSError, ValueError):
        title = path.stem
    return f"{title}: settled from the notes"


def read_settled(path: Path) -> list[Section]:
    """data/lore/settled/<session>.json: one section per fact the group settled."""
    from .settle import settled_sections
    return [Section(text, heading) for heading, text in settled_sections(json.loads(path.read_text(encoding="utf-8")))]


def read_transcript(path: Path) -> list[Section]:
    """One section per spoken line; chunking groups them into time windows."""
    data = json.loads(path.read_text(encoding="utf-8"))
    sections = []
    for seg in data.get("segments", []):
        if seg.get("dropped"):
            continue
        start, end = float(seg["start_s"]), float(seg["end_s"])
        sections.append(Section(seg.get("text", ""), location=fmt_clock(start),
                                start_s=start, end_s=end, speaker=seg.get("speaker", "")))
    return sections
