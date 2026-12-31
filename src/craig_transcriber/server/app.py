"""
The HTTP API behind the chat UI. Bound to 127.0.0.1 by default. To share it
through a tunnel, add logins first (scribe users add): with any user in
config/users.toml every route but the login page needs one. Admins may do
everything, and alone manage people and privileges; what the DM, editors and
members may do (change the rules, number the sessions, accept what others
suggest, ...) is each a switch on the Privileges page (privileges.py).
Without users, requests that come through a proxy (an X-Forwarded-For header)
are refused.

This file makes the app, signs people in and keeps what every part shares; the
routes below are in api/, a file per part of the site (api/__init__.py lists
them), and the helpers that need no app in shared.py.

    GET    /                      the UI
    GET    /login, POST /login    sign in (asked for as JSON: who greets them);  POST /logout
    GET    /forgot, POST /forgot  a forgotten password: a code to the login's email;  POST /forgot/new sets a new one with it
    GET    /emblem, /banner       the party's crest and its picture of the whole party (?w= for smaller)
    GET    /api/status            index size, models, LLM quota
    GET    /api/documents         indexed files
    POST   /api/documents         upload files (multipart; kind book/session/character/lore/rules, session, date, character), then index them
    POST   /api/documents/kind    {path, kind, session, date, character}: a file moved to where its kind goes
    DELETE /api/documents?path=   delete an uploaded file, then re-index
    POST   /api/reindex           index new / changed files  {"rebuild": false}
    GET    /api/passages/{id}     one passage with its neighbours
    POST   /api/classify          {"question"} -> one-step or multi-step
    GET    /api/focus             what each chat can be focused on: sessions, documents, books
    GET    /api/sessions         every session: number, date, name, who was there, the names it comes back to, rulings, notes
    GET    /api/sessions/{id}/lines?at=&span=   its transcript, `span` seconds from `at`
    PUT    /api/sessions/{id}    {"number": 19, "date": "2026-11-21", "time": "19:15", "name": "..."}: what's sent
    PUT    /api/sessions/{id}/number  {"number": 19} (null takes it away), then re-index
    GET    /api/users             who can sign in (admins);  DELETE /api/users/{name} takes a login away
    PUT    /api/users/{name}/character  {"character": "kael"} links a login to who they play ("" unlinks)
    PUT    /api/users/{name}/role {"role": "editor"} (admins; not their own)
    PUT    /api/users/{name}/email {"email"} (admins);  PUT /api/me/email {"email"}: your own, where your tasks are sent
    POST   /api/me/sign-out-elsewhere: every other sign-in of yours ends;  POST /api/users/{name}/sign-out (admins): all of theirs
    GET    /api/tasks             the tasks given to you, and (Give tasks) all of them;  POST gives one {title, text, link, due, to}
    PUT    /api/tasks/{id}        changes it;  DELETE puts it aside;  POST .../email emails who hasn't done it again
    PUT    /api/tasks/{id}/hold   {hold}: on hold (not counted, no reminders), or off it
    PUT    /api/tasks/{id}/done   {done, reply}: yours, done (with what you found) or not
    POST   /api/here              {tab, page, hidden, idle}: a page of yours is open;  POST /api/here/left {tab}: closed
    GET    /api/here              who has the site open now, and when each of the others was last here (See who's on the site)
    GET    /api/privileges        what each role may do, and who has which role (admins)
    PUT    /api/privileges        {"role", "privilege", "on"};  POST /api/privileges/{role}/reset: its defaults
    GET    /api/party            the characters in config/party.toml
    GET    /api/party/{id}        one character's page: sheet, sessions, mentions, what the players wrote
    GET    /api/party/{id}/portrait, /picture, /voice   their portrait, full-body picture (or video), voice
    GET    /api/party/{id}/story  their timeline and the people in their story (the AI's reading)
    POST   /api/party/{id}/story  read their story again (LLM; their player, the DM or an admin)
    POST   /api/party/{id}/sheet  a new copy of their sheet (multipart `file`; their player, or "sheets"), the old one put aside
    GET    /api/dm/picture, /api/dm/voice   the DM's own (assets/DM/): they play no one
    GET    /api/art/{who}         the pictures, voice samples and clone's phrases put up for a character (or "dm"),
                                   for their player, the DM and admins;  .../items/{id} one file, .../original/{kind}
    POST   /api/art/{who}/pictures  one file, shown from then on;  POST .../voices samples ("greet": the first greets)
    PUT    /api/art/{who}         {"picture"?, "voice"?}: which is used ("" the original in assets/)
    PUT    /api/art/{who}/items/{id}  {"text"}: what a sample says;  DELETE puts one aside, POST .../restore
    POST   /api/art/{who}/clone   {"clean"}: ElevenLabs (or this PC) makes their voice from the samples;  .../say {"text"}
    POST   /api/art/{who}/lines   {page, files | phrase | text}: lines said as their player opens that page;  PUT .../lines/{id} {on, page}
    GET    /api/lines/{page}      {last}: one of your own character's lines for that page, at random;  .../{id} its sound
    GET    /api/welcome           who greets you (as at sign-in): Home shows it when you come back after a while
    GET    /api/sound             your sound settings, and whether answers can be read to you;  PUT changes some
    GET    /api/sound/voices      the ready-made voices of your own ElevenLabs account
    POST   /api/listen            {"text"}: an answer to read aloud -> its parts;  GET /api/listen/{id}/{n} one, as MP3
    GET    /api/backups           the nightly backups (admins);  POST makes one now;  /api/backups/{name} downloads it
    GET    /api/backups/{name}/things    what in it differs from today (admins);  POST {thing} brings that one back
    GET    /api/health            for admins: AI calls left on each key, the last backup, free disk space, start-up errors
    GET    /api/lore              the places and items, the fields each kind of suggestion has
    POST   /api/lore/suggestions  {"kind", "target", "fields", "source"}: waits for review (an admin's or DM's goes in)
    GET    /api/lore/suggestions  the queue (admins and DMs), or your own;  POST .../seen marks your answers read
    PUT    /api/lore/suggestions/{id}  {"fields", "source"}: change yours while it waits
    POST   /api/lore/suggestions/{id}/accept  {"fields"?: reworded, or only some parts, "reply", "merge"?: another id};
                                   .../decline {"reply"};  DELETE takes yours back. Waiting ones come with "now",
                                   "effects" (what accepting changes), "stale" and, for reviewers, "clashes"
    POST   /api/lore/suggestions/{id}/merge  {"other"}: the language model's merged text, to check (nothing saved)
    POST   /api/lore/suggestions/{id}/check  what the session transcripts say about it (language model)
    PUT    /api/lore/suggestions/{id}/react  {"agree": true|false|null, "note"}: remember it the same way, or not
    POST   /api/lore/suggestions/accept-all  {"by", "reply"}: everything of theirs that needs no second look
    GET    /api/lore/history?kind=&target=   accepted changes, with what they replaced;  POST .../{id}/undo
    DELETE /api/lore/notes/{id}   removes a place or an item
    GET    /api/glossary          config/glossary.txt by section, and, for who may change it, the NPCs it spells another way
    POST   /api/glossary/lines    {"section", "line"};  PUT /api/glossary {"text", "version"}: the whole file
    POST   /api/glossary/renames  {"npc", "to", "skip"}: an NPC takes the glossary's spelling (or it isn't them)
    GET    /api/plans             the plans you may see (never the guild's for the DM), changes waiting, who to share with
    POST   /api/plans             {"title", "text", "status", "steps", "guild", "share"};  POST /api/plans/seen
    PUT    /api/plans/{id}        {"title"?, "text"?, "status"?, "steps"?, "why"}: in at once, or waits for an admin
    PUT    /api/plans/{id}/share  {"guild", "share"} (its author, while it's private)
    DELETE /api/plans/{id}        {"why"?}: put aside at once, or (from a guild plan's author) waits for an admin
    POST   /api/plans/{id}/restore  a deleted plan back as it was (an admin, a guild plan; its author, a private one)
    PUT    /api/plans/{id}/steps/{step} {"done"};  .../vote {"backing": true|false|null};  POST .../comments {"text"}
    POST   /api/plans/changes/{id}/accept|decline  {"reply"} (admins);  DELETE /api/plans/changes/{id}: take yours back
    GET    /api/npcs              every NPC, with your stars and the important ones;  GET /api/npcs/{id} one
    PUT    /api/npcs/{id}/star    {"on"}: your own star;  .../important: for everyone (admins and DMs)
    POST   /api/npcs/{id}/merge   {"into"} (admins);  DELETE /api/npcs/{id}
    POST   /api/places/find       read the sessions for places, as for NPCs;  GET: how far it has got
    POST   /api/items/find        the same for the items;  GET: how far it has got
    GET    /api/links             the Connections page: every thing (the party, NPCs, places, items) and link
    POST   /api/links             {from, to, says}: a link added by hand ("pc:kael", "item:iron-key", "carries")
    PUT    /api/links/{id}        {says, kept}: change what it says, or say it's right;  DELETE: take it off for good
    POST   /api/links/find        read the sessions for the links, as for the items;  GET: how far it has got
    GET    /api/links/removed     the links taken off;  POST /api/links/removed/{n} {from, to}: let one be found again
    GET    /api/lore/removed/{what}    the names taken off the NPCs, places or items, so reading the sessions
                                  again doesn't bring them back;  POST /api/lore/removed/{what}/{n} {name}: let one back
    PUT    /api/lore/notes/{id}/got   {got}: an item bought or found ("" when nobody knows)
    PUT    /api/npcs/{id}/rank    {rank}: a boss, a mini boss, or "" for a plain NPC
    POST   /api/lore/notes/{id}/merge   {"into"}: one place found under two names
    GET    /api/maps              every map in data/Maps with its pins;  POST: a new one (multipart file, name)
    GET    /api/maps/{id}/image   the picture (?w= a smaller copy);  PUT {name, about, place};  DELETE
    PUT    /api/maps/order        {maps: [{id, name}]}: their order and names
    POST   /api/maps/{id}/find    the AI reads the names on the map: {found, new}, pins to suggest (nothing saved)
    POST   /api/routes            {from, to, time, distance, how, note}: how long or far the trip is between two places;  PUT/DELETE /api/routes/{id}
    POST   /api/maps/{id}/pins    {x, y, place | map | new_place};  PUT/DELETE /api/maps/{id}/pins/{pin}
    POST   /api/maps/{id}/roads   {start, end, points}: a road drawn by hand, each end a pin, fork, spot on a road or in the open;  DELETE /api/maps/{id}/roads/{road}
    PUT    /api/maps/{id}/roads/{road}   {points, name, kind}: its bends moved, its name, what it is; its ends stay
    POST   /api/maps/{id}/roads/{road}/cut   {start, end}: the stretch between two spots on it taken off; the rest stays
    POST   /api/npcs/{id}/party   {"character"}: it was one of the party, called by race or looks (admins)
    POST   /api/npcs/find         find the NPCs in new sessions (LLM);  GET: how far it has got
    GET    /api/comics            the comics in assets/comics;  /api/comics/{id}/pages/{n}
    POST   /api/comics            a new comic: title, summary, date, characters and files (pictures or a PDF)
    PUT    /api/comics/{id}       {title, summary, date, characters, order, draft};  DELETE;  POST .../pages: more pages
    GET    /api/comics/{id}/words   the bubbles on each page, and its picture without them;  /api/comics/{id}/clean/{n}
    POST   /api/comics/{id}/pages/{n}/words   words (the items), rev, picture: the page with them drawn on it
    GET    /api/levels            the party's classes and levels, and the level-ups;  POST /api/levels/read {redo}: from the sheets
    POST   /api/levels/up         {session, choices}: everyone up one;  POST /api/levels/undo/{id};  PUT /api/levels/{character}
    GET    /api/settled           each session's settled facts and its notes' comparisons (settle.py)
    POST   /api/settled/compare   {note}: compare a session's note with its recap, other notes and transcript
    POST   /api/settled/{s}/{c}/{p}   {choice: note|site|own|skip, text}: settle one point;  DELETE undoes it
    DELETE /api/settled/{s}/facts/{f}  take a settled fact back
    GET    /api/recaps            every session's "Previously on...", oldest first;  POST /api/recaps/write: the missing ones (LLM)
    PUT    /api/recaps/{session}  {happened, stopped, open};  POST .../voice: the DM's voice reads it;  GET .../audio
    GET    /api/summaries         ?session=&session=&format=md|txt: all that's known of those sessions, in one file;  .../detailed: the recordings read in detail
    GET    /api/knowledge         each session: whether the AI has read it, what it asks and proposes;  /{s} one of them
    GET    /api/knowledge/search?q=  findings, questions and changes of every session read
    POST   /api/knowledge/{s}/read   {again}: read the whole session (LLM);  /{s}/sort: sort again with the answers (LLM)
    POST   /api/knowledge/{s}/questions/{q}  {do, text, choice}: answer, confirm, reject, unknown, skip
    PUT    /api/knowledge/{s}/proposals/{p}  change it;  POST .../approve, reject or reopen;  POST /{s}/apply: put in what's approved
    GET    /api/news              what's new since your last visit (sessions, NPCs, places, comics, level-ups, changes);  POST .../seen
    GET    /api/rules             the rulebooks, house rules and sessions;  POST adds a rule
    PUT    /api/rules/{id}        edit a rule;  DELETE removes it
    GET    /api/rules/sessions    the rules found in each session
    GET    /api/rules/books/{id}  a rulebook's contents;  /api/rules/books/{id}/{n} one of its rules
    GET    /api/search?q=         the top bar's search: every page, glossary line, session line and rule with those words
    GET    /api/rules/search?q=   rules with those words;  /api/rules/moment?session=&at= the lines around one
    POST   /api/rules/extract     find the rules in new sessions (LLM);  GET: how far it has got
    POST   /api/chat              {"question", "history", "mode", "scope", "focus"} -> server-sent events
"""
from __future__ import annotations

