"""
The campaign's knowledge manager: what a session brings, what has to be asked about it, and what the
site should record, for people to review (server/api/knowledge.py, the Knowledge page).

1. Reading. The session's own transcript (and notes) in small pieces, each read twice: once for
   everything in it, once more for what the first reading missed. Nothing the site wrote about the
   session (its recap, its details) is read instead. Each finding says how sure it is (fact, belief,
   rumor, theory, speculation), who knows it, and points to a line of the transcript.
2. Sorting. The findings about the same names go to the AI together with the site's records of them,
   the settled facts, and every answer given so far. It gives questions and proposals.
3. The answers. People answer, confirm, reject, mark as unknown or skip. Sorting again reads only the
   groups of findings whose questions were answered, as many rounds as it takes.
4. The review. Each proposal is approved, changed or rejected; what's approved goes in through the
   site's own ways of changing things (Lore.suggest and accept, Settled, Plans), so it has their
   history and undo.

What the AI answers is checked here, not trusted (clean_sort, clean_plans): without a finding or an
answer behind it, it isn't kept; it is never surer than what it rests on; the words of a record are
only replaced when an answer says so, else it becomes a question; a step is done only when something
that happened shows it; a question asked already isn't asked again.

The plans have calls of their own, and everything from them is kept as side "plans": the site shows
that only to who may see the guild's plans, so never to the DM.

    data/knowledge/<session>.json   {session, title, number, parts, told, piece, total, read, again, missed,
                                     groups, todo, questions, proposals, known, dropped, rounds, model}

It's outside data/lore, so the chats and their search never read it.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from pathlib import Path

from ..llm.base import Busy
from . import knowledge_prompts as kp
from . import prompts
from .details import GIVE_UP, patient
from .documents import fmt_clock
from .lore import (CHARACTER_FIELDS, FIELDS, NOTE_FIELDS, NPC_FIELDS, SHORT, TOPICS, _names, _norm, note_pieces, sounds_like,
                   split_aliases)
from .plan_ideas import CATEGORIES
from .reading import Garbled, evidence, numbered_lines, read_list
from .recaps import story_sessions
from .rules import _read_json, _write_json, transcript_lines
from .sharedlock import SharedLock

PIECE = 20_000                  # characters of transcript in one call
NOTE_WORDS = 2500               # words of the session's notes in one call
GROUP, GROUP_CHARS = 28, 14_000 # findings sorted in one call
PLAN_GROUP = 60
RECORD_CHARS, SHEET_CHARS = 5000, 9000
MAX_RECORDS, MAX_OLDER, MAX_FACTS = 25, 30, 40
MAX_QUESTIONS = 8               # from one call
PLAN_KINDS = ("plan", "progress")
SIDES = ("lore", "plans")
DOINGS = ("confirm", "answer", "reject", "unknown", "skip", "reopen")
ANSWERED = ("answered", "confirmed", "rejected", "unknown")
SURE = {c: n for n, c in enumerate(kp.CERTAINTIES)}
LABEL = {"belief": "Believed", "rumor": "Rumor", "theory": "Theory", "speculation": "Speculation"}
SECTIONS = {"characters": "Characters", "lore": "Story & lore", "items": "Items", "plans": "Plans", "growth": "Guild growth",
            "personal": "Personal", "job": "Side jobs", "unsorted": "Unsorted"}
PLAIN_WORDS = set("a an the of to in on at for by with and or is are was were be been did does do has have had it its that this who "
                  "what when where why how he she they his her their from as".split())
ALL = {"party", "the party", "everyone", "all", ""}


class Stale(ValueError):
    """What a proposal changes isn't as it was when it was made."""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _long(value, limit: int) -> str:
    return re.sub(r"\n{3,}", "\n\n", str(value or "").replace("\r\n", "\n")).strip()[:limit]


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _dicts(value) -> list[dict]:
    return [x for x in _list(value) if isinstance(x, dict)]


def _weight(value) -> int:
    digits = re.sub(r"\D", "", str(value))
    return min(3, max(1, int(digits or 1)))


def alike(a: str, b: str) -> bool:
    """Whether two texts say about the same thing, in nearly the same words."""
    x, y = _norm(a), _norm(b)
    if not x or not y:
        return False
    a, b = (set(t.split()) - PLAIN_WORDS for t in (x, y))
    return x == y or bool(a and b) and len(a & b) / len(a | b) >= 0.75


# -- the sessions, in pieces -----------------------------------------------------------

def sessions_to_read(lore) -> list[dict]:
    """The sessions as the table played them, oldest first, with their notes: {key, parts, title, number, sources}."""
    rows = lore.reading_sessions()
    by_id = {s["id"]: s for s in rows}
    out = []
    for g in story_sessions(rows):
        sources = [(p, by_id[p]) for p in g["parts"]]
        if any(s["segments"] or s["notes"] for _, s in sources):
            out.append(g | {"sources": sources})
    return out


def pieces(session: dict) -> list[dict]:
    """What one call each reads: {recording, note, segments}. The notes come first: they spell the names right."""
    out: list[dict] = []
    for recording, s in session["sources"]:
        for part in note_pieces(s["notes"], NOTE_WORDS):
            out.append({"recording": "", "note": part["note"], "segments": [
                {"speaker": "The players' notes", "start_s": 0.0, "text": p} for p in part["text"].split("\n\n") if p.strip()]})
    for recording, s in session["sources"]:
        size, now = 0, None
        for seg in s["segments"]:
            n = len(seg.get("text", "")) + len(seg.get("speaker", "")) + 20
            if now is None or size + n > PIECE:
                now, size = {"recording": recording, "note": "", "segments": []}, 0
                out.append(now)
            now["segments"].append(seg)
            size += n
    return out


def told(session: dict) -> str:
    """The session as it is now, as one hash: a correction, or a note changed, changes it."""
    words = "\n".join(transcript_lines(s["segments"]) + "\n" + "\n".join(n["text"] for n in s["notes"])
                      for _, s in session["sources"])
    return hashlib.sha256(words.encode("utf-8")).hexdigest()


