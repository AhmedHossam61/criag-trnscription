"""
The party's comics: one folder each in assets/comics, pages read in name order
(01.png, 02.png, ... 10.png). An optional comic.toml in the folder adds:

    title = "Two Minutes"            # else the folder name
    summary = "What happens in it."
    date = "2026-11-24"
    characters = ["Kael", "Arnok"]   # names or aliases from config/party.toml
    draft = true                     # still being made: only those who make comics see it

Those with "Add comics" make, change and delete them on the Comics page: the
site writes the folder and its comic.toml, numbers the pages 01, 02, ... in
the order chosen, and takes the pictures out of a PDF. A deleted comic's
folder moves to assets/comics/deleted; a page taken out of one, to the
comic's own deleted folder.

A page can be written on (static/js/writer.js): the browser draws the bubbles
on the picture, and that picture becomes the page, so everything that shows a
page shows its words. The words and the clean picture stay in the comic's
"words" folder, so they can be changed or taken off later: words/<print>.json,
named after the page it goes with (a hash of its bytes), not its number, so
the words follow a page that is moved, or taken out and brought back.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..rag.party import Character, slug

PAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
SETTINGS = {"title", "summary", "date", "characters", "draft"}
DELETED = "deleted"
WORDS = "words"
NO_PICTURE = ("Page {n} of the PDF has no picture in it, only drawn text and shapes. Turning those into pictures "
              "needs another free package (PyMuPDF), or save the pages as pictures and add those instead.")


def natural_key(path: Path) -> list:
    """2.png before 10.png, and "page.jpeg" before "page (1).jpeg" (how WhatsApp numbers copies)."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.stem)] + [path.suffix]


@dataclass
class Comic:
    id: str
    title: str
    folder: Path
    pages: list[Path]
    summary: str = ""
    date: str = ""
    characters: list[str] = field(default_factory=list)
    draft: bool = False

    def said(self) -> str:
        """Every word written on its pages on the site, in order (for the search)."""
        if not (self.folder / WORDS).is_dir():
            return ""
        return "\n".join(i.get("text", "") for p in self.pages for i in page_words(self, p)["items"] if i.get("text"))


def load_comics(root: Path | None) -> list[Comic]:
    """Every comic folder with at least one page, oldest first. ValueError on a bad comic.toml."""
    if root is None or not root.is_dir():
        return []
    comics: list[Comic] = []
    for folder in sorted((d for d in root.iterdir() if d.is_dir() and d.name != DELETED), key=natural_key):
        pages = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in PAGE_TYPES
                        and not p.name.startswith(".")), key=natural_key)
        if not pages:
            continue
        info: dict = {}
        settings = folder / "comic.toml"
        if settings.exists():
            try:
                with settings.open("rb") as fh:
                    info = tomllib.load(fh)
            except tomllib.TOMLDecodeError as exc:
                raise ValueError(f"{folder.name}/comic.toml: {exc}") from exc
            unknown = set(info) - SETTINGS
            if unknown:
                raise ValueError(f"{folder.name}/comic.toml: unknown setting(s) {', '.join(sorted(unknown))}")
        title = str(info.get("title") or folder.name)
        comic_id = slug(title)
        while any(c.id == comic_id for c in comics):
            comic_id += "-2"
        comics.append(Comic(comic_id, title, folder, pages, str(info.get("summary", "")),
                            str(info.get("date", "")), [str(n) for n in info.get("characters", [])],
                            info.get("draft") is True))
    return sorted(comics, key=lambda c: (c.date or "9999", natural_key(c.folder)))


def cast(comic: Comic, roster: list[Character]) -> list[dict]:
    """The comic's characters, linked to their pages when the roster knows them."""
    found = []
    for name in comic.characters:
        key = slug(name)
        c = next((c for c in roster if key == c.id or key in {slug(t) for t in c.terms if t.isascii()}), None)
        found.append({"name": c.name if c else name, "id": c.id if c else None})
    return found


# -- making and changing comics on the site -----------------------------------------

