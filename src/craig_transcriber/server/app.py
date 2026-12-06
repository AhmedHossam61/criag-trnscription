"""
The HTTP API behind the chat UI. Bound to 127.0.0.1 by default. To share it
through a tunnel, add logins first (scribe users add): with any user in
config/users.toml every route but the login page needs one. Admins may do
everything, and alone manage people and privileges; what the DM, editors and
members may do (change the rules, number the sessions, accept what others
suggest, ...) is each a switch on the Privileges page (privileges.py).
Without users, requests that come through a proxy (an X-Forwarded-For header)
are refused.

    GET    /                      the UI
    GET    /login, POST /login    sign in (asked for as JSON: who greets them);  POST /logout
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
    PUT    /api/tasks/{id}/done   {done, reply}: yours, done (with what you found) or not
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
    GET    /api/lore              lore notes, the fields each kind of suggestion has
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
    DELETE /api/lore/notes/{id}   removes a note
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
    PUT    /api/comics/{id}       {title, summary, date, characters, order};  DELETE;  POST .../pages: more pages
    GET    /api/levels            the party's classes and levels, and the level-ups;  POST /api/levels/read {redo}: from the sheets
    POST   /api/levels/up         {session, choices}: everyone up one;  POST /api/levels/undo/{id};  PUT /api/levels/{character}
    GET    /api/settled           each session's settled facts and its notes' comparisons (settle.py)
    POST   /api/settled/compare   {note}: compare a session's note with its recap, other notes and transcript
    POST   /api/settled/{s}/{c}/{p}   {choice: note|site|own|skip, text}: settle one point;  DELETE undoes it
    DELETE /api/settled/{s}/facts/{f}  take a settled fact back
    GET    /api/recaps            every session's "Previously on...", oldest first;  POST /api/recaps/write: the missing ones (LLM)
    PUT    /api/recaps/{session}  {happened, stopped, open};  POST .../voice: the DM's voice reads it;  GET .../audio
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
import json
import math
import re
import os
import secrets
import shutil
import threading
import time
import traceback
import zipfile
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..rag import prompts
from ..rag.documents import DOCUMENT_TYPES, fmt_clock
from ..rag.engine import SCOPES, RagEngine
from ..rag.glossary import add_line, add_spelling, glossary_sections, name_sections, rename_in_glossary, write_glossary
from ..llm.base import LLMUnavailable
from ..rag.lore import (CHARACTER_FIELDS, FIELDS, TOPICS, check_suggestion, described, draft_merge, find_items,
                        find_links, find_npcs, find_places, holder, plan_item_search, plan_link_search,
                        plan_npc_search, plan_place_search)
from ..rag.art import ANYONE, PAGES as ART_PAGES, TYPES as ART_TYPES
from ..rag.party import slug as name_slug
from ..rag.party import PORTRAIT_TYPES, VIDEO_TYPES, image_version, pick_picture, pick_voice
from ..rag.rules import BROKEN, BrokenFile, _read_json, _write_json, extract_sessions, plan_extraction, transcript_lines
from ..rag.levels import CLASSES as LEVEL_CLASSES, read_levels, sheet_text as level_sheet_text
from ..rag.routes import HOW as ROUTE_HOW
from ..rag.recaps import split_lines
from ..rag.settle import Settled, find_points, hear, text_hash
from ..rag.recaps import plan_recaps, previous, story_sessions, voiced_text, write_recap
from ..rag.stories import Stories, read_story, story_status, with_links
from ..sessions import (notes_session, parse_date, parse_name, parse_number, parse_time, session_date, session_name, session_number,
                        session_time, session_title, set_session_number, update_session)
from ..transcription.filters import normalize_arabic
from ..transcription.speakers import default_speaker_map, is_skipped, load_speaker_map, map_speaker
from .auth import ROLES, Auth, TooManyAttempts, check_email
from .mailer import MailError, Mailer
from .tasks import Tasks
from .restore import Restore
from .usage import ShareUsed, Usage
from .backup import Backups
from .comics import add_comic, cast, change_comic, delete_comic, load_comics
from .listen import Listening, Readings, parts, read_with, reading_key, speakable
from .plans import FIELDS as PLAN_FIELDS, STATUSES as PLAN_STATUSES, Plans, Viewer
from .privileges import PRIVILEGES, ROLE_ABOUT, Privileges
from .search import search as search_site
from .news import Visits, whats_new
from .images import ICON_SIZES, app_icon, prune_weekly, sized
from .sound import Sound
from .voice_clone import ElevenLabs, VoiceCloneError, find_keys, owns
from .voice_local import LONGEST, SHORTEST, LocalVoice

STATIC = Path(__file__).with_name("static")
EMBLEM_TYPES = (".png", ".svg", ".webp", ".jpg", ".jpeg")
COOKIE = "lore_session"
LOW_DISK = 2 * 1024 ** 3     # the health panel warns below this much free space (a session's recordings are near 1 GB)
STORES = ("data/lore", "data/Maps", "data/plans", "data/tasks", "data/rules")   # checked for broken files on the health panel
SAFETY_HEADERS = {           # on every response (safety_headers)
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'",
}
# What the login page itself needs before anyone has signed in.
# what a Library file can be (file_place): each has its folder, which the rest of the site reads
LIBRARY_KINDS = ("book", "session", "character", "lore", "rules")
OPEN_PATHS = {"/login", "/logout", "/static/app.css", "/static/greeting.js", "/emblem", "/banner",
              "/manifest.webmanifest", "/app-icon"}       # (and installing it on a phone, from the sign-in page)
# Types Windows often doesn't know, which browsers need to play the file.
MEDIA_TYPES = {".webp": "image/webp", ".gif": "image/gif", ".mp4": "video/mp4", ".webm": "video/webm",
               ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg",
               ".wav": "audio/wav", ".aac": "audio/aac"}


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


class SessionRequest(BaseModel):
    """What to change about a session; a field left out stays as it is, null or "" takes it away."""
    number: int | str | None = None
    date: str | None = None    # 2026-11-21
    time: str | None = None    # 19:15, the table's own clock
    name: str | None = None    # "The siege of Dawn"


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
    fields: dict[str, str] | None = None   # the admin's own wording, or only the parts they take
    reply: str = ""
    merge: str = ""                        # another suggestion `fields` is merged with: both are accepted


def sentence(text: str) -> str:
    """An error from below as a sentence: capital first letter (names keep theirs), full stop."""
    return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")


class ReactRequest(BaseModel):
    agree: bool | None = None              # remembers it the same way, or differently; None takes it back
    note: str = ""


class AcceptAllRequest(BaseModel):
    by: str                                # whose waiting suggestions
    reply: str = ""


class DraftMergeRequest(BaseModel):
    other: str = ""                        # the suggestion to merge with; "" for the change made since it was sent


class OnRequest(BaseModel):
    on: bool = True


class LinkRequest(BaseModel):
    character: str = ""        # "" unlinks


class RoleRequest(BaseModel):
    role: str


class SettleRequest(BaseModel):
    note: str                                  # the note's path, as /api/sessions gives it


class SettleAnswer(BaseModel):
    choice: str                                # note, site, own, skip
    text: str = Field("", max_length=600)      # their own words, for "own"


class FileKind(BaseModel):
    path: str
    kind: str                                  # book, session, character, lore, rules (LIBRARY_KINDS)
    session: int | None = None                 # a session's number
    date: str = ""                             # and the day it was played, if said
    character: str = ""                        # whose sheet


class BringBack(BaseModel):
    thing: str = Field(max_length=400)        # an id from GET /api/backups/{name}/things


class ShareRequest(BaseModel):
    share: int


class EmailRequest(BaseModel):
    email: str = ""            # "" takes it away


class TaskFields(BaseModel):
    title: str | None = Field(None, max_length=500)
    text: str | None = Field(None, max_length=8000)
    link: str | None = Field(None, max_length=500)   # a page of the site to look at: "npcs/abo-el-wafa"
    due: str | None = None                            # "2026-12-10", or "" for none
    to: list[str] | None = Field(None, max_length=60)


class TaskTick(BaseModel):
    done: bool = True
    reply: str = Field("", max_length=4000)        # what they found, for a review


class PrivilegeRequest(BaseModel):
    role: str
    privilege: str
    on: bool


class MergeRequest(BaseModel):
    into: str


class MapChange(BaseModel):
    name: str | None = None
    about: str | None = None
    place: str | None = None       # the place this map shows ("" for none)
    parent: str | None = None      # the map it's a sub-map of ("" for a top map)
    scale: dict | None = None      # how wide it is: {"across": 300, "unit": "miles"}; {} for none


class RecapEdit(BaseModel):
    happened: str | None = None
    stopped: str | None = None
    open: list[str] | None = None


class LevelsRead(BaseModel):
    redo: bool = False             # read again the characters that have a level already


class ClassLevel(BaseModel):
    name: str
    subclass: str = ""
    level: int = 1


class LevelsSet(BaseModel):
    classes: list[ClassLevel]      # [] forgets their level


class LevelChoice(BaseModel):
    name: str = ""                 # the class they go up in ("" for their only one)
    subclass: str = ""


class LevelUp(BaseModel):
    session: str                   # the session it happened in
    choices: dict[str, LevelChoice] = {}   # character id -> the class they go up in, and its subclass


class ComicChange(BaseModel):
    title: str | None = None
    summary: str | None = None
    date: str | None = None
    characters: list[str] | None = None
    order: list[int] | None = None   # the pages kept, by their numbers now, in the order wanted


class MapPlace(BaseModel):
    id: str
    name: str = ""


class RouteFields(BaseModel):
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    time: str | None = Field(default=None, max_length=60)
    distance: str | None = Field(default=None, max_length=60)
    how: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=300)


class RoadEnd(BaseModel):
    pin: str | None = None         # a pin's ...
    fork: str | None = None        # ... a fork's ...
    road: str | None = None        # ... or a spot on a road drawn before (cut in two there) ...
    x: float | None = None         # ... or in the open, at x, y
    y: float | None = None


class RoadRequest(BaseModel):
    start: RoadEnd
    end: RoadEnd
    points: list[tuple[float, float]] = Field(default_factory=list, max_length=400)   # the bends between


class RoadChange(BaseModel):
    points: list[tuple[float, float]] | None = Field(None, max_length=400)   # all its bends, in order
    name: str | None = Field(None, max_length=200)                           # "the King's Road"; "" takes it away
    kind: str | None = None                                                  # road, track, river, sea, pass


class RankRequest(BaseModel):
    rank: str = ""                 # boss, mini boss, or "" for a plain NPC


class LinkFields(BaseModel):
    from_: str = Field("", alias="from")      # "kind:id": pc:, npc:, place:, item:
    to: str = ""
    says: str = ""


class LinkChange(BaseModel):
    says: str | None = None
    kept: bool | None = None


class AllowAgain(BaseModel):
    name: str = ""                 # a name taken off: still the n-th's
    from_: str = Field("", alias="from")       # or a link taken off: its two ends
    to: str = ""


class GotRequest(BaseModel):
    got: str = ""                  # bought, found, or "" when nobody knows


class RoadCut(BaseModel):
    start: tuple[float, float]     # where the part taken off begins, as shares of the picture
    end: tuple[float, float]       # and where it ends


class MapsOrder(BaseModel):
    maps: list[MapPlace]           # in the order wanted, each with its name


class PinRequest(BaseModel):
    x: float | None = None         # where, as a share of the picture's width and height
    y: float | None = None
    place: str | None = None       # the place it stands on ...
    map: str | None = None         # ... or the map it opens
    new_place: str | None = None   # a place to make, under this name


class ClassifyRequest(BaseModel):
    question: str


class ReindexRequest(BaseModel):
    rebuild: bool = False


class PlanRequest(BaseModel):
    title: str
    text: str = ""
    status: str = "idea"
    steps: list[dict] = []
    guild: bool = False                    # every player sees it (never the DM); else only `share`
    share: list[str] = []


class PlanEditRequest(BaseModel):
    title: str | None = None
    text: str | None = None
    status: str | None = None
    steps: list[dict] | None = None
    why: str = ""                          # for the admin, with a change to a guild plan


class PlanShareRequest(BaseModel):
    guild: bool = False
    share: list[str] = []


class PlanDeleteRequest(BaseModel):
    why: str = ""                          # for the admin, when a guild plan's author asks


class TickRequest(BaseModel):
    done: bool


class VoteRequest(BaseModel):
    backing: bool | None = None            # in, against, or neither any more


class CommentRequest(BaseModel):
    text: str


class ReplyRequest(BaseModel):
    reply: str = ""


class GlossaryLine(BaseModel):
    section: str = Field(default="", max_length=120)
    line: str = Field(max_length=600)


class GlossaryText(BaseModel):
    text: str = Field(max_length=100_000)     # the whole file
    version: str = ""                         # as it was when they opened it


class GlossaryRename(BaseModel):
    npc: str
    to: str
    skip: bool = False                        # it isn't them: stop offering it
    keep: str = ""                            # "page": the glossary takes the page's name instead


class GlossaryNpcs(BaseModel):
    npcs: list[str]
    section: str


class ArtChoice(BaseModel):
    picture: str | None = None                # one put up on the site, or "" for the original
    voice: str | None = None


class ArtText(BaseModel):
    text: str | None = Field(default=None, max_length=2000)   # what a voice sample says; None leaves it
    mood: str | None = Field(default=None, max_length=60)     # the mood it's said in ("angry"); "" takes it away


class CloneRequest(BaseModel):
    clean: bool = False                       # the background noise comes out first


class LineChange(BaseModel):
    on: bool | None = None                    # off: kept, never said
    page: str | None = None


class SayRequest(BaseModel):
    text: str
    sample: str = ""                          # the sample to say it from (this PC); "" for the one in its [mood]


class SoundChanges(BaseModel):
    """Some of their sound settings (sound.py); what's left out stays as it is."""
    volume: float | None = None
    mute: bool | None = None
    greeting: str | None = None
    answers: bool | None = None
    recaps: bool | None = None
    lines: bool | None = None
    voice: str | None = None
    voice_name: str | None = None


