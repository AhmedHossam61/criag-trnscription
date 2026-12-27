"""
The Rules page, and the rules the archive keeps itself.

The site has two rules pages:

- Books & house rules: the rulebooks in data/Books, read rule by rule
  (rag/books.py), house-rule files next to them, and house rules added on the
  site.
- From the sessions: rules the LLM found in the transcripts (`scribe rules
  extract`, or the button on the page) and rulings added on the site.

Rules added on the site and rules found in the sessions are JSON files in
data/rules/, indexed like any other file, so the rules chat finds them:

    added.json            rules added on the site, for either page
    sessions/<id>.json    the rules found in one session's transcript
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Callable

from ..files import read_text, swap_in
from ..llm.base import LLMUnavailable
from ..transcription.filters import normalize_arabic
from . import prompts
from .chunking import doc_key
from .config import RagConfig
from .documents import fmt_clock, read_sections, scan_sources
from .index import Index, file_hash, load_sections
from .reading import ask_twice, evidence, missed_note, numbered_lines, parse_clock, plan_reading, redo_path, whole

ADDED = "added.json"
PAGES = ("books", "sessions")
LIMITS = {"title": 140, "text": 3000, "category": 40, "where": 140, "quote": 400, "speaker": 60}
SNIPPET = 220


def _norm(text: str) -> str:
    return normalize_arabic(text).lower()


def _terms(query: str) -> list[str]:
    return [t for t in re.findall(r"\w+", _norm(query)) if len(t) > 1 or t.isdigit()]


def _snippet(text: str, norm: str, terms: list[str]) -> str:
    at = min((norm.find(t) for t in terms if norm.find(t) >= 0), default=0)
    a = max(0, at - 70)
    b = min(len(text), a + SNIPPET)
    return ("…" if a else "") + " ".join(text[a:b].split()) + ("…" if b < len(text) else "")


# Store files that can't be read (a hand edit gone wrong): path -> what's wrong. Each reads as empty, so
# its page shows the rest instead of an error; admins see the list on the health panel, and nothing is
# written over one until it's fixed by hand.
BROKEN: dict[str, str] = {}


class BrokenFile(ValueError):
    pass


def _parse(path: Path) -> dict:
    try:
        data = json.loads(read_text(path))
    except json.JSONDecodeError as exc:
        BROKEN[str(path)] = f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
        return {}
    except UnicodeDecodeError:
        BROKEN[str(path)] = "not UTF-8 text"
        return {}
    BROKEN.pop(str(path), None)
    return data


def _write_json(path: Path, data: dict) -> None:
    if str(path) in BROKEN and path.exists() and not _parse(path) and str(path) in BROKEN:
        raise BrokenFile(f"{path.name} can't be read ({BROKEN[str(path)]}): fix it by hand first, "
                         "so what's in it isn't written over")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    swap_in(tmp, path)


def _read_json(path: Path) -> dict:
    if not path.exists():
        BROKEN.pop(str(path), None)
        return {}
    return _parse(path)


def batches(segments: list[dict], words: int) -> list[list[dict]]:
    """Consecutive transcript lines, about `words` words to a batch: one LLM call each."""
    out: list[list[dict]] = []
    current: list[dict] = []
    count = 0
    for seg in segments:
        n = len(seg.get("text", "").split())
        if current and count + n > words:
            out.append(current)
            current, count = [], 0
        current.append(seg)
        count += n
    if current:
        out.append(current)
    return out


def transcript_lines(segments: list[dict]) -> str:
    return "\n".join(f"[{fmt_clock(float(s['start_s']))}] {s.get('speaker', '')}: {s.get('text', '').strip()}"
                     for s in segments)


class Rules:
    def __init__(self, config: RagConfig, party):
        self.config = config
        self.party = party                       # its session cache serves the transcripts
        self.dir = config.path(config.rules.store)
        self._lock = threading.RLock()
        self._books: dict[str, tuple[str, list[dict]]] = {}   # doc_id -> (sha256, entries)
        self.extraction: dict = {"running": False}

    # -- the rules kept in data/rules ----------------------------------------

    def _files(self) -> list[Path]:
        if self.dir is None:
            return []
        sessions = sorted((self.dir / "sessions").glob("*.json")) if (self.dir / "sessions").is_dir() else []
        return [self.dir / ADDED, *sessions]

    def stored(self) -> list[dict]:
        """Every rule added on the site or found in a session."""
        titles = {s["id"]: s["title"] for s in self.party.sessions()}   # a session renumbered since
        out = []
        with self._lock:
            for path in self._files():
                data = _read_json(path)
                for rule in data.get("rules", []):
                    fresh = {"session_title": titles[rule["session"]]} if rule.get("session") in titles else {}
                    out.append(rule | fresh | {"source": "added" if path.name == ADDED else "session"})
        return out

    def _locate(self, rule_id: str) -> tuple[Path, dict, int]:
        for path in self._files():
            data = _read_json(path)
            for i, rule in enumerate(data.get("rules", [])):
                if rule.get("id") == rule_id:
                    return path, data, i
        raise KeyError(rule_id)

    def _clean(self, fields: dict, base: dict | None = None) -> dict:
        rule = dict(base or {})
        for key in ("title", "text", "category", "where", "quote", "speaker"):
            if key in fields:
                value = str(fields[key] or "").strip()
                rule[key] = (value if key == "text" else " ".join(value.split()))[:LIMITS[key]]
        if "kind" in fields:
            rule["kind"] = fields["kind"] if fields["kind"] in prompts.RULE_KINDS else "house rule"
        if "page" in fields:
            if fields["page"] not in PAGES:
                raise ValueError(f"page must be one of {', '.join(PAGES)}")
            rule["page"] = fields["page"]
        if "session" in fields:
            sessions = {s["id"]: s for s in self.sessions()}
            if fields["session"] and fields["session"] not in sessions:
                raise ValueError(f"no session '{fields['session']}'")
            rule["session"] = fields["session"] or ""
            rule["session_title"] = sessions[fields["session"]]["title"] if fields["session"] else ""
        if "at" in fields:
            at = parse_clock(fields["at"])
            rule["at"], rule["clock"] = (at, fmt_clock(at)) if at is not None else (None, "")
        if not rule.get("text"):
            raise ValueError("a rule needs its text")
        rule.setdefault("title", "")
        return rule

    def add(self, fields: dict, by: str = "") -> dict:
        with self._lock:
            rule = self._clean({"kind": "house rule", "page": "books"} | fields)
            rule |= {"id": "a-" + secrets.token_hex(4), "by": by, "added": time.strftime("%Y-%m-%d")}
            path = self.dir / ADDED
            data = _read_json(path) or {"title": "Rules added on the site", "rules": []}
            data["rules"].append(rule)
            _write_json(path, data)
            return rule

    def update(self, rule_id: str, fields: dict, by: str = "") -> dict:
        with self._lock:
            path, data, i = self._locate(rule_id)
            fields = {k: v for k, v in fields.items() if k != "id"}
            rule = self._clean(fields, data["rules"][i]) | {"edited": True, "edited_by": by}
            data["rules"][i] = rule
            _write_json(path, data)
            return rule

    def delete(self, rule_id: str) -> dict:
        with self._lock:
            path, data, i = self._locate(rule_id)
            rule = data["rules"].pop(i)
            _write_json(path, data)
            return rule

    # -- the sessions --------------------------------------------------------

    def sessions(self) -> list[dict]:
        """Every transcript, with how far finding its rules has got."""
        out = []
        for s in self.party.sessions():
            path = self.config.path(self.config.sources.transcripts) / s["id"] / "transcript.json"
            found = _read_json(self.dir / "sessions" / f"{s['id']}.json") if self.dir else {}
            out.append({
                "id": s["id"], "title": s["title"], "date": s["date"], "lines": len(s["segments"]),
                "words": sum(len(seg.get("text", "").split()) for seg in s["segments"]),
                "path": path,
                "extracted": found.get("extracted"), "model": found.get("model"),
                "rules": len(found.get("rules", [])),
                "batches_done": found.get("batches_done", 0), "batches_total": found.get("batches_total", 0),
                "batch_words": found.get("batch_words"), "transcript_sha256": found.get("transcript_sha256"),
            })
        return out

    def moment(self, session_id: str, at: float, before: float = 45, after: float = 120) -> dict | None:
        """The transcript lines around a moment, for the panel beside a ruling."""
        session = next((s for s in self.party.sessions() if s["id"] == session_id), None)
        if session is None:
            return None
        lines = [{"start_s": float(seg["start_s"]), "clock": fmt_clock(float(seg["start_s"])),
                  "speaker": seg.get("speaker", ""), "text": seg.get("text", "")}
                 for seg in session["segments"] if at - before <= float(seg["start_s"]) <= at + after]
        return {"id": session_id, "title": session["title"], "at": at, "clock": fmt_clock(at), "lines": lines}

    # -- the books -----------------------------------------------------------

    def _rule_docs(self, index: Index) -> list[dict]:
        return [d for d in index.docs.values() if d.get("collection") == "rules" and d["kind"] != "rules"]

    def entries(self, index: Index, doc: dict) -> list[dict]:
        """A book's rules: its sections, with the pieces of one heading on consecutive pages joined."""
        with self._lock:
            hit = self._books.get(doc["path"])
            if hit and hit[0] == doc.get("sha256"):
                return hit[1]
            sections = load_sections(index.dir / "sections", doc["path"])
            if sections is None:       # indexed before the Rules page existed: read it now (slow, once)
                src = next((s for s in scan_sources(self.config) if s.doc_id == doc["path"]), None)
                sections = [{"heading": s.heading, "location": s.location, "text": s.text}
                            for s in read_sections(src)] if src else []
            entries: list[dict] = []
            for s in sections:
                last = entries[-1] if entries else None
                if last and last["heading"] == s["heading"] and s["heading"]:
                    last["text"] += "\n\n" + s["text"]
                    last["last"] = s["location"]
                else:
                    entries.append({"heading": s["heading"], "location": s["location"], "last": s["location"],
                                    "text": s["text"]})
            for n, e in enumerate(entries):
                first, last = e.pop("location"), e.pop("last")
                e["n"] = n
                e["location"] = first if first == last else f"pp. {first[3:]}–{last[3:]}" \
                    if first.startswith("p. ") and last.startswith("p. ") else first
                e["norm"] = _norm(e["heading"] + "\n" + e["text"])
            self._books[doc["path"]] = (doc.get("sha256"), entries)
            return entries

    def books(self, index: Index) -> list[dict]:
        """The rulebooks and house-rule files, indexed or waiting to be."""
        indexed = {d["path"]: d for d in self._rule_docs(index)}
        out = []
        for src in scan_sources(self.config):
            if src.collection != "rules" or src.kind == "rules":
                continue
            doc = indexed.get(src.doc_id)
            info = {"id": doc_key(src.doc_id), "path": src.doc_id, "title": src.title, "kind": src.kind,
                    "house": src.kind != "pdf", "size_mb": round(src.path.stat().st_size / 1e6, 1),
                    "indexed": bool(doc), "passages": doc["passages"] if doc else 0, "entries": 0, "note": ""}
            if doc is None:
                info["note"] = "Not indexed yet: run Re-index to read it."
            elif not doc["passages"]:
                info["note"] = ("No text in this PDF: it is a scan. Run OCR on it first "
                                "(for example: ocrmypdf --skip-text in.pdf out.pdf), then re-index.")
            else:
                info["entries"] = len(self.entries(index, doc))
            out.append(info)
        return sorted(out, key=lambda b: (not b["house"], b["title"].lower()))

    def book(self, index: Index, book_id: str) -> tuple[dict, list[dict]] | None:
        doc = next((d for d in self._rule_docs(index) if doc_key(d["path"]) == book_id), None)
        if doc is None:
            return None
        return doc, self.entries(index, doc)

    # -- search ----------------------------------------------------------------

    def search(self, index: Index, query: str, page: str = "books", limit: int = 60,
               books: set[str] | None = None) -> list[dict]:
        """Rules with every word of the query, best first: a word in the heading counts most.

        books: only these, by their ids ("house" for the rules added on the site); None is all of them.
        """
        terms = _terms(query)
        if not terms:
            return []
        found = []
        for rule in self.stored():
            if rule.get("page", "books") != page or (books and page == "books" and "house" not in books):
                continue
            norm = _norm(" ".join(rule.get(k, "") for k in ("title", "text", "quote", "category", "speaker")))
            if all(t in norm for t in terms):
                score = 4 + sum(t in _norm(rule.get("title", "")) for t in terms) * 3
                found.append((score, {"type": "rule", "rule": rule}))
        if page == "books":
            for doc in self._rule_docs(index):
                if books and doc_key(doc["path"]) not in books:
                    continue
                for e in self.entries(index, doc):
                    if all(t in e["norm"] for t in terms):
                        head = _norm(e["heading"])
                        score = sum(t in head for t in terms) * 3 + sum(e["norm"].count(t) > 2 for t in terms)
                        found.append((score, {"type": "entry", "book": doc_key(doc["path"]), "book_title": doc["title"],
                                              "n": e["n"], "heading": e["heading"], "location": e["location"],
                                              "snippet": _snippet(e["text"], _norm(e["text"]), terms)}))
        found.sort(key=lambda f: -f[0])
        return [f[1] for f in found[:limit]]