def clean_finding(raw: dict, piece: dict, spelled=lambda name: name) -> dict | None:
    kind = str(raw.get("kind", "")).strip().lower()
    text = _text(raw.get("text"), 3000)
    if kind not in kp.KINDS or not text:
        return None
    said = evidence(raw, piece["segments"], 400)
    sure = str(raw.get("certainty", "")).strip().lower()
    subject = spelled(_text(raw.get("subject"), 100))
    names = [n for x in _list(raw.get("names")) if (n := spelled(_text(x, 80))) and _norm(n) != _norm(subject)]
    return {"kind": kind, "subject": subject or text[:60], "names": list(dict.fromkeys(names))[:20], "text": text,
            "certainty": sure if sure in SURE else "belief", "said_by": _text(raw.get("said_by"), 80),
            "known_by": [k for x in _list(raw.get("known_by")) if (k := _text(x, 60)) and k.lower() not in ALL][:10],
            "unclear": _text(raw.get("unclear"), 300), "weight": _weight(raw.get("weight", "")),
            "recording": piece["recording"], "at": said["at"], "speaker": said["speaker"],
            "clock": "" if piece["note"] else fmt_clock(said["at"]), "note": piece["note"],
            "quote": said["quote"]} | ({} if said["sure"] else {"unsure": True})


# -- what the site has -----------------------------------------------------------------

def records_of(lore) -> list[dict]:
    """Every record a session can add to: {key, kind, target, type, name, names, fields}."""
    party, out = lore.party, []
    for c in party.characters:
        out.append({"kind": "character", "target": c.id, "type": "character", "name": c.name,
                    "names": {_norm(t) for t in c.terms} - {""}, "fields": lore.current("character", c.id)})
    for n in lore.npcs():
        out.append({"kind": "npc", "target": n["id"], "type": "npc", "name": n["name"], "names": _names(n),
                    "fields": {k: n.get(k, "") for k in ("name", "summary", "details")} | {"aliases": ", ".join(n.get("aliases", []))}})
    for n in lore.notes():
        topic = n.get("topic") or "Other"
        out.append({"kind": "note", "target": n["note"], "type": {"Place": "place", "Item": "item"}.get(topic, "lore"), "topic": topic,
                    "name": n.get("title", ""), "names": _names(n), "fields": {k: n.get(k, "") for k in NOTE_FIELDS}})
    for r in out:
        r["key"] = f"{r['kind']}:{r['target']}"
    return out


def find_record(records: list[dict], name: str, kinds: tuple[str, ...] = ("character", "npc", "note")) -> dict | None:
    wanted = _norm(name)
    return next((r for k in kinds for r in records if r["kind"] == k and wanted and wanted in r["names"]), None)


def named_in(records: list[dict], findings: list[dict]) -> list[dict]:
    """The records these findings are about, then those they only mention."""
    first, then = {}, {}
    text = " " + " ".join(_norm(f["text"]) for f in findings) + " "
    for f in findings:
        if r := find_record(records, f["subject"]):
            first[r["key"]] = r
        for n in f["names"]:
            if r := find_record(records, n):
                then[r["key"]] = r
    for r in records:
        if any(len(n) >= 4 and f" {n} " in text for n in r["names"]):
            then[r["key"]] = r
    return list((first | {k: r for k, r in then.items() if k not in first}).values())[:MAX_RECORDS]


def group_findings(findings: list[dict], records: list[dict]) -> list[dict]:
    """The findings about one name together, and as few calls as that takes; the plans' in groups of their own."""
    about: dict[str, list[dict]] = {}
    for f in findings:
        if f["kind"] in PLAN_KINDS:
            continue
        r = find_record(records, f["subject"]) or next((r for n in f["names"] if (r := find_record(records, n))), None)
        about.setdefault(r["key"] if r else _norm(f["subject"]), []).append(f)
    groups: list[list[dict]] = []
    size = 0
    for cluster in about.values():
        length = sum(len(f["text"]) for f in cluster)
        # a name's findings aren't split between two calls when they fit in one
        fresh = not groups or len(groups[-1]) + len(cluster) > GROUP or size + length > GROUP_CHARS
        for f in cluster:
            if fresh or len(groups[-1]) >= GROUP or size + len(f["text"]) > GROUP_CHARS:
                groups.append([])
                size, fresh = 0, False
            groups[-1].append(f)
            size += len(f["text"])
    out = [{"side": "lore", "findings": [f["id"] for f in g]} for g in groups]
    deeds = [f for f in findings if f["kind"] in (*PLAN_KINDS, "deal", "unresolved") or (f["kind"] in ("event", "development") and f["weight"] > 1)]
    for n in range(0, len(deeds), PLAN_GROUP):
        out.append({"side": "plans", "findings": [f["id"] for f in deeds[n:n + PLAN_GROUP]]})
    return [g | {"id": f"g{n}"} for n, g in enumerate(out, 1)]


# -- a proposal and the record it changes ------------------------------------------------

def compose(changes: list[dict], now: dict) -> dict:
    """The fields as they'd be: each text added after what's there, or in place of the exact words it corrects."""
    out: dict[str, str] = {}
    for c in changes:
        field, text = c["field"], c["text"]
        have = out.get(field, now.get(field, "") or "")
        if c.get("old"):
            if c["old"] not in have:
                raise Stale("the words it corrects aren't there any more")
            out[field] = have.replace(c["old"], text, 1)
        elif field == "aliases":
            out[field] = ", ".join(split_aliases(f"{have}, {text}"))
        elif not have:
            out[field] = text
        elif _norm(text) not in _norm(have):
            out[field] = have + (" " if field == "summary" else "\n\n") + text
    return {k: v for k, v in out.items() if v != (now.get(k, "") or "")}


def section_of(p: dict) -> str:
    """Which part of the site it goes to (SECTIONS)."""
    if p["side"] == "plans":
        category = p.get("category", "")
        return {"story": "plans", "growth": "growth", "job": "job", "personal": "personal"}.get(category, "unsorted")
    if p["kind"] in ("character", "npc"):
        return "characters"
    if p["kind"] == "fact":
        return "lore"
    return {"Item": "items", "Person": "characters", "Other": "unsorted"}.get(p.get("topic", ""), "lore")


# -- checking the AI's answers -----------------------------------------------------------