class ListenRequest(BaseModel):
    text: str = Field(max_length=40_000)      # the answer, as the chat shows it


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
    """Changes whenever app.js, app.css or greeting.js does (checked per page load, so no restart is needed)."""
    return format(max((STATIC / name).stat().st_mtime_ns for name in ("app.js", "app.css", "greeting.js")), "x")


def find_emblem(configured: Path | None) -> Path | None:
    """The emblem image, trying the usual extensions when none is given."""
    if configured is None:
        return None
    candidates = [configured] if configured.suffix.lower() in EMBLEM_TYPES else \
        [configured.with_name(configured.name + ext) for ext in EMBLEM_TYPES]
    return next((p for p in candidates if p.is_file()), None)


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
            _talked_about()                         # the names each session comes back to, for Home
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
            threading.Thread(target=remind_tasks, args=(stop,), daemon=True).start()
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

    page, login_page = branded("index.html"), branded("login.html")
    users_file = config.path(config.server.users)
    auth = Auth(users_file, config.root / "data" / ".session_secret", config.server.session_days)
    privileges = Privileges((users_file.parent if users_file else config.root / "config") / "privileges.json")
    sound = Sound(config.root / "data" / "sound.json")
    usage = Usage(config.root / "data" / "usage.json")         # each player's questions today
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
        target, old = file_place("character", name, None, "", c.id)
        if c.sheet and target.resolve() != config.path(c.sheet).resolve():
            raise HTTPException(422, f"{c.name}'s sheet is set to {c.sheet} in config/party.toml: upload a "
                                     f"{Path(c.sheet).suffix} file, or have an admin change that line.")
        if old is not None and old.read_bytes() == data:
            return {"saved": None, "same": True}
        if old is not None:
            put_aside(old)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        try:
            indexed = _reindex()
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
        return {"comics": [_comic(c) for c in _comics()], "max_mb": config.server.max_upload_mb}

    comics_root = config.path(config.party.comics) or config.root / "assets" / "comics"

    def comic_call(change, folder: str | None = None) -> dict:
        """Run a change to the comics; the list after it, with the id of the comic in `folder` (titles make ids)."""
        try:
            folder = change() or folder
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        comics = _comics()
        made = next((c.id for c in comics if c.folder.name == folder), None)
        return {"comics": [_comic(c) for c in comics], "id": made, "max_mb": config.server.max_upload_mb}

    def comic_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
        try:
            return [read_upload(f) for f in files if f.filename]
        except ValueError as exc:
            raise HTTPException(413, str(exc)) from exc

    def find_comic(comic_id: str):
        comic = next((c for c in _comics() if c.id == comic_id), None)
        if comic is None:
            raise HTTPException(404, "no such comic")
        return comic

    @app.post("/api/comics")
    def comics_add(request: Request, title: str = Form(""), summary: str = Form(""), date: str = Form(""),
                   characters: list[str] = Form([]), files: list[UploadFile] = File(...)):
        """A new comic from its pages, in the order sent, or from one PDF."""
        require(request, "comics", "add comics")
        uploads = comic_uploads(files)
        return comic_call(lambda: add_comic(comics_root, title, uploads, summary=summary, date=date, characters=characters))

    @app.put("/api/comics/{comic_id}")
    def comics_change(request: Request, comic_id: str, req: ComicChange):
        require(request, "comics", "change comics")
        comic = find_comic(comic_id)
        return comic_call(lambda: change_comic(comic, fields=req.model_dump(exclude_unset=True, exclude={"order"}),
                                               order=req.order), comic.folder.name)

    @app.post("/api/comics/{comic_id}/pages")
    def comics_add_pages(request: Request, comic_id: str, files: list[UploadFile] = File(...)):
        """More pages, after the last one."""
        require(request, "comics", "change comics")
        comic = find_comic(comic_id)
        uploads = comic_uploads(files)
        return comic_call(lambda: change_comic(comic, uploads=uploads), comic.folder.name)

    @app.delete("/api/comics/{comic_id}")
    def comics_delete(request: Request, comic_id: str):
        require(request, "comics", "delete comics")
        comic = find_comic(comic_id)
        return comic_call(lambda: delete_comic(comics_root, comic) and None)

    @app.get("/api/comics/{comic_id}/pages/{number}", include_in_schema=False)
    def comic_page(request: Request, comic_id: str, number: int, w: int | None = None, v: str = ""):
        comic = next((c for c in _comics() if c.id == comic_id), None)
        if comic is None or not 1 <= number <= len(comic.pages):
            raise HTTPException(404, "no such page")
        return send_image(request, comic.pages[number - 1], w, v)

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

    # -- pictures and voices put up on the site, and the voice clone ----------------
    # A character's: their player, the DM or an admin. The DM's own ("dm"): the DM or an admin.

    local_python = config.path(config.voices.local_python)
    local_voice = (LocalVoice(local_python, config.voices.local_model, art.dir / "_local",
                              steps=config.voices.local_steps, idle=config.voices.local_idle,
                              arabic_model=config.voices.local_arabic_model)
                   if local_python and voice_maker is None else None)

    def voice_makers(names: list[str]) -> list:
        """
        What can make and speak a voice, in the order to try them: the ElevenLabs keys
        (theirs, everyone's, then the others'), and this PC first or last.
        """
        keys = [ElevenLabs(key, config.voices.model, label=label) for label, key in find_keys(names)]
        if local_voice is None or config.voices.local == "off" or not local_voice.ready():
            return keys
        return [local_voice, *keys] if config.voices.local == "first" else [*keys, local_voice]

    make_voice = voice_maker or voice_makers      # tests bring their own
    cloning, cloning_lock = set(), threading.Lock()   # whose voice is being made now

    def art_owner(request: Request, owner: str) -> dict:
        """Whose picture and voice, if they may change them, and the originals in assets/."""
        if owner == "dm":
            require(request, "art", "change the DM's picture and voice")
            return {"key": "dm", "name": "Dungeon Master", "names": ["dm"],
                    "picture": dm_file("picture", uploaded=False), "voice": dm_file("voice", uploaded=False)}
        c = _character(owner)
        if not may_change_art(request, c.id):
            raise HTTPException(403, f"only {c.name}'s player, or a role that may change anyone's picture and voice, "
                                     "can change theirs")
        return {"key": c.id, "name": c.name, "names": [c.id, c.name],
                "picture": engine.party.full_picture(c, uploaded=False), "voice": engine.party.voice(c, uploaded=False)}

    def art_call(action):
        """A change to someone's pictures and voices; its errors as HTTP ones."""
        try:
            return action()
        except KeyError as exc:
            raise HTTPException(404, "no such file") from exc
        except (ValueError, VoiceCloneError) as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    def env_name(o: dict) -> str:
        return "ELEVEN_API_KEY_" + o["key"].replace("-", "_")

    def voice_for(o: dict) -> list:
        accounts = make_voice(o["names"])
        if not accounts:
            raise HTTPException(422, f"Nothing can make {o['name']}'s voice yet: whoever runs the site sets up "
                                     "the voice on this PC (scripts\\setup_voice.cmd, free), or adds "
                                     f"{env_name(o)} (or ELEVEN_API_KEY, for everyone) to .env, for a paid "
                                     "ElevenLabs plan.")
        return accounts

    def switched(skipped: list[str], used: str) -> str:
        """The keys that said no (out of credits, say) before one did it, for the page."""
        return f"{' '.join(sentence(s) for s in skipped)} So {used} did it." if skipped else ""

    def art_page(o: dict, **extra) -> dict:
        """Everything on their Picture and voice page; `extra` names what was just put up or said."""
        key = o["key"]
        view = art.view(key)
        for item in (*view["pictures"], *view["samples"], *view["phrases"], *view["lines"], *view["deleted"]):
            path = art.path(key, item)
            item["url"] = f"/api/art/{key}/items/{item['id']}?v={image_version(path)}" if path.is_file() else None
            item["video"] = path.suffix.lower() in VIDEO_TYPES
        return view | extra | {
            "owner": key, "name": o["name"],
            "original": {k: f"/api/art/{key}/original/{k}?v={image_version(o[k])}" if o[k] else None
                         for k in ("picture", "voice")},
            "original_video": bool(o["picture"] and o["picture"].suffix.lower() in VIDEO_TYPES),
            "types": {k: ART_TYPES[k] for k in ("picture", "sample")}, "max_mb": config.server.max_upload_mb,
            "keys": [a.label for a in make_voice(o["names"])], "clone_key": env_name(o),
            "local": {"label": LocalVoice.label, "ready": bool(local_voice and local_voice.ready()),
                      "setup": "scripts\\setup_voice.cmd", "shortest": SHORTEST, "longest": LONGEST},
            "cloning": key in cloning, "max_phrase": config.voices.max_phrase,
            "pages": line_pages(key), "line_types": ART_TYPES["line"]}

    def read_upload(upload_file: UploadFile) -> tuple[str, bytes]:
        name = safe_name(upload_file.filename or "")
        limit = config.server.max_upload_mb * 1024 * 1024
        content = upload_file.file.read(limit + 1)
        if len(content) > limit:
            raise ValueError(f"{name} is larger than {config.server.max_upload_mb} MB")
        return name, content

    @app.get("/api/art/{owner}")
    def art_get(request: Request, owner: str):
        return art_page(art_owner(request, owner))

    @app.post("/api/art/{owner}/pictures")
    def art_add_picture(request: Request, owner: str, file: UploadFile = File(...)):
        """A new picture, shown from then on; the earlier ones stay, to go back to."""
        o = art_owner(request, owner)
        item = art_call(lambda: art.add(o["key"], "picture", *read_upload(file), who(request), use=True))
        return art_page(o, added=[item["id"]])

    @app.post("/api/art/{owner}/voices")
    def art_add_voices(request: Request, owner: str, files: list[UploadFile] = File(...), greet: bool = Form(False)):
        """Voice samples for the clone; with "greet", the first one greets them from now on."""
        o = art_owner(request, owner)
        added, rejected = [], {}
        for upload_file in files:
            try:
                added.append(art.add(o["key"], "sample", *read_upload(upload_file), who(request),
                                     use=greet and not added))
            except ValueError as exc:
                rejected[safe_name(upload_file.filename or "")] = sentence(str(exc))
        return art_page(o, added=[i["id"] for i in added], rejected=rejected)

    @app.put("/api/art/{owner}")
    def art_choose(request: Request, owner: str, req: ArtChoice):
        o = art_owner(request, owner)
        for kind, item_id in (("picture", req.picture), ("voice", req.voice)):
            if item_id is not None:
                art_call(lambda: art.choose(o["key"], kind, item_id))
        return art_page(o)

    @app.put("/api/art/{owner}/items/{item_id}")
    def art_describe(request: Request, owner: str, item_id: str, req: ArtText):
        o = art_owner(request, owner)
        art_call(lambda: art.describe(o["key"], item_id, req.text, req.mood))
        return art_page(o)

    @app.delete("/api/art/{owner}/items/{item_id}")
    def art_delete(request: Request, owner: str, item_id: str):
        o = art_owner(request, owner)
        art_call(lambda: art.delete(o["key"], item_id, who(request)))
        return art_page(o)

    @app.post("/api/art/{owner}/items/{item_id}/restore")
    def art_restore(request: Request, owner: str, item_id: str):
        o = art_owner(request, owner)
        art_call(lambda: art.restore(o["key"], item_id))
        return art_page(o)

    @app.get("/api/art/{owner}/items/{item_id}", include_in_schema=False)
    def art_file(request: Request, owner: str, item_id: str, w: int | None = None, v: str = ""):
        o = art_owner(request, owner)
        return send_image(request, art_call(lambda: art.file(o["key"], item_id)), w, v)

    @app.get("/api/art/{owner}/original/{kind}", include_in_schema=False)
    def art_original(request: Request, owner: str, kind: str, w: int | None = None, v: str = ""):
        path = art_owner(request, owner).get(kind) if kind in ("picture", "voice") else None
        if path is None:
            raise HTTPException(404, f"no original {kind}")
        return send_image(request, path, w, v)

    @app.post("/api/art/{owner}/clone")
    def art_clone(request: Request, owner: str, req: CloneRequest | None = None):
        """
        Their voice is made from the newest samples by the first key with credits left:
        ElevenLabs (a few seconds), or this PC (one sample, with its words); one made
        before is let go.
        """
        o = art_owner(request, owner)
        accounts = voice_for(o)
        with cloning_lock:
            if o["key"] in cloning:
                raise HTTPException(409, f"{o['name']}'s voice is being made already")
            cloning.add(o["key"])
        try:
            clone, skipped = art_call(lambda: art.make_clone(o["key"], accounts, f"{party} · {o['name']}", who(request),
                                                             clean=bool(req and req.clean)))
        finally:
            cloning.discard(o["key"])
        return art_page(o, switched=switched(skipped, clone["key"]))

    @app.post("/api/art/{owner}/say")
    def art_say(request: Request, owner: str, req: SayRequest):
        """
        Their clone says it, with the first key that has credits left (whose account
        learns the voice first, if it hasn't yet); the phrase is kept, to hear again,
        download or greet with. The glossary's "sounds like" says how to read a name;
        on this PC, a line in a [mood] is said from the sample with that mood.
        """
        o = art_owner(request, owner)
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "Write what they should say.")
        if len(text) > config.voices.max_phrase:
            raise HTTPException(422, f"At most {config.voices.max_phrase} characters at a time.")
        accounts = voice_for(o)
        spoken = engine.glossary.current.spoken(text)
        item, skipped = art_call(lambda: art.say(o["key"], accounts, text, who(request), f"{party} · {o['name']}",
                                                 sample=req.sample, spoken=spoken))
        return art_page(o, said=item["id"], switched=switched(skipped, item["key"]))

    # -- lines for each page: what your character says as you open a page ---------------

    def line_pages(key: str) -> dict[str, str]:
        """The pages `key` (a character, or "dm") has lines for: every page of the site; each other
        character's, to speak to them there; and, for a character, their answer to each visitor."""
        try:
            others = [(c.id, c.name) for c in engine.party.characters if c.id != key]
        except ValueError:
            others = []
        pages = {k: v for k, v in ART_PAGES.items() if not (key == "dm" and k == "mine")}
        pages |= {f"to:{i}": f"Opening {n}'s page" for i, n in others}
        if key != "dm":
            pages |= {f"from:{i}": f"Answering {n}" for i, n in [*others, ("dm", "the DM")]}
            pages[f"from:{ANYONE}"] = "Answering anyone else"
        return pages

    @app.post("/api/art/{owner}/lines")
    def art_add_lines(request: Request, owner: str, page: str = Form(...), files: list[UploadFile] = File(default=[]),
                      phrase: str = Form(""), text: str = Form("")):
        """New lines for a page: recordings, one of their clone's phrases, or text their clone says now."""
        o = art_owner(request, owner)
        if page not in line_pages(o["key"]):
            raise HTTPException(422, "A line is for one of the pages listed.")
        added, rejected = [], {}
        if phrase:
            added.append(art_call(lambda: art.line_from(o["key"], phrase, page, who(request))))
        if text.strip():
            said = art_say(request, owner, SayRequest(text=text))
            added.append(art_call(lambda: art.line_from(o["key"], said["said"], page, who(request))))
            art_call(lambda: art.delete(o["key"], said["said"], who(request)))   # it lives on as the line
        for upload_file in files:
            try:
                added.append(art.add_line(o["key"], page, *read_upload(upload_file), who(request)))
            except ValueError as exc:
                rejected[safe_name(upload_file.filename or "")] = sentence(str(exc))
        if not added and not rejected:
            raise HTTPException(422, "Add a recording, choose a phrase, or write what they should say.")
        return art_page(o, added=[i["id"] for i in added], rejected=rejected)

    @app.put("/api/art/{owner}/lines/{item_id}")
    def art_change_line(request: Request, owner: str, item_id: str, req: LineChange):
        o = art_owner(request, owner)
        if req.page is not None and req.page not in line_pages(o["key"]):
            raise HTTPException(422, "A line is for one of the pages listed.")
        art_call(lambda: art.set_line(o["key"], item_id, on=req.on, page=req.page))
        return art_page(o)

    @app.get("/api/lines/{page}")
    def page_line(request: Request, page: str, last: str = "", answer_last: str = ""):
        """A line of your own character's for the page you just opened, if they have one. On another
        character's page ("to:thalion"), with theirs: their answer to you, if they have one."""
        mine = played(request.state.user)
        line = art.pick_line(mine["key"], page, last) if mine and page in line_pages(mine["key"]) else None
        if not line:
            return {"line": None}
        path = art.path(mine["key"], line)
        out = {"line": {"id": line["id"], "text": line.get("text", ""),
                        "url": f"/api/lines/{page}/{line['id']}?v={image_version(path)}"}, "answer": None}
        host = page[3:] if page.startswith("to:") else ""
        answer = art.pick_answer(host, mine["key"], answer_last) if host else None
        if answer:
            out["answer"] = {"id": answer["id"], "text": answer.get("text", ""), "by": host,
                             "url": f"/api/lines/answer/{host}/{answer['id']}?v={image_version(art.path(host, answer))}"}
        return out

    @app.get("/api/lines/answer/{host}/{item_id}", include_in_schema=False)
    def page_answer_audio(request: Request, host: str, item_id: str, v: str = ""):
        """An answer you may hear: one of `host`'s lines for whoever you play, or for anyone."""
        mine = played(request.state.user)
        if not mine or host == mine["key"]:
            raise HTTPException(404, "no such line")
        _character(host)
        return send_image(request, art_call(lambda: art.answer_file(host, item_id, mine["key"])), None, v)

    @app.get("/api/lines/{page}/{item_id}", include_in_schema=False)
    def page_line_audio(request: Request, page: str, item_id: str, v: str = ""):
        mine = played(request.state.user)
        if not mine:
            raise HTTPException(404, "no such line")
        return send_image(request, art_call(lambda: art.file(mine["key"], item_id)), None, v)

    # -- sound settings, and the chat's answers read aloud (sound.py, listen.py) -------
    # Answers are read with the player's own ElevenLabs keys alone: theirs pay for it.

    readings, listening = Readings(config.root / "data" / ".cache" / "readings"), Listening()
    voice_lists: dict[str, tuple[float, list]] = {}      # a key's fingerprint -> (when, its ready-made voices)

    def played(user):
        """Who they play: their character, a DM's own art ("dm"), or nobody."""
        try:
            c = engine.party.get(user.character) if user and user.character else None
        except ValueError:
            c = None
        if c:
            return {"key": c.id, "name": c.name, "names": [c.id, c.name], "voice": engine.party.card(c)["voice"]}
        if user and user.role == "dm":
            return {"key": "dm", "name": "Dungeon Master", "names": ["dm"], "voice": (dm_art() or {}).get("voice")}
        return None

    def own_accounts(user) -> list:
        """Their own ElevenLabs keys alone (ELEVEN_API_KEY_<who they play>, or _<their name>), in order."""
        if not user:
            return []
        names = [user.name, *((played(user) or {}).get("names") or [])]
        return [a for a in make_voice(names) if owns(a.label, names)]

    def listen_accounts(request: Request) -> list:
        require(request, "listen", "hear the answers read aloud")
        accounts = own_accounts(request.state.user)
        if not accounts:
            user = request.state.user
            mine = (played(user) or {}).get("key") or (user.name if user else "yourname")
            raise HTTPException(422, "Answers are read with an ElevenLabs key of your own, and there's none yet: "
                                     f"whoever runs the site adds ELEVEN_API_KEY_{mine.replace('-', '_')} to .env.")
        return accounts

    def listen_info(request: Request) -> dict:
        """Whether answers can be read to them, with which keys, and whether their own voice can read."""
        user = request.state.user
        accounts = own_accounts(user) if can(request, "listen") else []
        mine = played(user)
        return {"can": bool(accounts), "keys": [a.label for a in accounts],
                "own": {"name": mine["name"], "made": bool(art.clone_made(mine["key"])), "hear": mine["voice"],
                        "art": f"#art/{mine['key']}"} if mine else None}

    def ready_voices(accounts) -> list[dict]:
        """Their account's ready-made voices, asked for once an hour."""
        kept = voice_lists.get(accounts[0].fingerprint)
        if kept and time.time() - kept[0] < 3600:
            return kept[1]
        voices = read_with(accounts, lambda a: a.voices())
        voice_lists[accounts[0].fingerprint] = (time.time(), voices)
        return voices

    def reading_voice(user, settings: dict, accounts) -> dict:
        """Who reads: their clone, or a ready-made voice (the one chosen, else their account's first)."""
        if settings["voice"] == "own":
            mine = played(user)
            if not mine:
                raise HTTPException(422, "You play no one, so there's no voice of your own: choose a ready-made one "
                                         "under Sound.")
            made = art.clone_made(mine["key"])
            if not made:
                raise HTTPException(422, f"{mine['name']}'s voice isn't made yet: make it on their Picture and voice "
                                         "page, or choose a ready-made voice under Sound.")
            return {"kind": "own", "who": mine["key"], "name": mine["name"], "made": made}
        voice_id, name = settings["voice"], settings["voice_name"]
        if not voice_id:
            try:
                voices = ready_voices(accounts)
            except (ValueError, VoiceCloneError) as exc:
                raise HTTPException(422, sentence(str(exc))) from exc
            if not voices:
                raise HTTPException(422, "Your ElevenLabs account has no ready-made voices to read with.")
            voice_id, name = voices[0]["id"], voices[0]["name"]
        return {"kind": "ready", "id": voice_id, "name": name or "a ready-made voice"}

    def voice_key(voice: dict) -> str:
        return f"own:{voice['who']}:{voice['made']}" if voice["kind"] == "own" else f"ready:{voice['id']}"

    @app.get("/api/sound")
    def sound_get(request: Request):
        """Their sound settings, and whether the chat's answers can be read to them."""
        return {"settings": sound.get(who(request)), "listen": listen_info(request)}

    @app.put("/api/sound")
    def sound_put(request: Request, req: SoundChanges):
        try:
            settings = sound.set(who(request), req.model_dump(exclude_unset=True))
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return {"settings": settings, "listen": listen_info(request)}

    @app.get("/api/sound/voices")
    def sound_voices(request: Request):
        """The ready-made voices of their own ElevenLabs account, to choose who reads the answers."""
        accounts = listen_accounts(request)
        try:
            return {"voices": ready_voices(accounts)}
        except (ValueError, VoiceCloneError) as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    @app.post("/api/listen")
    def listen_start(request: Request, req: ListenRequest):
        """
        An answer to read aloud, in the voice they chose under Sound: how many parts
        to ask for, one after another (the first is short, so it starts soon), and
        how many characters of their ElevenLabs allowance it costs (none, heard before).
        """
        accounts = listen_accounts(request)
        settings = sound.get(who(request))
        if settings["mute"]:
            raise HTTPException(409, "Sound is muted: turn it on under Sound, in the menu at the top right.")
        text = speakable(req.text)
        if not text:
            raise HTTPException(422, "There's nothing to read in that answer.")
        voice = reading_voice(request.state.user, settings, accounts)
        texts = parts(engine.glossary.current.spoken(text))
        new = sum(len(t) for t in texts if not readings.find(reading_key(voice_key(voice), config.voices.model, t)))
        return {"id": listening.start(who(request), voice, texts), "parts": len(texts), "voice": voice["name"],
                "characters": new}

    @app.get("/api/listen/{job_id}/{n}", include_in_schema=False)
    def listen_part(request: Request, job_id: str, n: int):
        """One part of a reading, read now with their own key if it hasn't been before."""
        job = listening.get(job_id)
        if job is None or job["who"].lower() != who(request).lower():
            raise HTTPException(404, "That reading is gone: press Listen again.")
        if not 0 <= n < len(job["parts"]):
            raise HTTPException(404, "no such part")
        voice, text = job["voice"], job["parts"][n]

        def read() -> bytes:
            accounts = listen_accounts(request)
            if voice["kind"] == "own":
                return art.speak(voice["who"], accounts, text, f"{party} · {voice['name']}")[0]
            return read_with(accounts, lambda a: a.say(voice["id"], text))

        try:
            path = readings.get(reading_key(voice_key(voice), config.voices.model, text), read)
        except (ValueError, VoiceCloneError) as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})

    # -- "Previously on...": each session's recap, read in the DM's voice (rag/recaps.py) ----
    recaps = lore.recaps
    recap_job: dict = {"running": False, "done": 0, "total": 0, "errors": []}
    voicing: dict[str, dict] = {}          # a recap being read by the DM's voice: {running, error}

    def recap_view(r: dict) -> dict:
        key = r["session"]
        heard = recaps.voiced(key, party)
        job = voicing.get(key, {})
        return {k: r.get(k) for k in ("session", "parts", "title", "happened", "stopped", "open", "written",
                                      "edited", "edited_by", "model")} | {
            "audio": f"/api/recaps/{key}/audio?v={image_version(recaps.audio(key))}" if heard else None,
            "voicing": bool(job.get("running")), "voice_error": job.get("error")}

    def recaps_view(request: Request) -> dict:
        sessions = engine.party.sessions()
        order = {s["key"]: n for n, s in enumerate(story_sessions(sessions))}
        found = sorted((r for r in recaps.all() if r.get("session") in order), key=lambda r: order[r["session"]])
        return {"recaps": [recap_view(r) for r in found], "missing": len(plan_recaps(recaps, sessions)),
                "can_edit": can(request, "recaps"), "writing": dict(recap_job)}

    def _write_recaps(todo: list[dict]) -> None:
        roster = "\n".join(x for x in (engine.party.describe(lore.titles()), lore.levels.describe(engine.party.characters)) if x)
        sessions = engine.party.sessions()
        for s in todo:
            try:
                recaps.save(write_recap(engine.story_llm, s, party=party, roster=roster,
                                        glossary=engine.glossary.current.text, before=previous(recaps, sessions, s["key"])))
            except Exception as exc:  # noqa: BLE001 -- shown on the page
                traceback.print_exc()
                recap_job["errors"].append(f"{s['title']}: {sentence(str(exc)) if isinstance(exc, (LLMUnavailable, ValueError)) else type(exc).__name__}")
                if isinstance(exc, LLMUnavailable):
                    break
            finally:
                recap_job["done"] += 1
        recap_job["running"] = False

    def dm_reader() -> list:
        """The DM's voice on this PC, which is free; an ElevenLabs key is never spent on a recap."""
        if not art.clone_made("dm"):
            raise HTTPException(422, "The DM's voice isn't made yet: the DM makes it on their Picture and voice page.")
        accounts = [a for a in make_voice(["dm"]) if not isinstance(a, ElevenLabs)]
        if not accounts:
            raise HTTPException(422, "The DM's voice reads the recaps on this PC, and it isn't set up here: whoever "
                                     "runs the site runs scripts\\setup_voice.cmd (free).")
        return accounts

    def _voice_recap(key: str, accounts) -> None:
        job = voicing[key]
        try:
            recap = recaps.get(key)
            text = voiced_text(recap, party)
            # names said the way the glossary's "sounds like" says; the voice on this PC reads it a sentence at a time
            audio = art.speak("dm", accounts, text, f"{party} · Dungeon Master",
                              spoken=engine.glossary.current.spoken(text))[0]
            recaps.keep_audio(key, audio, text)
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            job["error"] = sentence(str(exc)) if isinstance(exc, (ValueError, VoiceCloneError)) else f"{type(exc).__name__}: {exc}"
        finally:
            job["running"] = False

    # -- settling a session's notes (rag/settle.py) ----------------------------------------
    settled = Settled(lore.dir / "settled")
    settle_turn = threading.Lock()           # one comparison at a time: each spends AI calls
    reindexing = {"again": False, "running": False}

    def index_soon() -> None:
        """Settled facts into the archive, in the background, so the chats know them in a moment."""
        if reindexing["running"]:
            reindexing["again"] = True
            return
        reindexing["running"] = True

        def run():
            try:
                while True:
                    reindexing["again"] = False
                    try:
                        engine.reindex(progress=lambda _msg: None)
                    except RuntimeError:            # an index being made already: try again after it
                        time.sleep(5)
                        reindexing["again"] = True
                    if not reindexing["again"]:
                        break
            finally:
                reindexing["running"] = False
        threading.Thread(target=run, daemon=True).start()

    def note_session(note: dict) -> dict | None:
        """What a session note is compared with: the session's key and title, its recordings' lines, its
        recap and its other notes. None when the site has nothing about that session yet."""
        number, date = note["number"], note["date"]
        groups = story_sessions(engine.party.sessions())
        by_id = {s["id"]: s for s in engine.party.sessions()}
        group = next((g for g in groups if number is not None and g["number"] == number), None) or (
            next((g for g in groups if number is None and date and any(by_id[p]["date"] == date for p in g["parts"])), None))
        same = lambda n: (n["number"] == number if number is not None else n["date"] == date)  # noqa: E731
        others = [n for n in engine.party.session_notes() if n["path"] != note["path"] and same(n)]
        if group is None and not others:
            return None
        key = group["key"] if group else f"notes-{number if number is not None else date}"
        title = group["title"] if group else (f"Session {number}" if number is not None else f"The session of {date}")
        return {"key": key, "title": title, "number": number,
                "parts": [(p, by_id[p]["segments"]) for p in group["parts"]] if group else [],
                "recap": recaps.get(group["key"]) if group else None,
                "others": [n["text"][:20000] for n in others]}

    def _settle(key: str, cid: str, job: dict, note: dict) -> None:
        with settle_turn:
            try:
                ctx = {"party": party, "glossary": engine.glossary.current.text,
                       "roster": "\n".join(x for x in (engine.party.describe(lore.titles()),
                                                       lore.levels.describe(engine.party.characters)) if x)}
                points = find_points(engine.story_llm, job["title"], note["text"][:60000], job["recap"], job["others"], **ctx)
                calls = 1
                if points and job["parts"]:
                    calls += hear(engine.story_llm, points, job["parts"],
                                  lambda n, of: settled.progress(key, cid, n, of), **ctx)
                model = re.sub(r"\s*\(.*\)$", "", getattr(engine.story_llm, "last_used", None) or engine.story_llm.describe())
                settled.finish(key, cid, points, model, calls)
            except Exception as exc:  # noqa: BLE001 -- shown on the page
                traceback.print_exc()
                settled.fail(key, cid, sentence(str(exc)) if isinstance(exc, (LLMUnavailable, ValueError))
                             else f"{type(exc).__name__}: {exc}")

    def compare_note(path: str, again: bool = False) -> dict:
        """Start comparing one session note, unless it's compared already as it reads now (again: anyway)."""
        note = next((n for n in engine.party.session_notes() if n["path"] == path), None)
        if note is None:
            raise HTTPException(404, "That isn't a session's note: a file in data/documents/sessions named for its session.")
        job = note_session(note)
        if job is None:
            return {"started": False, "why": f"The site has nothing else about {note['title']} yet: it's the first word on it."}
        if not note["text"].strip():
            return {"started": False, "why": f"{note['title']} has no text the site can read."}
        digest = text_hash(note["text"])
        if not again and settled.compared(job["key"], path, digest):
            return {"started": False, "why": f"{note['title']} is compared already.", "session": job["key"]}
        try:
            cid = settled.start(job["key"], job["title"], job["number"], path, path.rsplit("/", 1)[-1], digest)
        except ValueError as exc:
            raise HTTPException(409, sentence(str(exc))) from exc
        threading.Thread(target=_settle, args=(job["key"], cid, job, note), daemon=True).start()
        return {"started": True, "session": job["key"], "compare": cid,
                "calls": 1 + sum(len(split_lines(transcript_lines(seg))) for _, seg in job["parts"])}

    def settled_view(request: Request) -> dict:
        groups = {g["key"]: g["parts"] for g in story_sessions(engine.party.sessions())}
        return {"sessions": [d | {"parts": groups.get(d["session"], [])} for d in settled.all()],
                "waiting": settled.waiting(), "can_settle": can(request, "settle")}

    def settle_call(fn):
        try:
            out = fn()
        except KeyError as exc:
            raise HTTPException(404, "That point is gone: the page will show what's there now.") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        index_soon()
        return out

    @app.get("/api/settled")
    def settled_list(request: Request):
        return settled_view(request)

    @app.post("/api/settled/compare")
    def settled_compare(request: Request, req: SettleRequest):
        require(request, "settle", "compare the session notes")
        return compare_note(req.note, again=True)

    @app.post("/api/settled/{key}/{cid}/{pid}")
    def settled_answer(request: Request, key: str, cid: str, pid: str, req: SettleAnswer):
        by = require(request, "settle", "settle the session notes")
        settle_call(lambda: settled.answer(key, cid, pid, req.choice, req.text, by))
        return settled_view(request)

    @app.delete("/api/settled/{key}/{cid}/{pid}")
    def settled_undo(request: Request, key: str, cid: str, pid: str):
        require(request, "settle", "settle the session notes")
        settle_call(lambda: settled.undo(key, cid, pid))
        return settled_view(request)

    @app.delete("/api/settled/{key}/facts/{fid}")
    def settled_fact_remove(request: Request, key: str, fid: str):
        require(request, "settle", "settle the session notes")
        settle_call(lambda: settled.remove_fact(key, fid))
        return settled_view(request)

    @app.get("/api/recaps")
    def recaps_list(request: Request):
        return recaps_view(request)

    @app.post("/api/recaps/write")
    def recaps_write(request: Request):
        """The AI writes the recaps still missing, oldest first, one session after another."""
        require(request, "recaps", "write the recaps")
        if recap_job["running"]:
            raise HTTPException(409, "already writing the recaps")
        todo = plan_recaps(recaps, engine.party.sessions())
        if not todo:
            raise HTTPException(422, "every session has its recap")
        recap_job.update(running=True, done=0, total=len(todo), errors=[])
        threading.Thread(target=_write_recaps, args=(todo,), daemon=True).start()
        return recaps_view(request)

    @app.put("/api/recaps/{key}")
    def recaps_edit(request: Request, key: str, req: RecapEdit):
        by = require(request, "recaps", "edit the recaps")
        try:
            recap = recaps.edit(key, req.model_dump(exclude_unset=True), by)
        except KeyError as exc:
            raise HTTPException(404, "no recap for that session") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return recap_view(recap)

    @app.post("/api/recaps/{key}/voice")
    def recaps_voice(request: Request, key: str):
        """The DM's voice reads it, once: the first press of play makes it, and it's kept."""
        recap = recaps.get(key)
        if recap is None:
            raise HTTPException(404, "no recap for that session")
        if not recaps.voiced(key, party) and not voicing.get(key, {}).get("running"):
            accounts = dm_reader()
            voicing[key] = {"running": True, "error": None}
            threading.Thread(target=_voice_recap, args=(key, accounts), daemon=True).start()
        return recap_view(recap)

    @app.get("/api/recaps/{key}", include_in_schema=False)
    def recaps_one(key: str):
        recap = recaps.get(key)
        if recap is None:
            raise HTTPException(404, "no recap for that session")
        return recap_view(recap)

    @app.get("/api/recaps/{key}/audio", include_in_schema=False)
    def recaps_audio(key: str):
        try:
            path = recaps.audio(key)
        except KeyError as exc:
            raise HTTPException(404, "no such recap") from exc
        if not path.is_file():
            raise HTTPException(404, "not read aloud yet")
        return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})

    # -- backups (backup.py): admins see them, make one now, and download one -------------

    def backups_view() -> dict:
        if backups is None:
            return {"on": False, "backups": []}
        return {"on": True, "backups": backups.list(), "hour": config.server.backup_hour,
                "kept": config.server.backups_kept, "folder": config.server.backups, "error": backups.error}

    @app.get("/api/health")
    def health(request: Request):
        """For admins, on People: what's wrong or running out, in one place instead of the console."""
        require_admin(request, "see how the site is doing")
        ai = [{"model": p.model, "keys": p.pool.report()}
              for p in getattr(engine.llm, "providers", [engine.llm]) if getattr(p, "pool", None) is not None]
        made = backups.list() if backups else []
        disk = shutil.disk_usage(config.root)
        status = engine.status()
        return {"ai": ai, "llm": status["llm"],
                "backup": {"on": backups is not None, "last": made[0] if made else None,
                           "error": backups.error if backups else "", "hour": config.server.backup_hour},
                "disk": {"free": disk.free, "total": disk.total, "low": disk.free < LOW_DISK},
                "startup_error": state["warmup_error"], "index_stale": status["index_stale"],
                "models_loaded": status["models_loaded"], "broken": broken_files(), "usage": usage.today()}

    @app.put("/api/usage/share")
    def usage_share(request: Request, req: ShareRequest):
        """How many questions a day each player may ask (0: no limit); admins."""
        require_admin(request, "set each player's share of the AI calls")
        try:
            usage.set_share(req.share)
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return usage.today()

    def broken_files() -> list[dict]:
        """The site's files that can't be read, each left out of its page until fixed by hand (rules.BROKEN)."""
        for part in STORES:
            top = config.root / part
            for path in top.rglob("*.json") if top.is_dir() else ():
                if ".deleted" not in path.parts:
                    _read_json(path)
        root = config.root.resolve()
        out = []
        for name, why in sorted(BROKEN.items()):
            path = Path(name)
            if not path.exists():
                continue
            shown = path.resolve().relative_to(root).as_posix() if path.resolve().is_relative_to(root) else name
            out.append({"file": shown, "error": why})
        return out

    @app.get("/api/backups")
    def backups_list(request: Request):
        require_admin(request, "see the backups")
        return backups_view()

    @app.post("/api/backups")
    def backups_make(request: Request):
        require_admin(request, "back up the site")
        if backups is None:
            raise HTTPException(400, "Backups are off: set `backups` under [server] in config/rag.toml.")
        try:
            made = backups.make(who(request))
        except OSError as exc:
            raise HTTPException(500, f"The backup didn't work: {exc}") from exc
        return backups_view() | {"made": made}

    restore = Restore(config.root, backups, lore) if backups else None

    def restore_call(fn):
        if restore is None:
            raise HTTPException(400, "Backups are off: set `backups` under [server] in config/rag.toml.")
        try:
            return fn()
        except KeyError as exc:
            raise HTTPException(404, "no such backup, or nothing like that in it") from exc
        except zipfile.BadZipFile as exc:
            raise HTTPException(409, "That backup can't be opened: the zip is damaged.") from exc

    @app.get("/api/backups/{name}/things")
    def backup_things(request: Request, name: str):
        """What one backup holds that today's site doesn't, or holds otherwise (E7)."""
        require_admin(request, "bring things back from a backup")
        return {"things": restore_call(lambda: restore.things(name))}

    @app.post("/api/backups/{name}/things")
    def backup_bring_back(request: Request, name: str, req: BringBack):
        """One thing from a backup, as it was then; today's copy kept beside the backups."""
        require_admin(request, "bring things back from a backup")
        return restore_call(lambda: restore.bring_back(name, req.thing))

    @app.get("/api/backups/{name}", include_in_schema=False)
    def backup_file(request: Request, name: str):
        require_admin(request, "download a backup")
        try:
            path = backups.path(name) if backups else None
        except KeyError:
            path = None
        if path is None or not path.is_file():
            raise HTTPException(404, "no such backup")
        return FileResponse(path, media_type="application/zip", filename=name)

    @app.get("/banner", include_in_schema=False)
    def banner_file(request: Request, w: int | None = None, v: str = ""):
        if not banner:
            raise HTTPException(404, "no party picture")
        return send_image(request, banner, w, v)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        """What a phone needs to put the site on its home screen and open it full screen."""
        icons = [{"src": f"/app-icon?size={n}&v={icon_version}", "sizes": f"{n}x{n}", "type": "image/png",
                  "purpose": "any maskable"} for n in ICON_SIZES if n != 180]
        return JSONResponse({"name": f"{party} Lore", "short_name": party, "description": config.party.tagline or None,
                             "start_url": "/", "scope": "/", "display": "standalone", "orientation": "any",
                             "background_color": "#121419", "theme_color": "#121419", "icons": icons},
                            media_type="application/manifest+json")

    @app.get("/app-icon", include_in_schema=False)
    def app_icon_file(size: int = 192, v: str = ""):
        try:
            path = app_icon(emblem, size, image_cache, party)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        if path is None:
            if not emblem:
                raise HTTPException(404, "no icon: Pillow isn't installed and there's no emblem")
            path = emblem
        cache = "public, max-age=31536000, immutable" if v else "no-cache"
        return FileResponse(path, media_type="image/png" if path.suffix == ".png" else None, headers={"Cache-Control": cache})

    @app.get("/emblem", include_in_schema=False)
    def emblem_file(request: Request, w: int | None = None, v: str = ""):
        if not emblem:
            raise HTTPException(404, "no emblem")
        return send_image(request, emblem, w, v)

    @app.get("/api/status")
    def status(request: Request):
        user = request.state.user
        return engine.status() | {"warmup_error": state["warmup_error"],
                                  "upload_types": sorted(DOCUMENT_TYPES), "emblem": emblem_url, "banner": banner_url,
                                  "dm": dm_art() if user and user.role == "dm" else None,
                                  "login": auth.enabled,
                                  "user": {"name": user.name, "admin": user.admin, "role": user.role,
                                           "character": user.character or None, "email": user.email} if user else None,
                                  "tasks": {"open": tasks.open_for(user.name) if user else 0},
                                  "questions": usage.mine(user.name, can(request, "ask_more")) if user else None,
                                  "can": [k for k in PRIVILEGES if can(request, k)],
                                  "sound": sound.get(who(request)),
                                  "listen": can(request, "listen") and bool(own_accounts(user)),
                                  "lore": lore.counts(who(request)) | {"review": reviewer(request)},
                                  "plans": plans.counts(viewer(request)),
                                  "settle": settled.waiting() if can(request, "settle") else 0,
                                  "glossary": glossary_count()}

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

    def file_place(kind: str, name: str, session: int | None, date: str, character: str) -> tuple[Path, Path | None]:
        """Where a Library file of this kind goes, under a name that ties it to its session or character
        (party.session_notes and party.sheet_path read them by name), and the file it stands in for there,
        if any: one by that name, or the character's sheet now."""
        if kind not in LIBRARY_KINDS:
            raise HTTPException(422, f"A file is one of: {', '.join(LIBRARY_KINDS)}.")
        suffix = Path(name).suffix.lower()
        if kind == "book":
            target = docs_dir / name
        elif kind == "lore":
            target = docs_dir / "lore" / name
        elif kind == "rules":
            folders = config.rules_folders()
            inside = [f for f in folders if f.resolve().is_relative_to(docs_dir.resolve())]
            if not (inside or folders):
                raise HTTPException(400, "No rules books folder: set books under [rules] in config/rag.toml.")
            target = (inside or folders)[0] / name
        elif kind == "session":
            said_n, said_d = notes_session(Path(name).stem)
            if date:
                try:
                    date = parse_date(date)
                except ValueError as exc:
                    raise HTTPException(422, f"{date} isn't a date: write it like 2026-03-14.") from exc
            if session is not None and not 1 <= session <= 9999:
                raise HTTPException(422, "A session's number is 1 to 9999.")
            if session is None and not date and said_n is None and not said_d:
                raise HTTPException(422, f"Say which session {name} is: its number, or the day it was played.")
            if (session is None or session == said_n) and (not date or date == said_d):
                target = docs_dir / "sessions" / name          # its name says it already
            else:
                n = session if session is not None else said_n
                stem = (f"Session {n}" if n is not None else "Notes") + (f" - {date or said_d}" if date or said_d else "")
                target = docs_dir / "sessions" / f"{stem}{suffix}"
        else:
            c = next((c for c in engine.party.characters if c.id == character), None)
            if c is None:
                raise HTTPException(422, f"Say whose character sheet {name} is.")
            sheet = engine.party.sheet_path(c)
            folder = docs_dir / "characters"
            if sheet and sheet.resolve().parent == folder.resolve():
                return folder / f"{sheet.stem}{suffix}", sheet           # in place of the sheet there now
            stem = c.name if name_slug(c.name) in ({name_slug(t) for t in c.terms if t.isascii()} | {c.id}) else c.id
            target = folder / f"{stem}{suffix}"
        return target, (target if target.exists() else None)

    def compare_added(request: Request, paths: list[Path]) -> dict:
        """Session notes just added: each one for a session the site has already is compared with it."""
        if not paths or not can(request, "settle"):
            return {}
        out = []
        for path in paths:
            try:
                rel = path.resolve().relative_to(config.root.resolve()).as_posix()
                out.append({"note": rel} | compare_note(rel))
            except HTTPException as exc:
                out.append({"note": path.name, "started": False, "why": exc.detail})
        return {"compared": out}

    def put_aside(target: Path) -> Path:
        """A library file out of the way, not erased: data/documents/.deleted, out of the index, to bring back by hand."""
        aside = docs_dir / ".deleted" / target.resolve().relative_to(docs_dir.resolve())
        if aside.exists():
            aside = aside.with_name(f"{aside.stem}-{secrets.token_hex(3)}{aside.suffix}")
        aside.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), aside)
        return aside

    @app.post("/api/documents")
    def upload(request: Request, files: list[UploadFile] = File(...), same_name: str = Form("ask"),
               kind: str = Form("book"), session: int | None = Form(None), date: str = Form(""),
               character: str = Form("")):
        """Files for the library, of one `kind` (file_place): a book, a session's notes or write-up (its
        number or date), a character's sheet (whose), lore or a rules book. One called like a file there,
        or a second sheet for a character, with other contents: with same_name "ask" it isn't saved but
        listed in `same`, for the page to ask; "replace" puts the old one aside (.deleted) and saves
        this; "keep" keeps both, this one as "name (2)"."""
        require(request, "library", "change the library")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured in rag.toml")
        if same_name not in ("ask", "replace", "keep"):
            raise HTTPException(422, "same_name is ask, replace or keep")
        docs_dir.mkdir(parents=True, exist_ok=True)
        limit = config.server.max_upload_mb * 1024 * 1024
        saved, rejected, same, replaced = [], {}, [], []
        for upload_file in files:
            name = safe_name(upload_file.filename or "")
            if Path(name).suffix.lower() not in DOCUMENT_TYPES:
                rejected[name] = f"unsupported type (use {', '.join(sorted(DOCUMENT_TYPES))})"
                continue
            data = upload_file.file.read(limit + 1)
            if len(data) > limit:
                rejected[name] = f"larger than {config.server.max_upload_mb} MB"
                continue
            target, clash = file_place(kind, name, session, date.strip(), character)
            if clash is not None and clash.read_bytes() != data:
                if same_name == "ask":
                    same.append(upload_file.filename or name)      # as sent, so the page knows which file
                    continue
                if same_name == "replace":
                    put_aside(clash)
                    replaced.append(clash.name)
                else:                               # both: this one is "name (2)"
                    n, first = 1, target
                    while target.exists() and target.read_bytes() != data:
                        n += 1
                        target = first.with_name(f"{first.stem} ({n}){first.suffix}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            saved.append(target.name)
        result = _reindex() if saved else {}
        return {"saved": saved, "rejected": rejected, "same": same, "replaced": replaced, **result,
                **compare_added(request, [docs_dir / "sessions" / n for n in saved] if kind == "session" else [])}

    @app.post("/api/documents/kind")
    def document_kind(request: Request, req: FileKind):
        """A Library file moved to where its kind goes, renamed to say its session or whose sheet it is."""
        require(request, "library", "change the library")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured")
        source = (config.root / req.path).resolve()
        if not source.is_relative_to(docs_dir.resolve()) or not source.is_file():
            raise HTTPException(404, f"{req.path} isn't a file in the Library")
        target, clash = file_place(req.kind, source.name, req.session, req.date.strip(), req.character)
        rel = lambda p: p.resolve().relative_to(config.root.resolve()).as_posix()  # noqa: E731
        if target.resolve() == source:
            return {"moved": rel(source)}
        if clash is not None or target.exists():
            other = clash if clash is not None else target
            raise HTTPException(409, f"There's {rel(other)} there already: delete one of the two first.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), target)
        return {"moved": rel(target), **_reindex(), **compare_added(request, [target] if req.kind == "session" else [])}

    @app.delete("/api/documents")
    def delete_document(request: Request, path: str):
        require(request, "library", "change the library")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured")
        target = (config.root / path).resolve()
        if not target.is_relative_to(docs_dir.resolve()):
            raise HTTPException(403, "only files in the documents folder can be deleted here")
        if not target.is_file():
            raise HTTPException(404, f"{path} not found")
        aside = put_aside(target)
        return {"deleted": path, "kept": aside.resolve().relative_to(config.root.resolve()).as_posix(), **_reindex()}

    @app.post("/api/reindex")
    def reindex(request: Request, req: ReindexRequest | None = None):
        require(request, "library", "change the library")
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
        return {"users": [{"name": u.name, "role": u.role, "character": u.character or None, "email": u.email,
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

    @app.post("/api/users/{name}/sign-out")
    def sign_out_user(request: Request, name: str):
        """An admin ends every sign-in of someone's (a lost phone), their password kept."""
        require_admin(request, "sign people out")
        me = request.state.user
        try:
            user = auth.sign_out_everywhere(name)
        except KeyError:
            raise HTTPException(404, f"no login called {name}") from None
        response = JSONResponse({"signed_out": user.name})
        return signed_in(request, response, user) if me and me.name.lower() == user.name.lower() else response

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

    # -- privileges: what each role may do, and who has which role (admins) ------

    def privileges_view(request: Request) -> dict:
        grid, me = privileges.grid(), request.state.user
        return {"privileges": [{"key": k, "group": p.group, "label": p.label, "about": p.about}
                               for k, p in PRIVILEGES.items()],
                "roles": [{"key": r, "about": ROLE_ABOUT[r], "can": grid[r],
                           "changed": r != "admin" and privileges.changed(r)} for r in ROLES],
                "users": [{"name": u.name, "role": u.role, "you": bool(me) and u.name == me.name}
                          for u in auth.users.values()]}

    @app.get("/api/privileges")
    def privileges_get(request: Request):
        require_admin(request, "see the privileges")
        return privileges_view(request)

    @app.put("/api/privileges")
    def privileges_turn(request: Request, req: PrivilegeRequest):
        """One switch: the role may do it from their next click on."""
        require_admin(request, "change the privileges")
        try:
            privileges.turn(req.role, req.privilege, req.on)
        except KeyError as exc:
            raise HTTPException(404, f"no role or privilege called {exc.args[0]}") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return privileges_view(request)

    @app.post("/api/privileges/{role}/reset")
    def privileges_reset(request: Request, role: str):
        require_admin(request, "change the privileges")
        try:
            privileges.reset(role)
        except KeyError as exc:
            raise HTTPException(404, f"no role called {role} to reset") from exc
        return privileges_view(request)

    @app.put("/api/users/{name}/role")
    def change_role(request: Request, name: str, req: RoleRequest):
        """An admin gives someone a role. Not their own, so there is always an admin left."""
        require_admin(request, "give roles")
        if req.role not in ROLES:
            raise HTTPException(422, f"a role is {', '.join(ROLES[:-1])} or {ROLES[-1]}")
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        me = request.state.user
        if me and key == me.name.lower():
            raise HTTPException(400, "you can't change your own role; another admin can")
        users[key].role = req.role
        auth.save(list(users.values()))
        return privileges_view(request)

    @app.get("/api/focus")
    def focus_options():
        return engine.focus_options()

    @app.put("/api/sessions/{session_id}/number")
    def number_session(request: Request, session_id: str, req: SessionNumberRequest):
        """Admins and the DM number the sessions; the archive renames it without re-embedding."""
        require(request, "sessions", "number the sessions")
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

    def _speaker_names():
        """
        Who a transcript's speaker is, as config/speaker_map.txt calls them now: an old
        transcript can still say "venom6469" or "Vaylor". None for a track the map skips.
        """
        path = default_speaker_map()
        names = load_speaker_map(path) if path else {}

        def shown(label: str) -> str | None:
            to = map_speaker(label, names) if label else None
            return None if is_skipped(to) else to or label or None
        return shown

    def _norm(text: str) -> str:
        return normalize_arabic(text).lower()

    def _names_to_count() -> tuple[dict[str, list[str]], dict[str, dict]]:
        """
        The names the sessions are searched for: the NPCs and the glossary's other names
        (places, factions, gods), not the party's own, who come up in every session. A
        glossary name that is another spelling of an NPC, or part of their name ("Riven"
        of "Lord Riven"), counts for the NPC.
        """
        mine = {_norm(t) for c in engine.party.characters for t in c.terms}
        names: dict[str, list[str]] = {}
        shown: dict[str, dict] = {}
        for npc in engine.lore.npcs():
            terms = [npc["name"], *npc.get("aliases", [])]
            if not any(_norm(t) in mine for t in terms):
                names[f"npc:{npc['id']}"] = terms
                shown[f"npc:{npc['id']}"] = {"name": npc["name"], "npc": npc["id"]}
        words = {k: [f" {_norm(t)} " for t in terms] for k, terms in names.items()}
        glossary = engine.glossary.current
        for name in glossary.names:
            group = next((g for g in glossary.spellings if name in g), [name])
            if any(_norm(t) in mine for t in group):
                continue
            spelled = [f" {_norm(t)} " for t in group]
            ours = next((k for k, ws in words.items() if any(a in b or b in a for a in spelled for b in ws)), None)
            if ours:
                names[ours] = [*names[ours], *group]
            elif f"name:{name}" not in names:
                names[f"name:{name}"] = group
                shown[f"name:{name}"] = {"name": name, "npc": ""}
        return names, shown

    def _talked_about() -> dict[str, list[dict]]:
        """Per session, the names it comes back to often and the other sessions less: what it was about."""
        names, shown = _names_to_count()
        counts = engine.party.talked_about(names)
        seen_in: dict[str, int] = {}
        for found in counts.values():
            for key in found:
                seen_in[key] = seen_in.get(key, 0) + 1
        out = {}
        for sid, found in counts.items():
            weight = {k: n * math.log((len(counts) + 1) / seen_in[k]) for k, n in found.items() if n >= 2}
            out[sid] = [shown[k] | {"lines": found[k]} for k in sorted(weight, key=lambda k: -weight[k])[:8]]
        return out

    @app.get("/api/sessions")
    def sessions_list():
        """
        Every session, oldest first: its number, when it was played, its name, who was
        at the table and for how long, the names it comes back to, the rulings found in
        it, and the notes written about it. Notes for a session with no recording are a
        session of their own.
        """
        root = config.path(config.sources.transcripts)
        indexed = {d.get("path", k) for k, d in engine.index.docs.items() if d.get("passages")}
        rulings = {s["id"]: s["rules"] for s in rules.sessions()}
        notes = engine.party.session_notes()
        speaker = _speaker_names()
        try:
            talked = _talked_about()
        except Exception:  # noqa: BLE001 -- a broken glossary or NPC file must not hide the sessions
            traceback.print_exc()
            talked = {}
        used: set[str] = set()
        out = []
        for s in engine.party.sessions():
            path = (root / s["id"] / "transcript.json").resolve().relative_to(config.root.resolve()).as_posix()
            talk: dict[str, float] = {}
            for seg in s["segments"]:
                who = speaker(seg.get("speaker", ""))
                if who:
                    talk[who] = talk.get(who, 0.0) + max(0.0, float(seg["end_s"]) - float(seg["start_s"]))
            mine = [n for n in notes if (s["number"] is not None and n["number"] == s["number"])
                    or (n["number"] is None and n["date"] and n["date"] == s["date"])]
            used.update(n["path"] for n in mine)
            out.append({"kind": "recording", "session": s["id"], "path": path, "indexed": path in indexed,
                        "number": s["number"], "date": s["date"], "time": s["time"], "start": s["start"],
                        "name": s["name"], "title": s["title"],
                        "length_s": round(max((float(seg["end_s"]) for seg in s["segments"]), default=0.0)),
                        "speakers": [name for name, _ in sorted(talk.items(), key=lambda kv: -kv[1])],
                        "talked_about": talked.get(s["id"], []),
                        "rulings": rulings.get(s["id"], 0),
                        "notes": [{"path": n["path"], "title": n["title"], "text": n["text"]} for n in mine]})
        for n in notes:
            if n["path"] in used or n["number"] is None:
                continue
            title = f"Session {n['number']} ({n['date']})" if n["date"] else f"Session {n['number']}"
            out.append({"kind": "notes", "session": "", "path": n["path"], "indexed": n["path"] in indexed,
                        "number": n["number"], "date": n["date"], "time": "", "start": "", "name": "",
                        "title": title, "length_s": 0, "speakers": [], "talked_about": [], "rulings": 0,
                        "notes": [{"path": n["path"], "title": n["title"], "text": n["text"]}]})
        return {"sessions": out}

    @app.get("/api/sessions/{session_id}/lines")
    def session_lines(session_id: str, at: float = 0.0, span: float = 600.0):
        """A stretch of a session's transcript, to read on the Sessions page: `span` seconds from `at`."""
        session = next((s for s in engine.party.sessions() if s["id"] == session_id), None)
        if session is None:
            raise HTTPException(404, "no such session")
        at, span = max(0.0, at), min(max(span, 60.0), 1800.0)
        speaker = _speaker_names()
        lines = []
        for seg in session["segments"]:
            start = float(seg["start_s"])
            who = speaker(seg.get("speaker", "")) if at <= start < at + span else None
            if who:
                lines.append({"start_s": start, "clock": fmt_clock(start), "speaker": who, "text": seg.get("text", "")})
        length = max((float(seg["end_s"]) for seg in session["segments"]), default=0.0)
        return {"session": session_id, "title": session["title"], "at": at, "until": min(at + span, length),
                "length_s": round(length), "lines": lines}

    @app.put("/api/sessions/{session_id}")
    def change_session(request: Request, session_id: str, req: SessionRequest):
        """Admins and the DM set a session's number, date, time and name; only what is sent changes."""
        require(request, "sessions", "change the sessions")
        root = config.path(config.sources.transcripts)
        folder = (root / session_id).resolve() if root else None
        if folder is None or folder.parent != root.resolve() or not (folder / "transcript.json").is_file():
            raise HTTPException(404, "no such session")
        sent = req.model_fields_set
        parsers = {"number": parse_number, "date": parse_date, "time": parse_time, "name": parse_name}
        try:
            changes = {k: parse(getattr(req, k)) for k, parse in parsers.items() if k in sent}
            info = update_session(folder, **changes)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        result = {"session": session_id, "number": session_number(info), "date": session_date(info),
                  "time": session_time(info), "name": session_name(info), "title": session_title(folder, info)}
        # the number, date and name are in its title, which the chats read; the time is only for the page
        return _after_change(result) if {"number", "date", "name"} & sent else result | {"indexed": True}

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

    # -- what's new since your last visit (news.py) -------------------------------------

    visits = Visits(config.root / "data" / "visits.json")

    def news_items() -> dict[str, list[dict]]:
        """Every session, NPC, place, comic, level-up and accepted suggestion there is, newest first."""
        order = session_order()
        notes = lore.notes()
        places = {n["note"]: n for n in notes if n.get("topic") == "Place"}
        items = {n["note"]: n for n in notes if n.get("topic") == "Item"}
        names = {c.id: c.name for c in engine.party.characters}
        npcs = sorted(lore.npcs(), key=lambda n: n.get("added", ""), reverse=True)

        def change_href(c):
            if c["kind"] == "npc":
                return f"#npcs/{c['target']}"
            if c["kind"] == "note":
                return "#places" if c["target"] in places else "#items" if c["target"] in items else "#lore"
            return f"#{c['target']}"

        return {
            "sessions": [{"id": i, "title": t, "sub": "", "href": f"#sessions/{i}"}
                         for i, (_n, t) in sorted(order.items(), key=lambda kv: -kv[1][0])],
            "npcs": [{"id": n["id"], "title": n["name"], "sub": n.get("summary", ""), "href": f"#npcs/{n['id']}"} for n in npcs],
            "places": [{"id": k, "title": n.get("title", ""), "sub": n.get("kind", ""), "href": "#places",
                        "query": n.get("title", "")} for k, n in places.items()],
            "items": [{"id": k, "title": n.get("title", ""), "sub": n.get("kind", ""), "href": "#items",
                       "query": n.get("title", "")} for k, n in items.items()],
            "comics": [{"id": c.id, "title": c.title, "sub": c.summary or c.date, "href": f"#comics/{c.id}"}
                       for c in reversed(_comics())],
            "levels": [{"id": h["id"], "title": ", ".join(f"{names.get(x['character'], x['character'])} to level {x['level']}"
                                                       for x in h["changes"]),
                        "sub": f"After {order.get(h['session'], (0, h['session']))[1]}" if h.get("session") else "",
                        "href": f"#{h['changes'][0]['character']}"} for h in lore.levels.history() if h.get("changes")],
            "changes": [{"id": c["id"], "title": c.get("target_name", c["target"]),
                         "sub": ("New, " if c.get("new") else "") + ", ".join(c.get("fields", {})) + f" · by {c.get('by', '')}",
                         "href": change_href(c)} for c in reversed(lore.changes()) if c.get("suggestion")],
        }

    @app.get("/api/news")
    def news(request: Request):
        """What's new since their last visit; each look counts as being here (VISIT_GAP)."""
        items = news_items()
        fresh, before = visits.look(who(request) or "", {k: [i["id"] for i in v] for k, v in items.items()})
        return {"groups": whats_new(fresh, items), "since": before}

    @app.post("/api/news/seen")
    def news_seen(request: Request):
        items = news_items()
        visits.look(who(request) or "", {k: [i["id"] for i in v] for k, v in items.items()}, clear=True)
        return {"groups": [], "since": None}

    @app.get("/api/search")
    def search_everything(request: Request, q: str = ""):
        """The top bar's search: pages, glossary lines, session lines and rules with every word; no LLM."""
        q = q.strip()[:200]
        if len(q) < 2:
            return {"q": q, "groups": []}
        party = engine.party
        try:
            characters = party.characters
        except ValueError:
            characters = []
        try:
            comics = load_comics(config.path(config.party.comics))
        except ValueError:
            comics = []
        gloss = engine.glossary.path
        found_rules = rules.search(engine.index, q, "books", limit=8) + rules.search(engine.index, q, "sessions", limit=4)
        return search_site(
            q, characters=characters, titles={c.id: lore.character(c.id)["fields"].get("title", "") for c in characters},
            npcs=lore.npcs(), notes=lore.notes(), maps=lore.maps.all(), comics=comics,
            glossary=gloss.read_text(encoding="utf-8") if gloss and gloss.is_file() else "",
            sessions=party.sessions(), rules=found_rules,
            spellings=[*engine.glossary.current.spellings, *(c.terms for c in characters),
                       *([n["name"], *n.get("aliases", [])] for n in lore.npcs()),
                       *([p["title"], *p.get("aliases", [])] for p in lore.places())],
            plans=plans.visible(viewer(request)) if can(request, "see_plans") or not auth.enabled else [])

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

    # -- the glossary: everyone reads it; the DM and admins add to it -------------

    glossary_meta = lore.dir / "glossary.json"       # who changed it last; NPCs someone said aren't the glossary's
    glossary_lock = threading.Lock()

    def glossary_count() -> int | None:
        try:
            return len(engine.glossary.current.names) if engine.glossary.path else None
        except (OSError, ValueError):
            return None

    def glossary_file() -> Path:
        if engine.glossary.path is None:
            raise HTTPException(404, "no glossary file is set: [party] glossary in rag.toml")
        return engine.glossary.path

    def glossary_view() -> dict:
        """The glossary as its editors see it: every change to it answers with this."""
        path = glossary_file()
        raw = path.read_text(encoding="utf-8") if path.is_file() else ""
        meta = _read_json(glossary_meta)
        skipped = {tuple(x) for x in meta.get("skipped", [])}
        try:
            label = path.resolve().relative_to(config.root.resolve()).as_posix()
        except ValueError:
            label = path.name
        glossary = engine.glossary.current
        renames = [x for x in lore.glossary_names(glossary) if (x["npc"], x["to"]) not in skipped]
        return {"text": raw, "version": image_version(path) if path.is_file() else "", "file": label,
                "sections": glossary_sections(raw), "name_sections": name_sections(raw), "changed": meta.get("changed"),
                "renames": renames, "missing": lore.not_in_glossary(glossary, skip={x["npc"] for x in renames}),
                "can_edit": True}

    def glossary_changed(path: Path, by: str, before: bytes | None = None) -> None:
        """Keep the version being replaced (the last 30), and say who changed it.
        before: that version, when the file is written already."""
        old = before if before is not None else path.read_bytes() if path.is_file() else b""
        if old:
            versions = lore.dir / "glossary-versions"
            versions.mkdir(parents=True, exist_ok=True)
            kept = versions / f"{time.strftime('%Y%m%d-%H%M%S')}.txt"
            if not kept.exists():          # several changes in one second: the version before all of them
                kept.write_bytes(old)
            for gone in sorted(versions.glob("*.txt"))[:-30]:
                gone.unlink()
        meta = _read_json(glossary_meta)
        meta["changed"] = {"by": by, "when": time.strftime("%Y-%m-%d %H:%M")}
        _write_json(glossary_meta, meta)

    def glossary_follows(old: str, new: str, by: str) -> list[dict]:
        """An NPC renamed on the site: the glossary calls them that too, when it named them at all."""
        path = engine.glossary.path
        if path is None or not path.is_file():
            return []
        with glossary_lock:
            before = path.read_bytes()
            changed = rename_in_glossary(path, old, new)
            if changed:
                glossary_changed(path, by, before)
        return changed

    lore.on_rename = glossary_follows

    def glossary_line(npc: dict) -> str:
        """An NPC as a glossary line: "Name, the first sentence of their summary"."""
        about = re.split(r"(?<=[.!?])\s", " ".join(npc.get("summary", "").split()), maxsplit=1)[0].rstrip(".")
        if re.match(r"(A|An|The) ", about):         # "Thorin, a dwarf smith", as a glossary line reads
            about = about[0].lower() + about[1:]
        return f"{npc['name']}, {about[:140]}" if about else npc["name"]

    @app.get("/api/glossary")
    def glossary_get(request: Request):
        """The glossary for everyone; what the NPC pages name differently is for whoever can change it."""
        if can(request, "glossary"):
            return glossary_view()
        return glossary_view() | {"can_edit": False, "renames": [], "missing": []}

    @app.post("/api/glossary/lines")
    def glossary_add(request: Request, req: GlossaryLine):
        by = require(request, "glossary", "add to the glossary")
        line = " ".join(req.line.split())
        if not line or line.startswith("#"):
            raise HTTPException(422, "write the name, then what it is or how it gets misheard")
        with glossary_lock:
            path = glossary_file()
            glossary_changed(path, by)
            add_line(path, req.section, line)
        return glossary_view()

    @app.put("/api/glossary")
    def glossary_put(request: Request, req: GlossaryText):
        by = require(request, "glossary", "change the glossary")
        with glossary_lock:
            path = glossary_file()
            if req.version != (image_version(path) if path.is_file() else ""):
                raise HTTPException(409, "someone changed the glossary while you were editing it. "
                                         "Copy what you wrote, then open it again")
            glossary_changed(path, by)
            write_glossary(path, req.text)
        return glossary_view()

    @app.post("/api/glossary/renames")
    def glossary_rename(request: Request, req: GlossaryRename):
        by = require(request, "glossary", "rename NPCs to the glossary's spelling")
        change = next((x for x in lore.glossary_names(engine.glossary.current)
                       if x["npc"] == req.npc and x["to"] == req.to), None)
        if change is None:
            raise HTTPException(404, "that NPC is spelled as the glossary spells them already")
        if req.skip:
            with glossary_lock:
                meta = _read_json(glossary_meta)
                meta["skipped"] = [*meta.get("skipped", []), [change["npc"], change["to"]]]
                _write_json(glossary_meta, meta)
            return glossary_view()
        if req.keep == "page":
            changed = glossary_follows(change["to"], change["name"], by)
            if not changed:
                raise HTTPException(422, f"no line of the glossary starts with {change['to']}: change it with Edit as text")
            return glossary_view() | {"glossary_lines": changed}
        lore.rename_to_glossary(change, by)
        if not change["sure"]:             # so `scribe correct` and the search know that spelling too
            with glossary_lock:
                add_spelling(glossary_file(), change["to"], change["name"])
        return _after_change(glossary_view() | {"renamed": change})

    @app.post("/api/glossary/sync")
    def glossary_sync(request: Request):
        """Make the clear differences match: the glossary takes the names people gave on the NPC
        pages, and NPCs found under a misheard name take the glossary's. The rest wait for a person."""
        by = require(request, "glossary", "sync the glossary and the NPC pages")
        into_glossary, onto_pages = [], []
        for x in glossary_view()["renames"]:
            if x["advice"] == "page" and glossary_follows(x["to"], x["name"], by):
                into_glossary.append(x["name"])
            elif x["advice"] == "glossary" and not x["into"]:      # merging two pages is for a person to decide
                lore.rename_to_glossary(x, by)
                onto_pages.append(x["to"])
        view = glossary_view() | {"synced": {"glossary": into_glossary, "pages": onto_pages}}
        return _after_change(view) if onto_pages else view

    @app.post("/api/glossary/npcs")
    def glossary_add_npcs(request: Request, req: GlossaryNpcs):
        """NPCs the glossary doesn't have yet: a line each in the section chosen, and their other spellings."""
        by = require(request, "glossary", "add to the glossary")
        if not req.section.strip() or req.section.strip().lower().startswith("other spellings"):
            raise HTTPException(422, "choose a section for names, not Other spellings")
        found = [_npc(i) for i in dict.fromkeys(req.npcs)]
        if not found:
            raise HTTPException(422, "choose an NPC to add")
        with glossary_lock:
            path = glossary_file()
            before = path.read_bytes() if path.is_file() else b""
            for npc in found:
                add_line(path, req.section, glossary_line(npc))
                for alias in npc.get("aliases", []):
                    add_spelling(path, npc["name"], alias)
            glossary_changed(path, by, before)
        return glossary_view() | {"added": [n["name"] for n in found]}

    def require_reviewer(request: Request) -> None:
        require(request, "review", "accept or decline suggestions")

    @app.get("/api/lore")
    def lore_overview(request: Request):
        changed, order = lore.last_changes("note"), session_order()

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
        return {"notes": [titled(n) | updated(n, changed.get(n["note"])) | described(n.get("seen", []))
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

    # -- tasks given to the players (tasks.py), each emailed to them (mailer.py) ----------

    tasks = Tasks(config.root / "data" / "tasks")

    def task_call(action):
        try:
            return action()
        except KeyError as exc:
            raise HTTPException(404, "no such task") from exc
        except PermissionError as exc:
            raise HTTPException(403, sentence(str(exc))) from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    def task_people() -> dict[str, str]:
        return {u.name.lower(): u.name for u in auth.users.values()}

    def site_address(request: Request | None) -> str:
        """Where the players open the site, for the links in an email: site_url in rag.toml, else the
        address the last task was given from."""
        if config.server.site_url:
            return config.server.site_url.rstrip("/")
        if request is not None:
            state["site"] = str(request.base_url).rstrip("/")
        return state.get("site", "")

    def task_email(task: dict, reminder: bool, site: str) -> tuple[str, str]:
        when = date.fromisoformat(task["due"]).strftime("%A %d %B %Y").replace(" 0", " ") if task.get("due") else ""
        subject = f"Due tomorrow: {task['title']}" if reminder else f"A task for you: {task['title']}"
        lines = [f"A reminder: this task is due tomorrow ({when})." if reminder
                 else f"{task['by'] or 'The DM'} gave you a task on {party}'s lore site.", "", task["title"]]
        lines += ["", task["text"]] if task.get("text") else []
        lines += ["", f"Due: {when}"] if when and not reminder else []
        lines += ["", f"Look at: {site}/#{task['link']}" if site else f"Look at: the site's {task['link']} page"] if task.get("link") else []
        lines += ["", f"Your tasks, to tick it done: {site}/#tasks" if site else "Tick it done on the site's Tasks page."]
        return f"[{party}] {subject}", "\n".join(lines)

    def mail_task(task: dict, names: list[str], site: str, reminder: bool = False) -> None:
        """Email each of `names` about the task, in a thread of its own (Gmail can take seconds); how it
        went is kept on the task for whoever gave it."""
        def run():
            subject, body = task_email(task, reminder, site)
            for name in names:
                user = auth.users.get(name.lower())
                if not user or not user.email:
                    result = "no email address"
                else:
                    try:
                        mailer.send(user.email, subject, body, from_name=f"{party} Lore")
                        result = "sent"
                    except MailError as exc:
                        result = str(exc)
                tasks.mailed(task["id"], name, result, reminder=date.today().isoformat() if reminder else "")
        if names:
            threading.Thread(target=run, daemon=True).start()

    def remind_tasks(stop: threading.Event) -> None:
        """Every hour: whoever has a task due tomorrow, not done, gets one reminder."""
        while not stop.wait(60 if not state.get("reminded") else 3600):
            state["reminded"] = True
            due: dict[str, tuple[dict, list[str]]] = {}
            for task, name in tasks.due_tomorrow(date.today()):
                due.setdefault(task["id"], (task, []))[1].append(name)
            for task, names in due.values():
                mail_task(task, names, site_address(None), reminder=True)

    def tasks_view(request: Request) -> dict:
        user, giver = request.state.user, can(request, "tasks")
        me = user.name if user else ""

        def own(t: dict) -> dict:       # a player sees their own reply, not the others'
            done = t.get("done", {})
            return {k: v for k, v in t.items() if k not in ("done", "mailed", "reminded")} | {
                "done": {me: done[me]} if me in done else {}, "others_done": len([n for n in done if n != me])}
        people = [{"name": u.name, "role": u.role, "email": bool(u.email)} for u in auth.users.values()] if giver else []
        return {"mine": [own(t) for t in tasks.mine(me)] if me else [], "given": tasks.all() if giver else [],
                "can_give": giver, "people": people, "me": me, "my_email": user.email if user else "",
                "mail": {"ready": mailer.ready(), "from": mailer.sender if giver else ""}}

    @app.get("/api/tasks")
    def tasks_list(request: Request):
        return tasks_view(request)

    @app.post("/api/tasks")
    def tasks_add(request: Request, req: TaskFields):
        by = require(request, "tasks", "give tasks")
        task = task_call(lambda: tasks.add(req.model_dump(exclude_none=True), by, task_people()))
        mail_task(task, task["to"], site_address(request))
        return tasks_view(request) | {"task": task["id"]}

    @app.put("/api/tasks/{task_id}")
    def tasks_change(request: Request, task_id: str, req: TaskFields):
        by = require(request, "tasks", "change tasks")
        task, new = task_call(lambda: tasks.change(task_id, req.model_dump(exclude_none=True), by, task_people()))
        mail_task(task, new, site_address(request))
        return tasks_view(request)

    @app.delete("/api/tasks/{task_id}")
    def tasks_delete(request: Request, task_id: str):
        by = require(request, "tasks", "delete tasks")
        task_call(lambda: tasks.delete(task_id, by))
        return tasks_view(request)

    @app.post("/api/tasks/{task_id}/email")
    def tasks_email_again(request: Request, task_id: str):
        """Email those who haven't done it again (after they gave an address, say)."""
        require(request, "tasks", "email tasks")
        task = task_call(lambda: tasks.get(task_id))
        mail_task(task, [n for n in task["to"] if n not in task.get("done", {})], site_address(request))
        return tasks_view(request)

    @app.put("/api/tasks/{task_id}/done")
    def tasks_tick(request: Request, task_id: str, req: TaskTick):
        if not request.state.user:
            raise HTTPException(400, "sign in to tick your tasks")
        task_call(lambda: tasks.tick(task_id, request.state.user.name, req.done, req.reply))
        return tasks_view(request)

    @app.put("/api/me/email")
    def my_email(request: Request, req: EmailRequest):
        """A player gives the address their tasks are emailed to (or takes it away)."""
        user = request.state.user
        if not user:
            raise HTTPException(400, "there are no logins on this site, so nobody to email")
        return {"email": set_email(user.name, req.email)}

    @app.put("/api/users/{name}/email")
    def user_email(request: Request, name: str, req: EmailRequest):
        require_admin(request, "change someone's email address")
        return {"name": name, "email": set_email(name, req.email)}

    def set_email(name: str, email: str) -> str:
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        try:
            users[key].email = check_email(email)
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        auth.save(list(users.values()))
        return users[key].email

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

    # -- maps: pictures in data/Maps, with a pin for each place on them ------------

    def maps_view(request: Request, **extra) -> dict:
        maps = []
        for m in lore.maps.all():
            path = lore.maps.dir / m["file"]
            size = lore.maps.size(path)
            maps.append(m | {"url": f"/api/maps/{m['id']}/image?v={image_version(path)}",
                             "w": size[0] if size else None, "h": size[1] if size else None})
        return {"maps": maps, "can_edit": can(request, "maps"), "can_routes": can(request, "routes"),
                "max_mb": config.server.max_upload_mb, "routes": lore.routes.all()} | extra

    def map_call(call):
        try:
            return call()
        except KeyError as exc:
            raise HTTPException(404, "no such map or pin") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    @app.get("/api/maps")
    def maps_list(request: Request):
        return maps_view(request)

    @app.get("/api/maps/{map_id}/image", include_in_schema=False)
    def map_image(request: Request, map_id: str, w: int | None = None, v: str = ""):
        return send_image(request, map_call(lambda: lore.maps.path(map_id)), w, v)

    @app.post("/api/maps")
    def maps_add(request: Request, file: UploadFile = File(...), name: str = Form(""), parent: str = Form("")):
        by = require(request, "maps", "add maps")
        added = map_call(lambda: lore.maps.add(name, *read_upload(file), by, parent))
        return maps_view(request, added=added["id"])

    @app.put("/api/maps/order")
    def maps_arrange(request: Request, req: MapsOrder):
        """The maps' order on the Maps page (and for Previous and Next), with their names."""
        by = require(request, "maps", "change the maps")
        map_call(lambda: lore.maps.arrange([m.model_dump() for m in req.maps], by))
        return maps_view(request)

    @app.put("/api/maps/{map_id}")
    def maps_change(request: Request, map_id: str, req: MapChange):
        by = require(request, "maps", "change the maps")
        map_call(lambda: lore.maps.change(map_id, req.model_dump(exclude_none=True), by))
        return maps_view(request)

    @app.delete("/api/maps/{map_id}")
    def maps_delete(request: Request, map_id: str):
        require(request, "maps", "delete maps")
        map_call(lambda: lore.maps.delete(map_id))
        return maps_view(request, deleted=map_id)

    @app.post("/api/maps/{map_id}/find")
    def maps_find(request: Request, map_id: str):
        """Where the places' names are written on the map, read by the AI: pins to suggest, nothing saved."""
        require(request, "maps", "find the places on the maps")
        llm = engine.story_llm
        try:
            found = lore.maps.read(map_id, llm)
        except KeyError as exc:
            raise HTTPException(404, "no such map") from exc
        except LLMUnavailable as exc:
            raise HTTPException(503, f"The AI can't look at it now: {sentence(str(exc))}") from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(502, sentence(str(exc))) from exc
        return found | {"model": getattr(llm, "last_used", None) or llm.describe()}

    def pin_fields(req: PinRequest, by: str) -> tuple[dict, bool]:
        """The pin's fields, making its place first when it's a new one. True when a place was made."""
        fields = req.model_dump(exclude_none=True, exclude={"new_place"})
        if not (req.new_place or "").strip():
            return fields, False
        before = {p["note"] for p in lore.places()}
        fields["place"] = map_call(lambda: lore.new_place(req.new_place, by))
        fields.pop("map", None)
        return fields, fields["place"] not in before

    @app.post("/api/maps/{map_id}/pins")
    def pins_add(request: Request, map_id: str, req: PinRequest):
        by = require(request, "maps", "pin places on the maps")
        map_call(lambda: lore.maps.get(map_id))        # before making a place for a map that isn't there
        fields, made = pin_fields(req, by)
        pin = map_call(lambda: lore.maps.add_pin(map_id, fields, by))
        view = maps_view(request, pin=pin["id"])
        return _after_change(view) if made else view

    @app.put("/api/maps/{map_id}/pins/{pin_id}")
    def pins_change(request: Request, map_id: str, pin_id: str, req: PinRequest):
        by = require(request, "maps", "move the pins")
        fields, made = pin_fields(req, by)
        map_call(lambda: lore.maps.change_pin(map_id, pin_id, fields, by))
        view = maps_view(request, pin=pin_id)
        return _after_change(view) if made else view

    @app.delete("/api/maps/{map_id}/pins/{pin_id}")
    def pins_delete(request: Request, map_id: str, pin_id: str):
        require(request, "maps", "take pins off the maps")
        map_call(lambda: lore.maps.delete_pin(map_id, pin_id))
        return maps_view(request)

    @app.post("/api/maps/{map_id}/roads")
    def roads_add(request: Request, map_id: str, req: RoadRequest):
        """A road drawn on the map by hand: where it meets a road drawn before, that one forks there."""
        by = require(request, "maps", "draw roads on the maps")
        fields = {"start": req.start.model_dump(exclude_none=True), "end": req.end.model_dump(exclude_none=True),
                  "points": [list(p) for p in req.points]}
        road = map_call(lambda: lore.maps.add_road(map_id, fields, by))
        return maps_view(request, road=road["id"])

    @app.put("/api/maps/{map_id}/roads/{road_id}")
    def roads_change(request: Request, map_id: str, road_id: str, req: RoadChange):
        """A road's bends dragged, added or taken off, or its name or kind; its ends stay."""
        by = require(request, "maps", "change the roads on the maps")
        fields = req.model_dump(exclude_none=True)
        if "points" in fields:
            fields["points"] = [list(p) for p in fields["points"]]
        map_call(lambda: lore.maps.change_road(map_id, road_id, fields, by))
        return maps_view(request, road=road_id)

    @app.post("/api/maps/{map_id}/roads/{road_id}/cut")
    def roads_cut(request: Request, map_id: str, road_id: str, req: RoadCut):
        """Part of a road taken off, between two spots on it; the rest stays."""
        require(request, "maps", "take roads off the maps")
        map_call(lambda: lore.maps.cut_road(map_id, road_id, list(req.start), list(req.end)))
        return maps_view(request)

    @app.delete("/api/maps/{map_id}/roads/{road_id}")
    def roads_delete(request: Request, map_id: str, road_id: str):
        require(request, "maps", "take roads off the maps")
        map_call(lambda: lore.maps.delete_road(map_id, road_id))
        return maps_view(request)

    # -- travel times between places (rag/routes.py) ---------------------------------

    def route_call(call):
        try:
            call()
        except KeyError as exc:
            raise HTTPException(404, "no such route") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return {"routes": lore.routes.all()}       # the chat reads them as they are: nothing to index

    @app.post("/api/routes")
    def routes_add(request: Request, req: RouteFields):
        """How long the trip takes between two places, both ways."""
        by = require(request, "routes", "add travel times")
        return route_call(lambda: lore.routes.add(req.model_dump(by_alias=True, exclude_none=True), by))

    @app.put("/api/routes/{route_id}")
    def routes_change(request: Request, route_id: str, req: RouteFields):
        by = require(request, "routes", "change travel times")
        return route_call(lambda: lore.routes.change(route_id, req.model_dump(by_alias=True, exclude_none=True), by))

    @app.delete("/api/routes/{route_id}")
    def routes_delete(request: Request, route_id: str):
        require(request, "routes", "remove travel times")
        return route_call(lambda: lore.routes.delete(route_id))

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
                       "items": (lore.item_extraction, find_items), "links": (lore.link_extraction, find_links)}[what]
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
                           "links": (lore.link_extraction, plan_link_search)}[what]
        if status.get("running"):
            raise HTTPException(409, f"already finding the {'NPCs' if what == 'npcs' else what} in the sessions")
        plan = planner(lore, req.sessions or None, req.redo)
        calls = sum(len(p["batches"]) - p["start"] for p in plan)
        if not calls or req.dry_run:
            return {"started": False, "sessions": len(plan) if calls else 0, "calls": calls}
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

    # -- the links between things, and the Connections page (rag/links.py) --------------

    def link_call(call):
        try:
            return call()
        except KeyError as exc:
            raise HTTPException(404, "that isn't there any more") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    @app.get("/api/links")
    def links_view(request: Request):
        read = lore.sessions_read("links")
        return lore.links.graph() | {
            "can_edit": can(request, "links"), "removed": len(lore.links.removed()) if can(request, "links") else 0,
            "sessions_read": sum(bool(s["total"]) and s["done"] >= s["total"] for s in read), "sessions_all": len(read),
            "extraction": lore.link_extraction}

    @app.post("/api/links")
    def links_add(request: Request, req: LinkFields):
        by = require(request, "links", "add links")
        link = link_call(lambda: lore.links.add(req.from_, req.to, req.says, by))
        return {"link": link} | links_view(request)

    @app.put("/api/links/{link_id}")
    def links_change(request: Request, link_id: str, req: LinkChange):
        by = require(request, "links", "change links")
        link = link_call(lambda: lore.links.change(link_id, by, req.says, req.kept))
        return {"link": link} | links_view(request)

    @app.delete("/api/links/{link_id}")
    def links_delete(request: Request, link_id: str):
        by = require(request, "links", "take links off")
        link_call(lambda: lore.links.delete(link_id, by))
        return links_view(request)

    @app.get("/api/links/removed")
    def links_removed(request: Request):
        require(request, "links", "see the links taken off")
        return {"removed": lore.links.removed()}

    @app.post("/api/links/removed/{n}")
    def links_allow(request: Request, n: int, req: AllowAgain):
        require(request, "links", "let a link be found again")
        link_call(lambda: lore.links.allow_again(n, req.from_, req.to))
        return {"removed": lore.links.removed()}

    @app.get("/api/links/find")
    def links_find_status():
        return lore.link_extraction

    @app.post("/api/links/find")
    def links_find(request: Request, req: ExtractRequest | None = None):
        require(request, "links", "find the links in the sessions")
        return _start_finding("links", req)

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

    @app.post("/api/chat")
    def chat(request: Request, req: ChatRequest):
        if req.mode not in ("auto", "single", "multi"):
            raise HTTPException(400, "mode must be auto, single or multi")
        if req.scope not in SCOPES:
            raise HTTPException(400, f"scope must be {' or '.join(SCOPES)}")
        if request.state.user:                  # their share of the day's AI calls (usage.py)
            try:
                usage.take(request.state.user.name, can(request, "ask_more"))
            except ShareUsed as exc:
                raise HTTPException(429, str(exc)) from exc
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
