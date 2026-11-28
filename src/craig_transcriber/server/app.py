"""
The HTTP API behind the chat UI. Bound to 127.0.0.1 by default. To share it
through a tunnel, add logins first (scribe users add): with any user in
config/users.toml every route but the login page needs one, only admins can
change the library, remove people and accept what members suggest, and admins
and DMs can change the rules, number the sessions and mark NPCs important.
Without users,
requests that come through a proxy (an X-Forwarded-For header) are refused.

    GET    /                      the UI
    GET    /login, POST /login    sign in;  POST /logout
    GET    /api/status            index size, models, LLM quota
    GET    /api/documents         indexed files
    POST   /api/documents         upload files (multipart), then index them
    DELETE /api/documents?path=   delete an uploaded file, then re-index
    POST   /api/reindex           index new / changed files  {"rebuild": false}
    GET    /api/passages/{id}     one passage with its neighbours
    POST   /api/classify          {"question"} -> one-step or multi-step
    GET    /api/focus             what each chat can be focused on: sessions, documents, books
    PUT    /api/sessions/{id}/number  {"number": 19} (null takes it away), then re-index
    GET    /api/users             who can sign in (admins);  DELETE /api/users/{name} takes a login away
    PUT    /api/users/{name}/character  {"character": "kael"} links a login to who they play ("" unlinks)
    GET    /api/party            the characters in config/party.toml
    GET    /api/party/{id}        one character's page: sheet, sessions, mentions, what the players wrote
    GET    /api/lore              lore notes, the fields each kind of suggestion has
    POST   /api/lore/suggestions  {"kind", "target", "fields", "source"}: waits for an admin (an admin's goes in)
    GET    /api/lore/suggestions  an admin's queue, or your own;  POST .../seen marks your answers read
    PUT    /api/lore/suggestions/{id}  {"fields", "source"}: change yours while it waits
    POST   /api/lore/suggestions/{id}/accept  {"fields"?, "reply"};  .../decline {"reply"};  DELETE takes yours back
    DELETE /api/lore/notes/{id}   an admin removes a note
    GET    /api/npcs              every NPC, with your stars and the important ones;  GET /api/npcs/{id} one
    PUT    /api/npcs/{id}/star    {"on"}: your own star;  .../important: for everyone (admins and DMs)
    POST   /api/npcs/{id}/merge   {"into"} (admins);  DELETE /api/npcs/{id}
    POST   /api/npcs/{id}/party   {"character"}: it was one of the party, called by race or looks (admins)
    POST   /api/npcs/find         find the NPCs in new sessions (LLM);  GET: how far it has got
    GET    /api/comics            the comics in assets/comics;  /api/comics/{id}/pages/{n}
    GET    /api/rules             the rulebooks, house rules and sessions;  POST adds a rule
    PUT    /api/rules/{id}        edit a rule;  DELETE removes it
    GET    /api/rules/sessions    the rules found in each session
    GET    /api/rules/books/{id}  a rulebook's contents;  /api/rules/books/{id}/{n} one of its rules
    GET    /api/rules/search?q=   rules with those words;  /api/rules/moment?session=&at= the lines around one
    POST   /api/rules/extract     find the rules in new sessions (LLM);  GET: how far it has got
    POST   /api/chat              {"question", "history", "mode", "scope", "focus"} -> server-sent events
"""

from __future__ import annotations

import html
import json
import re
import os
import threading
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..rag import prompts
from ..rag.documents import DOCUMENT_TYPES
from ..rag.engine import SCOPES, RagEngine
from ..rag.lore import CHARACTER_FIELDS, FIELDS, TOPICS, find_npcs, plan_npc_search
from ..rag.party import image_version
from ..rag.rules import extract_sessions, plan_extraction
from ..sessions import parse_number, session_number, session_title, set_session_number
from .auth import Auth, TooManyAttempts
from .comics import cast, load_comics
from .images import sized

STATIC = Path(__file__).with_name("static")
EMBLEM_TYPES = (".png", ".svg", ".webp", ".jpg", ".jpeg")
COOKIE = "lore_session"
# What the login page itself needs before anyone has signed in.
OPEN_PATHS = {"/login", "/logout", "/static/app.css", "/emblem"}


class ChatMessage(BaseModel):
    role: str
    content: str = ""