import html
import os
import threading
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from ..rag.engine import RagEngine
from ..rag.party import PORTRAIT_TYPES, VIDEO_TYPES, image_version, pick_picture, pick_voice
from ..rag.rules import BrokenFile
from .api import Site, install as install_parts
from .auth import MAX_PASSWORD, MIN_PASSWORD, Auth, TooManyAttempts
from .backup import Backups
from .comics import load_comics
from .images import prune_weekly, sized
from .mailer import MailError, Mailer
from .presence import Presence
from .privileges import Privileges
from .resets import CODE_MINUTES, Resets, TooManyCodes
from .shared import (COOKIE, MEDIA_TYPES, OPEN_PATHS, SAFETY_HEADERS, STATIC, VersionedStatic, assets_version,
                     find_emblem, safe_name)
from .sound import Sound
from .usage import Usage

__all__ = ["STATIC", "create_app", "safe_name"]     # what the rest of the code and the tests import from here


def create_app(engine: RagEngine, *, warm_up: bool = True, voice_maker=None, mailer: Mailer | None = None) -> FastAPI:
    config = engine.config
    mailer = mailer or Mailer()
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
            site._talked_about()                    # the names each session comes back to, for Home
            engine.rules.books(engine.index)        # each rulebook's contents, read from the index
            portraits = [p for p in map(engine.party.portrait, engine.party.characters) if p]
            pictures = [p for c in engine.party.characters if (p := engine.party.full_picture(c, still=True))]
            for path, widths in ([(p, (96, 192, 384)) for p in portraits] + [(emblem, (96, 384))] * bool(emblem)
                                 + [(banner, (800, 1600))] * bool(banner) + [(p, (800,)) for p in pictures]
                                 + [(m.pages[0], (96, 800)) for m in load_comics(config.path(config.party.comics))]):
                for w in widths:
                    sized(path, w, image_cache)
        except Exception:  # noqa: BLE001 -- the pages still work, just slower the first time
            traceback.print_exc()

    @asynccontextmanager
    async def lifespan(_app):
        stop = threading.Event()
        if warm_up:
            threading.Thread(target=_warm, daemon=True).start()
            threading.Thread(target=_warm_pages, daemon=True).start()
            if backups:
                threading.Thread(target=backups.run, args=(stop,), daemon=True).start()
            threading.Thread(target=site.remind_tasks, args=(stop,), daemon=True).start()
            threading.Thread(target=prune_weekly, args=(image_cache, stop), daemon=True).start()
        yield
        stop.set()

    party = config.party.name or "The party"
    emblem = find_emblem(config.path(config.party.emblem))
    emblem_url = f"/emblem?v={image_version(emblem)}" if emblem else None
    banner = find_emblem(config.path(config.party.banner))
    banner_url = f"/banner?v={image_version(banner)}" if banner else None
    dm_folder = config.path(config.party.dm)
    art = engine.party.art

    def dm_file(kind: str, still: bool = False, uploaded: bool = True) -> Path | None:
        """The DM's picture or voice: chosen on the site, or else in assets/DM/."""
        if uploaded and (up := art.chosen("dm", kind)):
            return None if still and up.suffix.lower() not in PORTRAIT_TYPES else up   # nothing still beside it
        return pick_voice(dm_folder) if kind == "voice" else pick_picture(dm_folder, still=still)

    def dm_art() -> dict | None:
        """The DM's own picture and voice (assets/DM/, or put up on the site): they play no one, so these greet them."""
        picture, still, voice = dm_file("picture"), dm_file("picture", still=True), dm_file("voice")
        if not (picture or voice):
            return None
        return {"picture": f"/api/dm/picture?v={image_version(picture)}" if picture else None,
                "picture_video": bool(picture and picture.suffix.lower() in VIDEO_TYPES),
                "picture_still": f"/api/dm/picture?still=1&v={image_version(still)}" if still else None,
                "voice": f"/api/dm/voice?v={image_version(voice)}" if voice else None}

    icon_version = image_version(emblem) if emblem else "letter"

    def branded(name: str) -> str:
        page = (STATIC / name).read_text(encoding="utf-8")
        page = (page.replace("{{party}}", html.escape(party))
                    .replace("{{tagline}}", html.escape(config.party.tagline)))
        if emblem:
            # Swap the built-in sigil for the party's emblem, and use it as the tab icon.
            start, end = page.index("<!--sigil-->"), page.index("<!--/sigil-->") + len("<!--/sigil-->")
            page = (page[:start] + f'<img class="sigil" src="{emblem_url}&amp;w=96" alt="">' + page[end:])
            page = page.replace("<!--icon-->", f'<link rel="icon" href="{emblem_url}&amp;w=96">\n<!--icon-->')
        # On a phone's home screen, like an app (E13): the manifest for Android, the rest for iPhones
        page = page.replace("<!--icon-->", "\n".join((
            '<link rel="manifest" href="/manifest.webmanifest">',
            f'<link rel="apple-touch-icon" href="/app-icon?size=180&amp;v={icon_version}">',
            '<meta name="theme-color" content="#121419">',
            '<meta name="mobile-web-app-capable" content="yes">',
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
            f'<meta name="apple-mobile-web-app-title" content="{html.escape(party)}">')))
        # The whole party behind the sign-in card
        return page.replace("{{banner_style}}", f'data-banner style="--banner: url(&quot;{banner_url}&amp;w=1600&quot;)"'
                            if banner else "")

    page, login_page, forgot_page = branded("index.html"), branded("login.html"), branded("forgot.html")
    users_file = config.path(config.server.users)
    auth = Auth(users_file, config.root / "data" / ".session_secret", config.server.session_days)
    resets = Resets(auth)
    privileges = Privileges((users_file.parent if users_file else config.root / "config") / "privileges.json")
    sound = Sound(config.root / "data" / "sound.json")
    usage = Usage(config.root / "data" / "usage.json")         # each player's questions today
    presence = Presence(config.root / "data" / "presence.json")   # who's on the site now
    backup_dir = config.path(config.server.backups)
    backups = Backups(config.root, backup_dir, config.server.backups_kept, config.server.backup_hour) if backup_dir else None

    app = FastAPI(title=f"{party} lore", lifespan=lifespan)
    app.mount("/static", VersionedStatic(directory=STATIC), name="static")
    # Pages, scripts and JSON shrink to about a quarter; images and the answer stream are left alone.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        request.state.user = None
        try:
            enabled = auth.enabled
            privileges.grid()
        except ValueError as exc:      # a mistake in config/users.toml or privileges.json: stay shut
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

    @app.middleware("http")
    async def safety_headers(request: Request, call_next):
        """No other site may show these pages inside its own (to trick a click), browsers don't guess a
        file's type, and forms only go here. Scripts aren't fenced: the pages run their own inline ones."""
        response = await call_next(request)
        for name, value in SAFETY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    @app.exception_handler(BrokenFile)
    async def broken_file(request: Request, exc: BrokenFile):
        return JSONResponse({"detail": str(exc)}, 409)

    def require_admin(request: Request, what: str) -> None:
        """People and privileges are the admins' alone."""
        user = request.state.user
        if auth.enabled and not (user and user.admin):
            raise HTTPException(403, f"only an admin can {what}")

    def can(request: Request, key: str) -> bool:
        """What their role may do (privileges.py); without logins, whoever is at this computer may do anything."""
        user = request.state.user
        return not auth.enabled or bool(user and privileges.allows(user.role, key))

    def require(request: Request, key: str, what: str) -> str:
        """Refused unless their role has that privilege. Returns who, for the record."""
        if not can(request, key):
            raise HTTPException(403, f"your role can't {what}; an admin can allow it on the Privileges page")
        user = request.state.user
        return user.name if user else ""

    def send_image(request: Request, original: Path, w: int | None, v: str) -> Response:
        """
        An image, made smaller when the page asks for a width. A URL that names the
        file's current version (?v=) always means the same picture, so browsers keep
        it instead of downloading it again on every page.
        """
        keep = "private, max-age=31536000, immutable" if v and v == image_version(original) else "no-cache"
        moving = original.suffix.lower() in MEDIA_TYPES and original.suffix.lower() not in (".webp", ".gif")
        path = original if moving else sized(original, w, image_cache)    # videos and voices as they are
        response = FileResponse(path, stat_result=os.stat(path), headers={"Cache-Control": keep},
                                media_type=MEDIA_TYPES.get(path.suffix.lower()))
        if response.headers["etag"] in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers={"ETag": response.headers["etag"], "Cache-Control": keep})
        return response

    def client_address(request: Request) -> str:
        """Who's asking. Behind Tailscale Funnel every request comes from this PC, and the proxy adds the real
        address last to X-Forwarded-For (anything before it, the sender could have written themselves)."""
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
        return request.client.host if request.client else ""

    def login_form(error: str = "", name: str = "", status: int = 200, notice: str = "") -> HTMLResponse:
        body = (login_page.replace("{{assets}}", assets_version())
                          .replace("{{error}}", html.escape(error))
                          .replace("{{name}}", html.escape(name))
                          .replace("{{error_hidden}}", "" if error else "hidden")
                          .replace("{{notice}}", html.escape(notice))
                          .replace("{{notice_hidden}}", "" if notice else "hidden")
                          .replace("{{name_focus}}", "" if name else "autofocus")
                          .replace("{{password_focus}}", "autofocus" if name else ""))
        return HTMLResponse(body, status)

    @app.get("/", include_in_schema=False)
    def index_page(request: Request):
        # who is signed in, so the browser keeps each one's chats apart (a shared computer)
        user = getattr(request.state, "user", None)
        who = f'<meta name="signed-in" content="{html.escape(user.name) if user else ""}">\n'
        return HTMLResponse(page.replace("{{assets}}", assets_version()).replace("<head>\n", "<head>\n" + who, 1),
                            headers={"Cache-Control": "no-cache"})

    @app.get("/login", include_in_schema=False)
    def login_get(request: Request):
        if not auth.enabled or request.state.user:
            return RedirectResponse("/", 303)
        return login_form()

    @app.post("/login", include_in_schema=False)
    def login_post(request: Request, name: str = Form(""), password: str = Form("")):
        if not auth.enabled:
            return RedirectResponse("/", 303)
        wants_json = "application/json" in request.headers.get("accept", "")
        try:
            user = auth.login(name, password, client_address(request))
        except TooManyAttempts as exc:
            user, error, status = None, str(exc).capitalize() + ".", 429
        else:
            error, status = "That name and password don't match. Capital letters in the password count.", 401
        if user is None:
            return JSONResponse({"detail": error}, status) if wants_json else login_form(error, name, status)
        # The sign-in page's script asks for JSON, and greets them with their character
        # before opening the site: sound may only start on the page they clicked on.
        response = (JSONResponse({"next": "/", "welcome": welcome(user), "sound": sound.get(user.name)}) if wants_json
                    else RedirectResponse("/", 303))
        return signed_in(request, response, user)

    # -- a forgotten password (resets.py) ---------------------------------------------------

    def forgot_form(step: str, error: str = "", name: str = "", ticket: str = "", code: str = "", status: int = 200) -> HTMLResponse:
        """ask: their name;  set: the code from the email and the new password."""
        other = "set" if step == "ask" else "ask"
        start, end = forgot_page.index(f"<!--{other}-->"), forgot_page.index(f"<!--/{other}-->")
        body = forgot_page[:start] + forgot_page[end:]
        for key, value in {"assets": assets_version(), "error": error, "error_hidden": "" if error else "hidden", "name": name,
                           "ticket": ticket, "code": code, "minutes": CODE_MINUTES, "min_password": MIN_PASSWORD,
                           "max_password": MAX_PASSWORD, "code_focus": "" if code else "autofocus",
                           "password_focus": "autofocus" if code else ""}.items():
            body = body.replace("{{" + key + "}}", html.escape(str(value)))
        return HTMLResponse(body, status, headers={"Cache-Control": "no-store"})

    def mail_code(email: str, name: str, code: str) -> None:
        try:
            mailer.send(email, f"[{party}] Your code to set a new password",
                        f"Someone, most likely you, asked for a new password for {name} on {party}'s lore site.\n\n"
                        f"Your code: {code}\n\nType it on the page where you asked for it, in the next {CODE_MINUTES} minutes. "
                        "Give it to nobody.\n\nIf it wasn't you, do nothing: your password stays as it is.",
                        from_name=f"{party} Lore")
        except MailError as exc:
            print(f"The code for {name}'s new password wasn't emailed: {exc}", flush=True)

    @app.get("/forgot", include_in_schema=False)
    def forgot_get(request: Request):
        if not auth.enabled:
            return RedirectResponse("/", 303)
        return forgot_form("ask", name=request.state.user.name if request.state.user else "")

    @app.post("/forgot", include_in_schema=False)
    def forgot_post(request: Request, name: str = Form("", max_length=100)):
        """The same answer whoever it is: which logins there are, and which have an email, isn't told."""
        if not auth.enabled:
            return RedirectResponse("/", 303)
        name = name.strip()
        if not name:
            return forgot_form("ask", "Type your name first.", status=422)
        if not mailer.ready():
            return forgot_form("ask", "The site can't send email now. Ask the party's archivist for a new password.", name, status=503)
        try:
            ticket, email, code = resets.ask(name, client_address(request))
        except TooManyCodes as exc:
            return forgot_form("ask", str(exc).capitalize() + ".", name, status=429)
        if email:       # in a thread: Gmail takes seconds, and the wait would tell that the login exists
            threading.Thread(target=mail_code, args=(email, auth.users[name.lower()].name, code), daemon=True).start()
        return forgot_form("set", name=name, ticket=ticket)

    @app.post("/forgot/new", include_in_schema=False)
    def forgot_new(ticket: str = Form(""), name: str = Form(""), code: str = Form(""),
                   password: str = Form(""), again: str = Form("")):
        if not auth.enabled:
            return RedirectResponse("/", 303)
        error = (f"The new password needs {MIN_PASSWORD} characters or more." if len(password) < MIN_PASSWORD
                 else f"The new password can have {MAX_PASSWORD} characters at most." if len(password) > MAX_PASSWORD
                 else "The two passwords aren't the same." if password != again else "")
        if error:       # the code isn't used up by it
            return forgot_form("set", error, name, ticket, code, 422)
        who = resets.use(ticket, code, password)
        if who is None:
            return forgot_form("set", "That code isn't right, or it's too old. Check it, or ask for another.", name, ticket, status=400)
        response = login_form(name=who, notice="Your new password is set. Sign in with it.")
        response.delete_cookie(COOKIE)
        return response

    def signed_in(request: Request, response, user):
        """The response, with the cookie that keeps them signed in."""
        https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(COOKIE, auth.token(user), max_age=auth.session_s, httponly=True,
                            samesite="lax", secure=https)
        return response

    @app.post("/api/me/sign-out-elsewhere")
    def sign_out_elsewhere(request: Request):
        """A lost phone: every other sign-in of theirs ends; this one goes on (with a new cookie)."""
        user = request.state.user
        if not user:
            raise HTTPException(400, "there are no logins on this site")
        user = auth.sign_out_everywhere(user.name)
        return signed_in(request, JSONResponse({"signed_out": user.name}), user)

    def welcome(user) -> dict | None:
        """
        Who greets them after signing in: their character's picture and voice, if
        it has either. A DM who plays no one gets their own (assets/DM/), or else
        the whole party.
        """
        try:
            c = engine.party.get(user.character) if user.character else None
        except ValueError:
            c = None
        if c is None and user.role == "dm" and not user.character:
            art = dm_art() or {}
            if art.get("picture"):
                shown = {k: art[k] for k in ("picture", "picture_video", "picture_still")} | {"wide": False}
            elif banner:
                shown = {"picture": banner_url, "picture_video": False, "picture_still": None, "wide": True}
            elif art.get("voice"):
                shown = {"picture": None, "picture_video": False, "picture_still": None, "wide": False}
            else:
                return None
            return {"player": user.name, "name": "Dungeon Master", "title": "", "portrait": None,
                    "voice": art.get("voice")} | shown
        if c is None:
            return None
        card = with_lore(engine.party.card(c))       # with the title the players wrote
        if not (card["picture"] or card["voice"]):
            return None
        return {"player": user.name} | {k: card[k] for k in
                ("id", "name", "title", "portrait", "picture", "picture_video", "picture_still", "voice")}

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
        """Whoever may accept what others suggest (an admin, and the DM until told otherwise)."""
        return can(request, "review")

    def may_write_about(request: Request, character_id: str) -> bool:
        """Their own character; a role with "characters" may write about anyone."""
        user = request.state.user
        return bool(user and user.character == character_id) or can(request, "characters")

    def may_change_art(request: Request, character_id: str) -> bool:
        """Their own character's picture and voice; a role with "art" anyone's."""
        user = request.state.user
        return bool(user and user.character == character_id) or can(request, "art")

    def may_replace_sheet(request: Request, character_id: str) -> bool:
        """Their own character's sheet; a role with "sheets" anyone's."""
        user = request.state.user
        return bool(user and user.character == character_id) or can(request, "sheets")

    def with_lore(card: dict) -> dict:
        """A title or summary the players wrote takes the place of the roster's."""
        written = lore.character(card["id"])["fields"]
        return card | {k: written[k] for k in ("title", "summary") if written.get(k)} | {
            "written": sorted(written), "levels": lore.levels.get(card["id"])}

    site = Site(_character=_character, art=art, auth=auth, backups=backups, banner=banner, banner_url=banner_url,
                can=can, config=config, dm_art=dm_art, dm_file=dm_file, docs_dir=docs_dir, emblem=emblem,
                emblem_url=emblem_url, engine=engine, icon_version=icon_version, image_cache=image_cache, lore=lore,
                mailer=mailer, may_change_art=may_change_art, may_replace_sheet=may_replace_sheet,
                may_write_about=may_write_about, party=party, presence=presence, privileges=privileges, require=require,
                require_admin=require_admin, reviewer=reviewer, send_image=send_image, signed_in=signed_in, sound=sound,
                state=state, usage=usage, voice_maker=voice_maker, welcome=welcome, who=who, with_lore=with_lore)
    install_parts(app, site)        # each adds its routes (api/__init__.py: in which order)
    return app