def _line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _date(text) -> str:
    text = str(text or "").strip()
    if text and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("the date must look like 2026-11-24")
    return text


def write_settings(folder: Path, title: str, summary: str = "", date: str = "", characters=(), draft: bool = False) -> None:
    """The comic's comic.toml. TOML reads JSON's strings and lists, so json.dumps writes them."""
    lines = [f"title = {json.dumps(_line(title, 120), ensure_ascii=False)}"]
    if summary := " ".join(str(summary or "").split())[:2000]:
        lines.append(f"summary = {json.dumps(summary, ensure_ascii=False)}")
    if date := _date(date):
        lines.append(f"date = {json.dumps(date)}")
    if names := [_line(n, 80) for n in characters if _line(n, 80)]:
        lines.append(f"characters = {json.dumps(names, ensure_ascii=False)}")
    if draft:
        lines.append("draft = true")
    tmp = folder / "comic.toml.tmp"       # written whole, then swapped in
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(folder / "comic.toml")


def _check_picture(name: str, content: bytes) -> None:
    try:
        from PIL import Image
    except ImportError:
        return
    try:
        with Image.open(io.BytesIO(content)) as im:
            im.verify()
    except Exception as exc:        # Pillow raises many kinds on a broken file
        raise ValueError(f"{name} isn't a picture this PC can read") from exc


def pictures_from(name: str, content: bytes) -> list[tuple[str, bytes]]:
    """The pages in one upload, each (suffix, bytes): a picture is one; a PDF gives the biggest picture on each page."""
    suffix = Path(name).suffix.lower()
    if suffix in PAGE_TYPES:
        _check_picture(name, content)
        return [(suffix, content)]
    if suffix != ".pdf":
        raise ValueError(f"{name}: a comic's pages must be pictures ({', '.join(t.lstrip('.') for t in PAGE_TYPES)}) or a PDF")
    try:
        from pypdf import PdfReader
        pages = list(PdfReader(io.BytesIO(content)).pages)
    except Exception as exc:        # pypdf raises many kinds on a broken file
        raise ValueError(f"{name} isn't a PDF this PC can read") from exc
    out = []
    for n, page in enumerate(pages, start=1):
        try:
            images = list(page.images)
        except Exception:
            images = []
        if not images:
            raise ValueError(NO_PICTURE.format(n=n))
        best = max(images, key=lambda im: len(im.data))
        kind = Path(best.name).suffix.lower()
        if kind in PAGE_TYPES:
            out.append((kind, best.data))
        else:                       # JPEG 2000, TIFF and the like: made a PNG, which every browser shows
            buf = io.BytesIO()
            best.image.save(buf, "PNG")
            out.append((".png", buf.getvalue()))
    if not out:
        raise ValueError(f"{name} has no pages")
    return out


def _number(folder: Path, pages: list) -> None:
    """Write the pages as 01, 02, ... in this order: new ones from (suffix, bytes), kept ones (a Path) moved."""
    width = max(2, len(str(len(pages))))
    moving = []
    for item in pages:              # out of the way first, so 02 can become 01 while 01 becomes 02
        if isinstance(item, Path):
            temp = folder / f".move-{secrets.token_hex(4)}{item.suffix.lower()}"
            item.rename(temp)
            moving.append(temp)
        else:
            moving.append(item)
    now = time.time_ns()
    for n, item in enumerate(moving, start=1):
        suffix = item.suffix if isinstance(item, Path) else item[0]
        target = folder / f"{n:0{width}d}{suffix}"
        if isinstance(item, Path):
            item.rename(target)
        else:
            target.write_bytes(item[1])
        os.utime(target, ns=(now + n, now + n))     # a page that moved is a new picture to browsers and the cache


