"""
Who's on the site now (presence.py): each open page says it's there, and who may see that asks for the list.
"""
from __future__ import annotations

from fastapi import FastAPI, Request
from pydantic import BaseModel, Field

from ..presence import PAGES, device_of
from . import Site


class HereRequest(BaseModel):
    tab: str = Field(min_length=1, max_length=40)          # which of their open pages, by a number it made up
    page: str = Field(default="", max_length=80)
    hidden: bool = False
    idle: float = Field(default=0, ge=0, le=10 ** 7)       # seconds since someone touched it


class LeftRequest(BaseModel):
    tab: str = Field(min_length=1, max_length=40)


def install(app: FastAPI, site: Site) -> None:
    auth, can, engine, presence, require = site.auth, site.can, site.engine, site.presence, site.require

    def page_name(page: str, request: Request) -> str:
        """What the page is called; "" when it isn't known, or is the plans and the one asking can't see those."""
        page = page.split("/")[0]                          # never which plan, NPC or session
        if page == "plans" and not can(request, "see_plans"):
            return ""
        if page in PAGES:
            return PAGES[page]
        c = next((c for c in engine.party.characters if c.id == page), None)
        return f"{c.name}'s page" if c else ""

    @app.post("/api/here")
    def here(request: Request, req: HereRequest):
        user = request.state.user
        if user:
            presence.here(user.name, req.tab, req.page.split("/")[0], req.hidden, req.idle,
                          device_of(request.headers.get("user-agent", "")))
        return {"ok": bool(user)}

    @app.post("/api/here/left")
    def left(request: Request, req: LeftRequest):
        user = request.state.user
        if user:
            presence.left(user.name, req.tab)
        return {"ok": bool(user)}

    @app.get("/api/here")
    def who_is_here(request: Request):
        """Who has the site open now, those using it first, and when each of the others was last here."""
        require(request, "see_online", "see who's on the site")
        me = request.state.user
        now, last, visits = presence.now(), presence.last(), site.visits.last()
        characters = {c.id: c.name for c in engine.party.characters}
        people, away = [], []
        for u in auth.users.values():
            who = {"name": u.name, "role": u.role, "you": bool(me) and u.name == me.name,
                   "character": u.character if u.character in characters else None}
            if u.name in now:
                people.append(who | now[u.name] | {"page": page_name(now[u.name]["page"], request)})
            else:         # from before this was kept: their last look at Home's news
                away.append(who | {"last": max(last.get(u.name, 0), visits.get(u.name, 0)) or None})
        people.sort(key=lambda p: (not p["using"], p["hidden"], p["idle_s"], p["name"].lower()))
        away.sort(key=lambda p: (-(p["last"] or 0), p["name"].lower()))
        return {"here": people, "away": away}
