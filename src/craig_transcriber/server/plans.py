"""
The guild's plans, kept from the DM and from the chats.

    data/plans/plans.json     every plan, with its steps, comments and who is in or against
    data/plans/changes.json   changes to guild plans for an admin to accept, and the decided ones
    data/plans/seen.json      when each person last opened Plans (what's new since)

A guild plan is seen by every player: any login but the DM's. Any of them can
post one; after that an admin changes it directly, and the others send a change
for an admin to accept. It is the guild's for good, never private again: an
admin deletes it, and its author asks an admin to, the same way as a change.
A private plan is its author's: they choose who sees it (the DM too, if they
like), and only they change it. Whoever sees a plan can tick its steps, comment,
and say they're in or against.

Deleting only puts a plan aside, with its steps, comments, votes and the changes
waiting on it: an admin restores a guild plan, its author a private one.

Each plan has a category, what it's about (rag/plan_ideas.CATEGORIES), or none ("", unsorted):
its author sorts their own; a guild plan is sorted by whoever has "Sort guild plans", directly if
they run the plans, else as a change an admin accepts.

Nothing here is indexed: the chats and their search never read plans.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..rag.plan_ideas import CATEGORIES
from ..rag.rules import _read_json, _write_json

STATUSES = {"idea": "Idea", "underway": "Underway", "done": "Done", "dropped": "Dropped"}
FIELDS = {"title": "Title", "text": "The plan", "status": "Status", "steps": "Steps", "outcome": "What came of it",
          "category": "Category"}
MAX_STEPS = 40


@dataclass(frozen=True)
class Viewer:
    name: str               # "" without logins
    player: bool            # any login but the DM's: sees the guild's plans
    admin: bool             # accepts changes to guild plans, and changes them directly
    sort: bool = True       # gives a guild plan its category (their own plans, always)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _clean(text: str, limit: int) -> str:
    return str(text or "").strip()[:limit]


def _same(a: str, b: str) -> bool:
    return a.lower() == b.lower()


class Plans:
    def __init__(self, folder: Path):
        self.dir = folder
        self._lock = threading.RLock()

    # -- storage ---------------------------------------------------------------

    def _plans(self) -> list[dict]:
        return _read_json(self.dir / "plans.json").get("plans", [])

    def snapshot(self) -> list[dict]:
        """Every plan as it is now, read under the lock (for the AI's ideas: rag/plan_ideas.py)."""
        with self._lock:
            return self._plans()

    def _save(self, plans: list[dict]) -> None:
        _write_json(self.dir / "plans.json", {"plans": plans})

    def _changes(self) -> list[dict]:
        return _read_json(self.dir / "changes.json").get("changes", [])

    def _save_changes(self, changes: list[dict]) -> None:
        _write_json(self.dir / "changes.json", {"changes": changes[-2000:]})

    def _find(self, plans: list[dict], plan_id: str, me: Viewer) -> dict:
        """The plan, if they may see it: KeyError otherwise, so the DM can't even tell a guild plan exists."""
        plan = next((p for p in plans if p["id"] == plan_id), None)
        if plan is None or plan.get("deleted") or not self.can_see(plan, me):
            raise KeyError(plan_id)
        return plan

    # -- who sees what ------------------------------------------------------------

    @staticmethod
    def can_see(plan: dict, me: Viewer) -> bool:
        if plan["guild"]:
            return me.player
        return _same(plan["by"], me.name) or any(_same(n, me.name) for n in plan["share"])

    @staticmethod
    def can_restore(plan: dict, me: Viewer) -> bool:
        return me.player and me.admin if plan["guild"] else _same(plan["by"], me.name)

    def visible(self, me: Viewer) -> list[dict]:
        return [p for p in self._plans() if not p.get("deleted") and self.can_see(p, me)]

    def deleted(self, me: Viewer) -> list[dict]:
        """The deleted plans they can restore, the last deleted first."""
        return sorted((p for p in self._plans() if p.get("deleted") and self.can_restore(p, me)),
                      key=lambda p: p["deleted"], reverse=True)

    def titles(self) -> dict[str, str]:
        """Every guild plan's title, deleted ones too: the changes to them name them by it."""
        return {p["id"]: p["title"] for p in self._plans() if p["guild"]}

    def shared_with(self, share: list[str], people: list[str], me: Viewer) -> list[str]:
        """Their names as the logins spell them; ValueError for someone who can't sign in."""
        known = {n.lower(): n for n in people}
        out = []
        for name in share:
            key = str(name).strip().lower()
            if not key or key == me.name.lower():
                continue
            if key not in known:
                raise ValueError(f"no one called {name} can sign in")
            if known[key] not in out:
                out.append(known[key])
        return out

    # -- writing a plan -------------------------------------------------------------

    @staticmethod
    def _steps(steps: list, current: list[dict]) -> list[dict]:
        """The steps as written; one already there keeps whether it's done (editing never unticks)."""
        old = {s["id"]: s for s in current}
        out = []
        for s in steps[:MAX_STEPS]:
            if not isinstance(s, dict):
                continue
            text = _clean(s.get("text"), 300)
            if not text:
                continue
            sid = str(s.get("id") or "")
            kept = old.get(sid)
            out.append({"id": sid if kept else "s-" + secrets.token_hex(3), "text": text, "who": _clean(s.get("who"), 40),
                        "done": kept["done"] if kept else False, "done_by": kept.get("done_by", "") if kept else ""})
        return out

    def _fields(self, fields: dict, plan: dict | None) -> dict:
        """What can be written: title, text, status and steps, cleaned. ValueError on a bad one."""
        out = {}
        if "title" in fields:
            out["title"] = _clean(fields["title"], 120)
            if not out["title"]:
                raise ValueError("give it a title")
        if "text" in fields:
            out["text"] = _clean(fields["text"], 8000)
        if "status" in fields:
            if fields["status"] not in STATUSES:
                raise ValueError(f"the status is one of {', '.join(STATUSES)}")
            out["status"] = fields["status"]
        if "steps" in fields:
            out["steps"] = self._steps(fields["steps"] or [], plan["steps"] if plan else [])
        if "outcome" in fields:
            out["outcome"] = _clean(fields["outcome"], 2000)
        if "category" in fields:
            out["category"] = str(fields["category"] or "")
            if out["category"] and out["category"] not in CATEGORIES:
                raise ValueError(f"the category is one of {', '.join(CATEGORIES)}, or none")
        return out

    @staticmethod
    def _may_sort(guild: bool, me: Viewer) -> None:
        if guild and not me.sort:
            raise PermissionError("your role can't sort guild plans; an admin can allow it on the Privileges page")

    def create(self, fields: dict, me: Viewer, guild: bool, share: list[str]) -> dict:
        if not me.player:
            raise PermissionError("plans are the players'")
        data = self._fields({"title": "", "text": "", "status": "idea", "steps": [], "outcome": "", "category": "", **fields}, None)
        if data["status"] != "done":
            data["outcome"] = ""                # what came of it is a done plan's
        if data["category"]:
            self._may_sort(guild, me)
        now = _now()
        plan = {"id": "p-" + secrets.token_hex(4), **data, "status_since": now, "guild": guild, "share": [] if guild else share,
                "by": me.name, "created": now, "edited": "", "edited_by": "", "updated": now, "updated_by": me.name,
                "comments": [], "votes": {}}
        with self._lock:
            plans = self._plans()
            plans.append(plan)
            self._save(plans)
        return plan

    def edit(self, plan_id: str, fields: dict, me: Viewer, why: str = "") -> dict:
        """
        Change it: {"plan"} when it went in, {"change"} when it waits for an admin
        (a guild plan changed by someone who isn't one). Sending again replaces
        your waiting change to that plan.
        """
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            data = self._fields(fields, plan)
            if data.get("status", plan["status"]) != "done" and ("outcome" in data or plan.get("outcome")):
                data["outcome"] = ""            # reopened (or not done yet): what came of it goes with it
            changed = {k: v for k, v in data.items() if v != plan.get(k, "")}      # older plans have no outcome, or category
            if "category" in changed:
                self._may_sort(plan["guild"], me)
            if plan["guild"] and not me.admin:
                if not changed:
                    raise ValueError("nothing changed")
                return {"change": self._propose(plan, changed, me, why)}
            if not plan["guild"] and not _same(plan["by"], me.name):
                raise PermissionError(f"only {plan['by']} can change it")
            if changed:
                self._apply(plan, changed, me.name)
                self._save(plans)
            return {"plan": plan}

    def _apply(self, plan: dict, fields: dict, by: str) -> None:
        if "steps" in fields:          # ticked meanwhile: stays ticked
            fields = {**fields, "steps": self._steps(fields["steps"], plan["steps"])}
        if "status" in fields and fields["status"] != plan.get("status"):
            plan["status_since"] = _now()       # "done before Session 21": what came of it is in the sessions after
        plan.update(fields)
        plan["edited"] = plan["updated"] = _now()
        plan["edited_by"] = plan["updated_by"] = by

    def share(self, plan_id: str, me: Viewer, guild: bool, share: list[str]) -> dict:
        """Who sees a private plan; or give it to the guild (for good: it's theirs then)."""
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            if plan["guild"]:
                raise ValueError("it's the guild's: an admin can delete it, but it can't go back to being private")
            if not _same(plan["by"], me.name):
                raise PermissionError(f"only {plan['by']} chooses who sees it")
            if guild and not me.player:
                raise PermissionError("guild plans are the players'")
            if guild and plan.get("category") and not me.sort:
                plan["category"] = ""           # sorted as their own; the guild's are sorted by whoever may
            plan["guild"], plan["share"] = guild, [] if guild else share
            plan["updated"], plan["updated_by"] = _now(), me.name
            self._save(plans)
            return plan

    def delete(self, plan_id: str, me: Viewer, why: str = "") -> dict:
        """
        Delete it: {"deleted"} when it went, {"change"} when it waits for an admin
        (a guild plan's author who isn't one asks, as with a change). It can be restored.
        """
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            if plan["guild"] and not me.admin:
                if not _same(plan["by"], me.name):
                    raise PermissionError(f"only {plan['by']} can ask to delete it, and an admin delete it")
                return {"change": self._propose_removal(plan, me, why)}
            if not plan["guild"] and not _same(plan["by"], me.name):
                raise PermissionError(f"only {plan['by']} can delete it")
            self._put_aside(plan, me)
            self._save(plans)
            return {"deleted": plan_id}

    @staticmethod
    def _put_aside(plan: dict, me: Viewer, asked: dict | None = None) -> None:
        plan["deleted"], plan["deleted_by"] = _now(), me.name
        plan["deleted_for"], plan["deleted_asked_by"] = (asked["id"], asked["by"]) if asked else ("", "")   # the request it answered

    def restore(self, plan_id: str, me: Viewer) -> dict:
        """A deleted plan back as it was: a guild plan by an admin, a private one by its author."""
        with self._lock:
            plans = self._plans()
            plan = next((p for p in plans if p["id"] == plan_id and p.get("deleted")), None)
            if plan is None or not self.can_see(plan, me):
                raise KeyError(plan_id)
            if not self.can_restore(plan, me):
                raise PermissionError("only an admin can restore a guild plan" if plan["guild"] else f"only {plan['by']} can restore it")
            if plan.get("deleted_for"):
                changes = self._changes()
                for c in changes:
                    if c["id"] == plan["deleted_for"]:
                        c.update(restored=_now(), restored_by=me.name)
                self._save_changes(changes)
            for key in ("deleted", "deleted_by", "deleted_for", "deleted_asked_by"):
                plan.pop(key, None)
            return self._touch(plans, plan, me)

    # -- what anyone who sees it can do -----------------------------------------------

    def _touch(self, plans: list[dict], plan: dict, me: Viewer) -> dict:
        plan["updated"], plan["updated_by"] = _now(), me.name
        self._save(plans)
        return plan

    def tick(self, plan_id: str, step_id: str, done: bool, me: Viewer) -> dict:
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            step = next((s for s in plan["steps"] if s["id"] == step_id), None)
            if step is None:
                raise KeyError(step_id)
            step["done"], step["done_by"] = bool(done), me.name if done else ""
            return self._touch(plans, plan, me)

    def vote(self, plan_id: str, me: Viewer, backing: bool | None) -> dict:
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            if backing is None:
                plan["votes"].pop(me.name.lower(), None)
            else:
                plan["votes"][me.name.lower()] = {"by": me.name, "in": bool(backing), "when": _now()}
            return self._touch(plans, plan, me)

    def comment(self, plan_id: str, text: str, me: Viewer) -> dict:
        text = _clean(text, 2000)
        if not text:
            raise ValueError("write something first")
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            plan["comments"].append({"id": "m-" + secrets.token_hex(3), "by": me.name, "text": text, "when": _now()})
            return self._touch(plans, plan, me)

    def uncomment(self, plan_id: str, comment_id: str, me: Viewer) -> dict:
        """Your own comment; an admin, any on a guild plan; the author, any on their private plan."""
        with self._lock:
            plans = self._plans()
            plan = self._find(plans, plan_id, me)
            c = next((c for c in plan["comments"] if c["id"] == comment_id), None)
            if c is None:
                raise KeyError(comment_id)
            if not (_same(c["by"], me.name) or (plan["guild"] and me.admin) or (not plan["guild"] and _same(plan["by"], me.name))):
                raise PermissionError("only who wrote it can take it away")
            plan["comments"].remove(c)
            self._save(plans)
            return plan

    # -- changes to guild plans, for an admin ---------------------------------------------

    def _propose(self, plan: dict, fields: dict, me: Viewer, why: str) -> dict:
        changes = self._changes()
        before = {k: plan.get(k) for k in fields}
        mine = next((c for c in changes if c["plan"] == plan["id"] and c["status"] == "pending" and _same(c["by"], me.name)
                     and not c.get("remove")), None)
        if mine:
            mine.update(fields=fields, before=before, why=_clean(why, 300), revised=_now())
        else:
            mine = {"id": "c-" + secrets.token_hex(4), "plan": plan["id"], "by": me.name, "fields": fields, "before": before,
                    "why": _clean(why, 300), "created": _now(), "status": "pending"}
            changes.append(mine)
        self._save_changes(changes)
        return mine

    def _propose_removal(self, plan: dict, me: Viewer, why: str) -> dict:
        """Its author asking to delete it; asking again only changes why."""
        changes = self._changes()
        mine = next((c for c in changes if c["plan"] == plan["id"] and c["status"] == "pending" and _same(c["by"], me.name)
                     and c.get("remove")), None)
        if mine:
            mine.update(why=_clean(why, 300), revised=_now())
        else:
            mine = {"id": "c-" + secrets.token_hex(4), "plan": plan["id"], "by": me.name, "remove": True,
                    "fields": {}, "before": {}, "why": _clean(why, 300), "created": _now(), "status": "pending"}
            changes.append(mine)
        self._save_changes(changes)
        return mine

    def changes(self, me: Viewer) -> list[dict]:
        """For players: every change waiting, and their own decided ones; an admin, the decided ones too."""
        if not me.player:
            return []
        return [c for c in self._changes()
                if c["status"] == "pending" or me.admin or _same(c["by"], me.name)]

    def decide(self, change_id: str, me: Viewer, accept: bool, reply: str = "") -> dict:
        if not me.admin:
            raise PermissionError("only an admin can accept or decline a change to a guild plan")
        with self._lock:
            changes = self._changes()
            c = next((c for c in changes if c["id"] == change_id), None)
            if c is None:
                raise KeyError(change_id)
            if c["status"] != "pending":
                raise ValueError(f"already {c['status']}")
            plans = self._plans()
            plan = self._find(plans, c["plan"], me)
            c.update(status="accepted" if accept else "declined", decided=_now(), decided_by=me.name, reply=_clean(reply, 300))
            if accept and c.get("remove"):
                self._put_aside(plan, me, c)
            else:
                if accept:
                    self._apply(plan, dict(c["fields"]), c["by"])
                    plan["accepted_by"] = me.name
                plan["updated"], plan["updated_by"] = _now(), me.name
            self._save(plans)
            self._save_changes(changes)
            return c

    def withdraw(self, change_id: str, me: Viewer) -> None:
        with self._lock:
            changes = self._changes()
            c = next((c for c in changes if c["id"] == change_id and c["status"] == "pending"), None)
            if c is None or not _same(c["by"], me.name):
                raise KeyError(change_id)
            self._save_changes([x for x in changes if x is not c])

    # -- what's new -----------------------------------------------------------------------

    def _seen(self) -> dict:
        return _read_json(self.dir / "seen.json")

    def seen(self, me: Viewer) -> str:
        return self._seen().get(me.name.lower(), "")

    def mark_seen(self, me: Viewer) -> None:
        with self._lock:
            seen = self._seen()
            seen[me.name.lower()] = _now()
            _write_json(self.dir / "seen.json", seen)

    def news(self, plan: dict, me: Viewer, since: str) -> bool:
        return plan["updated"] > since and not _same(plan["updated_by"], me.name)

    def counts(self, me: Viewer) -> dict:
        """For the status line: whether they have a Plans page at all, what's new, what waits for them."""
        plans, since = self.visible(me), self.seen(me)
        here = {p["id"] for p in plans}            # a deleted plan's changes wait for it to come back
        return {"open": me.player or bool(plans), "player": me.player,
                "news": sum(self.news(p, me, since) for p in plans),
                "waiting": sum(c["status"] == "pending" and c["plan"] in here for c in self._changes()) if me.admin else 0}