def add_comic(root: Path, title: str, uploads: list[tuple[str, bytes]], *, summary: str = "", date: str = "",
              characters=(), draft: bool = False) -> str:
    """A new comic from pictures (in this order) or a PDF. Returns its folder's name."""
    title = _line(title, 120)
    if not title:
        raise ValueError("a comic needs a title")
    date = _date(date)
    pages = [p for name, content in uploads for p in pictures_from(name, content)]
    if not pages:
        raise ValueError("add at least one page")
    root.mkdir(parents=True, exist_ok=True)
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title).strip(" .")[:60] or "Comic"
    if base.lower() == DELETED:
        base += " comic"
    folder, n = root / base, 1
    while folder.exists():
        n += 1
        folder = root / f"{base} {n}"
    folder.mkdir()
    try:
        _number(folder, pages)
        write_settings(folder, title, summary, date, characters, draft)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder.name


def change_comic(comic: Comic, *, fields: dict | None = None, order: list[int] | None = None,
                 uploads: list[tuple[str, bytes]] = ()) -> None:
    """
    fields: title, summary, date, characters, draft (those given). order: the pages kept, by their numbers
    now (1 is the first), in the order wanted; a page left out goes to the comic's own deleted folder.
    uploads: more pages, after those.
    """
    if fields:
        now = {"title": comic.title, "summary": comic.summary, "date": comic.date, "characters": comic.characters,
               "draft": comic.draft}
        now |= {k: v for k, v in fields.items() if k in SETTINGS and v is not None}
        if not _line(now["title"], 120):
            raise ValueError("a comic needs a title")
        _date(now["date"])
    new = [p for name, content in uploads for p in pictures_from(name, content)]
    if order is not None or new:
        keep = list(range(1, len(comic.pages) + 1)) if order is None else order
        if len(set(keep)) != len(keep) or any(not 1 <= n <= len(comic.pages) for n in keep):
            raise ValueError("those aren't this comic's pages")
        if not keep and not new:
            raise ValueError("a comic needs at least one page: delete the comic instead")
        gone = [p for n, p in enumerate(comic.pages, start=1) if n not in keep]
        if gone:
            bin_ = comic.folder / DELETED
            bin_.mkdir(exist_ok=True)
            for p in gone:
                p.rename(bin_ / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}-{p.name}")
        _number(comic.folder, [comic.pages[n - 1] for n in keep] + new)
    if fields:
        write_settings(comic.folder, now["title"], now["summary"], now["date"], now["characters"], now["draft"])


def delete_comic(root: Path, comic: Comic) -> Path:
    """Move the comic's folder to assets/comics/deleted."""
    bin_ = root / DELETED
    bin_.mkdir(exist_ok=True)
    target = bin_ / comic.folder.name
    if target.exists():
        target = bin_ / f"{comic.folder.name} {secrets.token_hex(3)}"
    shutil.move(str(comic.folder), target)
    return target


# -- writing on the pages -------------------------------------------------------------

class Rewritten(Exception):
    """The page isn't the one they opened: someone else has written on it since."""


DRAWN = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
_prints: dict[str, tuple[int, int, str]] = {}


def _print(content: bytes) -> str:
    return hashlib.sha1(content).hexdigest()[:20]


def page_print(page: Path) -> str:
    """A hash of the page's bytes, worked out again only when the file changes."""
    st = page.stat()
    known = _prints.get(str(page))
    if known is None or known[:2] != (st.st_mtime_ns, st.st_size):
        known = _prints[str(page)] = (st.st_mtime_ns, st.st_size, _print(page.read_bytes()))
    return known[2]


def page_words(comic: Comic, page: Path) -> dict:
    """What's written on a page: its items, who wrote them last and when, the page's print (`rev`), and the
    picture without them (the page itself, when nothing is, or when its clean picture is gone)."""
    rev = page_print(page)
    found = {"rev": rev, "items": [], "by": "", "at": "", "clean": page}
    kept = comic.folder / WORDS / f"{rev}.json"
    if not kept.is_file():
        return found
    try:
        data = json.loads(kept.read_text(encoding="utf-8"))
        clean = kept.parent / Path(data["picture"]).name
        if clean.is_file() and isinstance(data["items"], list):
            found |= {"items": data["items"], "by": data.get("by", ""), "at": data.get("at", ""), "clean": clean}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return found


