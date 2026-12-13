"""
Rules: the house rules and rulings, the rulebooks, and the index kept up to date after a change.
"""
from __future__ import annotations

import threading
import time
import traceback

from fastapi import FastAPI, HTTPException, Request

from ...rag import prompts
from ...rag.rules import extract_sessions, plan_extraction
from ..shared import ExtractRequest, RuleRequest
from . import Site


def install(app: FastAPI, site: Site) -> None:
    can, engine, require = site.can, site.engine, site.require

    # -- rules ----------------------------------------------------------------

    rules = engine.rules

    def _book(book_id: str):
        found = rules.book(engine.index, book_id)
        if found is None:
            raise HTTPException(404, "no such rulebook in the index (re-index after adding one)")
        return found

    # A change saved while a re-index runs waits for it to end, then goes in. One
    # waiter covers every change saved meanwhile.
    waiting = {"dirty": False, "thread": None}
    waiting_lock = threading.Lock()

    def _reindex_soon() -> None:
        with waiting_lock:
            waiting["dirty"] = True
            if waiting["thread"] is None:
                waiting["thread"] = threading.Thread(target=_reindex_waiter, daemon=True)
                waiting["thread"].start()

    def _reindex_waiter() -> None:
        deadline = time.monotonic() + 3 * 3600     # a full re-index of every file can take a while
        while time.monotonic() < deadline:
            with waiting_lock:
                if not waiting["dirty"]:
                    waiting["thread"] = None
                    return
                waiting["dirty"] = False
            try:
                engine.reindex(progress=lambda _msg: None)
            except RuntimeError:                   # still busy
                with waiting_lock:
                    waiting["dirty"] = True
                time.sleep(2.0)
            except Exception:  # noqa: BLE001 -- the next change or re-index tries again
                traceback.print_exc()
                break
        with waiting_lock:
            waiting["thread"] = None

    def _after_change(result: dict) -> dict:
        """Embed the change, so the chats' search finds it at once."""
        try:
            report = engine.reindex(progress=lambda _msg: None)
        except RuntimeError:          # indexing already: the change goes in when that ends
            _reindex_soon()
            return result | {"indexed": False,
                             "note": "Saved. Another re-index is running; this goes in as soon as it ends."}
        return result | {"indexed": True, "summary": report.summary()}

    @app.get("/api/rules")
    def rules_overview(request: Request):
        stored = rules.stored()
        sessions = [{k: v for k, v in s.items() if k not in ("path", "transcript_sha256")}
                    for s in rules.sessions()]
        return {"books": rules.books(engine.index),
                "house": [r for r in stored if r.get("page", "books") == "books"],
                "rulings": sum(r.get("page") == "sessions" for r in stored),
                "sessions": sessions, "categories": prompts.RULE_CATEGORIES, "kinds": prompts.RULE_KINDS,
                "can_edit": can(request, "rules"),
                "extraction": rules.extraction}

    @app.get("/api/rules/sessions")
    def rules_by_session():
        stored = [r for r in rules.stored() if r.get("page") == "sessions"]
        groups = []
        for s in rules.sessions():
            found = sorted((r for r in stored if r.get("session") == s["id"]), key=lambda r: r.get("at") or 0)
            groups.append({"id": s["id"], "title": s["title"], "date": s["date"], "extracted": s["extracted"],
                           "model": s["model"], "done": s["batches_done"], "total": s["batches_total"],
                           "rules": found})
        loose = [r for r in stored if not r.get("session")]
        if loose:
            groups.append({"id": "", "title": "Not tied to a session", "date": "", "rules": loose})
        return {"sessions": groups}

    @app.get("/api/rules/books/{book_id}")
    def rulebook(book_id: str):
        doc, entries = _book(book_id)
        return {"id": book_id, "title": doc["title"], "path": doc["path"], "kind": doc["kind"],
                "entries": [{"n": e["n"], "heading": e["heading"], "location": e["location"],
                             "words": len(e["text"].split())} for e in entries]}

    @app.get("/api/rules/books/{book_id}/{n}")
    def rulebook_entry(book_id: str, n: int):
        doc, entries = _book(book_id)
        if not 0 <= n < len(entries):
            raise HTTPException(404, "no such rule in this book")

        def side(i: int) -> dict | None:
            return {"n": i, "heading": entries[i]["heading"]} if 0 <= i < len(entries) else None
        e = entries[n]
        return {"book": book_id, "book_title": doc["title"], "n": n, "heading": e["heading"],
                "location": e["location"], "text": e["text"], "prev": side(n - 1), "next": side(n + 1)}

    @app.get("/api/rules/search")
    def rules_search(q: str = "", page: str = "books", books: str = ""):
        """books: the ids to search in, separated by commas ("house" for the rules added here); "" is all."""
        picked = {b for b in books.split(",") if b} or None
        return {"q": q, "results": rules.search(engine.index, q, page, books=picked)}

    @app.get("/api/rules/moment")
    def rules_moment(session: str, at: float):
        found = rules.moment(session, at)
        if found is None:
            raise HTTPException(404, "no such session")
        return found

    @app.post("/api/rules")
    def rules_add(request: Request, req: RuleRequest):
        by = require(request, "rules", "change the rules")
        try:
            rule = rules.add(req.model_dump(), by)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"rule": rule})

    @app.put("/api/rules/{rule_id}")
    def rules_edit(request: Request, rule_id: str, req: RuleRequest):
        by = require(request, "rules", "change the rules")
        try:
            rule = rules.update(rule_id, req.model_dump(exclude_unset=True), by)
        except KeyError as exc:
            raise HTTPException(404, "no such rule") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"rule": rule})

    @app.delete("/api/rules/{rule_id}")
    def rules_delete(request: Request, rule_id: str):
        require(request, "rules", "change the rules")
        try:
            rule = rules.delete(rule_id)
        except KeyError as exc:
            raise HTTPException(404, "no such rule") from exc
        return _after_change({"deleted": rule["id"]})

    def _extract(redo: bool, sessions: list[str]) -> None:
        try:
            result = extract_sessions(engine, sessions or None, redo,
                                      lambda s: rules.extraction.update(s, running=True))
            rules.extraction.update(result)
            try:
                engine.reindex(progress=lambda _msg: None)
            except RuntimeError:               # someone else's re-index: go in after it
                _reindex_soon()
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            rules.extraction["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            rules.extraction.update(running=False, finished=time.strftime("%H:%M"))

    @app.post("/api/rules/extract")
    def rules_extract(request: Request, req: ExtractRequest | None = None):
        require(request, "rules", "change the rules")
        return _start_rules(req)

    def _start_rules(req: ExtractRequest | None) -> dict:
        """Read the sessions for rulings in the background: how many sessions and LLM calls first."""
        req = req or ExtractRequest()
        if rules.extraction.get("running"):
            raise HTTPException(409, "already finding rules in the sessions")
        plan = plan_extraction(rules, req.sessions or None, req.redo)
        calls = sum(len(p["batches"]) - p["start"] for p in plan)
        if not calls or req.dry_run:
            return {"started": False, "sessions": len(plan) if calls else 0, "calls": calls}
        rules.extraction.clear()
        rules.extraction.update(running=True, sessions=len(plan), calls=calls, calls_done=0, found=0,
                                session="", error=None, started=time.strftime("%H:%M"))
        threading.Thread(target=_extract, args=(req.redo, req.sessions), daemon=True).start()
        return {"started": True, "sessions": len(plan), "calls": calls}

    @app.get("/api/rules/extract")
    def rules_extract_status():
        return rules.extraction

    site.keep(_after_change=_after_change, _reindex_soon=_reindex_soon, rules=rules, _start_rules=_start_rules)
