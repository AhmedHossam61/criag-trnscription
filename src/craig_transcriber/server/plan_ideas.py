"""
The AI's plan ideas, kept for whoever asked (rag/plan_ideas.py makes and checks them).

    data/plans/ideas.json
        {"batches":   {"<login>|guild" or "<login>|me|<character>": {made, model, kind, character, hash,
                       ideas: [{id, fp, title, why, objective, category, steps, sources: [{label, text, link}],
                               entities, similar?, dismissed?, plan?}], dropped: [why]},
                       "<login>|ask|guild" or "<login>|ask|me|<character>": the same, with the goal asked},
         "dismissed": {"<batch key>": [fp, ...]},
         "posted":    {"guild" or "<batch key>": {fp: plan id}}}

Ideas are the asker's alone, the guild's too, until they post one: then it's an ordinary plan.
One for a character is kept under the login and the character, so a login given another character
doesn't see the last one's. A goal asked is the asker's alone too, and goes with their login.
Nothing here is indexed, or in news or the plans' counts.
"""

from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path

from ..rag.rules import _read_json, _write_json


def login_key(name: str) -> str:
    """A login as a key's first part: a "|" in a name can't make it read as another login's key."""
    return name.lower().replace("%", "%25").replace("|", "%7c")


def owner(key: str) -> str:
    return key.split("|", 1)[0]


def batch_key(name: str, kind: str, character: str = "", mode: str = "suggest") -> str:
    who = login_key(name) + ("|ask" if mode == "ask" else "")
    return f"{who}|guild" if kind == "guild" else f"{who}|me|{character}"


def posted_scope(key: str) -> str:
    """Posted guild ideas are the guild's (anyone asking again shouldn't get them); one's own, theirs."""
    return "guild" if key.endswith("|guild") else key


