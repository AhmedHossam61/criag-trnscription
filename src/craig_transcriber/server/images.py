"""
Smaller copies of big images for the site: portraits shown in small circles,
the emblem, comic covers. Each copy is made once, as WebP, and kept in
data/.cache/images under a name that changes when the original does.
Without Pillow, or for an image that is already small, the original is served.
A copy still asked for is marked so (its date, once a day); `prune`, once a
week, clears the copies nobody has asked for in KEEP_DAYS: those of pictures
changed or taken off since.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

WIDTHS = (96, 192, 384, 800, 1600)   # the sizes the pages ask for; anything else snaps to the next one up
_lock = threading.Lock()
KEEP_DAYS = 30
DAY = 86400


def snap(width: int | None) -> int | None:
    if not width:
        return None
    return next((w for w in WIDTHS if w >= width), WIDTHS[-1])


def sized(path: Path, width: int | None, cache_dir: Path) -> Path:
    """`path` at most `width` pixels wide, or `path` itself when that's no smaller."""
    width = snap(width)
    if width is None:
        return path
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return path
    st = path.stat()
    key = hashlib.sha1(f"{path.resolve()}|{st.st_mtime_ns}|{st.st_size}|{width}".encode()).hexdigest()[:20]
    out = cache_dir / f"{key}.webp"
    if out.exists():
        _used(out)
        return out
    with _lock:   # two requests for the same new image make it once
        if out.exists():
            return out
        try:
            with Image.open(path) as im:
                if (im.width <= width and st.st_size < 200_000) or getattr(im, "is_animated", False):
                    return path          # a smaller copy would stop a moving picture
                im = ImageOps.exif_transpose(im)
                if im.width > width:
                    im = im.resize((width, max(1, round(im.height * width / im.width))), Image.LANCZOS)
                im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp")
                im.save(tmp, "WEBP", quality=82, method=4)
                tmp.replace(out)
        except OSError:      # not an image Pillow can read: serve it as it is
            return path
    return out


def _used(copy: Path) -> None:
    """Mark a copy as still wanted, at most once a day."""
    try:
        if copy.stat().st_mtime < time.time() - DAY:
            os.utime(copy)
    except OSError:
        pass


def prune(cache_dir: Path, keep_days: int = KEEP_DAYS) -> int:
    """Take off the copies nobody has asked for in `keep_days`; how many went."""
    gone, old = 0, time.time() - keep_days * DAY
    for copy in cache_dir.glob("*.webp") if cache_dir.is_dir() else ():
        try:
            if copy.stat().st_mtime < old:
                copy.unlink()
                gone += 1
        except OSError:          # being served right now, or already gone
            pass
    return gone


def prune_weekly(cache_dir: Path, stop: threading.Event) -> None:
    """Prune a few minutes after the server starts, then once a week, until `stop` is set."""
    wait = 300.0
    while not stop.wait(wait):
        prune(cache_dir)
        wait = 7 * DAY


ICON_SIZES = (180, 192, 512)       # the iPhone's home screen, and Android's two
ICON_GROUND = (18, 20, 25)         # the dark theme's page (#121419)


def app_icon(emblem: Path | None, size: int, cache_dir: Path, letter: str = "") -> Path | None:
    """A square PNG for a phone's home screen: the emblem, a little in from the edges (phones cut the
    corners round) on the dark page colour; with no emblem, the party's first letter. None without Pillow."""
    if size not in ICON_SIZES:
        raise ValueError(f"icons come in {', '.join(map(str, ICON_SIZES))}")
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageOps
    except ImportError:
        return None
    if emblem is not None:
        st = emblem.stat()
        source = f"{emblem.resolve()}|{st.st_mtime_ns}|{st.st_size}"
    else:
        source = f"letter|{letter}"
    out = cache_dir / f"icon-{size}-{hashlib.sha1(source.encode()).hexdigest()[:12]}.png"
    if out.exists():
        _used(out)
        return out
    with _lock:
        if out.exists():
            return out
        icon = Image.new("RGB", (size, size), ICON_GROUND)
        inner = round(size * 0.72)              # Android's round mask keeps the middle 80%
        if emblem is not None:
            try:
                with Image.open(emblem) as im:
                    im = ImageOps.exif_transpose(im).convert("RGBA")
                    im.thumbnail((inner, inner), Image.LANCZOS)
                    icon.paste(im, ((size - im.width) // 2, (size - im.height) // 2), im)
            except OSError:
                emblem = None
        if emblem is None:
            draw = ImageDraw.Draw(icon)
            try:
                font = ImageFont.truetype("georgia.ttf", inner)
            except OSError:
                font = ImageFont.load_default(size=inner) if hasattr(ImageFont, "load_default") else None
            draw.text((size / 2, size / 2), (letter or "L")[:1].upper(), fill=(211, 174, 116), font=font, anchor="mm")
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp")
        icon.save(tmp, "PNG", optimize=True)
        tmp.replace(out)
    return out
