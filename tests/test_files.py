"""Saving a file while someone has it open (files.py): Windows refuses the swap for that moment."""
import threading
import time

import pytest

from craig_transcriber.files import swap_in
from craig_transcriber.rag.rules import _read_json, _write_json


def test_a_file_open_somewhere_is_saved_once_it_is_let_go(tmp_path):
    path, tmp = tmp_path / "a.json", tmp_path / "a.tmp"
    path.write_text("old"), tmp.write_text("new")
    held = path.open()
    threading.Timer(0.2, held.close).start()
    swap_in(tmp, path)
    assert path.read_text() == "new" and not tmp.exists()


def test_a_file_never_let_go_says_so(tmp_path):
    path, tmp = tmp_path / "a.json", tmp_path / "a.tmp"
    path.write_text("old"), tmp.write_text("new")
    with path.open():
        try:
            swap_in(tmp, path, wait_s=0.1)
        except PermissionError:            # Windows; elsewhere an open file can be swapped
            assert path.read_text() == "old"


def test_pages_read_while_others_save(tmp_path):
    """Four readers and 200 saves: every save lands, every read is a whole file."""
    path, done, wrong = tmp_path / "a.json", threading.Event(), []
    _write_json(path, {"n": 0, "text": "x" * 20000})

    def read():
        while not done.is_set():
            try:
                if len(_read_json(path).get("text", "")) != 20000:
                    wrong.append("cut short")
            except Exception as exc:       # noqa: BLE001 -- whatever it is, the test says it
                wrong.append(repr(exc))
            time.sleep(0.003)
    readers = [threading.Thread(target=read) for _ in range(4)]
    for r in readers:
        r.start()
    try:
        for n in range(1, 201):
            _write_json(path, {"n": n, "text": "x" * 20000})
    finally:
        done.set()
        for r in readers:
            r.join()
    assert not wrong, wrong[:3]
    assert _read_json(path)["n"] == 200
