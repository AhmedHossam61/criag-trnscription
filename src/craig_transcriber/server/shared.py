"""
What app.py and the parts of the API (api/) share: the request bodies, and the helpers and
settings that need no app.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field


STATIC = Path(__file__).with_name("static")
EMBLEM_TYPES = (".png", ".svg", ".webp", ".jpg", ".jpeg")
COOKIE = "lore_session"
LOW_DISK = 2 * 1024 ** 3     # the health panel warns below this much free space (a session's recordings are near 1 GB)
STORES = ("data/lore", "data/Maps", "data/knowledge", "data/plans", "data/tasks", "data/rules")   # checked for broken files on the health panel
SAFETY_HEADERS = {           # on every response (safety_headers)
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'",
}
# What the login page itself needs before anyone has signed in.
# what a Library file can be (file_place): each has its folder, which the rest of the site reads
LIBRARY_KINDS = ("book", "session", "character", "lore", "rules")
OPEN_PATHS = {"/login", "/logout", "/forgot", "/forgot/new", "/static/app.css", "/static/greeting.js", "/emblem", "/banner",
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
    strong: bool = False       # the answer by the stronger model ([llm.gemini] strong_models)


class NotesText(BaseModel):
    path: str                                  # a session's notes file, in data/documents/sessions
    text: str = Field(max_length=200_000)


class SessionDelete(BaseModel):
    recordings: list[str] = Field(default_factory=list, max_length=50)   # its recordings' folder names
    notes: list[str] = Field(default_factory=list, max_length=50)        # its notes files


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


class DaysSet(BaseModel):
    days: int | None = Field(None, ge=0, le=365)   # None: as the reading found; 0: only for sessions with no recording


class LineFix(BaseModel):
    key: str                       # the line: "<track>:<chunk>", as the reader has it
    text: str                      # as it was said
    why: str = ""


class LineFixDecision(BaseModel):
    approve: bool


class DayNot(BaseModel):
    at: float | None = None        # the moment, as the page has it: its time in the session
    quote: str = ""                # (one read from the notes has no time: its words)
    what: str = ""
    wrong: bool = True             # False: it is a day-end after all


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
    same_name: str = "ask"                     # a file there by the new name: ask, replace or keep (both)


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


class TaskHold(BaseModel):
    hold: bool = True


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
    draft: bool | None = None        # still being made; false shows it to everyone


class ComicItem(BaseModel):
    """One bubble, box or sound effect on a comic's page. Lengths are in thousandths of the page's width."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    id: str = Field(max_length=20)
    kind: Literal["speech", "thought", "shout", "whisper", "caption", "sound"]
    text: str = Field("", max_length=600)
    x: float = Field(ge=-1000, le=50000)        # its middle
    y: float = Field(ge=-1000, le=50000)
    w: float = Field(ge=0, le=5000)
    h: float = Field(ge=0, le=50000)
    auto: bool = True                           # as big as its words need; false once sized by hand
    tail: tuple[float, float] | None = None     # where its tail points
    tail_set: bool = False                      # pointed by hand: it stays there when the bubble moves
    font: Literal["comic", "hand", "story", "old", "loud"] = "comic"
    size: float = Field(34, ge=8, le=400)
    tilt: float = Field(0, ge=-180, le=180)
    ink: str = Field("#141214", pattern=r"^#[0-9a-fA-F]{6}$")
    fill: str = Field("#f4f0e6", pattern=r"^#[0-9a-fA-F]{6}$")


class ComicWords(BaseModel):
    items: list[ComicItem] = Field(max_length=80)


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
    outcome: str = ""                      # what came of it, once it's done
    category: str = ""                     # what it's about (rag/plan_ideas.CATEGORIES), or unsorted
    guild: bool = False                    # every player sees it (never the DM); else only `share`
    share: list[str] = []


class PlanEditRequest(BaseModel):
    title: str | None = None
    text: str | None = None
    status: str | None = None
    steps: list[dict] | None = None
    outcome: str | None = None
    category: str | None = None
    why: str = ""                          # for the admin, with a change to a guild plan


class IdeasRequest(BaseModel):
    kind: str                              # "guild", or "me": for the asker's character
    goal: str | None = None                # what they ask a plan for; none: ideas from what's open


class IdeaDismiss(BaseModel):
    kind: str
    mode: str = "suggest"                  # or "ask": an idea for a goal they asked
    undo: bool = False


class KnowledgeAnswer(BaseModel):
    do: str                                # confirm, answer, reject, unknown, skip, reopen (rag/knowledge.DOINGS)
    text: str = Field("", max_length=2000)
    choice: int | None = None              # which interpretation, for "confirm"


class KnowledgeEdit(BaseModel):
    fields: dict[str, str] | None = None   # a lore change, as it should read once it's in
    plan: dict | None = None               # a plan's: title, text, category, status, steps
    guild: bool | None = None              # a new plan: the guild's, or only the approver's


class IdeaPost(BaseModel):
    kind: str
    mode: str = "suggest"
    title: str
    text: str = ""
    steps: list[dict] = []
    category: str | None = None            # none: the AI's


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


class OriginsCheck(BaseModel):
    redo: bool = False                        # search the names checked before too
    names: list[str] = Field(default_factory=list)     # only these; none: every name
    dry_run: bool = False                     # only say how many names and calls it would take


class OriginDismiss(BaseModel):
    name: str
    on: bool = True                           # False: the note shows again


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
    model: str = ""                           # "chatterbox": the second model on this PC says it, to compare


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
    The pages link their scripts and app.css with ?v=<version>. Such a link always means
    the same file, so browsers keep it; without one they ask each time. Either way
    an update reaches everyone on their next page load.
    """

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        versioned = b"v=" in scope.get("query_string", b"")
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable" if versioned else "no-cache"
        return response


def assets_version() -> str:
    """Changes whenever the page script (js/), app.css or greeting.js does (checked per page load, so no restart is needed)."""
    files = [STATIC / "app.css", STATIC / "greeting.js", *(STATIC / "js").glob("*.js")]
    return format(max(f.stat().st_mtime_ns for f in files), "x")


def find_emblem(configured: Path | None) -> Path | None:
    """The emblem image, trying the usual extensions when none is given."""
    if configured is None:
        return None
    candidates = [configured] if configured.suffix.lower() in EMBLEM_TYPES else \
        [configured.with_name(configured.name + ext) for ext in EMBLEM_TYPES]
    return next((p for p in candidates if p.is_file()), None)
