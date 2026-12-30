"""
Tasks given to the players, each emailed to them.
"""
from __future__ import annotations

import threading
from datetime import date

from fastapi import FastAPI, HTTPException, Request

from ..auth import check_email
from ..mailer import MailError
from ..shared import EmailRequest, TaskFields, TaskHold, TaskTick, sentence
from ..tasks import Tasks
from . import Site


def install(app: FastAPI, site: Site) -> None:
    auth, can, config, mailer, party = site.auth, site.can, site.config, site.mailer, site.party
    require, require_admin, state = site.require, site.require_admin, site.state

    # -- tasks given to the players (tasks.py), each emailed to them (mailer.py) ----------

    tasks = Tasks(config.root / "data" / "tasks")

    def task_call(action):
        try:
            return action()
        except KeyError as exc:
            raise HTTPException(404, "no such task") from exc
        except PermissionError as exc:
            raise HTTPException(403, sentence(str(exc))) from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    def task_people() -> dict[str, str]:
        return {u.name.lower(): u.name for u in auth.users.values()}

    def site_address(request: Request | None) -> str:
        """Where the players open the site, for the links in an email: site_url in rag.toml, else the
        address the last task was given from."""
        if config.server.site_url:
            return config.server.site_url.rstrip("/")
        if request is not None:
            state["site"] = str(request.base_url).rstrip("/")
        return state.get("site", "")

    def task_email(task: dict, reminder: bool, site: str) -> tuple[str, str]:
        when = date.fromisoformat(task["due"]).strftime("%A %d %B %Y").replace(" 0", " ") if task.get("due") else ""
        subject = f"Due tomorrow: {task['title']}" if reminder else f"A task for you: {task['title']}"
        lines = [f"A reminder: this task is due tomorrow ({when})." if reminder
                 else f"{task['by'] or 'The DM'} gave you a task on {party}'s lore site.", "", task["title"]]
        lines += ["", task["text"]] if task.get("text") else []
        lines += ["", f"Due: {when}"] if when and not reminder else []
        lines += ["", f"Look at: {site}/#{task['link']}" if site else f"Look at: the site's {task['link']} page"] if task.get("link") else []
        lines += ["", f"Your tasks, to tick it done: {site}/#tasks" if site else "Tick it done on the site's Tasks page."]
        return f"[{party}] {subject}", "\n".join(lines)

    def mail_task(task: dict, names: list[str], site: str, reminder: bool = False) -> None:
        """Email each of `names` about the task, in a thread of its own (Gmail can take seconds); how it
        went is kept on the task for whoever gave it."""
        def run():
            subject, body = task_email(task, reminder, site)
            for name in names:
                user = auth.users.get(name.lower())
                if not user or not user.email:
                    result = "no email address"
                else:
                    try:
                        mailer.send(user.email, subject, body, from_name=f"{party} Lore")
                        result = "sent"
                    except MailError as exc:
                        result = str(exc)
                # a reminder is for the day it's due (moved, it reminds again); one that failed is tried next hour
                tasks.mailed(task["id"], name, result,
                             reminder=task["due"] if reminder and result in ("sent", "no email address") else "")
        if names:
            threading.Thread(target=run, daemon=True).start()

    def remind_tasks(stop: threading.Event) -> None:
        """Every hour: whoever has a task due tomorrow, not done, gets one reminder."""
        while not stop.wait(60 if not state.get("reminded") else 3600):
            state["reminded"] = True
            due: dict[str, tuple[dict, list[str]]] = {}
            for task, name in tasks.due_tomorrow(date.today()):
                due.setdefault(task["id"], (task, []))[1].append(name)
            for task, names in due.values():
                mail_task(task, names, site_address(None), reminder=True)

    def tasks_view(request: Request) -> dict:
        user, giver = request.state.user, can(request, "tasks")
        me = user.name if user else ""

        def own(t: dict) -> dict:       # a player sees their own reply, not the others'
            done = t.get("done", {})
            return {k: v for k, v in t.items() if k not in ("done", "mailed", "reminded")} | {
                "done": {me: done[me]} if me in done else {}, "others_done": len([n for n in done if n != me])}
        people = [{"name": u.name, "role": u.role, "email": bool(u.email)} for u in auth.users.values()] if giver else []
        return {"mine": [own(t) for t in tasks.mine(me)] if me else [], "given": tasks.all() if giver else [],
                "can_give": giver, "people": people, "me": me, "my_email": user.email if user else "",
                "mail": {"ready": mailer.ready(), "from": mailer.sender if giver else ""}}

    @app.get("/api/tasks")
    def tasks_list(request: Request):
        return tasks_view(request)

    @app.post("/api/tasks")
    def tasks_add(request: Request, req: TaskFields):
        by = require(request, "tasks", "give tasks")
        task = task_call(lambda: tasks.add(req.model_dump(exclude_none=True), by, task_people()))
        mail_task(task, task["to"], site_address(request))
        return tasks_view(request) | {"task": task["id"]}

    @app.put("/api/tasks/{task_id}")
    def tasks_change(request: Request, task_id: str, req: TaskFields):
        by = require(request, "tasks", "change tasks")
        task, new = task_call(lambda: tasks.change(task_id, req.model_dump(exclude_none=True), by, task_people()))
        mail_task(task, [] if task.get("hold") else new, site_address(request))    # on hold: told when it's taken off
        return tasks_view(request)

    @app.put("/api/tasks/{task_id}/hold")
    def tasks_hold(request: Request, task_id: str, req: TaskHold):
        by = require(request, "tasks", "put tasks on hold")
        task, untold = task_call(lambda: tasks.hold(task_id, req.hold, by))
        mail_task(task, untold, site_address(request))
        return tasks_view(request)

    @app.delete("/api/tasks/{task_id}")
    def tasks_delete(request: Request, task_id: str):
        by = require(request, "tasks", "delete tasks")
        task_call(lambda: tasks.delete(task_id, by))
        return tasks_view(request)

    @app.post("/api/tasks/{task_id}/email")
    def tasks_email_again(request: Request, task_id: str):
        """Email those who haven't done it again (after they gave an address, say)."""
        require(request, "tasks", "email tasks")
        task = task_call(lambda: tasks.get(task_id))
        mail_task(task, [n for n in task["to"] if n not in task.get("done", {})], site_address(request))
        return tasks_view(request)

    @app.post("/api/tasks/test-email")
    def tasks_test_email(request: Request):
        """A test email to whoever gives tasks (their own address, else the Gmail it's sent from), sent
        now and not in a thread, so a wrong App Password shows here at once, with the reason."""
        require(request, "tasks", "send a test email")
        user = request.state.user
        to = (user.email if user else "") or mailer.sender
        if not to:
            raise HTTPException(422, "No Gmail set up to send from: GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env.")
        try:
            mailer.send(to, f"[{party}] A test email",
                        f"This is the test email sent from {party}'s lore site"
                        f"{f' by {user.name}' if user else ''}. Tasks will be emailed the same way.",
                        from_name=f"{party} Lore")
        except MailError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return {"sent_to": to}

    @app.put("/api/tasks/{task_id}/done")
    def tasks_tick(request: Request, task_id: str, req: TaskTick):
        if not request.state.user:
            raise HTTPException(400, "sign in to tick your tasks")
        task_call(lambda: tasks.tick(task_id, request.state.user.name, req.done, req.reply))
        return tasks_view(request)

    @app.put("/api/me/email")
    def my_email(request: Request, req: EmailRequest):
        """A player gives the address their tasks are emailed to (or takes it away)."""
        user = request.state.user
        if not user:
            raise HTTPException(400, "there are no logins on this site, so nobody to email")
        return {"email": set_email(user.name, req.email)}

    @app.put("/api/users/{name}/email")
    def user_email(request: Request, name: str, req: EmailRequest):
        require_admin(request, "change someone's email address")
        return {"name": name, "email": set_email(name, req.email)}

    def set_email(name: str, email: str) -> str:
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        try:
            users[key].email = check_email(email)
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        auth.save(list(users.values()))
        return users[key].email

    site.keep(remind_tasks=remind_tasks, tasks=tasks)
