"""The lock the site and the scribe commands share while changing the lore."""

import subprocess
import sys
import textwrap
import time

import pytest

from craig_transcriber.rag.sharedlock import LoreBusy, SharedLock

HOLD = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, sys.argv[2])
    from pathlib import Path
    from craig_transcriber.rag.sharedlock import SharedLock
    with SharedLock(Path(sys.argv[1])):
        print("held", flush=True)
        time.sleep(float(sys.argv[3]))
""")


def holder(path, seconds):
    """Another program (as `scribe update` would be) holding the lock for a while."""
    src = str(__import__("craig_transcriber").__path__[0]).rsplit("craig_transcriber", 1)[0]
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(path), src, str(seconds)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_another_program_waits_its_turn(tmp_path):
    path = tmp_path / ".lock"
    p = holder(path, 1.0)
    try:
        started = time.monotonic()
        with SharedLock(path):                            # the site's change waits for the command's
            waited = time.monotonic() - started
        assert waited > 0.5
    finally:
        p.wait(10)

    p = holder(path, 3.0)
    try:
        with pytest.raises(LoreBusy):
            SharedLock(path, wait_s=0.3).acquire()
    finally:
        p.wait(10)


def test_one_program_takes_it_again_inside(tmp_path):
    lock = SharedLock(tmp_path / ".lock")
    with lock:
        with lock:                                        # a change calling another, in one thread
            pass
        assert lock._file is not None
    assert lock._file is None