class Ideas:
    def __init__(self, folder: Path):
        self.path = folder / "ideas.json"
        self._lock = threading.RLock()          # every read-change-write of the file
        # what's asked for now, kept in memory under one small lock (taken after the file's, never before):
        self._busy: dict[str, dict] = {}        # batch key -> its job {key, goal, epoch, token}: a second press doesn't ask
        self._busy_lock = threading.Lock()
        self._errors: dict[str, str] = {}       # batch key -> why its last ask failed, until it's asked again
        self._gone: dict[str, int] = {}         # login -> times forgotten: a job begun before is dead after

    def _live(self, job: dict) -> bool:
        """Under _busy_lock: the job is still its batch's, and its login wasn't removed since it began."""
        return self._gone.get(owner(job["key"]), 0) == job["epoch"] and self._busy.get(job["key"]) is job

    def error(self, key: str) -> str:
        with self._busy_lock:
            return self._errors.get(key, "")

    def fail(self, job: dict, why: str) -> None:
        with self._busy_lock:
            if self._live(job):
                self._errors[job["key"]] = why

    def clear_error(self, key: str) -> None:
        with self._busy_lock:
            self._errors.pop(key, None)

    def _read(self) -> dict:
        data = _read_json(self.path)
        return {"batches": data.get("batches", {}), "dismissed": data.get("dismissed", {}), "posted": data.get("posted", {})}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.path, data)

    def batch(self, key: str) -> dict | None:
        """Their ideas, less any posted since (by them, or as the guild's by another player)."""
        with self._lock:
            data = self._read()
        batch = data["batches"].get(key)
        if batch:
            posted = data["posted"].get(posted_scope(key), {})
            left = [i for i in batch["ideas"] if not i.get("plan") and i["fp"] not in posted]
            batch["posted_n"], batch["ideas"] = len(batch["ideas"]) - len(left), left
        return batch

    def hidden(self, key: str) -> set[str]:
        """The fingerprints not to offer again: dismissed by them, or posted already."""
        with self._lock:
            return self._hidden(self._read(), key)

    @staticmethod
    def _hidden(data: dict, key: str) -> set[str]:
        return set(data["dismissed"].get(key, [])) | set(data["posted"].get(posted_scope(key), {}))

    def forget(self, name: str) -> None:
        """A login removed: their ideas and dismissals go too, so whoever gets the name next starts with none."""
        login = login_key(name)
        with self._lock:
            with self._busy_lock:           # what they're asking for now goes too: its answer is never kept
                self._gone[login] = self._gone.get(login, 0) + 1
                self._busy = {k: v for k, v in self._busy.items() if owner(k) != login}
                self._errors = {k: v for k, v in self._errors.items() if owner(k) != login}
            data = self._read()
            for part in ("batches", "dismissed", "posted"):
                # "guild" (what's posted for the guild) is everyone's, whoever's login is called that
                data[part] = {k: v for k, v in data[part].items() if owner(k) != login or (part == "posted" and k == "guild")}
            self._write(data)

    def start(self, key: str, goal: str = "") -> dict | None:
        """The job for one ask (to save, fail and finish with), or None while that batch is asked for already."""
        with self._busy_lock:
            if key in self._busy:
                return None
            job = {"key": key, "goal": goal, "epoch": self._gone.get(owner(key), 0), "token": secrets.token_hex(4)}
            self._busy[key] = job
            return job

    def finish(self, job: dict) -> None:
        with self._busy_lock:
            if self._busy.get(job["key"]) is job:
                del self._busy[job["key"]]

    def asking(self, key: str) -> bool:
        with self._busy_lock:
            return key in self._busy

    def asked_now(self, key: str) -> str:
        """The goal being asked for now, if any."""
        with self._busy_lock:
            job = self._busy.get(key)
            return job["goal"] if job else ""

    def save(self, key: str, batch: dict, job: dict | None = None) -> dict | None:
        """The new ideas in place of the last ones (whose dismissals and posts are kept by fingerprint).
        None, and nothing kept, when the `job` that asked is dead: their login was removed meanwhile."""
        for idea in batch["ideas"]:
            idea["id"] = "i-" + secrets.token_hex(4)
        batch["made"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            with self._busy_lock:
                if job is not None and not self._live(job):
                    return None
            data = self._read()
            hidden = self._hidden(data, key)        # dismissed or posted while the AI was answering
            batch["ideas"] = [i for i in batch["ideas"] if i["fp"] not in hidden]
            data["batches"][key] = batch
            self._write(data)
        return batch

    def dismiss(self, key: str, idea_id: str, undo: bool = False) -> dict:
        with self._lock:
            data = self._read()
            idea = self._idea(data, key, idea_id)
            gone = data["dismissed"].setdefault(key, [])
            if undo:
                idea.pop("dismissed", None)
                data["dismissed"][key] = [f for f in gone if f != idea["fp"]]
            else:
                idea["dismissed"] = True
                if idea["fp"] not in gone:
                    gone.append(idea["fp"])
            self._write(data)
            return idea

    def post(self, key: str, idea_id: str, make_plan) -> dict:
        """
        Make the plan (make_plan(idea) -> plan) and remember it was posted, under one lock, so two
        presses can't post it twice. The ideas lock is taken before the plans' one, never after.
        """
        with self._lock:
            data = self._read()
            idea = self._idea(data, key, idea_id)
            if idea.get("plan") or idea["fp"] in data["posted"].get(posted_scope(key), {}):
                raise ValueError("it's a plan already")         # theirs, or another player's same idea
            plan = make_plan(idea)
            idea["plan"] = plan["id"]
            data["posted"].setdefault(posted_scope(key), {})[idea["fp"]] = plan["id"]
            self._write(data)
            return plan

    @staticmethod
    def _idea(data: dict, key: str, idea_id: str) -> dict:
        idea = next((i for i in (data["batches"].get(key) or {}).get("ideas", []) if i["id"] == idea_id), None)
        if idea is None:
            raise KeyError(idea_id)
        return idea
