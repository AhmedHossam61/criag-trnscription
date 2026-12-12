"""
Names found elsewhere: the search agent checks the campaign's names on the web for ones an anime,
a game, a film or a book has already. Everyone reads the notes; a role with "origins" runs the search
and says when a note is wrong.
"""
from __future__ import annotations

import math
import threading
import time
import traceback

from fastapi import FastAPI, HTTPException, Request

from ...rag.origins import BATCH, Origins, campaign_names, name_key
from ..shared import OriginDismiss, OriginsCheck
from . import Site


def install(app: FastAPI, site: Site) -> None:
    can, engine, lore, require = site.can, site.engine, site.lore, site.require
    origins = Origins(lore.dir / "origins.json")

    def names() -> list[dict]:
        try:
            glossary = engine.glossary.current if engine.glossary.path else None
        except (OSError, ValueError):          # a glossary that can't be read: the pages' names still count
            glossary = None
        return campaign_names(lore, glossary)

    def view(request: Request) -> dict:
        """The names that look borrowed (dismissed ones too, marked), and how far the checking got."""
        current, kept = names(), origins.all()
        checked = [n | kept[n["key"]] for n in current if n["key"] in kept]
        return {"names": [n for n in checked if n.get("similar")], "checked": len(checked), "total": len(current),
                "status": origins.status, "can_check": can(request, "origins")}

    def run(todo: list[dict]) -> None:
        status = origins.status
        try:
            result = origins.check(engine.llm, todo, lambda s: status.update(s, running=True),
                                   stop=lambda: bool(status.get("cancel")))
            status.update(result)
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            status["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            status.update(running=False, finished=time.strftime("%H:%M"))

    @app.get("/api/origins")
    def origins_get(request: Request):
        return view(request)

    @app.post("/api/origins/check")
    def origins_check(request: Request, req: OriginsCheck | None = None):
        """Search the names not checked yet (or, redo, again) in the background: how many and how many calls first."""
        require(request, "origins", "check the names online")
        req = req or OriginsCheck()
        if origins.status.get("running"):
            raise HTTPException(409, "already checking the names")
        todo = origins.to_check(names(), req.redo, req.names or None)
        calls = math.ceil(len(todo) / BATCH)
        if not todo or req.dry_run:
            return {"started": False, "names": len(todo), "calls": calls}
        origins.status.clear()
        origins.status.update(running=True, total=len(todo), calls=calls, done=0, found=0, name="", error=None,
                              started=time.strftime("%H:%M"))
        threading.Thread(target=run, args=(todo,), daemon=True).start()
        return {"started": True, "names": len(todo), "calls": calls}

    @app.post("/api/origins/cancel")
    def origins_cancel(request: Request):
        """The check stops before its next batch of names (one AI call at most goes on); what it checked stays."""
        by = require(request, "origins", "check the names online")
        if origins.status.get("running"):
            origins.status.update(cancel=True, cancelled_by=by)
        return view(request)

    @app.put("/api/origins/dismiss")
    def origins_dismiss(request: Request, req: OriginDismiss):
        """Not the same at all: the note stops showing on the pages, and a new search leaves it so."""
        by = require(request, "origins", "say a name note is wrong")
        try:
            origins.dismiss(name_key(req.name), req.on, by)
        except KeyError as exc:
            raise HTTPException(404, f"{req.name} hasn't been checked") from exc
        return view(request)