class Batch:
    """What one sorting call was sent, numbered as the AI saw it, to check its answer against."""

    def __init__(self, side: str, group: dict, title: str, findings: list[dict], records: list[dict], every: list[dict],
                 answers: list[dict], opened: list[dict], asked: list[dict], older: list[dict], rejected: list[dict],
                 plans: list[dict] = ()):
        self.side, self.group, self.title = side, group, title
        self.findings, self.records, self.every = findings, records, every
        self.answers, self.opened, self.asked, self.older = answers, opened, asked, older
        self.rejected, self.plans = rejected, list(plans)
        self.dropped: list[str] = []

    def drop(self, why: str) -> None:
        self.dropped.append(why)

    def sources(self, raw: dict) -> tuple[list[dict], list[dict]]:
        """The findings and answers it says it rests on: those that are real."""
        found, answers = [], []
        for ref in _list(raw.get("sources")):
            m = re.fullmatch(r"\s*\[?\s*([AaFf#]?)\s*(\d+)\s*\]?\s*", str(ref))
            if not m:
                continue
            among, into = (self.answers, answers) if m.group(1).lower() == "a" else (self.findings, found)
            n = int(m.group(2))
            # left unknown, or only called wrong: nothing to write down from
            silent = among is self.answers and 1 <= n <= len(among) and not (among[n - 1].get("answer") or {}).get("text")
            if 1 <= n <= len(among) and not silent and among[n - 1] not in into:
                into.append(among[n - 1])
        return found, answers

    @staticmethod
    def pick(ref, letter: str, among: list):
        m = re.fullmatch(rf"\s*\[?\s*{letter}\s*(\d+)\s*\]?\s*", str(ref or ""), re.IGNORECASE)
        return among[int(m.group(1)) - 1] if m and 1 <= int(m.group(1)) <= len(among) else None


def _evidence(findings: list[dict]) -> list[dict]:
    keep = ("kind", "text", "certainty", "said_by", "known_by", "recording", "at", "clock", "note", "speaker", "quote", "unsure")
    return [{k: f[k] for k in keep if k in f} for f in findings]


def _question(b: Batch, *, kind: str, ask: str, why: str, needed: str, reading: str, options: list[str], weight: int,
              found: list[dict], record: dict | None = None, **more) -> dict:
    choices: list[str] = []
    for o in ([reading] if reading else []) + options:
        if o and not any(_norm(o) == _norm(x) for x in choices):
            choices.append(o)
    return {"id": "q-" + secrets.token_hex(4), "side": b.side, "group": b.group["id"], "kind": kind, "ask": ask, "why": why,
            "needed": needed, "reading": reading, "options": choices[:4], "weight": weight, "record": record,
            "sources": [f["id"] for f in found], "evidence": _evidence(found), "status": "open", "answer": None} | more


def clean_questions(b: Batch, raw: list[dict]) -> list[dict]:
    out: list[dict] = []
    for q in raw:
        ask, (found, _) = _text(q.get("ask"), 400), b.sources(q)
        if not ask:
            continue
        if not any(not f.get("unsure") for f in found):
            b.drop("a question nothing in the session leads to")
            continue
        if any(alike(ask, x["ask"]) for x in [*b.asked, *out]):
            b.drop("a question asked already")
            continue
        if b.side == "plans":
            plan = b.pick(q.get("record"), "P", b.plans)
            record = {"kind": "plan", "target": plan["id"], "name": plan["title"]} if plan else None
        else:
            r = b.pick(q.get("record"), "R", b.records)
            record = {k: r[k] for k in ("kind", "target", "name")} if r else None
        kind = q.get("kind") if q.get("kind") in ("gap", "unclear", "unresolved", "conflict") else "unclear"
        out.append(_question(b, kind=kind, ask=ask, why=_text(q.get("why"), 700), needed=_text(q.get("needed"), 400),
                             reading=_text(q.get("reading"), 500), options=[_text(o, 500) for o in _list(q.get("options"))][:4],
                             weight=_weight(q.get("weight", "")), found=found, record=record))
    out.sort(key=lambda q: -q["weight"])
    if len(out) > MAX_QUESTIONS:
        b.drop(f"{len(out) - MAX_QUESTIONS} smaller questions")
    return out[:MAX_QUESTIONS]


def clean_later(b: Batch, raw: list[dict]) -> list[dict]:
    """An older session's open question this one seems to answer: asked, for someone to confirm."""
    out = []
    for x in raw:
        old, answer, (found, _) = b.pick(x.get("question"), "Q", b.older), _text(x.get("answer"), 500), b.sources(x)
        if old is None or not answer or not any(not f.get("unsure") for f in found):
            continue
        ask = f"{old['title']} left this open: “{old['ask']}” Does this session answer it?"
        if any(alike(ask, a["ask"]) for a in b.asked):
            continue
        out.append(_question(b, kind="unresolved", ask=ask, why="It was left open in an earlier session, and this one speaks of it.",
                             needed="Whether this is the answer.", reading=answer, options=[], weight=2, found=found,
                             record=old.get("record"), older={"session": old["session"], "id": old["id"]}))
    return out


def _sureness(raw, found: list[dict], answers: list[dict]) -> str:
    """What the AI says, never surer than the least sure thing it rests on. What people answered is a fact."""
    claimed = str(raw or "").strip().lower()
    claimed = claimed if claimed in SURE else "belief"
    if answers and not found:
        return claimed
    best = min((f["certainty"] for f in found), key=SURE.get, default="fact")
    return claimed if answers else min((claimed, best), key=SURE.get)


def _worded(text: str, certainty: str, known_by: list[str], who: str) -> str:
    """The text saying itself that it isn't a fact, and who knows it: the pages and the chats show only the text."""
    if certainty != "fact" and not re.search(rf"\b{LABEL[certainty][:6].lower()}", text.lower()):
        text = f"{LABEL[certainty]}{f' (from {who})' if who else ''}: {text}"
    if known_by and not all(k.lower() in text.lower() for k in known_by):
        text += (" (Known to the players, not to their characters.)" if any("player" in k.lower() for k in known_by)
                 else f" (Known only to {', '.join(known_by)}.)")
    return text


