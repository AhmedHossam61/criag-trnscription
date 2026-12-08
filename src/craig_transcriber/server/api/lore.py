"""
The lore: notes, suggestions for them, their history, and what was taken off.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request

from ...llm.base import LLMUnavailable
from ...rag.lore import FIELDS, TOPICS, check_suggestion, described, draft_merge, holder
from ...rag.routes import HOW as ROUTE_HOW
from ..shared import (AcceptAllRequest, AllowAgain, DecisionRequest, DraftMergeRequest, GotRequest, MergeRequest,
                      ReactRequest, ReviseRequest, SuggestionRequest, sentence)
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _after_change, can, engine, lore = site._after_change, site.can, site.engine, site.lore
    may_write_about, require, require_reviewer = site.may_write_about, site.require, site.require_reviewer
    reviewer, who = site.reviewer, site.who

    @app.get("/api/lore")
    def lore_overview(request: Request):
        changed, order = lore.last_changes("note"), site.session_order()

        def titled(n: dict) -> dict:          # a moment under the session's name as it is now
            if not n.get("seen"):
                return n
            return n | {"seen": [s | {"session_title": order.get(s["session"], (0, s.get("session_title", "")))[1]}
                                 for s in n["seen"]]}

        # each read once for every place: read per place, a page of many places took seconds
        read, maps, routes = lore.sessions_read("places"), lore.maps.all(), lore.routes.by_place()
        read_items = lore.sessions_read("items")
        pinned = lore.maps.where(maps)
        own = {m["place"]: m["id"] for m in maps if m["place"]}
        return {"notes": [titled(n) | site.updated(n, changed.get(n["note"])) | described(n.get("seen", []))
                          | ({"maps": pinned.get(n["note"], []), "own_map": own.get(n["note"], ""),
                              "routes": routes.get(n["note"], [])}
                             if n.get("topic") == "Place" else {"holder": holder(n.get("seen", []))}
                             if n.get("topic") == "Item" else {})
                          for n in lore.notes()],
                "fields": FIELDS, "topics": TOPICS, "can_review": reviewer(request),
                "places": {"can_find": can(request, "places"), "sessions": len(read),
                           "sessions_read": sum(bool(s["total"]) and s["done"] >= s["total"] for s in read),
                           "extraction": lore.place_extraction},
                "items": {"can_find": can(request, "items"), "sessions": len(read_items),
                          "sessions_read": sum(bool(s["total"]) and s["done"] >= s["total"] for s in read_items),
                          "extraction": lore.item_extraction},
                "routes": {"can_edit": can(request, "routes"), "how": [h for h in ROUTE_HOW if h]}}

    @app.post("/api/lore/suggestions")
    def lore_suggest(request: Request, req: SuggestionRequest):
        if req.kind == "character" and not may_write_about(request, req.target):
            raise HTTPException(403, "you can write about your own character only" if request.state.user.character
                                else "an admin links your login to your character first, on the People page")
        try:
            item = lore.suggest(req.kind, req.target, req.fields, who(request), req.source)
            if reviewer(request):              # an admin's or the DM's own change needs nobody's yes
                item = lore.accept(item["id"], who(request))
        except KeyError as exc:
            raise HTTPException(404, "that isn't there any more") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"suggestion": item}) if item["status"] == "accepted" else {"suggestion": item}

    @app.get("/api/lore/suggestions")
    def lore_suggestions(request: Request):
        """
        An admin or the DM sees everyone's; anyone else, their own and the others'
        still waiting (to say whether they remember it the same way). Newest first.
        """
        everyone = lore.suggestions()
        me = who(request).lower()
        items = everyone if reviewer(request) else [s for s in everyone if s["by"].lower() == me or s["status"] == "pending"]
        for s in items:
            s["mine"] = s["by"].lower() == me
            s["your_reaction"] = s.get("reactions", {}).get(me)
            if s["status"] == "pending":       # what it would change now, and where that shows
                try:
                    s["now"] = lore.current(s["kind"], s["target"])
                except KeyError:
                    s["now"] = {}
                s["effects"] = lore.effects(s, everyone if reviewer(request) else None)
                s["stale"] = [k for k in s["fields"] if s["target"] and s["before"].get(k, "") != s["now"].get(k, "")]
                if reviewer(request):          # the ones it can be merged with, and why to read it first
                    s["clashes"] = [{"id": o["id"], "by": o["by"], "created": o["created"],
                                     "fields": [k for k in o["fields"] if k in s["fields"]]}
                                    for o in lore.overlaps(s, everyone)]
                    s["look"] = lore.needs_a_look(s, everyone)
        return {"suggestions": items[::-1], "can_review": reviewer(request), "fields": FIELDS}

    @app.put("/api/lore/suggestions/{suggestion_id}")
    def lore_revise(request: Request, suggestion_id: str, req: ReviseRequest):
        try:
            item = lore.revise(suggestion_id, who(request), req.fields, req.source)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion, or what it changes is gone") from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"suggestion": item}

    @app.post("/api/lore/suggestions/seen")
    def lore_seen(request: Request):
        return {"seen": lore.mark_seen(who(request))}

    @app.post("/api/lore/suggestions/{suggestion_id}/accept")
    def lore_accept(request: Request, suggestion_id: str, req: DecisionRequest | None = None):
        require_reviewer(request)
        req = req or DecisionRequest()
        try:
            item = lore.accept(suggestion_id, who(request), req.fields, req.reply, req.merge)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion, or what it changes is gone") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"suggestion": item})

    @app.post("/api/lore/suggestions/accept-all")
    def lore_accept_all(request: Request, req: AcceptAllRequest):
        """Everything one player has waiting that needs no second look; one re-index for all of it."""
        require_reviewer(request)
        done = lore.accept_all(req.by, who(request), req.reply)
        return _after_change(done) if done["accepted"] else done

    @app.put("/api/lore/suggestions/{suggestion_id}/react")
    def lore_react(request: Request, suggestion_id: str, req: ReactRequest):
        try:
            item = lore.react(suggestion_id, who(request), req.agree, req.note)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion") from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"reactions": item.get("reactions", {})}

    @app.post("/api/lore/suggestions/{suggestion_id}/check")
    def lore_check(request: Request, suggestion_id: str):
        """What the session transcripts say about it, by the language model (kept on the suggestion)."""
        require_reviewer(request)
        try:
            return check_suggestion(engine, suggestion_id)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion waiting") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        except LLMUnavailable as exc:
            raise HTTPException(503, f"No language model could check it ({exc}). Try again later.") from exc

    @app.get("/api/lore/history")
    def lore_history(kind: str, target: str):
        return {"changes": lore.history(kind, target), "fields": FIELDS.get(kind, {})}

    @app.post("/api/lore/history/{change_id}/undo")
    def lore_undo(request: Request, change_id: str):
        require_reviewer(request)
        try:
            item = lore.undo(change_id, who(request))
        except KeyError as exc:
            raise HTTPException(404, "no such change, or what it changed is gone") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return _after_change({"suggestion": item})

    @app.post("/api/lore/suggestions/{suggestion_id}/merge")
    def lore_merge(request: Request, suggestion_id: str, req: DraftMergeRequest | None = None):
        """The language model's merge, for the reviewer to check and accept: nothing is saved."""
        require_reviewer(request)
        try:
            return draft_merge(engine, suggestion_id, (req or DraftMergeRequest()).other)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion waiting, or what it changes is gone") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except LLMUnavailable as exc:
            raise HTTPException(503, f"No language model could merge them ({exc}). Merge them by hand instead.") from exc

    @app.post("/api/lore/suggestions/{suggestion_id}/decline")
    def lore_decline(request: Request, suggestion_id: str, req: DecisionRequest | None = None):
        require_reviewer(request)
        try:
            item = lore.decline(suggestion_id, who(request), (req or DecisionRequest()).reply)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"suggestion": item}

    @app.delete("/api/lore/suggestions/{suggestion_id}")
    def lore_withdraw(request: Request, suggestion_id: str):
        try:
            item = lore.withdraw(suggestion_id, who(request))
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion") from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"withdrawn": item["id"]}

    @app.delete("/api/lore/notes/{note_id}")
    def lore_delete_note(request: Request, note_id: str):
        try:
            note = lore.note(note_id)
        except KeyError as exc:
            raise HTTPException(404, "no such note") from exc
        finder = "items" if note.get("topic") == "Item" else "places"
        if not (can(request, "delete_notes") or (note.get("found") and can(request, finder))):
            require(request, "delete_notes", "delete notes")
        lore.delete_note(note_id, who(request))
        return _after_change({"deleted": note_id})

    @app.put("/api/lore/notes/{note_id}/got")
    def lore_item_got(request: Request, note_id: str, req: GotRequest):
        """Whether the party bought an item or found it."""
        by = require(request, "items", "say how the party got an item")
        try:
            item = lore.set_got(note_id, req.got, by)
        except KeyError as exc:
            raise HTTPException(404, "no such item") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return _after_change({"item": note_id, "got": item["got"]})

    @app.post("/api/lore/notes/{note_id}/merge")
    def lore_merge_places(request: Request, note_id: str, req: MergeRequest):
        """One place (or item) found under two names: this one goes into `into`."""
        try:
            item = lore.note(note_id).get("topic") == "Item"
        except KeyError as exc:
            raise HTTPException(404, "no such place or item") from exc
        require(request, "items" if item else "places", "merge items" if item else "merge places")
        try:
            kept = lore.merge_places(note_id, req.into)
        except KeyError as exc:
            raise HTTPException(404, "no such place") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return _after_change({"merged": note_id, "into": kept["note"]})

    REMOVED_BY = {"npcs": "npcs", "places": "places", "items": "items"}     # who may let a name taken off back

    @app.get("/api/lore/removed/{what}")
    def lore_removed(request: Request, what: str):
        if what not in REMOVED_BY:
            raise HTTPException(404, "npcs, places or items")
        require(request, REMOVED_BY[what], "see the names taken off")
        return {"removed": lore.removed(what)}

    @app.post("/api/lore/removed/{what}/{n}")
    def lore_allow(request: Request, what: str, n: int, req: AllowAgain):
        if what not in REMOVED_BY:
            raise HTTPException(404, "npcs, places or items")
        require(request, REMOVED_BY[what], "let a name taken off back")
        try:
            lore.allow_again(what, n, req.name)
        except KeyError as exc:
            raise HTTPException(404, "it isn't on the list any more") from exc
        return {"removed": lore.removed(what)}
