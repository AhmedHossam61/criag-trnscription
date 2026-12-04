"""
The party's comics: one folder each in assets/comics, pages read in name order
(01.png, 02.png, ... 10.png). An optional comic.toml in the folder adds:

    title = "Two Minutes"            # else the folder name
    summary = "What happens in it."
    date = "2026-11-24"
    characters = ["Kael", "Arnok"]   # names or aliases from config/party.toml

Those with "Add comics" make, change and delete them on the Comics page: the
site writes the folder and its comic.toml, numbers the pages 01, 02, ... in
the order chosen, and takes the pictures out of a PDF. A deleted comic's
folder moves to assets/comics/deleted; a page taken out of one, to the
comic's own deleted folder.
"""

from __future__ import annotations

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
SETTINGS = {"title", "summary", "date", "characters"}
DELETED = "deleted"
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
                            str(info.get("date", "")), [str(n) for n in info.get("characters", [])]))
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


def write_settings(folder: Path, title: str, summary: str = "", date: str = "", characters=()) -> None:
    """The comic's comic.toml. TOML reads JSON's strings and lists, so json.dumps writes them."""
    lines = [f"title = {json.dumps(_line(title, 120), ensure_ascii=False)}"]
    if summary := " ".join(str(summary or "").split())[:2000]:
        lines.append(f"summary = {json.dumps(summary, ensure_ascii=False)}")
    if date := _date(date):
        lines.append(f"date = {json.dumps(date)}")
    if names := [_line(n, 80) for n in characters if _line(n, 80)]:
        lines.append(f"characters = {json.dumps(names, ensure_ascii=False)}")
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
              characters=()) -> str:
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
        write_settings(folder, title, summary, date, characters)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder.name


def change_comic(comic: Comic, *, fields: dict | None = None, order: list[int] | None = None,
                 uploads: list[tuple[str, bytes]] = ()) -> None:
    """
    fields: title, summary, date, characters (those given). order: the pages kept, by their numbers
    now (1 is the first), in the order wanted; a page left out goes to the comic's own deleted folder.
    uploads: more pages, after those.
    """
    if fields:
        now = {"title": comic.title, "summary": comic.summary, "date": comic.date, "characters": comic.characters}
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
        write_settings(comic.folder, now["title"], now["summary"], now["date"], now["characters"])


def delete_comic(root: Path, comic: Comic) -> Path:
    """Move the comic's folder to assets/comics/deleted."""
    bin_ = root / DELETED
    bin_.mkdir(exist_ok=True)
    target = bin_ / comic.folder.name
    if target.exists():
        target = bin_ / f"{comic.folder.name} {secrets.token_hex(3)}"
    shutil.move(str(comic.folder), target)
    return target