def clean_sort(b: Batch, data: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """(questions, proposals, known) from a sorting answer about the lore."""
    questions = clean_questions(b, _dicts(data.get("questions"))) + clean_later(b, _dicts(data.get("later")))
    proposals = []
    for raw in _dicts(data.get("proposals")):
        found, answers = b.sources(raw)
        found = [f for f in found if not f.get("unsure")]
        if not found and not answers:
            b.drop("a change nothing in the session leads to")
            continue
        type_, name = str(raw.get("type", "")).strip().lower(), _text(raw.get("name"), 80)
        record = b.pick(raw.get("record"), "R", b.records)
        certainty = _sureness(raw.get("certainty"), found, answers)
        topic = {"place": "Place", "item": "Item"}.get(type_, raw.get("topic") if raw.get("topic") in TOPICS else "Other")
        if type_ == "event" and certainty == "fact" and not record:
            kind, target = "fact", ""
        else:
            if type_ == "event":
                topic = "Event"
            if record is None:      # new, as the AI has it: under any of its names, it may have a page
                record = find_record(b.every, name)
            kind = record["kind"] if record else "npc" if type_ == "npc" else "note"
            target = record["target"] if record else ""
            if record is None and type_ == "character":
                kind = "npc"        # someone not in the roster
        if not name and not record:
            b.drop("a new page without a name")
            continue
        if record:
            name, topic = record["name"], record.get("topic", topic)
        known_by = [k for x in _list(raw.get("known_by")) if (k := _text(x, 60)) and k.lower() not in ALL][:6]
        who = next((f["said_by"] for f in found if f["said_by"]), "")
        allowed = {"character": CHARACTER_FIELDS, "npc": NPC_FIELDS, "note": NOTE_FIELDS, "fact": {"text": ""}}[kind]
        other = {"character": "notes", "npc": "details", "note": "text", "fact": "text"}[kind]
        changes, asks = [], []
        for c in _dicts(raw.get("changes")):
            field, text, old = str(c.get("field", "")), _long(c.get("text"), 4000), str(c.get("old") or "").strip()
            field = field if field in allowed and field not in ("title", "name", "topic") else other
            if not text:
                continue
            if old and target:
                have = record["fields"].get(field, "") or ""
                if old not in have:
                    field = next((k for k, v in record["fields"].items() if k not in ("title", "name", "topic") and old in (v or "")), "")
                if not field:
                    b.drop("a correction to words the record doesn't have")
                    continue
                if not answers:     # the site says one thing and the session another: people choose, not the AI
                    asks.append((field, old, text))
                    continue
            if field != "aliases":
                text = _worded(text, certainty, known_by, who)
            changes.append({"field": field, "text": text[:SHORT.get(field, 4000)], "old": old if target else ""})
        for field, old, text in asks:
            ask = f"Which is right about {name}: “{_text(old, 160)}” or “{_text(text, 160)}”?"
            before = [*b.asked, *questions]
            if found and not any(alike(ask, q["ask"]) or (q.get("old") == old and (q.get("record") or {}).get("target") == target)
                                 for q in before):
                questions.append(_question(
                    b, kind="conflict", ask=ask, needed="Which one is true now, or what really happened.",
                    why=f"The site's page says “{_text(old, 300)}”, and this session says otherwise. Neither is changed until you say.",
                    reading=_text(text, 500), options=[_text(old, 500)], weight=3, found=found,
                    record={"kind": kind, "target": target, "name": name}, old=old))
        if not changes:
            continue
        if kind == "npc" and not target and not any(c["field"] == "summary" for c in changes):
            changes[0] = changes[0] | {"field": "summary"} if changes[0]["field"] != "aliases" else changes[0]
        if target:
            try:
                if not compose(changes, record["fields"]):
                    continue            # the page says it already
            except Stale:
                b.drop("a correction to words the record doesn't have")
                continue
        words = " ".join(c["text"] for c in changes)
        if any(r["kind"] == kind and (r["target"] or _norm(r["name"])) == (target or _norm(name)) and alike(r["words"], words)
               for r in b.rejected):
            b.drop("a change rejected before")
            continue
        near = [r["name"] for r in b.every if not target and kind != "fact" and sounds_like(r["name"], name) >= 0.8][:3]
        p = {"id": "k-" + secrets.token_hex(4), "side": "lore", "group": b.group["id"], "kind": kind, "target": target, "name": name,
             "topic": topic if kind == "note" else "", "changes": changes, "certainty": certainty, "known_by": known_by,
             "why": _text(raw.get("why"), 500), "sources": [f["id"] for f in found], "evidence": _evidence(found),
             "answers": [a["line"] for a in answers], "status": "pending"} | ({"near": near} if near else {})
        proposals.append(p | {"section": section_of(p)})
    known = []
    for k in _dicts(data.get("known")):
        found, _ = b.sources({"sources": [k.get("finding")]})
        if (r := b.pick(k.get("record"), "R", b.records)) and found:
            known.append({"finding": found[0]["id"], "kind": r["kind"], "target": r["target"], "name": r["name"], "group": b.group["id"]})
    return questions, proposals, known


def _happened(found: list[dict]) -> bool:
    """Something done in play, that the transcript shows: not a plan, a hope or a guess."""
    return any(f["certainty"] == "fact" and not f.get("unsure") and f["kind"] not in ("plan", "unresolved") for f in found)


def clean_plans(b: Batch, data: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """(questions, proposals, []) from a sorting answer about the plans."""
    questions = clean_questions(b, _dicts(data.get("questions"))) + clean_later(b, _dicts(data.get("later")))
    proposals = []
    for raw in _dicts(data.get("proposals")):
        found, answers = b.sources(raw)
        found = [f for f in found if not f.get("unsure")]
        if not found and not answers:
            b.drop("a change to the plans nothing in the session leads to")
            continue
        action, plan = raw.get("action"), b.pick(raw.get("plan"), "P", b.plans)
        title, text = _text(raw.get("title"), 120), _long(raw.get("text"), 4000)
        steps = [{"text": t, "who": _text(s.get("who"), 40)} for s in _dicts(raw.get("steps")) if (t := _text(s.get("text"), 300))][:20]
        status, step = str(raw.get("status") or ""), None
        if action == "new" and plan is None:
            plan = next((p for p in b.plans if alike(p["title"], title)), None)
            if plan:                # there is one already: what's new goes to it
                action = "steps" if steps else "note"
        if action == "new":
            if not title:
                continue
            category = raw.get("category") if raw.get("category") in CATEGORIES else ""
            fields = {"title": title, "text": text, "category": category, "steps": steps,
                      "status": "underway" if status == "underway" and _happened(found) else "idea"}
        elif plan is None:
            b.drop("a change to a plan that isn't there")
            continue
        elif action == "done":
            m = re.search(r"(?:\.|^)\s*(\d+)\s*$", str(raw.get("step") or ""))
            step = plan["steps"][int(m.group(1)) - 1] if m and 1 <= int(m.group(1)) <= len(plan["steps"]) else None
            if step is None or step["done"]:
                continue
            if not answers and not _happened(found):
                b.drop("a step called done that was only talked about")
                continue
            fields = {}
        elif action == "steps":
            steps = [s for s in steps if not any(alike(s["text"], x["text"]) for x in plan["steps"])]
            if not steps:
                continue
            fields = {"steps": steps}
        elif action == "status":
            if status not in ("underway", "done", "dropped") or status == plan["status"]:
                continue
            if not answers and (status == "dropped" or not _happened(found)):
                b.drop("a plan's status changed on talk alone")
                continue
            fields = {"status": status}
        elif action == "note" and text:
            fields = {"text": text}
        else:
            continue
        name = plan["title"] if plan else title
        words = " ".join([action, step["id"] if step else "", fields.get("title", ""), fields.get("text", ""), fields.get("status", ""),
                          *(s["text"] for s in fields.get("steps", []))])
        if any(r["target"] == (plan["id"] if plan else "") and alike(r["words"], words) for r in b.rejected):
            b.drop("a change rejected before")
            continue
        p = {"id": "k-" + secrets.token_hex(4), "side": "plans", "group": b.group["id"], "kind": "plan", "action": action,
             "target": plan["id"] if plan else "", "name": name, "category": plan.get("category", "") if plan else fields["category"],
             "fields": fields, "step": {"id": step["id"], "text": step["text"]} if step else None, "words": words,
             # someone's own aim is theirs to keep, unless whoever approves it says it's the guild's
             "guild": fields.get("category") != "personal", "certainty": "fact", "known_by": [], "why": _text(raw.get("why"), 500),
             "sources": [f["id"] for f in found], "evidence": _evidence(found), "answers": [a["line"] for a in answers],
             "status": "pending"}
        proposals.append(p | {"section": section_of(p)})
    return questions, proposals, []


# -- the store ---------------------------------------------------------------------------

def _answer_line(q: dict) -> str | None:
    """A question dealt with, as the next round reads it. None: nothing was said (skipped)."""
    a = q["answer"] or {}
    about = f" (about {q['record']['name']})" if q.get("record") else ""
    said = {"answered": f"they answered: {a.get('text', '')}", "confirmed": f"they confirmed: {a.get('text', '')}",
            "rejected": f"they said this reading is WRONG: “{q['reading']}”" + (f" What is right: {a['text']}" if a.get("text") else ""),
            "unknown": "unknown on purpose: don't ask, and record nothing about it"}.get(q["status"])
    return f"“{q['ask']}”{about} -> {said}" if said else None


class Knowledge:
    def __init__(self, folder: Path):
        self.dir = folder
        # shared with `scribe knowledge`, which may read a session while someone answers on the site
        self.lock = SharedLock(folder / ".lock")

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", key or ""):
            raise KeyError(key)
        return self.dir / f"{key}.json"

    def get(self, key: str) -> dict:
        path = self._path(key)
        return _read_json(path) if path.is_file() else {}

    def all(self) -> list[dict]:
        return [d for p in sorted(self.dir.glob("*.json")) if (d := _read_json(p))] if self.dir.is_dir() else []

    def change(self, key: str, fn):
        """One read, change and write of a session's file, that no other program's comes between."""
        with self.lock:
            data = self.get(key)
            out = fn(data)
            _write_json(self._path(key), data)
            return out

    # -- reading and sorting ----------------------------------------------------------

    def state(self, session: dict) -> str:
        """new, reading (some pieces are left), sorting (some groups are), ready, or changed (its lines, since)."""
        d = self.get(session["key"])
        if not d.get("told"):
            return "new"
        if d["told"] != told(session) or d["piece"] != PIECE:
            return "changed"
        if self._pieces_left(d):
            return "reading"
        return "sorting" if d.get("todo") or not d.get("groups") and self.findings(d) else "ready"

    @staticmethod
    def _pieces_left(d: dict) -> list[int]:
        gone = set(d.get("missed", []))
        return [n for n in range(d.get("total", 0)) if n not in gone and (str(n) not in d["read"] or n not in d["again"])]

    @staticmethod
    def findings(d: dict) -> list[dict]:
        return [f for n in sorted(d.get("read", {}), key=int) for f in d["read"][n]]

    def calls(self, session: dict, state: str | None = None) -> tuple[int, bool]:
        """The AI calls still to make for a session, and whether that's exact (how many groups there'll be isn't known)."""
        state = state or self.state(session)
        d, total = self.get(session["key"]), len(pieces(session))
        if state == "ready":
            return 0, True
        if state == "sorting" and d.get("groups"):
            return len(d["todo"]), True
        if state in ("new", "changed"):
            return 2 * total + total + 1, False
        left = self._pieces_left(d)
        return sum(1 + (str(n) not in d["read"]) for n in left) + total + 1, False

    def begin(self, session: dict, again: bool = False) -> None:
        """The session's file ready to be read: new, or over again when its lines changed (or `again`). What people
        answered, rejected, approved and put in is kept; what was only waiting is worked out anew."""
        def fn(d):
            now = told(session)
            if d.get("told") == now and d.get("piece") == PIECE and not again:
                d.update(title=session["title"], number=session["number"], parts=session["parts"])
                return
            for q in d.get("questions", []):
                q["used"] = True
            d.update(session=session["key"], title=session["title"], number=session["number"], parts=session["parts"], told=now,
                     piece=PIECE, total=len(pieces(session)), read={}, again=[], missed=[], groups=[], todo=[], known=[], dropped=[],
                     questions=[q for q in d.get("questions", []) if q["status"] != "open"],
                     proposals=[p for p in d.get("proposals", []) if p["status"] != "pending" or p.get("edited")],
                     rounds=d.get("rounds", []))
        self.change(session["key"], fn)

    def run(self, llm, session: dict, lore, *, guild_plans=lambda: [], facts=lambda: [], system="", spelled=lambda n: n,
            by: str = "", progress=None, waiting=None) -> dict:
        """
        Read and sort whatever is left of a session (begin() first). Every answer is kept as it comes, so
        LLMUnavailable, which goes through, loses nothing: run it again and it carries on. `system`: who is
        who and the glossary, after the instructions (a function of the instructions). `guild_plans` and
        `facts` are called when they're needed, so they're as they are then.
        """
        key, todo = session["key"], pieces(session)
        say = progress or (lambda *_: None)
        system = system or (lambda text: text)
        busy = 0
        left = self._pieces_left(self.get(key))
        for i, n in enumerate(left):
            say("reading", i + 1, len(left))
            d = self.get(key)
            before = list(dict.fromkeys(f["subject"] for f in d["read"].get(str(n - 1), [])))[-25:]
            lines = numbered_lines(todo[n]["segments"])
            try:
                if str(n) not in d["read"]:
                    self._read(llm, key, n, todo[n], system, kp.read_prompt(session["title"], n + 1, len(todo), lines, before=before),
                               waiting, spelled)
                if n not in self.get(key)["missed"]:
                    first = self.get(key)["read"][str(n)]
                    self._read(llm, key, n, todo[n], system, kp.read_prompt(
                        session["title"], n + 1, len(todo), lines, [f"{f['subject']}: {_text(f['text'], 260)}" for f in first]),
                        waiting, spelled, again=True)
                busy = 0
            except Busy:
                busy += 1
                if busy >= GIVE_UP:
                    raise
        if still := self._pieces_left(self.get(key)):
            raise Busy(f"Google was too busy for {len(still)} of {len(todo)} parts of the session; the rest is kept")
        records = records_of(lore)

        def grouped(d):
            if not d["groups"]:
                d["groups"] = group_findings(self.findings(d), records)
                d["todo"] = [g["id"] for g in d["groups"]]
        self.change(key, grouped)
        plan = self.get(key)["todo"]
        for i, gid in enumerate(plan):
            say("sorting", i + 1, len(plan))
            self._sort(llm, session, gid, lore, guild_plans, facts, system, waiting)

        def done(d):
            d["rounds"].append({"n": len(d["rounds"]) + 1, "when": _now(), "by": by, "model": _model(llm)})
            d["model"] = _model(llm)
        if plan or not self.get(key)["rounds"]:
            self.change(key, done)
        return self.get(key)

    def _read(self, llm, key, n, piece, system, prompt, waiting, spelled, again=False) -> None:
        found = None
        for _ in range(2):              # an answer that can't be read is asked once more
            try:
                found = read_list(patient(llm, system(kp.READ_SYSTEM), prompt, kp.READ_SCHEMA, waiting, 0.2), "findings")
                break
            except Garbled:
                continue

        def fn(d):
            if found is None:
                if again:               # the first reading stands
                    d["again"].append(n)
                else:
                    d["missed"].append(n)
                return
            have = d["read"].setdefault(str(n), [])
            for raw in found:
                f = clean_finding(raw, piece, spelled)
                if f is None or any(_norm(f["text"]) == _norm(x["text"]) for x in have):
                    continue
                have.append({"id": f"{n + 1}.{len(have) + 1}"} | f)
            if again:
                d["again"].append(n)
        self.change(key, fn)

    def _sort(self, llm, session, gid, lore, guild_plans, facts, system, waiting) -> None:
        key = session["key"]
        d = self.get(key)
        group = next(g for g in d["groups"] if g["id"] == gid)
        side, wanted = group["side"], set(group["findings"])
        findings = [f for f in self.findings(d) if f["id"] in wanted]
        every = records_of(lore)
        records = named_in(every, findings) if side == "lore" else []
        plans = [p for p in guild_plans() if p["guild"] and not p.get("deleted") and p["status"] != "dropped"][-30:] if side == "plans" else []
        if side == "plans" and not plans and not any(f["kind"] in PLAN_KINDS for f in findings):
            self.change(key, lambda d: d["todo"].remove(gid))
            return                          # no plan to change, and none spoken of
        mine = [q for q in d["questions"] if q["side"] == side]
        # the other sessions' answers about the same names go too, so nobody is asked twice in the campaign
        names = {n for r in records for n in r["names"]} | {_norm(f["subject"]) for f in findings}
        near = lambda q: side == "plans" or any(len(n) >= 3 and n in _norm(q["ask"] + " " + q["why"]) for n in names)   # noqa: E731
        others = [q | {"session": o["session"], "title": o["title"]} for o in self.all() if o["session"] != key
                  for q in o.get("questions", []) if q["side"] == side and near(q)]
        answers = [q | {"line": line} for q in [*mine, *others] if (line := _answer_line(q))]
        opened = [q for q in mine if q["status"] == "open"]
        order = {s["key"]: n for n, s in enumerate(sessions_to_read(lore))}
        older = [q for q in others if q["status"] in ("open", "skipped") and not q.get("older")
                 and order.get(q["session"], -1) < order.get(key, 0)][-MAX_OLDER:]
        rejected = [p | {"words": p.get("words") or " ".join(c["text"] for c in p["changes"])}
                    for p in d["proposals"] if p["status"] == "rejected" and p["side"] == side]
        b = Batch(side, group, session["title"], findings, records, every, answers, opened,
                  [*mine, *others], older, rejected, plans)
        raw = {}
        prompt = kp.sort_prompt(session["title"], self._sections(b, lore, facts(), d))
        for attempt in range(2):
            try:
                answer = patient(llm, system(kp.PLANS_SYSTEM if side == "plans" else kp.SORT_SYSTEM), prompt,
                                 kp.PLANS_SCHEMA if side == "plans" else kp.SORT_SCHEMA, waiting, 0.2)
                read_list(answer, "proposals")
                raw = json.loads(answer)
                break
            except Garbled:
                if attempt:
                    raise ValueError("the AI's answer couldn't be read, twice: try again, and it carries on from there") from None
        questions, proposals, known = (clean_plans if side == "plans" else clean_sort)(b, raw)
        moot = {q["id"] for x in _list(raw.get("moot")) if (q := b.pick(x, "O", opened))} if answers else set()
        read = {q["id"] for q in answers}

        def fn(d):
            # made from what was known then: this round's take their place, but for one someone changed or decided
            d["proposals"] = [p for p in d["proposals"] if p["group"] != gid or p["status"] != "pending" or p.get("edited")]
            taken = [p for p in d["proposals"] if p["status"] in ("pending", "approved")]
            same = lambda p: any(x["kind"] == p["kind"] and x["target"] == p["target"] and _norm(x["name"]) == _norm(p["name"])   # noqa: E731
                                 and set(x["sources"]) & set(p["sources"]) and x.get("action") == p.get("action")
                                 and x.get("step") == p.get("step") for x in taken)
            d["proposals"] += [p | {"round": len(d["rounds"]) + 1} for p in proposals if not same(p)]
            d["known"] = [k for k in d["known"] if k["group"] != gid] + known
            asked = [q["ask"] for q in d["questions"]]      # someone may have been answering meanwhile
            d["questions"] += [q | {"round": len(d["rounds"]) + 1} for q in questions if not any(alike(q["ask"], a) for a in asked)]
            for q in d["questions"]:
                if q["id"] in moot and q["status"] == "open":
                    q.update(status="settled", answer={"text": "An answer to another question settled it.", "by": "", "date": _now()})
                if q["id"] in read and q["group"] == gid:
                    q["used"] = True
            d["dropped"] += [{"side": side, "why": w} for w in b.dropped]
            if gid in d["todo"]:
                d["todo"].remove(gid)
        self.change(key, fn)

    def _sections(self, b: Batch, lore, facts: list[str], d: dict) -> list[tuple[str, list[str]]]:
        def finding(n, f):
            bits = [f["certainty"] + (f", from {f['said_by']}" if f["said_by"] else "")]
            if f["known_by"]:
                bits.append(f"known by {', '.join(f['known_by'])}")
            if f["unclear"]:
                bits.append(f"UNCLEAR: {f['unclear']}")
            return f"[{n}] ({f['kind']}; {'; '.join(bits)}) {f['subject']}: {f['text']}" + (f" -- said: “{_text(f['quote'], 200)}”" if f["quote"] else "")
        out = [("Findings", [finding(n, f) for n, f in enumerate(b.findings, 1)])]
        if b.side == "plans":
            rows = []
            for n, p in enumerate(b.plans, 1):
                rows.append(f"[P{n}] {p['title']} ({p['status']}; {CATEGORIES.get(p.get('category', ''), 'unsorted')}) {_text(p['text'], 900)}")
                rows += [f"  P{n}.{i} [{'done' if s['done'] else 'to do'}] {_text(s['text'], 300)}{f' ({who})' if (who := s.get('who')) else ''}"
                         for i, s in enumerate(p["steps"], 1)]
            out.append(("The party's plans", rows))
        else:
            rows, sheets = [], 0
            for n, r in enumerate(b.records, 1):
                rows.append(f"[R{n}] {r['type']}: {r['name']}")
                rows += [f"  {k}: {_long(v, RECORD_CHARS)}" for k, v in r["fields"].items() if v and k not in ("name", "title", "topic")]
                c = lore.party.get(r["target"]) if r["kind"] == "character" else None
                if c and sheets < 3 and any(find_record([r], x) for f in b.findings for x in (f["subject"], *f["names"])):
                    text = "\n".join(s["text"] for s in (lore.party.sheet(c) or {}).get("sections", []))
                    if text.strip():
                        rows.append(f"  background, from their sheet (to check against, not to change): {_long(text, SHEET_CHARS)}")
                        sheets += 1
            out.append(("The site's records", rows))
            words = {n for r in b.records for n in r["names"] if len(n) >= 4} | {_norm(f["subject"]) for f in b.findings}
            out.append(("Settled facts", [f"- {t}" for t in facts if any(w and w in _norm(t) for w in words)][-MAX_FACTS:]))
        out.append(("Answers", [f"[A{n}] {q['line']}" for n, q in enumerate(b.answers, 1)]))
        out.append(("Asked already, not answered yet", [f"[O{n}] {q['ask']}" for n, q in enumerate(b.opened, 1)]))
        out.append(("Open questions of earlier sessions", [f"[Q{n}] {q['title']}: {q['ask']}" for n, q in enumerate(b.older, 1)]))
        out.append(("Proposals people rejected (don't make them again)", [f"- {p['name']}: {_text(p['words'], 300)}" for p in b.rejected]))
        kept = [p for p in d["proposals"] if p["side"] == b.side and (p["status"] in ("approved", "applied") or p.get("edited") and p["status"] == "pending")]
        out.append(("Proposals people took already (don't make them again)", [
            f"- {p['name']}: {_text(p.get('words') or ' '.join(c['text'] for c in p['changes']), 300)}" for p in kept]))
        return out

    # -- the answers -----------------------------------------------------------------------

    def answer(self, key: str, question_id: str, do: str, text: str, choice: int | None, by: str, may=lambda q: True) -> dict:
        """Confirm one of the interpretations, answer, reject the AI's reading, mark as unknown, skip, or take that back."""
        if do not in DOINGS:
            raise ValueError(f"a question is dealt with as {', '.join(DOINGS)}")
        text = _text(text, 2000)
        with self.lock:
            def fn(d):
                q = next((q for q in d.get("questions", []) if q["id"] == question_id and may(q)), None)
                if q is None:
                    raise KeyError(question_id)
                if do == "reopen":
                    q.update(status="open", answer=None)
                    q.pop("used", None)
                    return q
                if q["status"] != "open":
                    raise ValueError("it's dealt with already: take that back first")
                said = text
                if do == "confirm":
                    if choice is None or not 0 <= choice < len(q["options"]):
                        raise ValueError("say which of the interpretations is right")
                    said = q["options"][choice] + (f" ({text})" if text else "")
                if do == "answer" and not said:
                    raise ValueError("write the answer first")
                if do == "reject" and not q["reading"]:
                    raise ValueError("the AI gave no interpretation to reject: answer it instead")
                status = {"confirm": "confirmed", "answer": "answered", "reject": "rejected", "unknown": "unknown", "skip": "skipped"}[do]
                q.update(status=status, answer={"text": said if do not in ("unknown", "skip") else "", "by": by, "date": _now()})
                q.pop("used", None)
                return q
            q = self.change(key, fn)
            if (older := q.get("older")) and do in ("confirm", "answer", "reopen"):
                title = self.get(key)["title"]

                def follow(d):          # the earlier session's question is answered by this one
                    for o in d.get("questions", []):
                        if o["id"] != older["id"]:
                            continue
                        if do == "reopen" and o.get("answered_in") == key:
                            o.update(status="open", answer=None)
                            o.pop("answered_in")
                        elif do != "reopen" and o["status"] in ("open", "skipped"):
                            o.update(status="answered", used=True, answered_in=key,
                                     answer={"text": f"{q['answer']['text']} ({title})", "by": by, "date": _now()})
                if self.get(older["session"]):
                    self.change(older["session"], follow)
            return q

    def fresh_answers(self, d: dict, may=lambda q: True) -> list[dict]:
        """The answers no round has read yet: what sorting again is for."""
        return [q for q in d.get("questions", []) if q["status"] in ANSWERED and not q.get("used") and may(q)]

    def sort_again(self, key: str) -> list[str]:
        """The groups whose questions were answered since, to be sorted again. Returns them."""
        def fn(d):
            groups = {q["group"] for q in self.fresh_answers(d)}
            have = [g["id"] for g in d["groups"] if g["id"] in groups or g["id"] in d["todo"]]
            if groups and not have:     # the groups went when the session was read again
                for q in d["questions"]:
                    q["used"] = q.get("used") or q["status"] in ANSWERED
            d["todo"] = have
            return have
        return self.change(key, fn)

    # -- the review --------------------------------------------------------------------------

    @staticmethod
    def held_by(d: dict, p: dict) -> list[str]:
        """The open questions a waiting proposal rests on the same moments as: it can't go in before they're dealt with."""
        return [q["id"] for q in d.get("questions", []) if q["status"] == "open" and q["side"] == p["side"]
                and q["group"] == p["group"] and set(q["sources"]) & set(p["sources"])] if p["status"] in ("pending", "approved") else []

    @staticmethod
    def as_it_goes_in(lore, p: dict, records: list[dict]) -> dict:
        """A lore proposal against the site as it is now: {target, before, after, stale}. Something new whose name got a
        page meanwhile (another proposal's, or someone's) goes to that page."""
        if p["kind"] == "fact":
            text = (p.get("edited") or {}).get("text") or " ".join(c["text"] for c in p["changes"])
            return {"kind": "fact", "target": "", "before": {}, "after": {"text": text}, "stale": ""}
        record = (next((r for r in records if r["key"] == f"{p['kind']}:{p['target']}"), None) if p["target"]
                  else find_record(records, p["name"]))
        if p["target"] and record is None:
            return {"kind": p["kind"], "target": p["target"], "before": {}, "after": {}, "stale": "Its page isn't on the site any more."}
        kind, now = (record["kind"], record["fields"]) if record else (p["kind"], {})
        edited, stale = p.get("edited"), ""
        if edited and (record is None) == (not edited.get("was")):
            if any((now.get(k, "") or "") != v for k, v in (edited.get("was") or {}).items()):
                stale = "The page changed since you changed this. Change it again, starting from the page as it is now."
            after = {k: v for k, v in edited["fields"].items() if v != (now.get(k, "") or "")}
        else:
            changes = p["changes"]
            if edited and not p["target"]:      # written for a new page, and there is one now: added to it
                changes = [{"field": k, "text": v, "old": ""} for k, v in edited["fields"].items()
                           if v and k not in ("name", "title", "topic")]
            if record and kind != p["kind"]:
                other = {"character": "notes", "npc": "details", "note": "text"}[kind]
                changes = [c | {"field": other} for c in changes if c["field"] != "aliases"]
            elif record and not p["target"] and kind == "npc" and now.get("summary"):
                changes = [c | {"field": "details"} if c["field"] == "summary" else c for c in changes]
            try:
                after = compose(changes, now)
            except Stale:
                after, stale = {}, "The words it corrects aren't on the page any more. Reject it, or change it by hand."
        if record is None:
            after = ({"name": p["name"]} if kind == "npc" else {"title": p["name"], "topic": p["topic"] or "Other"}) | after
        return {"kind": kind, "target": record["target"] if record else "", "before": {k: now.get(k, "") or "" for k in after} if record else {},
                "after": after, "stale": stale}

    def proposal(self, d: dict, proposal_id: str, may=lambda p: True) -> dict:
        p = next((p for p in d.get("proposals", []) if p["id"] == proposal_id and may(p)), None)
        if p is None:
            raise KeyError(proposal_id)
        return p

    def decide(self, key: str, proposal_id: str, decision: str, by: str, may=lambda p: True) -> dict:
        """approve, reject, or reopen (waiting again). Nothing goes in yet."""
        def fn(d):
            p = self.proposal(d, proposal_id, may)
            if p["status"] == "applied":
                raise ValueError("it's in already: undo it on its page")
            if decision == "approve" and self.held_by(d, p):
                raise ValueError("a question about it is still open: answer it, mark it as unknown or skip it first")
            p.update(status={"approve": "approved", "reject": "rejected", "reopen": "pending"}[decision], decided_by=by, decided=_now())
            p.pop("error", None)
            return p
        return self.change(key, fn)


def _model(llm) -> str:
    return re.sub(r"\s*\(.*\)$", "", getattr(llm, "last_used", None) or llm.describe())


def glossary_speller(glossary):
    """A name as the glossary spells it, when it lists that spelling."""
    listed = {_norm(v): g[0] for g in glossary.spellings for v in g[1:]}
    return lambda name: listed.get(_norm(name), name)


def system_for(config, lore, glossary) -> tuple:
    """run()'s `system` and `spelled`: the party, who is who, the levels and the glossary."""
    party = lore.party
    roster = "\n".join(x for x in (party.describe(lore.titles()), lore.levels.describe(party.characters)) if x)
    return (lambda text: prompts.for_party(text, config.party.name, roster, glossary.text)), glossary_speller(glossary)


def next_sessions(knowledge: Knowledge, sessions: list[dict]) -> list[dict]:
    """What `scribe update` reads: the sessions left unfinished, and those after the last one read (the newest
    alone when none was), never the whole campaign unasked."""
    states = [knowledge.state(s) for s in sessions]
    last = max((n for n, s in enumerate(states) if s != "new"), default=len(sessions) - 2)
    return [s for n, (s, state) in enumerate(zip(sessions, states)) if state in ("reading", "sorting") or (state == "new" and n > last)]


__all__ = ["FIELDS", "Knowledge", "SECTIONS", "SIDES", "Stale", "alike", "compose", "next_sessions", "records_of", "section_of",
           "sessions_to_read", "system_for"]
