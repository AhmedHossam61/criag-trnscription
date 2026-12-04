"""
A lock the site and the scribe commands share, so `scribe update` finding NPCs
in a new session and someone renaming an NPC on the site at that moment don't
each write over the other's change. Inside one program it's an ordinary
re-entrant lock; across programs, a lock on a file beside what it guards
(data/lore/.lock), taken while the first holder in this program has it and
let go when the last lets go. The operating system lets go of it too if the
program dies, so a crash leaves nothing locked.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class LoreBusy(TimeoutError):
    """Another program held the lock for longer than anyone should."""


class SharedLock:
    def __init__(self, path: Path, wait_s: float = 120.0):
        self.path, self.wait_s = path, wait_s
        self._thread = threading.RLock()
        self._depth = 0
        self._file = None

    def acquire(self) -> bool:
        self._thread.acquire()
        if self._depth == 0:
            try:
                self._take()
            except BaseException:
                self._thread.release()
                raise
        self._depth += 1
        return True

    def release(self) -> None:
        self._depth -= 1
        try:
            if self._depth == 0:
                self._give()
        finally:
            self._thread.release()

    def __enter__(self) -> "SharedLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    def _take(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")
        until = time.monotonic() + self.wait_s
        while True:
            try:
                if os.name == "nt":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._file = f
                return
            except OSError:
                if time.monotonic() > until:
                    f.close()
                    raise LoreBusy(f"another program has held {self.path} for over {self.wait_s:.0f} s") from None
                time.sleep(0.05)

    def _give(self) -> None:
        f, self._file = self._file, None
        if f is None:
            return
        try:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()
