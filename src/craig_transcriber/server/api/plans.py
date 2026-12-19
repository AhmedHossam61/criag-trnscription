"""
Plans: the players', never the DM's (unless one of them shares a plan of their own).
"""
from __future__ import annotations

import re
import threading
import traceback

from fastapi import FastAPI, HTTPException, Request

from ...llm.base import LLMUnavailable
from ...rag import plan_ideas as pi
from ...rag.prompts import PLAN_ASK_SYSTEM, PLAN_IDEAS_SCHEMA, PLAN_IDEAS_SYSTEM
from ...rag.recaps import story_sessions
from ...rag.stories import story_status
from ..plan_ideas import Ideas, batch_key
from ..plans import FIELDS as PLAN_FIELDS, STATUSES as PLAN_STATUSES, Plans, Viewer
from ..shared import (CommentRequest, IdeaDismiss, IdeaPost, IdeasRequest, PlanDeleteRequest, PlanEditRequest, PlanRequest,
                      PlanShareRequest, ReplyRequest, TickRequest, VoteRequest, sentence)
from ..usage import ShareUsed
from . import Site


def install(app: FastAPI, site: Site) -> None:
    auth, can, config, engine = site.auth, site.can, site.config, site.engine

    # -- plans: the players', never the DM's (unless one of them shares a plan of their own) --

    plans = Plans(config.root / "data" / "plans")

    def viewer(request: Request) -> Viewer:
        user = request.state.user
        if not auth.enabled:
            return Viewer("", player=True, admin=True)
        # never the DM's, whatever the Privileges page says: a plan they're shared on is theirs to see all the same
        player = user.role != "dm" and can(request, "see_plans")
        admin = player and can(request, "plans")
        return Viewer(user.name, player=player, admin=admin, sort=admin or (player and can(request, "categorize_plans")))

    def plan_call(action):
        """Run a change to the plans; their errors as HTTP ones. A plan you can't see is a 404, as one that isn't there."""
        try:
            return action()
        except KeyError as exc:
            raise HTTPException(404, "no such plan") from exc
        except PermissionError as exc:
            raise HTTPException(403, sentence(str(exc))) from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    def logins() -> list[str]:
        return [u.name for u in auth.users.values()] if auth.enabled else []

    @app.get("/api/plans")
    def plans_list(request: Request):
        me = viewer(request)
        since, waiting = plans.seen(me), plans.changes(me)
        mine = lambda p: p["by"].lower() == me.name.lower()     # noqa: E731
        out = []
        for p in plans.visible(me):
            here = [c | {"stale": [k for k in c["fields"] if c["before"].get(k) != p.get(k)]}
                    for c in waiting if c["plan"] == p["id"] and c["status"] == "pending"]
            out.append(p | {"category": p.get("category", ""), "mine": mine(p), "new": plans.news(p, me, since),
                            "your_vote": p["votes"].get(me.name.lower()),
                            "can_edit": me.admin if p["guild"] else mine(p), "can_suggest": p["guild"] and not me.admin,
                            "can_share": not p["guild"] and mine(p), "can_ask_removal": p["guild"] and mine(p) and not me.admin,
                            "waiting": here})
        titles = plans.titles()
        answered = [c | {"title": titles.get(c["plan"], c.get("title", "a deleted plan"))} for c in waiting if c["status"] != "pending"]
        people = [{"name": u.name, "dm": u.role == "dm"} for u in auth.users.values()
                  if u.name.lower() != me.name.lower()] if auth.enabled else []
        return {"plans": out[::-1], "answered": answered[::-1][:30], "deleted": plans.deleted(me), "people": people, "me": me.name,
                "player": me.player, "admin": me.admin, "can_sort": me.sort, "since": since, "statuses": PLAN_STATUSES,
                "fields": PLAN_FIELDS, "categories": pi.CATEGORIES}

    @app.post("/api/plans")
    def plans_add(request: Request, req: PlanRequest):
        me = viewer(request)
        return {"plan": plan_call(lambda: plans.create(
            req.model_dump(include={"title", "text", "status", "steps", "outcome", "category"}), me, req.guild,
            [] if req.guild else plans.shared_with(req.share, logins(), me)))}

    @app.post("/api/plans/seen")
    def plans_seen(request: Request):
        plans.mark_seen(viewer(request))
        return {"ok": True}

    @app.put("/api/plans/{plan_id}")
    def plans_edit(request: Request, plan_id: str, req: PlanEditRequest):
        me = viewer(request)
        return plan_call(lambda: plans.edit(plan_id, req.model_dump(exclude_none=True, exclude={"why"}), me, req.why))

    @app.put("/api/plans/{plan_id}/share")
    def plans_share(request: Request, plan_id: str, req: PlanShareRequest):
        me = viewer(request)
        return {"plan": plan_call(lambda: plans.share(
            plan_id, me, req.guild, [] if req.guild else plans.shared_with(req.share, logins(), me)))}

    @app.delete("/api/plans/{plan_id}")
    def plans_delete(request: Request, plan_id: str, req: PlanDeleteRequest | None = None):
        return plan_call(lambda: plans.delete(plan_id, viewer(request), req.why if req else ""))

    @app.post("/api/plans/{plan_id}/restore")
    def plans_restore(request: Request, plan_id: str):
        return {"plan": plan_call(lambda: plans.restore(plan_id, viewer(request)))}

    @app.put("/api/plans/{plan_id}/steps/{step_id}")
    def plans_tick(request: Request, plan_id: str, step_id: str, req: TickRequest):
        return {"plan": plan_call(lambda: plans.tick(plan_id, step_id, req.done, viewer(request)))}

    @app.put("/api/plans/{plan_id}/vote")
    def plans_vote(request: Request, plan_id: str, req: VoteRequest):
        return {"plan": plan_call(lambda: plans.vote(plan_id, viewer(request), req.backing))}

    @app.post("/api/plans/{plan_id}/comments")
    def plans_comment(request: Request, plan_id: str, req: CommentRequest):
        return {"plan": plan_call(lambda: plans.comment(plan_id, req.text, viewer(request)))}

    @app.delete("/api/plans/{plan_id}/comments/{comment_id}")
    def plans_uncomment(request: Request, plan_id: str, comment_id: str):
        return {"plan": plan_call(lambda: plans.uncomment(plan_id, comment_id, viewer(request)))}

    @app.post("/api/plans/changes/{change_id}/{decision}")
    def plans_decide(request: Request, change_id: str, decision: str, req: ReplyRequest | None = None):
        if decision not in ("accept", "decline"):
            raise HTTPException(404, "accept or decline")
        return {"change": plan_call(lambda: plans.decide(change_id, viewer(request), decision == "accept",
                                                         req.reply if req else ""))}

    @app.delete("/api/plans/changes/{change_id}")
    def plans_withdraw(request: Request, change_id: str):
        plan_call(lambda: plans.withdraw(change_id, viewer(request)))
        return {"withdrawn": change_id}

    # -- the AI's plan ideas (rag/plan_ideas.py): the asker's alone until they post one --------------

    ideas = Ideas(config.root / "data" / "plans")
    stories = site.stories
    WHY_NOT = {"nothing": "Nothing is open in the last sessions' recaps yet.",
               "no_character": "Your login has no character, so there's no story to start from.",
               "story": "Nothing in your character's story meets the campaign yet. Read their story on their page "
                        "first, if it isn't read (or changed since).",
               "none": "No lead from your character's story or the last sessions yet.",
               "empty": "Nothing in the campaign to plan from yet: no recaps, settled facts or NPC, place or item pages."}

    def asker(request: Request):
        """Who may ask: a signed-in player (never the DM) with "Ask the AI for plan ideas"."""
        if not auth.enabled:
            raise HTTPException(404, "plan ideas need logins: they are the asker's alone")
        me = viewer(request)
        if not me.player or not can(request, "suggest_plans"):
            raise HTTPException(403, "your role can't ask the AI for plan ideas; an admin can allow it on the Privileges page")
        return me, request.state.user

    def campaign_day() -> dict | None:
        """The campaign's day (rag/days.py), once some session's days are counted; else nothing is said."""
        lore = engine.lore
        try:
            done = {s["id"] for s in lore.sessions_read("days") if s["total"] and s["done"] >= s["total"]}
            v = lore.days.view(lore.reading_sessions(), done)
        except Exception:  # noqa: BLE001 -- the day is a help, never a reason not to ask
            return None
        return pi.day_record(v["day"], v["about"]) if any(s["counted"] for s in v["sessions"]) else None

    def campaign() -> dict:
        """What every kind of idea reads from, gathered once per request."""
        party = engine.party
        rows = party.sessions()
        played = story_sessions(rows)
        for s in played:
            s["date"] = min((r.get("date") or "") for r in rows if r["id"] in s["parts"])
        recaps = {s["key"]: r for s in played if (r := engine.lore.recaps.get(s["key"]))}
        settled = getattr(site, "settled", None)
        return {"played": played, "recaps": recaps,
                "newest": [(s, recaps[s["key"]]) for s in reversed(played) if s["key"] in recaps],
                "entities": pi.catalog(engine.lore.npcs(), engine.lore.places(), engine.lore.items(), party.characters),
                "facts": {d["session"]: [{"id": f["id"], "text": f["text"]} for f in d.get("facts", [])]
                          for d in (settled.all() if settled else [])}}

    def character_of(kind: str, user):
        return engine.party.get(user.character) if kind == "me" and user.character else None

    def key_of(kind: str, user, mode: str) -> str | None:
        character = character_of(kind, user)
        if kind == "me" and character is None:
            return None
        return batch_key(user.name, kind, character.id if character else "", mode)

    def gather(kind: str, user, mode: str = "suggest", goal: str | None = None, world: dict | None = None) -> dict:
        """Everything for one kind, before any call: the records the AI may read, and whether to ask at all."""
        w = world or campaign()
        entities = w["entities"]
        character = character_of(kind, user)
        if kind == "me" and character is None:
            return {"ready": "no_character", "records": [], "entities": entities, "character": None, "key": None, "mode": mode}
        history = pi.plan_history(plans.snapshot(), kind, user.name, w["played"], w["recaps"])
        lead_records, read = [], False
        if character:
            saved = stories.get(character.id)
            read = story_status(engine.party, character, saved) == "read"
            lead_records = pi.leads(character, saved if read else None, entities, w["newest"][:6])
        asked = mode == "ask"
        extra = {"goal": goal or "", "pool": pi.pool(w["played"], w["recaps"], w["facts"], entities),
                 "day": campaign_day()} if asked else {}
        records = pi.evidence(kind, recaps=w["newest"], facts=w["facts"], history=history, entities=entities,
                              lead_records=lead_records, **extra)
        if asked:       # a goal needs something in the campaign to rest on (a lead or not); a dropped plan isn't
            usable = any(r["kind"] not in ("goal", "day", "dropped") for r in records)
            ready = "ok" if usable or (not goal and extra["pool"]) else "empty"
        elif kind == "me":
            ready = "ok" if lead_records else "none" if read else "story"
        else:
            ready = "ok" if any(r["kind"] in pi.PREMISES["guild"] for r in records) else "nothing"
        return {"ready": ready, "records": records, "entities": entities, "character": character, "mode": mode,
                "key": batch_key(user.name, kind, character.id if character else "", mode)}

    def audience_plans(kind: str, me: Viewer) -> list[dict]:
        """The plans an idea of this kind is checked against: the guild's, or the asker's own."""
        return [p for p in plans.snapshot()
                if (p["guild"] if kind == "guild" else (not p["guild"] and p["by"].lower() == me.name.lower()))]

    def ideas_view(kind: str, user, mode: str = "suggest", got: dict | None = None, world: dict | None = None) -> dict:
        key = got["key"] if got else key_of(kind, user, mode)
        batch = ideas.batch(key) if key else None
        got = got or gather(kind, user, mode, (batch or {}).get("goal"), world)
        out = {"ready": got["ready"], "why_not": WHY_NOT.get(got["ready"], ""), "ideas": [], "dismissed": [], "made": "",
               "stale": False, "left_out": 0, "posted": 0, "character": got["character"].name if got["character"] else "",
               "asking": bool(key) and ideas.asking(key), "error": ideas.error(key or ""), "goal": "", "mode": mode,
               "asking_goal": ideas.asked_now(key) if key else ""}
        if batch:
            out["made"] = batch["made"]
            out["goal"] = batch.get("goal", "")
            out["stale"] = batch["hash"] != pi.evidence_hash(got["records"])
            out["left_out"] = len(batch.get("dropped", []))
            out["posted"] = batch.get("posted_n", 0)      # plans already, by them or (the guild's) another player
            out["ideas"] = [i for i in batch["ideas"] if not i.get("dismissed")]
            out["dismissed"] = [{"id": i["id"], "title": i["title"]} for i in batch["ideas"] if i.get("dismissed")]
        return out

    @app.get("/api/plans/ideas")
    def plan_ideas(request: Request):
        if not auth.enabled:
            return {"enabled": False}
        me = viewer(request)
        if not me.player or not can(request, "suggest_plans"):
            return {"enabled": False}
        user, world = request.state.user, campaign()
        return {"enabled": True, "left": site.usage.mine(user.name, can(request, "ask_more"))["left"],
                "guild": ideas_view("guild", user, world=world), "me": ideas_view("me", user, world=world),
                "ask": {kind: ideas_view(kind, user, "ask", world=world) for kind in pi.KINDS},
                "max_goal": pi.MAX_GOAL}

    @app.post("/api/plans/ideas")
    def plan_ideas_ask(request: Request, req: IdeasRequest):
        if req.kind not in pi.KINDS:
            raise HTTPException(422, "ideas are for the guild or for your character")
        goal = " ".join((req.goal or "").split()) if req.goal is not None else None
        if goal is not None and not 0 < len(goal) <= pi.MAX_GOAL:
            raise HTTPException(422, f"Write what you want a plan for, in {pi.MAX_GOAL} letters at most.")
        mode = "ask" if goal is not None else "suggest"
        me, user = asker(request)
        got = gather(req.kind, user, mode, goal)
        if got["ready"] != "ok":
            raise HTTPException(409, WHY_NOT.get(got["ready"], "Nothing to start from yet."))
        job = ideas.start(got["key"], goal or "")
        if job is None:
            raise HTTPException(409, "Already asking: the ideas come in a moment.")
        try:                                  # one of their questions for the day, as a chat question is
            site.usage.take(user.name, can(request, "ask_more"))
        except ShareUsed as exc:
            ideas.finish(job)
            raise HTTPException(429, str(exc)) from exc
        ideas.clear_error(got["key"])
        # the AI can take a minute: asked in the background, so a dropped connection (a phone put away,
        # the tunnel) loses nothing; the page asks every few seconds until the ideas are in
        threading.Thread(target=_ask, args=(req.kind, me, got, goal, job), daemon=True).start()
        return ideas_view(req.kind, user, mode, got) | {"goal": goal or ""}

    def _ask(kind: str, me: Viewer, got: dict, goal: str | None, job: dict) -> None:
        mode = got["mode"]
        try:
            llm = engine.story_llm
            text = pi.prompt(kind, got["records"], got["entities"], config.party.name or "the party", got["character"])
            system = PLAN_IDEAS_SYSTEM + (PLAN_ASK_SYSTEM if mode == "ask" else "")
            raw = llm.complete(system, text, schema=PLAN_IDEAS_SCHEMA, temperature=0.2)
            found, dropped = pi.clean_ideas(raw, kind, got["records"], got["entities"], mode)
            char_id = got["character"].id if got["character"] else ""
            by_ref = {r["ref"]: r for r in got["records"]}
            for idea in found:
                idea["fp"] = pi.fingerprint(kind, char_id, idea)
                # what they asked stays in their batch: never a source shown with the idea, or kept with a plan
                idea["sources"] = [{"label": by_ref[ref]["label"], "text": by_ref[ref]["text"], "link": by_ref[ref]["link"]}
                                   for ref in idea["sources"] if by_ref[ref]["kind"] != "goal"]
                idea["steps"] = [{"text": st["text"]} for st in idea["steps"]]
            kept = pi.duplicates(found, audience_plans(kind, me), got["entities"], hidden=ideas.hidden(got["key"]))
            model = re.sub(r"\s*\(.*\)$", "", getattr(llm, "last_used", None) or llm.describe())
            ideas.save(got["key"], {"kind": kind, "mode": mode, "goal": goal or "", "character": char_id, "model": model,
                                    "ideas": kept, "hash": pi.evidence_hash(got["records"]), "dropped": dropped}, job)
        except LLMUnavailable as exc:
            ideas.fail(job, f"The AI couldn't answer just now: {sentence(str(exc))} Try again in a while.")
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            ideas.fail(job, f"Asking the AI failed: {type(exc).__name__}: {exc}")
        finally:
            ideas.finish(job)

    def idea_key(request: Request, kind: str, mode: str):
        if kind not in pi.KINDS or mode not in pi.MODES:
            raise HTTPException(422, "ideas are for the guild or for your character")
        me, user = asker(request)
        key = key_of(kind, user, mode)
        if key is None:
            raise HTTPException(404, "no such idea")
        return me, user, key

    @app.post("/api/plans/ideas/{idea_id}/dismiss")
    def plan_idea_dismiss(request: Request, idea_id: str, req: IdeaDismiss):
        _me, user, key = idea_key(request, req.kind, req.mode)
        try:
            ideas.dismiss(key, idea_id, req.undo)
        except KeyError as exc:
            raise HTTPException(404, "no such idea") from exc
        return ideas_view(req.kind, user, req.mode)

    @app.post("/api/plans/ideas/{idea_id}/post")
    def plan_idea_post(request: Request, idea_id: str, req: IdeaPost):
        """The idea as they changed it, made a plan: the guild's for a guild idea, theirs alone for their own."""
        me, _user, key = idea_key(request, req.kind, req.mode)
        guild = req.kind == "guild"

        def make(idea: dict) -> dict:
            # the category they chose; else the AI's, unless it's a guild plan and they can't sort those
            category = req.category if req.category is not None else (
                idea.get("category", "") if me.sort or not guild else "")
            fields = {"title": req.title, "text": req.text, "status": "idea", "steps": req.steps, "category": category}
            return plans.create(fields, me, guild=guild, share=[])
        return {"plan": plan_call(lambda: ideas.post(key, idea_id, make))}

    site.keep(plans=plans, viewer=viewer, ideas=ideas)
