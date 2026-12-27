"""
Saving a file whole: written beside it, then swapped in, so nobody ever reads half of one.

Windows refuses the swap while anyone has either file open (a page being read from it, the
antivirus), and refuses a read that lands on the swap. Both last a moment, so both are tried again.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")


def _patiently(do: Callable[[], T], wait_s: float) -> T:
    until = time.monotonic() + wait_s
    while True:
        try:
            return do()
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.01)


def swap_in(tmp: Path, path: Path, wait_s: float = 2.0) -> None:
    """`tmp` takes the place of `path`."""
    _patiently(lambda: tmp.replace(path), wait_s)


def read_text(path: Path, wait_s: float = 2.0) -> str:
    """What's in a file others may be saving."""
    return _patiently(lambda: path.read_text(encoding="utf-8"), wait_s)