# -- finding rules in the sessions ---------------------------------------------

def _rule_from_llm(raw: dict, session: dict, batch: list[dict]) -> dict | None:
    text = " ".join(str(raw.get("rule", "")).split())
    if not text:
        return None
    said = evidence(raw, batch, LIMITS["quote"])       # the time, the speaker and the words are the transcript's
    kind = raw.get("kind") if raw.get("kind") in prompts.RULE_KINDS else "ruling"
    category = raw.get("category") if raw.get("category") in prompts.RULE_CATEGORIES else "Other"
    return {"id": f"s-{secrets.token_hex(4)}", "page": "sessions", "kind": kind,
            "title": " ".join(str(raw.get("title", "")).split())[:LIMITS["title"]],
            "text": text[:LIMITS["text"]], "category": category,
            "session": session["id"], "session_title": session["title"], "at": said["at"], "clock": fmt_clock(said["at"]),
            "speaker": " ".join(str(said["speaker"] or raw.get("speaker", "")).split())[:LIMITS["speaker"]],
            "quote": said["quote"]} | ({} if said["sure"] else {"unsure": True})


def _same(a: dict, b: dict) -> bool:
    key = lambda r: re.sub(r"\W+", " ", r.get("title", "").lower()).strip()
    return key(a) == key(b) and abs((a.get("at") or 0) - (b.get("at") or 0)) < 900