class ChatRequest(BaseModel):
    question: str
    history: list[ChatMessage] = Field(default_factory=list)
    mode: str = "auto"
    scope: str = "story"       # story | rules: which chat
    focus: list[str] = Field(default_factory=list, max_length=500)   # files to search instead of all


class SessionNumberRequest(BaseModel):
    number: int | None = None  # None takes the number away


class RuleRequest(BaseModel):
    page: str = "books"        # books (house rules) | sessions (rulings)
    title: str = ""
    text: str = ""
    kind: str = "house rule"
    category: str = ""
    where: str = ""
    session: str = ""
    at: str = ""


class ExtractRequest(BaseModel):
    redo: bool = False
    sessions: list[str] = Field(default_factory=list)
    dry_run: bool = False      # only say how many sessions and calls it would take


class SuggestionRequest(BaseModel):
    kind: str                  # character | note | npc
    target: str = ""           # its id; "" for a new note or NPC
    fields: dict[str, str | list[str]] = Field(default_factory=dict)
    source: str = ""           # where it comes from: "session 12", "my backstory doc"


class ReviseRequest(BaseModel):
    fields: dict[str, str | list[str]] = Field(default_factory=dict)
    source: str | None = None


class DecisionRequest(BaseModel):
    fields: dict[str, str] | None = None   # the admin's own wording, when they changed it
    reply: str = ""


class OnRequest(BaseModel):
    on: bool = True


class LinkRequest(BaseModel):
    character: str = ""        # "" unlinks


class MergeRequest(BaseModel):
    into: str


class ClassifyRequest(BaseModel):
    question: str


class ReindexRequest(BaseModel):
    rebuild: bool = False


def safe_name(name: str) -> str:
    """Keep a file name readable but harmless: no folders, no odd characters."""
    stem = Path(name or "upload").name
    stem = re.sub(r"[^\w.\- ()؀-ۿ]+", "_", stem).strip(" .") or "upload"
    return stem[:150]


class VersionedStatic(StaticFiles):
    """
    The pages link app.js and app.css with ?v=<version>. Such a link always means
    the same file, so browsers keep it; without one they ask each time. Either way
    an update reaches everyone on their next page load.
    """

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        versioned = b"v=" in scope.get("query_string", b"")
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable" if versioned else "no-cache"
        return response


def assets_version() -> str:
    """Changes whenever app.js or app.css does (checked per page load, so no restart is needed)."""
    return format(max((STATIC / name).stat().st_mtime_ns for name in ("app.js", "app.css")), "x")


def find_emblem(configured: Path | None) -> Path | None:
    """The emblem image, trying the usual extensions when none is given."""
    if configured is None:
        return None
    candidates = [configured] if configured.suffix.lower() in EMBLEM_TYPES else \
        [configured.with_name(configured.name + ext) for ext in EMBLEM_TYPES]
    return next((p for p in candidates if p.is_file()), None)