def _drawn_on(clean: Path, picture: bytes) -> str:
    """The suffix for the picture with the words drawn on it. ValueError when it isn't that page's picture."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return ".jpg"
    try:
        with Image.open(io.BytesIO(picture)) as im:
            im.load()
            kind, (w, h) = im.format, im.size
        with Image.open(clean) as im:
            was_w, was_h = ImageOps.exif_transpose(im).size
    except Exception as exc:        # Pillow raises many kinds on a broken file
        raise ValueError("the page with its words didn't arrive whole; save it again") from exc
    if kind not in DRAWN or abs(w * was_h - h * was_w) > 0.02 * w * was_h:
        raise ValueError("that isn't this page's picture; open the page again")
    return DRAWN[kind]


def _when_free(change, tries: int = 20) -> None:
    """Windows won't replace a file while it's being sent to someone's browser: wait for it, up to 6 seconds."""
    for left in range(tries - 1, -1, -1):
        try:
            return change()
        except PermissionError as exc:
            if not left:
                raise ValueError("someone is opening this page right now; save it again in a moment") from exc
            time.sleep(0.3)


def write_page(comic: Comic, number: int, items: list[dict], picture: bytes | None, *, rev: str, by: str = "") -> None:
    """
    `items` written on a page (1 is the first), and `picture`, the page with them drawn on it, in its place.
    No items: the clean picture is the page again. `rev`: the page's print when they opened it.
    """
    page = comic.pages[number - 1]
    now = page_words(comic, page)
    if rev != now["rev"]:
        raise Rewritten
    folder, clean, made = comic.folder / WORDS, now["clean"], None
    if items:
        if not picture:
            raise ValueError("the page with its words didn't arrive; save it again")
        suffix, content = _drawn_on(clean, picture), picture
        if _print(content) == rev:
            return
        folder.mkdir(exist_ok=True)
        if clean == page:
            clean = folder / f"{rev}{page.suffix.lower()}"
            shutil.copy2(page, clean)
        made = folder / f"{_print(content)}.json"
        tmp = made.with_suffix(".tmp")
        tmp.write_text(json.dumps({"picture": clean.name, "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "items": items}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(made)
    elif clean == page:
        return                      # nothing was written on it
    else:
        suffix, content = clean.suffix, clean.read_bytes()

    target = page.with_suffix(suffix)
    if target != page and target.exists():      # 01.png beside a page 01.jpg of its own
        target = page.with_name(f"{page.stem} (words){suffix}")
    drawn = comic.folder / f".write-{secrets.token_hex(4)}.tmp"
    drawn.write_bytes(content)
    try:
        if target == page:
            _when_free(lambda: drawn.replace(page))
        else:
            _when_free(page.unlink)
            drawn.replace(target)
    except ValueError:
        drawn.unlink(missing_ok=True)
        if made:
            made.unlink(missing_ok=True)
        raise
    _tidy_words(comic, rev, all_off=not items)


def _tidy_words(comic: Comic, old: str, all_off: bool) -> None:
    """The words just replaced go (kept in words/deleted when they were all taken off), and so do clean
    pictures no words need. Those of a page taken out of the comic stay, for the day it's put back."""
    folder, kept = comic.folder / WORDS, comic.folder / WORDS / f"{old}.json"
    pages = [p for p in comic.folder.iterdir() if p.is_file() and p.suffix.lower() in PAGE_TYPES and not p.name.startswith(".")]
    if kept.is_file() and old not in {page_print(p) for p in pages}:
        if all_off:
            (folder / DELETED).mkdir(exist_ok=True)
            kept.replace(folder / DELETED / f"{time.strftime('%Y%m%d-%H%M%S')}-{kept.name}")
        else:
            kept.unlink()
    used = set()
    for path in folder.glob("*.json"):
        try:
            used.add(json.loads(path.read_text(encoding="utf-8"))["picture"])
        except (OSError, ValueError, KeyError, TypeError):
            return                  # one that can't be read: leave every picture where it is
    for path in folder.iterdir():
        if path.suffix.lower() in PAGE_TYPES and path.name not in used:
            try:
                path.unlink()
            except PermissionError:     # still being sent to a browser: the next save takes it
                pass