def plan_extraction(rules: Rules, session_ids: list[str] | None = None, redo: bool = False) -> list[dict]:
    """Which sessions need reading, and how many LLM calls each will take."""
    words = rules.config.rules.session_words
    plan = []
    for s in rules.sessions():
        if session_ids and s["id"] not in session_ids:
            continue
        full = next(x for x in rules.party.sessions() if x["id"] == s["id"])
        parts = batches(full["segments"], words)
        path = rules.dir / "sessions" / f"{s['id']}.json"
        sha = file_hash(s["path"])
        # carry on with the parts not read yet, unless the transcript or the batch size changed
        left = plan_reading(_read_json(path), _read_json(redo_path(path)), sha, words, len(parts), redo) if parts else None
        if left:
            plan.append({"session": full, "sha": sha, "batches": parts} | left)
    return plan


def extract_sessions(engine, session_ids: list[str] | None = None, redo: bool = False,
                     progress: Callable[[dict], None] = lambda _: None) -> dict:
    """
    Ask the LLM for the rules in each session that hasn't been read (or has
    changed), a batch of lines per call. Each batch is saved as it's done, so a
    run cut short by the daily quota carries on where it stopped next time.
    Rules someone edited on the site are kept when a session is read again, and
    the ones found before stay until the whole session has been (reading.py).
    """
    rules: Rules = engine.rules
    system = engine._system(prompts.SESSION_RULES_SYSTEM)
    system += "\n\nCategories: " + ", ".join(prompts.RULE_CATEGORIES) + "."
    plan = plan_extraction(rules, session_ids, redo)
    total_calls = sum(len(p["todo"]) for p in plan)
    status = {"sessions": len(plan), "session_n": 0, "calls": total_calls, "calls_done": 0, "found": 0,
              "session": "", "error": None, "missed": ""}
    unread: list[tuple[str, int]] = []
    for p in plan:
        session = p["session"]
        status.update(session_n=status["session_n"] + 1, session=session["title"])
        path = rules.dir / "sessions" / f"{session['id']}.json"
        with rules._lock:
            old = _read_json(path)
        total = len(p["batches"])
        found = old.get("rules", []) if p["start"] and not p["replaces"] else [r for r in old.get("rules", []) if r.get("edited")]
        done, missed, parts = p["start"], set(p["missed"]), dict(p["parts"])

        def take(items: list[dict], batch: list[dict]) -> None:
            for item in items:
                rule = _rule_from_llm(item, session, batch)
                if rule and not any(_same(rule, r) for r in found):
                    found.append(rule)
                    status["found"] += 1

        def save(to: Path, **more) -> None:
            _write_json(to, {
                "title": f"Rules from {session['title']}", "session": session["id"],
                "session_title": session["title"], "date": session["date"],
                "transcript_sha256": p["sha"], "batch_words": engine.config.rules.session_words,
                "batches_done": done, "batches_total": total, "missed": sorted(missed),
                "model": getattr(engine.llm, "last_used", None) or engine.llm.describe() if p["todo"] else old.get("model"),
                "extracted": time.strftime("%Y-%m-%d %H:%M")} | more)

        for b in p["todo"]:
            progress(status | {"batch": b + 1, "batches": total})
            batch = p["batches"][b]
            try:
                items = ask_twice(lambda: engine.llm.complete(system, numbered_lines(batch), schema=prompts.SESSION_RULES_SCHEMA,
                                                              temperature=0.1), "rules")
            except LLMUnavailable as exc:
                status["error"] = f"stopped: no language model could answer ({exc}). Run it again to carry on."
                status["missed"] = missed_note(unread) if unread else ""
                return status
            if items is None:
                missed.add(b)
                unread.append((session["title"], b + 1))
            else:
                missed.discard(b)
                done += 1
            status["calls_done"] += 1
            with rules._lock:
                if p["replaces"]:        # read again: what was found before stays until every part is in
                    if items is not None:
                        parts[str(b)] = items
                    save(redo_path(path), parts=parts)
                else:
                    take(items or [], batch)
                    save(path, rules=found)
        if p["replaces"] and whole(parts, total, p["missed"]):
            with rules._lock:            # what someone edited while it was being read is kept too
                found = [r for r in _read_json(path).get("rules", []) if r.get("edited")]
                for b in sorted(int(b) for b in parts):
                    take(parts[str(b)], p["batches"][b])
                save(path, rules=found)
                redo_path(path).unlink(missing_ok=True)
    status["missed"] = missed_note(unread) if unread else ""
    progress(status | {"batch": 0, "batches": 0})
    return status


def rules_digest(rules: Rules) -> str:
    """Changes whenever a rule is added, edited or deleted: for the page to know when to reload."""
    h = hashlib.sha1()
    for path in rules._files():
        if path.exists():
            st = path.stat()
            h.update(f"{path.name}:{st.st_mtime_ns}:{st.st_size};".encode())
    return h.hexdigest()[:12]
