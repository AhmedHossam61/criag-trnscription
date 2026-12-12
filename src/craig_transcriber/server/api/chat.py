"""
The chat: what it may search, and its answers.
"""
from __future__ import annotations

import json
import traceback

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

from ...rag.engine import SCOPES
from ..shared import ChatRequest
from ..usage import ShareUsed
from . import Site


def install(app: FastAPI, site: Site) -> None:
    can, engine, usage = site.can, site.engine, site.usage

    @app.get("/api/focus")
    def focus_options():
        return engine.focus_options()

    @app.post("/api/chat")
    def chat(request: Request, req: ChatRequest):
        if req.mode not in ("auto", "single", "multi"):
            raise HTTPException(400, "mode must be auto, single or multi")
        if req.scope not in SCOPES:
            raise HTTPException(400, f"scope must be {' or '.join(SCOPES)}")
        if req.strong and not can(request, "strong_model"):
            raise HTTPException(403, "your role can't ask the stronger model; an admin can allow it on the Privileges page")
        if request.state.user:                  # their share of the day's AI calls (usage.py)
            try:
                usage.take(request.state.user.name, can(request, "ask_more"))
            except ShareUsed as exc:
                raise HTTPException(429, str(exc)) from exc
        history = [m.model_dump() for m in req.history]

        def events():
            try:
                for event in engine.ask(req.question, history, req.mode, req.scope, req.focus, strong=req.strong):
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except Exception as exc:  # noqa: BLE001 -- report instead of cutting the stream
                traceback.print_exc()
                err = {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
                yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
