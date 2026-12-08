"""
Plans: the players', never the DM's (unless one of them shares a plan of their own).
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request

from ..plans import FIELDS as PLAN_FIELDS, STATUSES as PLAN_STATUSES, Plans, Viewer
from ..shared import (CommentRequest, PlanDeleteRequest, PlanEditRequest, PlanRequest, PlanShareRequest, ReplyRequest,
                      TickRequest, VoteRequest, sentence)
from . import Site


def install(app: FastAPI, site: Site) -> None:
    auth, can, config = site.auth, site.can, site.config

    # -- plans: the players', never the DM's (unless one of them shares a plan of their own) --

    plans = Plans(config.root / "data" / "plans")

    def viewer(request: Request) -> Viewer:
        user = request.state.user
        if not auth.enabled:
            return Viewer("", player=True, admin=True)
        return Viewer(user.name, player=can(request, "see_plans"), admin=can(request, "plans"))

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
            out.append(p | {"mine": mine(p), "new": plans.news(p, me, since), "your_vote": p["votes"].get(me.name.lower()),
                            "can_edit": me.admin if p["guild"] else mine(p), "can_suggest": p["guild"] and not me.admin,
                            "can_share": not p["guild"] and mine(p), "can_ask_removal": p["guild"] and mine(p) and not me.admin,
                            "waiting": here})
        titles = plans.titles()
        answered = [c | {"title": titles.get(c["plan"], c.get("title", "a deleted plan"))} for c in waiting if c["status"] != "pending"]
        people = [{"name": u.name, "dm": u.role == "dm"} for u in auth.users.values()
                  if u.name.lower() != me.name.lower()] if auth.enabled else []
        return {"plans": out[::-1], "answered": answered[::-1][:30], "deleted": plans.deleted(me), "people": people, "me": me.name,
                "player": me.player, "admin": me.admin, "since": since, "statuses": PLAN_STATUSES, "fields": PLAN_FIELDS}

    @app.post("/api/plans")
    def plans_add(request: Request, req: PlanRequest):
        me = viewer(request)
        return {"plan": plan_call(lambda: plans.create(
            req.model_dump(include={"title", "text", "status", "steps"}), me, req.guild,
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

    site.keep(plans=plans, viewer=viewer)
