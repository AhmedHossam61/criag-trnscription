"""
NPCs, and finding NPCs, places and items in the sessions.
"""
from __future__ import annotations

import threading
import time
import traceback

from fastapi import FastAPI, HTTPException, Request

from ...rag.lore import (described, find_days, find_items, find_links, find_npcs, find_places, plan_day_search,
                         plan_item_search, plan_link_search, plan_npc_search, plan_place_search)
from ..shared import DayNot, DaysSet, ExtractRequest, LinkRequest, MergeRequest, OnRequest, RankRequest, sentence
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _after_change, _reindex_soon, can, engine = site._after_change, site._reindex_soon, site.can, site.engine
    lore, require, who = site.lore, site.require, site.who

    # -- NPCs -------------------------------------------------------------------

    def updated(page: dict, last: dict | None) -> dict:
        """When a page last changed and who changed it: added, edited, or its latest accepted change."""
        stamps = [(page.get("added", ""), page.get("by", "")), (page.get("edited", ""), page.get("edited_by", ""))]
        if last:
            stamps.append((last["when"], last["by"]))   # to the minute, so it sorts above a plain day
        when, by = max(stamps, key=lambda s: s[0])
        return {"updated": when, "updated_by": by}

    def npc_card(npc: dict, starred: set, important: set, sessions: dict, changed: dict | None = None) -> dict:
        """sessions: id -> (order, current title), so a session numbered since shows its new name.
        changed: each NPC's latest accepted change (lore.last_changes), read once for a whole list."""
        seen = npc.get("seen", [])
        ids = sorted(dict.fromkeys(s["session"] for s in seen), key=lambda i: sessions.get(i, (1e9, ""))[0])
        title = lambda i: sessions.get(i, (0, ""))[1]
        changed = lore.last_changes("npc") if changed is None else changed
        return {"id": npc["id"], "name": npc["name"], "aliases": npc.get("aliases", []),
                "summary": npc.get("summary", ""), "sessions": len(ids), "moments": len(seen),
                "first": title(ids[0]) if ids else "", "last": title(ids[-1]) if ids else "",
                "last_n": sessions.get(ids[-1], (-1, ""))[0] if ids else -1, "session_ids": ids,
                "starred": npc["id"] in starred, "important": npc["id"] in important, "rank": npc.get("rank", ""),
                "found": bool(npc.get("found")), "edited_by": npc.get("edited_by", ""), "by": npc.get("by", ""),
                "added": npc.get("added", "")} | described(seen) | updated(npc, changed.get(npc["id"]))

    def session_order() -> dict:
        """Every session read for NPCs and places, in order: a session with only notes too (notes-<number>)."""
        return {s["id"]: (n, s["title"]) for n, s in enumerate(lore.reading_sessions())}

    def _npc(npc_id: str) -> dict:
        try:
            return lore.npc(npc_id)
        except KeyError as exc:
            raise HTTPException(404, f"no NPC '{npc_id}'") from exc

    @app.get("/api/npcs")
    def npc_list(request: Request):
        starred, important = set(lore.starred(who(request))), set(lore.important())
        order, changed = session_order(), lore.last_changes("npc")
        read = lore.sessions_read()
        return {"npcs": [npc_card(n, starred, important, order, changed) for n in lore.npcs()],
                # newest first, for the "mentioned in" filter
                "session_list": [{"id": i, "n": n, "title": t} for i, (n, t) in sorted(order.items(), key=lambda kv: -kv[1][0])],
                "can_mark": can(request, "npcs"), "can_edit": can(request, "npcs"), "can_rank": can(request, "bosses"),
                "sessions": len(read), "sessions_read": sum(bool(s["total"]) and s["done"] >= s["total"] for s in read),
                "extraction": lore.extraction}

    @app.get("/api/npcs/find")        # before /api/npcs/{npc_id}, which would take "find" for a name
    def npcs_find_status():
        return lore.extraction

    @app.get("/api/npcs/{npc_id}")
    def npc_page(request: Request, npc_id: str):
        npc = _npc(npc_id)
        order, me = session_order(), who(request).lower()
        waiting = [s for s in lore.suggestions() if s["kind"] == "npc" and s["target"] == npc_id
                   and s["status"] == "pending"]
        seen = [s | {"session_title": order.get(s["session"], (0, s.get("session_title", "")))[1]}
                for s in npc.get("seen", [])]
        return npc_card(npc, set(lore.starred(who(request))), set(lore.important()), order) | {
            "details": npc.get("details", ""), "seen": seen, "added": npc.get("added", ""),
            "edited": npc.get("edited", ""), "waiting": len(waiting), "can_rank": can(request, "bosses"),
            "your_waiting": [s for s in waiting if s["by"].lower() == me],
            "others": [{"id": n["id"], "name": n["name"]} for n in lore.npcs() if n["id"] != npc_id]}

    @app.put("/api/npcs/{npc_id}/star")
    def npc_star(request: Request, npc_id: str, req: OnRequest):
        _npc(npc_id)
        lore.mark(npc_id, req.on, who(request))
        return {"id": npc_id, "starred": req.on}

    @app.put("/api/npcs/{npc_id}/important")
    def npc_important(request: Request, npc_id: str, req: OnRequest):
        require(request, "npcs", "mark NPCs important for everyone")
        _npc(npc_id)
        lore.mark(npc_id, req.on)
        return {"id": npc_id, "important": req.on}

    @app.put("/api/npcs/{npc_id}/rank")
    def npc_rank(request: Request, npc_id: str, req: RankRequest):
        """A boss, a mini boss, or a plain NPC."""
        by = require(request, "bosses", "mark the bosses")
        _npc(npc_id)
        try:
            npc = lore.set_rank(npc_id, req.rank, by)
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return _after_change({"id": npc_id, "rank": npc.get("rank", "")})

    @app.post("/api/npcs/{npc_id}/merge")
    def npc_merge(request: Request, npc_id: str, req: MergeRequest):
        require(request, "npcs", "merge NPCs")
        try:
            kept = lore.merge_npcs(npc_id, req.into)
        except KeyError as exc:
            raise HTTPException(404, "no such NPC") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"merged": npc_id, "into": kept["id"]})

    @app.post("/api/npcs/{npc_id}/party")
    def npc_party(request: Request, npc_id: str, req: LinkRequest):
        require(request, "npcs", "say an NPC is one of the party")
        try:
            lore.delete_npc(npc_id, req.character)
        except KeyError as exc:
            raise HTTPException(404, "no such NPC or character") from exc
        return _after_change({"removed": npc_id, "character": req.character})

    @app.delete("/api/npcs/{npc_id}")
    def npc_delete(request: Request, npc_id: str):
        require(request, "npcs", "delete NPCs")
        try:
            lore.delete_npc(npc_id)
        except KeyError as exc:
            raise HTTPException(404, "no such NPC") from exc
        return _after_change({"deleted": npc_id})

    def _find(redo: bool, sessions: list[str], what: str = "npcs") -> None:
        status, run = {"npcs": (lore.extraction, find_npcs), "places": (lore.place_extraction, find_places),
                       "items": (lore.item_extraction, find_items), "links": (lore.link_extraction, find_links),
                       "days": (lore.day_extraction, find_days)}[what]
        try:
            result = run(engine, sessions or None, redo, lambda s: status.update(s, running=True))
            status.update(result)
            try:
                engine.reindex(progress=lambda _msg: None)
            except RuntimeError:               # someone else's re-index: go in after it
                _reindex_soon()
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            status["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            status.update(running=False, finished=time.strftime("%H:%M"))

    def _start_finding(what: str, req: ExtractRequest | None) -> dict:
        """Read the sessions for NPCs or places in the background: how many sessions and LLM calls first."""
        req = req or ExtractRequest()
        status, planner = {"npcs": (lore.extraction, plan_npc_search), "places": (lore.place_extraction, plan_place_search),
                           "items": (lore.item_extraction, plan_item_search),
                           "links": (lore.link_extraction, plan_link_search),
                           "days": (lore.day_extraction, plan_day_search)}[what]
        if status.get("running"):
            raise HTTPException(409, f"already finding the {'NPCs' if what == 'npcs' else what} in the sessions")
        plan = planner(lore, req.sessions or None, req.redo)
        calls = sum(len(p["todo"]) for p in plan)
        if not plan or req.dry_run:
            return {"started": False, "sessions": len(plan), "calls": calls}
        status.clear()
        status.update(running=True, sessions=len(plan), calls=calls, calls_done=0, found=0, new=0,
                      session="", error=None, started=time.strftime("%H:%M"))
        threading.Thread(target=_find, args=(req.redo, req.sessions, what), daemon=True).start()
        return {"started": True, "sessions": len(plan), "calls": calls}

    @app.post("/api/npcs/find")
    def npcs_find(request: Request, req: ExtractRequest | None = None):
        require(request, "npcs", "find the NPCs in the sessions")
        return _start_finding("npcs", req)

    @app.get("/api/places/find")
    def places_find_status():
        return lore.place_extraction

    @app.post("/api/places/find")
    def places_find(request: Request, req: ExtractRequest | None = None):
        require(request, "places", "find the places in the sessions")
        return _start_finding("places", req)

    @app.get("/api/items/find")
    def items_find_status():
        return lore.item_extraction

    @app.post("/api/items/find")
    def items_find(request: Request, req: ExtractRequest | None = None):
        require(request, "items", "find the items in the sessions")
        return _start_finding("items", req)

    # -- the days the story covers (rag/days.py) ----------------------------------

    def days_view(request: Request) -> dict:
        read = lore.sessions_read("days")
        done = {s["id"] for s in read if s["total"] and s["done"] >= s["total"]}
        return lore.days.view(lore.reading_sessions(), done) | {
            "left": sum(s["id"] not in done for s in read), "status": lore.day_extraction,
            "can_count": can(request, "count_days")}

    @app.get("/api/days")
    def days_get(request: Request):
        return days_view(request)

    @app.post("/api/days/find")
    def days_find(request: Request, req: ExtractRequest | None = None):
        require(request, "count_days", "count the days in the sessions")
        return _start_finding("days", req)

    @app.put("/api/days/{session_id}")
    def days_set(request: Request, session_id: str, req: DaysSet):
        """How many days a session is played on, as the DM says; no number: as the reading found. For a gap
        (sessions with no recording or notes, "gap-9-11"): how many days passed in it."""
        by = require(request, "count_days", "set a session's days")
        if session_id not in {g["id"] for g in days_view(request)["gaps"]}:
            if session_id not in {s["id"] for s in lore.reading_sessions()}:
                raise HTTPException(404, f"no session {session_id}")
            if req.days == 0:
                raise HTTPException(422, "a session is played on one day at least")
        lore.days.set(session_id, req.days, by)
        return days_view(request)

    @app.put("/api/days/{session_id}/not")
    def days_not(request: Request, session_id: str, req: DayNot):
        """A moment the reading took for a day-end that isn't one (kept off when the session is counted again)."""
        by = require(request, "count_days", "say a moment isn't a day-end")
        if not any(lore.days._same(m, {"session": session_id, "at": req.at, "quote": req.quote, "what": req.what})
                   for m in lore.days.moments(session_id)):
            raise HTTPException(404, "no such moment in that session")
        lore.days.not_a_day({"session": session_id, "at": req.at, "quote": req.quote, "what": req.what}, req.wrong, by)
        return days_view(request)

    site.keep(_npc=_npc, _start_finding=_start_finding, session_order=session_order, updated=updated)