def create_app(engine: RagEngine, *, warm_up: bool = True) -> FastAPI:
    config = engine.config
    docs_dir = config.path(config.sources.documents)
    image_cache = config.root / "data" / ".cache" / "images"
    state = {"warmup_error": None}

    def _warm() -> None:
        try:
            engine.warm_up()
        except Exception as exc:  # noqa: BLE001 -- surfaced through /api/status
            state["warmup_error"] = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()

    def _warm_pages() -> None:
        """Scan the transcripts and shrink the images now, not on someone's first visit."""
        try:
            engine.party.warm(engine.index.passages)
            engine.rules.books(engine.index)        # each rulebook's contents, read from the index
            portraits = [p for p in map(engine.party.portrait, engine.party.characters) if p]
            for path, widths in ([(p, (96, 192, 384)) for p in portraits] + [(emblem, (96, 384))] * bool(emblem)
                                 + [(m.pages[0], (96, 800)) for m in load_comics(config.path(config.party.comics))]):
                for w in widths:
                    sized(path, w, image_cache)
        except Exception:  # noqa: BLE001 -- the pages still work, just slower the first time
            traceback.print_exc()

    @asynccontextmanager
    async def lifespan(_app):
        if warm_up:
            threading.Thread(target=_warm, daemon=True).start()
            threading.Thread(target=_warm_pages, daemon=True).start()
        yield

    party = config.party.name or "The party"
    emblem = find_emblem(config.path(config.party.emblem))
    emblem_url = f"/emblem?v={image_version(emblem)}" if emblem else None

    def branded(name: str) -> str:
        page = (STATIC / name).read_text(encoding="utf-8")
        page = (page.replace("{{party}}", html.escape(party))
                    .replace("{{tagline}}", html.escape(config.party.tagline)))
        if emblem:
            # Swap the built-in sigil for the party's emblem, and use it as the tab icon.
            start, end = page.index("<!--sigil-->"), page.index("<!--/sigil-->") + len("<!--/sigil-->")
            page = (page[:start] + f'<img class="sigil" src="{emblem_url}&amp;w=96" alt="">' + page[end:])
            page = page.replace("<!--icon-->", f'<link rel="icon" href="{emblem_url}&amp;w=96">')
        return page

    page, login_page = branded("index.html"), branded("login.html")
    auth = Auth(config.path(config.server.users), config.root / "data" / ".session_secret",
                config.server.session_days)

    app = FastAPI(title=f"{party} lore", lifespan=lifespan)
    app.mount("/static", VersionedStatic(directory=STATIC), name="static")
    # Pages, scripts and JSON shrink to about a quarter; images and the answer stream are left alone.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        request.state.user = None
        try:
            enabled = auth.enabled
        except ValueError as exc:      # a mistake in config/users.toml: stay shut
            return JSONResponse({"detail": str(exc)}, 503)
        if not enabled:
            if "x-forwarded-for" in request.headers:
                return JSONResponse({"detail": "This site has no logins yet. On the server, run "
                                     "`scribe users add NAME --admin` before sharing it."}, 403)
            return await call_next(request)
        request.state.user = auth.user_for(request.cookies.get(COOKIE))
        if request.state.user or request.url.path in OPEN_PATHS:
            return await call_next(request)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "sign in first"}, 401)
        return RedirectResponse("/login", 303)

    def require_admin(request: Request, what: str = "change the library") -> None:
        user = request.state.user
        if auth.enabled and not (user and user.admin):
            raise HTTPException(403, f"only an admin can {what}")

    def require_rules_editor(request: Request, what: str = "change the rules") -> str:
        """Admins and DMs change the rules (and number the sessions). Returns who, for the record."""
        user = request.state.user
        if auth.enabled and not (user and user.rules_editor):
            raise HTTPException(403, f"only the DM or an admin can {what}")
        return user.name if user else ""

    def send_image(request: Request, original: Path, w: int | None, v: str) -> Response:
        """
        An image, made smaller when the page asks for a width. A URL that names the
        file's current version (?v=) always means the same picture, so browsers keep
        it instead of downloading it again on every page.
        """
        keep = "private, max-age=31536000, immutable" if v and v == image_version(original) else "no-cache"
        path = sized(original, w, image_cache)
        response = FileResponse(path, stat_result=os.stat(path), headers={"Cache-Control": keep},
                                # Windows often doesn't know .webp, and would send it untyped
                                media_type="image/webp" if path.suffix.lower() == ".webp" else None)
        if response.headers["etag"] in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers={"ETag": response.headers["etag"], "Cache-Control": keep})
        return response

    def login_form(error: str = "", name: str = "", status: int = 200) -> HTMLResponse:
        body = (login_page.replace("{{assets}}", assets_version())
                          .replace("{{error}}", html.escape(error))
                          .replace("{{name}}", html.escape(name))
                          .replace("{{error_hidden}}", "" if error else "hidden")
                          .replace("{{name_focus}}", "" if name else "autofocus")
                          .replace("{{password_focus}}", "autofocus" if name else ""))
        return HTMLResponse(body, status)

    @app.get("/", include_in_schema=False)
    def index_page():
        return HTMLResponse(page.replace("{{assets}}", assets_version()), headers={"Cache-Control": "no-cache"})

    @app.get("/login", include_in_schema=False)
    def login_get(request: Request):
        if not auth.enabled or request.state.user:
            return RedirectResponse("/", 303)
        return login_form()

    @app.post("/login", include_in_schema=False)
    def login_post(request: Request, name: str = Form(""), password: str = Form("")):
        if not auth.enabled:
            return RedirectResponse("/", 303)
        try:
            user = auth.login(name, password)
        except TooManyAttempts as exc:
            return login_form(str(exc).capitalize() + ".", name, 429)
        if user is None:
            return login_form("That name and password don't match. Capital letters in the password count.", name, 401)
        response = RedirectResponse("/", 303)
        https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(COOKIE, auth.token(user), max_age=auth.session_s, httponly=True,
                            samesite="lax", secure=https)
        return response

    @app.post("/logout", include_in_schema=False)
    def logout():
        response = RedirectResponse("/login", 303)
        response.delete_cookie(COOKIE)
        return response

    def _character(character_id: str):
        try:
            c = engine.party.get(character_id)
        except ValueError as exc:     # a mistake in config/party.toml
            raise HTTPException(422, str(exc)) from exc
        if c is None:
            raise HTTPException(404, f"no character '{character_id}' in the roster")
        return c

    lore = engine.lore

    def who(request: Request) -> str:
        """The signed-in name ("" without logins): stars and suggestions are kept under it."""
        user = request.state.user
        return user.name if user else ""

    def reviewer(request: Request) -> bool:
        """Admins and the DM accept what others suggest; without logins, whoever is at this computer does."""
        user = request.state.user
        return not auth.enabled or bool(user and user.rules_editor)

    def may_write_about(request: Request, character_id: str) -> bool:
        """Their own character; an admin or the DM may write about anyone."""
        user = request.state.user
        return not auth.enabled or bool(user and (user.rules_editor or user.character == character_id))

    def with_lore(card: dict) -> dict:
        """A title or summary the players wrote takes the place of the roster's."""
        written = lore.character(card["id"])["fields"]
        return card | {k: written[k] for k in ("title", "summary") if written.get(k)} | {"written": sorted(written)}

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
            "written": lore.character(c.id), "fields": CHARACTER_FIELDS,
            "can_suggest": may_write_about(request, c.id), "yours": bool(user and user.character == c.id),
            "waiting": len(waiting), "your_waiting": [s for s in waiting if s["by"].lower() == me]}

    @app.get("/api/party/{character_id}/portrait", include_in_schema=False)
    def party_portrait(request: Request, character_id: str, w: int | None = None, v: str = ""):
        path = engine.party.portrait(_character(character_id))
        if path is None:
            raise HTTPException(404, "no portrait")
        return send_image(request, path, w, v)

    def _comics():
        try:
            return load_comics(config.path(config.party.comics))
        except ValueError as exc:      # a mistake in a comic.toml
            raise HTTPException(422, str(exc)) from exc

    def _comic(comic) -> dict:
        try:
            roster = engine.party.characters
        except ValueError:
            roster = []
        return {"id": comic.id, "title": comic.title, "summary": comic.summary, "date": comic.date,
                "characters": cast(comic, roster),
                "pages": [f"/api/comics/{comic.id}/pages/{n}?v={image_version(p)}"
                          for n, p in enumerate(comic.pages, start=1)]}

    @app.get("/api/comics")
    def comics_list():
        return {"comics": [_comic(c) for c in _comics()]}

    @app.get("/api/comics/{comic_id}/pages/{number}", include_in_schema=False)
    def comic_page(request: Request, comic_id: str, number: int, w: int | None = None, v: str = ""):
        comic = next((c for c in _comics() if c.id == comic_id), None)
        if comic is None or not 1 <= number <= len(comic.pages):
            raise HTTPException(404, "no such page")
        return send_image(request, comic.pages[number - 1], w, v)

    @app.get("/emblem", include_in_schema=False)
    def emblem_file(request: Request, w: int | None = None, v: str = ""):
        if not emblem:
            raise HTTPException(404, "no emblem")
        return send_image(request, emblem, w, v)

    @app.get("/api/status")
    def status(request: Request):
        user = request.state.user
        return engine.status() | {"warmup_error": state["warmup_error"],
                                  "upload_types": sorted(DOCUMENT_TYPES), "emblem": emblem_url,
                                  "login": auth.enabled,
                                  "user": {"name": user.name, "admin": user.admin, "role": user.role,
                                           "character": user.character or None} if user else None,
                                  "lore": lore.counts(who(request)) | {"review": reviewer(request)}}

    @app.get("/api/documents")
    def documents():
        return {"documents": engine.documents(), "documents_dir": str(docs_dir)}

    def _reindex(rebuild: bool = False) -> dict:
        try:
            report = engine.reindex(rebuild=rebuild, progress=lambda _msg: None)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"summary": report.summary(), "added": report.added, "updated": report.updated,
                "removed": report.removed, "failed": report.failed, "passages": report.passages}

    @app.post("/api/documents")
    def upload(request: Request, files: list[UploadFile] = File(...)):
        require_admin(request)
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured in rag.toml")
        docs_dir.mkdir(parents=True, exist_ok=True)
        limit = config.server.max_upload_mb * 1024 * 1024
        saved, rejected = [], {}
        for upload_file in files:
            name = safe_name(upload_file.filename or "")
            if Path(name).suffix.lower() not in DOCUMENT_TYPES:
                rejected[name] = f"unsupported type (use {', '.join(sorted(DOCUMENT_TYPES))})"
                continue
            data = upload_file.file.read(limit + 1)
            if len(data) > limit:
                rejected[name] = f"larger than {config.server.max_upload_mb} MB"
                continue
            (docs_dir / name).write_bytes(data)
            saved.append(name)
        result = _reindex() if saved else {}
        return {"saved": saved, "rejected": rejected, **result}

    @app.delete("/api/documents")
    def delete_document(request: Request, path: str):
        require_admin(request)
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured")
        target = (config.root / path).resolve()
        if not target.is_relative_to(docs_dir.resolve()):
            raise HTTPException(403, "only files in the documents folder can be deleted here")
        if not target.is_file():
            raise HTTPException(404, f"{path} not found")
        target.unlink()
        return {"deleted": path, **_reindex()}

    @app.post("/api/reindex")
    def reindex(request: Request, req: ReindexRequest | None = None):
        require_admin(request)
        return _reindex(bool(req and req.rebuild))

    @app.get("/api/passages/{passage_id}")
    def passage(passage_id: str):
        found = engine.passage(passage_id)
        if found is None:
            raise HTTPException(404, "passage not found (the index may have changed)")
        return found

    @app.post("/api/classify")
    def classify(req: ClassifyRequest):
        return engine.classify(req.question).as_dict()

    @app.get("/api/users")
    def list_users(request: Request):
        """Who can sign in, for the admins' People page. Passwords never leave the server."""
        require_admin(request, "see who can sign in")
        me = request.state.user
        return {"users": [{"name": u.name, "role": u.role, "character": u.character or None,
                           "you": bool(me) and u.name == me.name} for u in auth.users.values()]}

    @app.delete("/api/users/{name}")
    def remove_user(request: Request, name: str):
        """An admin takes someone's login away; they are signed out at once. Admins can't remove
        themselves, so there is always one left."""
        require_admin(request, "remove people")
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        me = request.state.user
        if me and key == me.name.lower():
            raise HTTPException(400, "you can't remove yourself here; another admin can")
        gone = users.pop(key)
        auth.save(list(users.values()))
        return {"removed": gone.name}

    @app.put("/api/users/{name}/character")
    def link_character(request: Request, name: str, req: LinkRequest):
        """An admin says who someone plays: their Home and that character's page become theirs."""
        require_admin(request, "link logins to characters")
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        character = _character(req.character).id if req.character else ""
        users[key].character = character
        auth.save(list(users.values()))
        return {"name": users[key].name, "character": character or None}

    @app.get("/api/focus")
    def focus_options():
        return engine.focus_options()

    @app.put("/api/sessions/{session_id}/number")
    def number_session(request: Request, session_id: str, req: SessionNumberRequest):
        """Admins and the DM number the sessions; the archive renames it without re-embedding."""
        require_rules_editor(request, "number the sessions")
        root = config.path(config.sources.transcripts)
        folder = (root / session_id).resolve() if root else None
        if folder is None or folder.parent != root.resolve() or not (folder / "transcript.json").is_file():
            raise HTTPException(404, "no such session")
        try:
            info = set_session_number(folder, parse_number(req.number))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"session": session_id, "number": session_number(info),
                              "title": session_title(folder, info)})

    # -- rules ----------------------------------------------------------------

    rules = engine.rules

    def _book(book_id: str):
        found = rules.book(engine.index, book_id)
        if found is None:
            raise HTTPException(404, "no such rulebook in the index (re-index after adding one)")
        return found

    def _after_change(result: dict) -> dict:
        """Embed the change, so the chats' search finds it at once."""
        try:
            report = engine.reindex(progress=lambda _msg: None)
        except RuntimeError:          # indexing already: the change is saved and goes in next time
            return result | {"indexed": False, "note": "Saved. The index is busy, so it goes in on the next re-index."}
        return result | {"indexed": True, "summary": report.summary()}

    @app.get("/api/rules")
    def rules_overview(request: Request):
        user = request.state.user
        stored = rules.stored()
        sessions = [{k: v for k, v in s.items() if k not in ("path", "transcript_sha256")}
                    for s in rules.sessions()]
        return {"books": rules.books(engine.index),
                "house": [r for r in stored if r.get("page", "books") == "books"],
                "rulings": sum(r.get("page") == "sessions" for r in stored),
                "sessions": sessions, "categories": prompts.RULE_CATEGORIES, "kinds": prompts.RULE_KINDS,
                "can_edit": not auth.enabled or bool(user and user.rules_editor),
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
    def rules_search(q: str = "", page: str = "books"):
        return {"q": q, "results": rules.search(engine.index, q, page)}

    @app.get("/api/rules/moment")
    def rules_moment(session: str, at: float):
        found = rules.moment(session, at)
        if found is None:
            raise HTTPException(404, "no such session")
        return found

    @app.post("/api/rules")
    def rules_add(request: Request, req: RuleRequest):
        by = require_rules_editor(request)
        try:
            rule = rules.add(req.model_dump(), by)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"rule": rule})

    @app.put("/api/rules/{rule_id}")
    def rules_edit(request: Request, rule_id: str, req: RuleRequest):
        by = require_rules_editor(request)
        try:
            rule = rules.update(rule_id, req.model_dump(exclude_unset=True), by)
        except KeyError as exc:
            raise HTTPException(404, "no such rule") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"rule": rule})

    @app.delete("/api/rules/{rule_id}")
    def rules_delete(request: Request, rule_id: str):
        require_rules_editor(request)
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
            for _ in range(120):               # wait out a re-index someone else started
                try:
                    engine.reindex(progress=lambda _msg: None)
                    break
                except RuntimeError:
                    time.sleep(1.0)
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            rules.extraction["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            rules.extraction.update(running=False, finished=time.strftime("%H:%M"))

    @app.post("/api/rules/extract")
    def rules_extract(request: Request, req: ExtractRequest | None = None):
        require_rules_editor(request)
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

    # -- what the players write -------------------------------------------------

    def require_reviewer(request: Request) -> None:
        if not reviewer(request):
            raise HTTPException(403, "only an admin or the DM can accept or decline suggestions")

    @app.get("/api/lore")
    def lore_overview(request: Request):
        return {"notes": lore.notes(), "fields": FIELDS, "topics": TOPICS, "can_review": reviewer(request)}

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
        """An admin sees everyone's; anyone else, their own. Newest first."""
        items = lore.suggestions()
        if not reviewer(request):
            items = [s for s in items if s["by"].lower() == who(request).lower()]
        for s in items:
            if s["status"] == "pending":       # what it would change now, for editing it
                try:
                    s["now"] = lore.current(s["kind"], s["target"])
                except KeyError:
                    s["now"] = {}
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
            item = lore.accept(suggestion_id, who(request), req.fields, req.reply)
        except KeyError as exc:
            raise HTTPException(404, "no such suggestion, or what it changes is gone") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"suggestion": item})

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
        require_admin(request, "delete notes")
        try:
            lore.delete_note(note_id)
        except KeyError as exc:
            raise HTTPException(404, "no such note") from exc
        return _after_change({"deleted": note_id})

    # -- NPCs -------------------------------------------------------------------

    def npc_card(npc: dict, starred: set, important: set, sessions: dict) -> dict:
        """sessions: id -> (order, current title), so a session numbered since shows its new name."""
        seen = npc.get("seen", [])
        ids = sorted(dict.fromkeys(s["session"] for s in seen), key=lambda i: sessions.get(i, (1e9, ""))[0])
        title = lambda i: sessions.get(i, (0, ""))[1]
        return {"id": npc["id"], "name": npc["name"], "aliases": npc.get("aliases", []),
                "summary": npc.get("summary", ""), "sessions": len(ids), "moments": len(seen),
                "first": title(ids[0]) if ids else "", "last": title(ids[-1]) if ids else "",
                "last_n": sessions.get(ids[-1], (-1, ""))[0] if ids else -1,
                "starred": npc["id"] in starred, "important": npc["id"] in important,
                "found": bool(npc.get("found")), "edited_by": npc.get("edited_by", ""), "by": npc.get("by", "")}

    def session_order() -> dict:
        return {s["id"]: (n, s["title"]) for n, s in enumerate(engine.party.sessions())}

    def _npc(npc_id: str) -> dict:
        try:
            return lore.npc(npc_id)
        except KeyError as exc:
            raise HTTPException(404, f"no NPC '{npc_id}'") from exc

    @app.get("/api/npcs")
    def npc_list(request: Request):
        user = request.state.user
        starred, important = set(lore.starred(who(request))), set(lore.important())
        order = session_order()
        read = lore.sessions_read()
        return {"npcs": [npc_card(n, starred, important, order) for n in lore.npcs()],
                "can_mark": not auth.enabled or bool(user and user.rules_editor), "can_edit": not auth.enabled or bool(user and user.admin),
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
            "edited": npc.get("edited", ""), "waiting": len(waiting),
            "your_waiting": [s for s in waiting if s["by"].lower() == me],
            "others": [{"id": n["id"], "name": n["name"]} for n in lore.npcs() if n["id"] != npc_id]}

    @app.put("/api/npcs/{npc_id}/star")
    def npc_star(request: Request, npc_id: str, req: OnRequest):
        _npc(npc_id)
        lore.mark(npc_id, req.on, who(request))
        return {"id": npc_id, "starred": req.on}

    @app.put("/api/npcs/{npc_id}/important")
    def npc_important(request: Request, npc_id: str, req: OnRequest):
        require_rules_editor(request, "mark NPCs important for everyone")
        _npc(npc_id)
        lore.mark(npc_id, req.on)
        return {"id": npc_id, "important": req.on}

    @app.post("/api/npcs/{npc_id}/merge")
    def npc_merge(request: Request, npc_id: str, req: MergeRequest):
        require_admin(request, "merge NPCs")
        try:
            kept = lore.merge_npcs(npc_id, req.into)
        except KeyError as exc:
            raise HTTPException(404, "no such NPC") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _after_change({"merged": npc_id, "into": kept["id"]})

    @app.post("/api/npcs/{npc_id}/party")
    def npc_party(request: Request, npc_id: str, req: LinkRequest):
        require_admin(request, "say an NPC is one of the party")
        try:
            lore.delete_npc(npc_id, req.character)
        except KeyError as exc:
            raise HTTPException(404, "no such NPC or character") from exc
        return _after_change({"removed": npc_id, "character": req.character})

    @app.delete("/api/npcs/{npc_id}")
    def npc_delete(request: Request, npc_id: str):
        require_admin(request, "delete NPCs")
        try:
            lore.delete_npc(npc_id)
        except KeyError as exc:
            raise HTTPException(404, "no such NPC") from exc
        return _after_change({"deleted": npc_id})

    def _find(redo: bool, sessions: list[str]) -> None:
        try:
            result = find_npcs(engine, sessions or None, redo, lambda s: lore.extraction.update(s, running=True))
            lore.extraction.update(result)
            for _ in range(120):               # wait out a re-index someone else started
                try:
                    engine.reindex(progress=lambda _msg: None)
                    break
                except RuntimeError:
                    time.sleep(1.0)
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            lore.extraction["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            lore.extraction.update(running=False, finished=time.strftime("%H:%M"))

    @app.post("/api/npcs/find")
    def npcs_find(request: Request, req: ExtractRequest | None = None):
        require_rules_editor(request, "find the NPCs in the sessions")
        req = req or ExtractRequest()
        if lore.extraction.get("running"):
            raise HTTPException(409, "already finding the NPCs in the sessions")
        plan = plan_npc_search(lore, req.sessions or None, req.redo)
        calls = sum(len(p["batches"]) - p["start"] for p in plan)
        if not calls or req.dry_run:
            return {"started": False, "sessions": len(plan) if calls else 0, "calls": calls}
        lore.extraction.clear()
        lore.extraction.update(running=True, sessions=len(plan), calls=calls, calls_done=0, found=0, new=0,
                               session="", error=None, started=time.strftime("%H:%M"))
        threading.Thread(target=_find, args=(req.redo, req.sessions), daemon=True).start()
        return {"started": True, "sessions": len(plan), "calls": calls}

    @app.post("/api/chat")
    def chat(req: ChatRequest):
        if req.mode not in ("auto", "single", "multi"):
            raise HTTPException(400, "mode must be auto, single or multi")
        if req.scope not in SCOPES:
            raise HTTPException(400, f"scope must be {' or '.join(SCOPES)}")
        history = [m.model_dump() for m in req.history]

        def events():
            try:
                for event in engine.ask(req.question, history, req.mode, req.scope, req.focus):
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except Exception as exc:  # noqa: BLE001 -- report instead of cutting the stream
                traceback.print_exc()
                err = {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
                yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app
