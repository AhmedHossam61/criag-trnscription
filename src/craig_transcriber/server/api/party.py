"""
The party: each character's page, their story and sheet, classes and levels, their pictures and
voices as first given, and the DM's.
"""
from __future__ import annotations

import threading
import traceback
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile

from ...llm.base import LLMUnavailable
from ...rag.documents import DOCUMENT_TYPES
from ...rag.levels import CLASSES as LEVEL_CLASSES, sheet_text as level_sheet_text, read_levels
from ...rag.lore import CHARACTER_FIELDS
from ...rag.stories import Stories, read_story, story_status, with_links
from ..shared import LevelUp, LevelsRead, LevelsSet, safe_name, sentence
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _character, can, config, dm_file, docs_dir = site._character, site.can, site.config, site.dm_file, site.docs_dir
    engine, lore, may_change_art = site.engine, site.lore, site.may_change_art
    may_replace_sheet, may_write_about, party = site.may_replace_sheet, site.may_write_about, site.party
    require, send_image, welcome, who = site.require, site.send_image, site.welcome, site.who
    with_lore = site.with_lore

    @app.get("/api/party")
    def party_list():
        try:
            characters = engine.party.characters
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"name": party, "roster": config.party.roster,
                "characters": [with_lore(engine.party.card(c)) for c in characters]}

    @app.get("/api/party/{character_id}")
    def party_page(request: Request, character_id: str):
        c = _character(character_id)
        user, me = request.state.user, who(request).lower()
        waiting = [s for s in lore.suggestions() if s["kind"] == "character" and s["target"] == c.id
                   and s["status"] == "pending"]
        return with_lore(engine.party.page(c, engine.index.passages)) | {
            "story": story_view(request, c),
            "written": lore.character(c.id), "fields": CHARACTER_FIELDS,
            "can_suggest": may_write_about(request, c.id), "yours": bool(user and user.character == c.id),
            "can_change_art": may_change_art(request, c.id),
            "can_replace_sheet": may_replace_sheet(request, c.id) and docs_dir is not None,
            "waiting": len(waiting), "your_waiting": [s for s in waiting if s["by"].lower() == me]}

    # -- their story: the AI reads each character's sheet once ------------------
    stories = Stories(lore.dir / "stories")
    site.keep(stories=stories)          # the plan ideas read the same store (one lock)
    story_jobs: dict[str, dict] = {}     # character id -> {running, error}

    def story_view(request: Request, c) -> dict:
        saved, job = stories.get(c.id), story_jobs.get(c.id, {})
        out = {"status": story_status(engine.party, c, saved), "running": bool(job.get("running")),
               "error": job.get("error"), "can_read": may_write_about(request, c.id),
               "models": config.stories.models}
        if saved:
            out["story"] = with_links(saved, engine.party, lore.npcs())
        return out

    def _read_story(c, by: str) -> None:
        job = story_jobs[c.id]
        try:
            stories.save(c.id, read_story(engine.story_llm, engine.party, c, by, engine.glossary.current.text))
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            job["error"] = sentence(str(exc)) if isinstance(exc, (LLMUnavailable, ValueError)) else f"{type(exc).__name__}: {exc}"
        finally:
            job["running"] = False

    @app.get("/api/party/{character_id}/story")
    def party_story(request: Request, character_id: str):
        return story_view(request, _character(character_id))

    @app.post("/api/party/{character_id}/story")
    def party_story_read(request: Request, character_id: str):
        c = _character(character_id)
        if not may_write_about(request, c.id):
            raise HTTPException(403, f"only {c.name}'s player, or a role that may write about any character, "
                                     "can have their story read")
        if engine.party.sheet_path(c) is None:
            raise HTTPException(422, f"{c.name} has no story yet: add their sheet to data/documents/characters")
        if story_jobs.get(c.id, {}).get("running"):
            raise HTTPException(409, f"already reading {c.name}'s story")
        story_jobs[c.id] = {"running": True, "error": None}
        threading.Thread(target=_read_story, args=(c, who(request)), daemon=True).start()
        return story_view(request, c)

    @app.post("/api/party/{character_id}/sheet")
    def party_sheet_upload(request: Request, character_id: str, file: UploadFile = File(...)):
        """A new copy of their sheet in place of the old one, which is put aside (data/documents/.deleted);
        then the archive is indexed again. Their story says it has changed, to be read again."""
        c = _character(character_id)
        if not may_replace_sheet(request, c.id):
            raise HTTPException(403, f"only {c.name}'s player, or a role that may replace any sheet, "
                                     f"can upload {c.name}'s sheet")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured in rag.toml")
        name = safe_name(file.filename or "")
        suffix = Path(name).suffix.lower()
        if suffix not in DOCUMENT_TYPES:
            raise HTTPException(422, f"A sheet is one of: {', '.join(sorted(DOCUMENT_TYPES))}.")
        limit = config.server.max_upload_mb * 1024 * 1024
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"{name} is larger than {config.server.max_upload_mb} MB.")
        if not data:
            raise HTTPException(422, f"{name} is empty.")
        target, old = site.file_place("character", name, None, "", c.id)
        if c.sheet and target.resolve() != config.path(c.sheet).resolve():
            raise HTTPException(422, f"{c.name}'s sheet is set to {c.sheet} in config/party.toml: upload a "
                                     f"{Path(c.sheet).suffix} file, or have an admin change that line.")
        if old is not None and old.read_bytes() == data:
            return {"saved": None, "same": True}
        if old is not None:
            site.put_aside(old)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        try:
            indexed = site._reindex()
        except HTTPException:               # an index already under way: it's on the page now, searched after the next
            indexed = {"summary": "The archive was being indexed already: the chats read it after the next Re-index."}
        return {"saved": target.name, "replaced": old.name if old is not None else None, **indexed}

    # -- classes and levels: read from the sheets once, then milestones -------------------
    level_job: dict = {"running": False, "done": 0, "total": 0, "errors": [], "found": 0}

    def levels_view(request: Request) -> dict:
        try:
            characters = engine.party.characters
        except ValueError:
            characters = []
        found = {c.id: x for c in characters if (x := lore.levels.get(c.id))}
        return {"characters": found, "party_level": lore.levels.party_level(c.id for c in characters if c.role == "main"),
                "history": lore.levels.history(), "classes": list(LEVEL_CLASSES),
                "with_sheet": [c.id for c in characters if engine.party.sheet_path(c) is not None],
                "can_level": can(request, "levels"), "reading": dict(level_job)}

    def _read_levels(characters, by: str) -> None:
        for c in characters:
            try:
                sheet = engine.party.sheet(c)
                if not sheet or sheet.get("error"):
                    raise ValueError("its sheet can't be read")
                classes = read_levels(engine.story_llm, level_sheet_text(sheet["sections"]), c.name)
                if classes:
                    lore.levels.set(c.id, classes, by, source="sheet")
                    level_job["found"] += 1
                else:
                    level_job["errors"].append(f"{c.name}: the sheet doesn't say")
            except Exception as exc:  # noqa: BLE001 -- shown on the page
                traceback.print_exc()
                level_job["errors"].append(f"{c.name}: {sentence(str(exc)) if isinstance(exc, (LLMUnavailable, ValueError)) else type(exc).__name__}")
            finally:
                level_job["done"] += 1
        level_job["running"] = False

    @app.get("/api/levels")
    def levels_get(request: Request):
        return levels_view(request)

    @app.post("/api/levels/read")
    def levels_read(request: Request, req: LevelsRead):
        """The AI reads each character's class and level from their sheet (those not known yet, or all with redo)."""
        by = require(request, "levels", "level up the party")
        if level_job["running"]:
            raise HTTPException(409, "already reading the sheets")
        todo = [c for c in engine.party.characters if engine.party.sheet_path(c) is not None
                and (req.redo or not lore.levels.get(c.id))]
        if not todo:
            raise HTTPException(422, "every character with a sheet has a level already")
        level_job.update(running=True, done=0, total=len(todo), errors=[], found=0)
        threading.Thread(target=_read_levels, args=(todo, by), daemon=True).start()
        return levels_view(request)

    @app.put("/api/levels/{character_id}")
    def levels_set(request: Request, character_id: str, req: LevelsSet):
        """A character's classes, subclasses and levels, corrected by hand."""
        by = require(request, "levels", "change the levels")
        c = _character(character_id)
        try:
            lore.levels.set(c.id, [x.model_dump() for x in req.classes], by)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return levels_view(request)

    @app.post("/api/levels/up")
    def levels_up(request: Request, req: LevelUp):
        """Everyone with a level goes up one, in the class chosen for them, in that session."""
        by = require(request, "levels", "level up the party")
        try:
            lore.levels.level_up([c.id for c in engine.party.characters], req.session,
                                 {k: v.model_dump() for k, v in req.choices.items()}, by)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return levels_view(request)

    @app.post("/api/levels/undo/{step_id}")
    def levels_undo(request: Request, step_id: str):
        require(request, "levels", "undo a level-up")
        try:
            lore.levels.undo(step_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return levels_view(request)

    @app.get("/api/party/{character_id}/portrait", include_in_schema=False)
    def party_portrait(request: Request, character_id: str, w: int | None = None, v: str = ""):
        path = engine.party.portrait(_character(character_id))
        if path is None:
            raise HTTPException(404, "no portrait")
        return send_image(request, path, w, v)

    @app.get("/api/party/{character_id}/picture", include_in_schema=False)
    def party_picture(request: Request, character_id: str, w: int | None = None, v: str = "", still: bool = False):
        path = engine.party.full_picture(_character(character_id), still=still)
        if path is None:
            raise HTTPException(404, "no full picture")
        return send_image(request, path, w, v)

    @app.get("/api/party/{character_id}/voice", include_in_schema=False)
    def party_voice(request: Request, character_id: str, v: str = ""):
        path = engine.party.voice(_character(character_id))
        if path is None:
            raise HTTPException(404, "no voice")
        return send_image(request, path, None, v)

    @app.get("/api/welcome")
    def welcome_back(request: Request):
        """The greeting Home shows a player who comes back after a while: as at sign-in."""
        user = request.state.user
        return {"welcome": welcome(user) if user else None}

    @app.get("/api/dm/picture", include_in_schema=False)
    def dm_picture(request: Request, w: int | None = None, v: str = "", still: bool = False):
        path = dm_file("picture", still=still)
        if path is None:
            raise HTTPException(404, "no picture for the DM")
        return send_image(request, path, w, v)

    @app.get("/api/dm/voice", include_in_schema=False)
    def dm_voice(request: Request, v: str = ""):
        path = dm_file("voice")
        if path is None:
            raise HTTPException(404, "no voice for the DM")
        return send_image(request, path, None, v)
