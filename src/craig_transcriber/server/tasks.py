"""
Tasks the DM (and admins, and whoever has Give tasks on Privileges) give the
players: read the recap and say if it's right, check an NPC's page, bring the
map of the city. Each has a title, what to do, a page of the site to look at if
there's one, a due date if there's one, and who it's for.

    data/tasks/tasks.json
    {"tasks": [{"id": "a1b2c3", "title": "Check the recap", "text": "...", "link": "recaps",
                "due": "2026-12-10", "to": ["Seif", "Rica"], "by": "Hazem", "added": "2026-12-04 20:15:00",
                "done": {"Seif": {"at": "2026-12-05 18:02:11", "reply": "Right, but it's Valthoraak"}},
                "mailed": {"Seif": "sent", "Rica": "no email address"},
                "reminded": {"Seif": "2026-12-10"}}]}      (the due day it reminded them of)

A player sees the tasks given to them, ticks theirs done with a reply if they
like (for a review, what they found), and can untick it. Whoever gives tasks sees
them all, and who's done what. Each player told is emailed (mailer.py), and again
the day before it's due if they haven't done it. One put on hold (`hold`: who, and
when) keeps its answers, but isn't counted or reminded of until it's taken off.
Deleting a task puts it aside (`deleted`), not away.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from datetime import date
from pathlib import Path

from ..rag.rules import _read_json, _write_json

STORE = "tasks.json"
MAX_TO = 30


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _text(text, limit: int) -> str:
    """A few paragraphs as typed, the blank lines between them kept."""
    lines = [" ".join(x.split()) for x in str(text or "").replace("\r", "").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:limit]


def _due(value) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("a due date is a day: 2026-12-10") from None


def _link(value) -> str:
    """A page of this site to look at: "npcs/abo-el-wafa", as after the # in its address. A whole
    address of the site, pasted from the address bar, is cut to that."""
    value = str(value or "").strip()
    if "#" in value:
        value = value.split("#", 1)[1]
    value = value.strip().strip("/")
    if value and not re.fullmatch(r"[\w\-./%]{1,200}", value):
        raise ValueError("the page to look at is one of this site's: copy its address from the address bar")
    return value


_LOCKS: dict[Path, threading.RLock] = {}


class Tasks:
    def __init__(self, folder: Path):
        self.path = folder / STORE
        # one lock for the file, held to read it too: the emails' thread writes while pages read, and
        # Windows won't swap in a new file while another thread has it open
        self._lock = _LOCKS.setdefault(self.path.resolve(), threading.RLock())

    def _stored(self) -> list[dict]:
        with self._lock:
            return _read_json(self.path).get("tasks", [])

    def _save(self, tasks: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.path, {"tasks": tasks})

    def all(self) -> list[dict]:
        """Every task not deleted, the newest first."""
        return sorted((t for t in self._stored() if not t.get("deleted")), key=lambda t: t["added"], reverse=True)

    def mine(self, name: str) -> list[dict]:
        key = name.lower()
        return [t for t in self.all() if any(n.lower() == key for n in t["to"])]

    def get(self, task_id: str) -> dict:
        for t in self.all():
            if t["id"] == task_id:
                return t
        raise KeyError(task_id)

    def open_for(self, name: str) -> int:
        """How many of the tasks given to them they haven't done, those on hold aside: the number beside Tasks."""
        return sum(name not in t.get("done", {}) and not t.get("hold") for t in self.mine(name))

    @staticmethod
    def _fields(fields: dict, people: dict[str, str]) -> dict:
        """`people`: who can be given a task, lower-cased name -> name."""
        out = {}
        if "title" in fields:
            out["title"] = _line(fields["title"], 140)
        if "text" in fields:
            out["text"] = _text(fields["text"], 4000)
        if "link" in fields:
            out["link"] = _link(fields["link"])
        if "due" in fields:
            out["due"] = _due(fields["due"])
        if "to" in fields:
            to = []
            for name in fields["to"] or []:
                found = people.get(str(name).strip().lower())
                if not found:
                    raise ValueError(f"there's nobody called {name} to give it to")
                if found not in to:
                    to.append(found)
            out["to"] = to[:MAX_TO]
        return out

    @staticmethod
    def _check(task: dict) -> None:
        if not task["title"]:
            raise ValueError("give the task a title: what it is in a few words")
        if not task["to"]:
            raise ValueError("choose who it's for")

    def add(self, fields: dict, by: str, people: dict[str, str]) -> dict:
        task = {"id": secrets.token_hex(3), "title": "", "text": "", "link": "", "due": "", "to": []}
        task |= self._fields(fields, people)
        self._check(task)
        task |= {"by": by, "added": _now(), "done": {}, "mailed": {}, "reminded": {}}
        with self._lock:
            tasks = self._stored()
            tasks.append(task)
            self._save(tasks)
        return task

    def _change(self, task_id: str, change) -> dict:
        with self._lock:
            tasks = self._stored()
            task = next((t for t in tasks if t["id"] == task_id and not t.get("deleted")), None)
            if task is None:
                raise KeyError(task_id)
            change(task)
            self._save(tasks)
            return task

    def change(self, task_id: str, fields: dict, by: str, people: dict[str, str]) -> tuple[dict, list[str]]:
        """The task changed, and who's new to it (to email)."""
        new: list[str] = []

        def apply(task):
            changed = task | self._fields(fields, people)
            self._check(changed)
            new.extend(n for n in changed["to"] if n not in task["to"])
            gone = [n for n in task["to"] if n not in changed["to"]]
            task |= changed | {"edited_by": by, "edited": _now()}
            # after the change, so it doesn't bring them back: given it again, they start it again
            for key in ("done", "mailed", "reminded"):
                task[key] = {n: v for n, v in task.get(key, {}).items() if n not in gone}
        return self._change(task_id, apply), new

    def delete(self, task_id: str, by: str) -> dict:
        def apply(task):
            task["deleted"] = {"by": by, "at": _now()}
        return self._change(task_id, apply)

    def hold(self, task_id: str, on: bool, by: str) -> tuple[dict, list[str]]:
        """The task put on hold, or taken off it, and who to email now: those added while it was on hold."""
        untold: list[str] = []

        def apply(task):
            if on:
                task.setdefault("hold", {"by": by, "at": _now()})
            elif task.pop("hold", None):
                untold.extend(n for n in task["to"] if n not in task.get("mailed", {}) and n not in task.get("done", {}))
        return self._change(task_id, apply), untold

    def tick(self, task_id: str, name: str, done: bool, reply: str = "") -> dict:
        """One of those it's for has done it (with what they found, if they say), or not after all."""
        def apply(task):
            mine = next((n for n in task["to"] if n.lower() == name.lower()), None)
            if mine is None:
                raise PermissionError("this task isn't yours")
            if done:
                task.setdefault("done", {})[mine] = {"at": _now(), "reply": _text(reply, 2000)}
            else:
                task.get("done", {}).pop(mine, None)
        return self._change(task_id, apply)

    def mailed(self, task_id: str, name: str, result: str, reminder: str = "") -> None:
        """How emailing someone about it went ("sent", or why not); `reminder`: the due day it reminded them of."""
        def apply(task):
            task.setdefault("mailed", {})[name] = result
            if reminder:
                task.setdefault("reminded", {})[name] = reminder
        try:
            self._change(task_id, apply)
        except KeyError:                    # deleted meanwhile
            pass

    def due_tomorrow(self, today: date) -> list[tuple[dict, str]]:
        """(task, name) for each player with a task due tomorrow, not done, and not reminded of that day yet
        (a reminder kept before was the day it went: today, for one due tomorrow)."""
        tomorrow = date.fromordinal(today.toordinal() + 1).isoformat()
        return [(t, n) for t in self.all() if t.get("due") == tomorrow and not t.get("hold") for n in t["to"]
                if n not in t.get("done", {}) and t.get("reminded", {}).get(n) not in (tomorrow, today.isoformat())]
