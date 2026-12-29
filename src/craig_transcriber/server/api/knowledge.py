"""
The Knowledge page: what the AI found in a session, what it asks about it, and what it would record
(rag/knowledge.py). Nothing goes on the site until someone approves it and presses Put in.

Everything about the guild's plans (side "plans") is shown and answered only by who may see those
plans, so never by the DM: to anyone else it isn't there, and neither is how much of it there is.
"""
from __future__ import annotations

import threading
import traceback

from fastapi import FastAPI, HTTPException, Request

from ...llm.base import Busy, LLMUnavailable
from ...rag import knowledge as kn
from ...rag.lore import FIELDS, _norm, clean_fields
from ...rag.plan_ideas import CATEGORIES
from ..plans import STATUSES
from ..shared import KnowledgeAnswer, KnowledgeEdit, sentence
from . import Site


def install(app: FastAPI, site: Site) -> None:
    can, config, engine, lore, require = site.can, site.config, site.engine, site.lore, site.require
    plans, settled = site.plans, site.settled
    store = kn.Knowledge(config.root / "data" / "knowledge")
    jobs: dict[str, dict] = {}              # session -> {running, step, done, of, waiting, error}
    turn = threading.Lock()                 # one session at a time: each spends the day's AI calls
    starting = threading.Lock()

    def sees(request: Request):
        """Which side's questions and proposals they may see."""
        player = site.viewer(request).player
        return lambda x: x.get("side") != "plans" or player

    def allowed(request: Request) -> str:
        return require(request, "knowledge", "manage the campaign's knowledge")

    def session_of(key: str) -> dict:
        found = next((s for s in kn.sessions_to_read(lore) if s["key"] == key), None)
        if found is None:
            raise HTTPException(404, "no such session")
        return found

    def call(action):
        try:
            return action()
        except KeyError as exc:
            raise HTTPException(404, "That's gone: the page will show what's there now.") from exc
        except PermissionError as exc:
            raise HTTPException(403, sentence(str(exc))) from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    def facts() -> list[str]:
        return [f["text"] for d in settled.all() for f in d.get("facts", [])]

    # -- the AI's part, in the background ----------------------------------------------------

    def _run(session: dict, by: str, job: dict) -> None:
        with turn:
            try:
                system, spelled = kn.system_for(config, lore, engine.glossary.current)

                def progress(step, n, of):
                    job.update(step=step, done=n - 1, of=of, waiting=0)
                store.run(engine.story_llm, session, lore, guild_plans=plans.snapshot, facts=facts, system=system, spelled=spelled,
                          by=by, progress=progress, waiting=lambda s: job.update(waiting=s))
            except Busy as exc:
                job["error"] = f"{sentence(str(exc))} Press Go on in a while: it carries on where it stopped."
            except LLMUnavailable as exc:
                job["error"] = f"The AI couldn't go on: {sentence(str(exc))} What it read is kept: press Go on later (tomorrow, if the day's quota ran out)."
            except ValueError as exc:
                job["error"] = sentence(str(exc))
            except Exception as exc:  # noqa: BLE001 -- shown on the page
                traceback.print_exc()
                job["error"] = f"It stopped: {type(exc).__name__}. What it read is kept."
            finally:
                job["running"] = False

    def start(session: dict, by: str, prepare) -> None:
        with starting:
            if jobs.get(session["key"], {}).get("running"):
                raise HTTPException(409, "The AI is at work on that session already.")
            prepare()
            job = jobs[session["key"]] = {"running": True, "step": "waiting", "done": 0, "of": 0, "waiting": 0, "error": ""}
        threading.Thread(target=_run, args=(session, by, job), daemon=True).start()

    # -- what the page shows --------------------------------------------------------------------

    def job_of(key: str) -> dict | None:
        """The job as it is this moment. Taken before the session's file is read: once it says it's over, what's
        read after is all of it (the page stops looking then)."""
        job = jobs.get(key)
        return dict(job) if job else None

    def summary(session: dict, job: dict | None, d: dict, may) -> dict:
        state = store.state(session)
        calls, exact = store.calls(session, state)
        questions, proposals = ([x for x in d.get(k, []) if may(x)] for k in ("questions", "proposals"))
        return {"session": session["key"], "title": session["title"], "number": session["number"], "state": state,
                "calls": calls, "exact": exact, "job": job,
                "open": sum(q["status"] == "open" for q in questions), "left": sum(q["status"] == "skipped" for q in questions),
                "waiting": sum(p["status"] == "pending" for p in proposals), "approved": sum(p["status"] == "approved" for p in proposals),
                "applied": sum(p["status"] == "applied" for p in proposals),
                "fresh": len(store.fresh_answers(d, may)), "model": d.get("model", ""),
                "rounds": d.get("rounds", [])}

    def shown_proposal(d: dict, p: dict, records: list[dict], guild: dict) -> dict:
        out = {k: v for k, v in p.items() if k not in ("words", "sources", "group")} | {"held": store.held_by(d, p)}
        if p["status"] == "applied":
            return out
        if p["side"] == "lore":
            return out | store.as_it_goes_in(lore, p, records) | {"kind": p["kind"]}
        fields = p["fields"] | (p.get("edited") or {})
        plan = guild.get(p["target"]) if p["target"] else None
        stale = "That plan isn't there any more." if p["target"] and plan is None else (
            "That step is done already." if p["action"] == "done" and any(s["id"] == p["step"]["id"] and s["done"] for s in plan["steps"]) else "")
        return out | {"fields": fields, "stale": stale, "plan_status": plan["status"] if plan else ""}

    def view(request: Request, key: str) -> dict:
        session, may = session_of(key), sees(request)
        job = job_of(key)
        d, me = store.get(key), site.viewer(request)
        records = kn.records_of(lore)
        guild = {p["id"]: p for p in plans.visible(me)} if me.player else {}
        findings = [f for f in store.findings(d) if f["kind"] not in kn.PLAN_KINDS or me.player]
        proposals = [shown_proposal(d, p, records, guild) for p in d.get("proposals", []) if may(p)]
        used = {s for p in d.get("proposals", []) if may(p) and p["status"] != "rejected" for s in p["sources"]}
        asked = {s for q in d.get("questions", []) if may(q) and q["status"] == "open" for s in q["sources"]}
        known = {k["finding"]: k for k in d.get("known", [])}
        for f in findings:
            f["use"] = "proposed" if f["id"] in used else "asked" if f["id"] in asked else "known" if f["id"] in known else ""
            if f["use"] == "known":
                f["record"] = {k: known[f["id"]][k] for k in ("kind", "target", "name")}
        drops: dict[str, int] = {}
        for x in d.get("dropped", []):
            if may(x):
                drops[x["why"]] = drops.get(x["why"], 0) + 1
        return summary(session, job, d, may) | {
            "questions": [{k: v for k, v in q.items() if k not in ("sources", "group")} for q in d.get("questions", []) if may(q)],
            "proposals": proposals, "findings": findings, "dropped": drops, "missed": len(d.get("missed", [])),
            "sections": kn.SECTIONS, "fields": FIELDS, "categories": CATEGORIES, "statuses": STATUSES, "player": me.player,
            "earlier": unresolved(may, before=key)}

    def unresolved(may, before: str = "") -> list[dict]:
        """What's still open in the sessions (before one), so it isn't lost: oldest first."""
        order = [s["key"] for s in kn.sessions_to_read(lore)]
        if before in order:
            order = order[:order.index(before)]
        return [{"session": key, "title": d["title"], "id": q["id"], "ask": q["ask"], "status": q["status"]}
                for key in order if (d := store.get(key)) for q in d.get("questions", [])
                if q["status"] in ("open", "skipped") and may(q)]

    @app.get("/api/knowledge")
    def knowledge_list(request: Request):
        allowed(request)
        may = sees(request)
        return {"sessions": [summary(s, job_of(s["key"]), store.get(s["key"]), may) for s in reversed(kn.sessions_to_read(lore))],
                "unresolved": unresolved(may)}

    def matcher(q: str):
        """Whether a text has every word of the search, or the name searched for under another of its spellings
        (the glossary's, and the pages')."""
        wanted = _norm(q)
        words, phrases = wanted.split(), {wanted}
        for names in [{_norm(n) for n in g} for g in engine.glossary.current.spellings] + [r["names"] for r in kn.records_of(lore)]:
            if wanted in names:
                phrases |= {n for n in names if len(n) >= 3}

        def match(*texts: str) -> bool:
            hay = f" {_norm(' '.join(t for t in texts if t))} "
            return all(w in hay for w in words) or any(f" {p} " in hay for p in phrases)
        return match

    @app.get("/api/knowledge/search")
    def knowledge_search(request: Request, q: str = ""):
        """Findings, questions with their answers, and changes, in every session read: the newest first. No AI."""
        allowed(request)
        if len(_norm(q)) < 2:
            return {"total": 0, "sessions": []}
        may, player, match = sees(request), site.viewer(request).player, matcher(q)
        out, total = [], 0
        for s in reversed(kn.sessions_to_read(lore)):
            if not (d := store.get(s["key"])):
                continue
            hits = []
            for x in d.get("questions", []):
                a = x.get("answer") or {}
                if may(x) and match(x["ask"], x["why"], x["reading"], (x.get("record") or {}).get("name", ""), a.get("text", ""), *x["options"]):
                    hits.append({"type": "question", "id": x["id"], "title": x["ask"], "text": a.get("text", ""), "status": x["status"]})
            for p in d.get("proposals", []):
                fields = (p.get("fields") or {}) | (p.get("edited") or {})
                own = fields.get("fields") if p["side"] == "lore" else None
                text = (" ".join(v for v in own.values() if isinstance(v, str)) if own else fields.get("text") if p["side"] == "lore" and fields.get("text")
                        else " ".join(c["text"] for c in p["changes"]) if p["side"] == "lore"
                        else " ".join([(p["step"] or {}).get("text", ""), fields.get("text", ""), *(x["text"] for x in fields.get("steps", []))]))
                if may(p) and match(p["name"], text):
                    hits.append({"type": "change", "id": p["id"], "title": p["name"], "text": text.strip(), "status": p["status"], "certainty": p["certainty"]})
            for f in store.findings(d):
                if (player or f["kind"] not in kn.PLAN_KINDS) and match(f["subject"], f["text"], *f["names"]):
                    hits.append({"type": "finding", "id": f["id"], "title": f["subject"], "text": f["text"]} | {
                        k: f[k] for k in ("kind", "certainty", "said_by", "known_by", "recording", "at", "clock", "note", "unsure") if k in f})
            total += len(hits)
            room = 200 - sum(len(x["hits"]) for x in out)
            if hits and room > 0:
                out.append({"session": s["key"], "title": s["title"], "hits": hits[:room]})
        return {"total": total, "sessions": out}

    @app.get("/api/knowledge/{key}")
    def knowledge_one(request: Request, key: str):
        allowed(request)
        return view(request, key)

    @app.post("/api/knowledge/{key}/read")
    def knowledge_read(request: Request, key: str, again: bool = False):
        """Read the session, or go on where it stopped; `again`: from the start."""
        by, session = allowed(request), session_of(key)
        start(session, by, lambda: store.begin(session, again))
        return view(request, key)

    @app.post("/api/knowledge/{key}/sort")
    def knowledge_sort(request: Request, key: str):
        """The next round: what the answers since touch, sorted again with them."""
        by, session = allowed(request), session_of(key)
        if store.state(session) != "ready":
            raise HTTPException(409, "The session isn't all read as it is now: press Go on (or Read it again) first.")

        def prepare():
            if not store.sort_again(key):
                raise HTTPException(422, "Nothing was answered since the last round.")
        start(session, by, prepare)
        return view(request, key)

    @app.post("/api/knowledge/{key}/questions/{question}")
    def knowledge_answer(request: Request, key: str, question: str, req: KnowledgeAnswer):
        by = allowed(request)
        call(lambda: store.answer(key, question, req.do, req.text, req.choice, by, sees(request)))
        return view(request, key)

    # -- the review ----------------------------------------------------------------------------

    @app.put("/api/knowledge/{key}/proposals/{proposal}")
    def knowledge_edit(request: Request, key: str, proposal: str, req: KnowledgeEdit):
        """It in their words: the whole of each field, as it should read once it's in."""
        by, may, records = allowed(request), sees(request), kn.records_of(lore)

        def fn(d):
            p = store.proposal(d, proposal, may)
            if p["status"] == "applied":
                raise ValueError("it's in already: change it on its page")
            if p["side"] == "plans":
                if req.guild is not None and p["action"] == "new":
                    p["guild"] = req.guild
                if req.plan is not None:
                    fields = plans._fields({k: v for k, v in req.plan.items() if k in p["fields"]}, None)
                    if "steps" in fields:
                        fields["steps"] = [{"text": s["text"], "who": s["who"]} for s in fields["steps"]]
                        if p["action"] == "steps" and not fields["steps"]:
                            raise ValueError("keep at least one step, or reject it")
                    if p["action"] == "note" and not fields.get("text"):
                        raise ValueError("write something, or reject it")
                    p["edited"] = fields
            else:
                if not req.fields:
                    raise ValueError("write something, or reject it")
                goes = store.as_it_goes_in(lore, {k: v for k, v in p.items() if k != "edited"}, records)
                fields = {"text": req.fields.get("text", "").strip()} if p["kind"] == "fact" else clean_fields(goes["kind"], req.fields)
                if not any(fields.values()):
                    raise ValueError("write something, or reject it")
                now = next((r["fields"] for r in records if r["key"] == f"{goes['kind']}:{goes['target']}"), None) if goes["target"] else None
                p["edited"] = fields if p["kind"] == "fact" else {
                    "fields": fields, "was": {k: now.get(k, "") or "" for k in fields} if now is not None else {}}
            p.update(status="pending" if p["status"] != "approved" else "approved", edited_by=by)
            p.pop("error", None)
        call(lambda: store.change(key, fn))
        return view(request, key)

    @app.post("/api/knowledge/{key}/proposals/{proposal}/{decision}")
    def knowledge_decide(request: Request, key: str, proposal: str, decision: str):
        by = allowed(request)
        if decision not in ("approve", "reject", "reopen"):
            raise HTTPException(404, "approve, reject or reopen")
        call(lambda: store.decide(key, proposal, decision, by, sees(request)))
        return view(request, key)

    def put_in(request: Request, d: dict, p: dict, by: str) -> dict:
        """One approved proposal into the site, by its own way of changing things. Says what came of it."""
        source = f"The Knowledge page, from {d['title']}"
        if p["side"] == "plans":
            return put_in_plan(request, d, p)
        goes = store.as_it_goes_in(lore, p, kn.records_of(lore))
        if goes["stale"]:
            raise ValueError(goes["stale"])
        if goes["kind"] == "fact":
            if not can(request, "settle"):
                raise PermissionError("your role can't settle what happened in a session; an admin can allow it on the Privileges page")
            settled.add_fact(d["session"], d["title"], d["number"], goes["after"]["text"], p["name"], by, "the Knowledge page")
            return {"said": f"One of {d['title']}'s settled facts now.", "link": f"#sessions/{d['session']}"}
        if not goes["after"]:
            return {"said": "The page said it already.", "link": ""}
        quotes = " / ".join(f"[{e['clock'] or e['note']}] {e['text']}" for e in p["evidence"][:2])
        item = lore.suggest(goes["kind"], goes["target"], goes["after"], by, f"{source}. {quotes}")
        if can(request, "review"):
            try:
                item = lore.accept(item["id"], by)
            except Exception:
                lore.withdraw(item["id"], by)       # nothing half done is left waiting under Suggestions
                raise
            page = {"character": "#{}", "npc": "#npcs/{}"}.get(goes["kind"], {"Place": "#places", "Item": "#items"}.get(p["topic"], "#lore"))
            return {"said": "It's on the page.", "link": page.format(item["target"]), "change": item["change"]}
        return {"said": "Sent: it waits under Suggestions for whoever reviews them.", "link": "#suggestions"}

    def put_in_plan(request: Request, d: dict, p: dict) -> dict:
        me, fields = site.viewer(request), p["fields"] | (p.get("edited") or {})
        if p["action"] == "new":
            if p["guild"] and not me.sort:
                fields = fields | {"category": ""}
            plan = plans.create(fields, me, guild=p["guild"], share=[])
            return {"said": "A guild plan now." if p["guild"] else "One of your own plans now: only you see it.", "link": f"#plans/{plan['id']}"}
        plan = next((x for x in plans.visible(me) if x["id"] == p["target"]), None)
        if plan is None:
            raise ValueError("that plan isn't there any more")
        link = f"#plans/{plan['id']}"
        if p["action"] == "done":
            if any(s["id"] == p["step"]["id"] and s["done"] for s in plan["steps"]):
                return {"said": "That step was ticked already.", "link": link}
            if not any(s["id"] == p["step"]["id"] for s in plan["steps"]):
                raise ValueError("that step isn't in the plan any more")
            plans.tick(plan["id"], p["step"]["id"], True, me)
            return {"said": "The step is ticked.", "link": link}
        if p["action"] == "note":
            plans.comment(plan["id"], f"{d['title']}: {fields['text']}"[:2000], me)
            return {"said": "It's a comment on the plan.", "link": link}
        change = {"steps": plan["steps"] + fields["steps"]} if p["action"] == "steps" else {"status": fields["status"]}
        if p["action"] == "status" and plan["status"] == fields["status"]:
            return {"said": "The plan had that status already.", "link": link}
        waiting = next((c for c in plans.changes(me) if c["plan"] == plan["id"] and c["status"] == "pending"
                        and c["by"].lower() == me.name.lower() and not c.get("remove")), None)
        if waiting and not me.admin:        # sending another would take its place
            change = {**waiting["fields"], **change}
            if p["action"] == "steps" and "steps" in waiting["fields"]:
                change["steps"] = waiting["fields"]["steps"] + fields["steps"]
        res = plans.edit(plan["id"], change, me, f"From {d['title']}: {p['why']}")
        return {"said": "The plan is changed." if "plan" in res else "Sent: an admin accepts changes to guild plans.", "link": link}

    @app.post("/api/knowledge/{key}/apply")
    def knowledge_apply(request: Request, key: str):
        """Put in everything approved, and nothing else. One that can't go in stays, saying why."""
        by, may = allowed(request), sees(request)
        done, failed = [], []
        with store.lock:                    # two people pressing it don't put anything in twice
            ids = [p["id"] for p in store.get(key).get("proposals", []) if p["status"] == "approved" and may(p)]
            if not ids:
                raise HTTPException(422, "Nothing is approved yet.")
            for pid in ids:
                d = store.get(key)
                p = store.proposal(d, pid)
                try:
                    if store.held_by(d, p):
                        raise ValueError("a question about it is still open")
                    result, error = put_in(request, d, p, by), ""
                except (ValueError, KeyError, PermissionError) as exc:
                    result, error = None, "what it changes isn't there any more" if isinstance(exc, KeyError) else str(exc)

                def mark(d, pid=pid, result=result, error=error):
                    q = store.proposal(d, pid)
                    if error:
                        q.update(status="pending", error=sentence(error))
                    else:
                        q.update(status="applied", applied_by=by, applied=kn._now(), result=result)
                        q.pop("error", None)
                store.change(key, mark)
                (failed if error else done).append(p)
        note = {}
        if any(p["side"] == "lore" for p in done):
            try:
                note = {k: v for k, v in site._after_change({}).items() if k in ("indexed", "note")}
            except Exception:  # noqa: BLE001 -- what went in is in: only the chats don't know it yet
                traceback.print_exc()
                note = {"indexed": False, "note": "It's on the pages, but the chats can't find it yet: re-index in the Library."}
        return view(request, key) | {"done": len(done), "failed": len(failed)} | note

    site.keep(knowledge=store)
