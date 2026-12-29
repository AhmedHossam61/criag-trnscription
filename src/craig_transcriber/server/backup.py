"""
A nightly backup of everything the site changes, as one zip in data/backups:

    config/            logins, privileges, the glossary, the roster and the settings
    data/lore/         notes, places, NPCs, what the players wrote, their stories
    data/knowledge/    what the AI found in each session, asked and proposed (the Knowledge page)
    data/plans/        the guild's plans and everyone's own
    data/tasks/        the tasks given to the players, and their replies
    data/rules/        house rules, and the rulings found in the sessions
    data/art/          pictures and voice samples put up, and what the clones said
    data/documents/    the library: the files put up on the site
    data/transcripts/  the sessions, with the numbers and names given on the site
    data/Maps/         the maps, the pins on them (maps.json) and the travel times (routes.json)
    data/sound.json    each player's sound settings
    data/visits.json   when each player was last here, for what's new
    data/usage.json    each player's share of the AI calls, and the questions asked today
    data/voices.npz    the speakers' voice prints, that tell phone recordings who is speaking
    assets/comics/     the comics, with the ones added on the site
    data/.deleted/     what Delete and Reset took off a session, kept to bring back by hand

Left out: the rulebook PDFs (data/Books), the index (`scribe rag ingest` makes it
again), the recordings, and what data/.cache keeps. It runs inside `scribe serve`
at `backup_hour` by this PC's clock, and when the server starts if the last one is
a day old; admins make one at once with Back up now, on the People page. The newest
`backups_kept` stay. To restore one: stop the server, unzip it into the project
folder (it holds config/ and data/ as they were), and start it again.
"""

from __future__ import annotations

import re
import threading
import time
import traceback
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

INCLUDE = ("config", "data/lore", "data/knowledge", "data/plans", "data/tasks", "data/rules", "data/art", "data/documents", "data/transcripts",
           "data/Maps", "data/sound.json", "data/visits.json", "data/usage.json", "data/voices.npz", "assets/comics",
           "data/.deleted")
# Already squeezed: stored as they are, which is as small and much quicker
STORED = {".png", ".jpg", ".jpeg", ".jfif", ".webp", ".gif", ".mp4", ".webm", ".mp3", ".m4a", ".ogg", ".opus", ".aac",
          ".pdf", ".docx", ".zip", ".npz"}
NAME = re.compile(r"lore-\d{4}-\d\d-\d\d_\d{4}(-\d+)?\.zip")


def next_run(now: datetime, hour: int) -> datetime:
    """The next time it's `hour` o'clock."""
    run = now.replace(hour=hour % 24, minute=0, second=0, microsecond=0)
    return run if run > now else run + timedelta(days=1)


class Backups:
    def __init__(self, root: Path, folder: Path, keep: int = 14, hour: int = 3):
        self.root, self.dir, self.keep, self.hour = root, folder, keep, hour
        self.error = ""                     # what went wrong the last time, for the page
        self._lock = threading.Lock()

    def path(self, name: str) -> Path:
        if not NAME.fullmatch(name):
            raise KeyError(name)
        return self.dir / name

    def list(self) -> list[dict]:
        """The backups kept, the newest first: name, size, when and by whom."""
        found = []
        for path in self.dir.glob("lore-*.zip") if self.dir.is_dir() else ():
            if not (m := NAME.fullmatch(path.name)):
                continue
            try:
                with zipfile.ZipFile(path) as z:
                    by, files = z.comment.decode("utf-8", "replace"), len(z.infolist())
            except (OSError, zipfile.BadZipFile):
                continue
            stat = path.stat()
            found.append(((stat.st_mtime_ns, int(m.group(1)[1:]) if m.group(1) else 1), {
                "name": path.name, "size": stat.st_size, "files": files, "by": by,
                "made": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")}))
        return [b for _, b in sorted(found, key=lambda f: f[0], reverse=True)]

    def _files(self):
        for part in INCLUDE:
            top = self.root / part
            for path in sorted(top.rglob("*")) if top.is_dir() else [top] if top.is_file() else []:
                if path.is_file() and path.suffix not in (".tmp", ".lock"):
                    yield path

    def make(self, by: str = "") -> dict:
        """One backup now. `by`: who asked ("" for the nightly one)."""
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
            name, n = f"lore-{stamp}.zip", 1
            while (self.dir / name).exists():
                n += 1
                name = f"lore-{stamp}-{n}.zip"
            part = self.dir / (name + ".part")
            try:
                with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                    z.comment = (f"Backed up by {by}" if by else "The nightly backup").encode("utf-8")
                    for path in self._files():
                        kind = zipfile.ZIP_STORED if path.suffix.lower() in STORED else zipfile.ZIP_DEFLATED
                        z.write(path, path.relative_to(self.root).as_posix(), compress_type=kind)
                part.replace(self.dir / name)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            self._prune()
            self.error = ""
        return next(b for b in self.list() if b["name"] == name)

    def _prune(self) -> None:
        if self.keep > 0:
            for old in self.list()[self.keep:]:
                (self.dir / old["name"]).unlink(missing_ok=True)

    def due(self) -> bool:
        """Whether the last backup is most of a day old (or there's none)."""
        kept = self.list()
        return not kept or datetime.now() - datetime.fromisoformat(kept[0]["made"]) > timedelta(hours=20)

    def _nightly(self) -> None:
        try:
            self.make()
        except Exception as exc:  # noqa: BLE001 -- shown on the People page; tried again the next night
            traceback.print_exc()
            self.error = f"The last backup didn't work: {type(exc).__name__}: {exc}"

    def run(self, stop: threading.Event, first: float = 60.0) -> None:
        """Back up every night until `stop` is set; a minute after starting too, when the last one is old."""
        if not stop.wait(first) and self.due():
            self._nightly()
        while not stop.wait(max(1.0, (next_run(datetime.now(), self.hour) - datetime.now()).total_seconds())):
            self._nightly()
            time.sleep(1)                   # past the hour, so the next wait is a day long
