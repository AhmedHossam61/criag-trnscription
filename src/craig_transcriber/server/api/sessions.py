"""
Sessions: their recaps, settling their notes, numbering and naming them, and their lines.
"""
from __future__ import annotations

import contextlib
import functools
import io
import json
import math
import re
import shutil
import threading
import time
import traceback
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from ...correction.corrector import rewrite
from ...llm.base import LLMUnavailable
from ...rag.documents import fmt_clock
from ...rag.index import file_hash
from ...rag.lore import (FOUND, plan_day_search, plan_item_search, plan_link_search, plan_npc_search, plan_place_search,
                          reading_hash)
from ...rag.party import image_version
from ...rag.recaps import moved, plan_recaps, previous, retold, split_lines, story_sessions, voiced_text, write_recap
from ...rag.reading import redo_path
from ...rag.rules import plan_extraction, transcript_lines
from ...rag.settle import Settled, find_points, hear, text_hash
from ...sessions import (parse_date, parse_name, parse_number, parse_time, session_date, session_name, session_number,
                         session_time, session_title, set_session_number, update_session)
from ...transcription.filters import normalize_arabic
from ...transcription.outputs import PLAYER_FIXES_FILE
from ...transcription.pipeline import load_done
from ...transcription.speakers import default_speaker_map, is_skipped, load_speaker_map, map_speaker
from ..line_fixes import LineFixes
from ..shared import (ExtractRequest, LineFix, LineFixDecision, NotesText, RecapEdit, SessionDelete, SessionNumberRequest,
                      SessionRequest, SettleAnswer, SettleRequest, safe_name, sentence)
from ..voice_clone import ElevenLabs, VoiceCloneError
from . import Site

EDITABLE = (".txt", ".md", ".markdown")     # notes saved over as they are; the rest become a .txt


def install(app: FastAPI, site: Site) -> None:
    art, can, config, engine, lore = site.art, site.can, site.config, site.engine, site.lore
    make_voice, party, require = site.make_voice, site.party, site.require

    line_fixes = LineFixes(lore.dir)

    # -- "Previously on...": each session's recap, read in the DM's voice (rag/recaps.py) ----
    recaps = lore.recaps
    recap_job: dict = {"running": False, "done": 0, "total": 0, "errors": []}
    voicing: dict[str, dict] = {}          # a recap being read by the DM's voice: {running, error}

    def recap_view(r: dict, sessions: list[dict] | None = None) -> dict:
        key = r["session"]
        heard = recaps.voiced(key, party)
        job = voicing.get(key, {})
        return {k: r.get(k) for k in ("session", "parts", "title", "happened", "stopped", "open", "written",
                                      "edited", "edited_by", "model")} | {
            "audio": f"/api/recaps/{key}/audio?v={image_version(recaps.audio(key))}" if heard else None,
            "voicing": bool(job.get("running")), "voice_error": job.get("error"),
            "recordings_changed": moved(r, sessions if sessions is not None else engine.party.sessions())}

    def recaps_view(request: Request) -> dict:
        sessions = engine.party.sessions()
        # a session nobody recorded can have one too, written from the players' notes (notes-<number>)
        order = {s["key"]: n for n, s in enumerate(story_sessions(lore.reading_sessions()))}
        found = sorted((r for r in recaps.all() if r.get("session") in order), key=lambda r: order[r["session"]])
        return {"recaps": [recap_view(r, sessions) for r in found], "missing": len(plan_recaps(recaps, sessions)),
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
            raise HTTPException(422, "The DM's voice isn't made yet: the DM makes it on their Voices page.")
        here = [a for a in make_voice(["dm"]) if not isinstance(a, ElevenLabs)]
        accounts = [a for a in here if not getattr(a, "choice", "")] or here     # Chatterbox only if it's all there is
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

    # before the undo below, whose {cid} would take "facts" for a comparison's id
    @app.delete("/api/settled/{key}/facts/{fid}")
    def settled_fact_remove(request: Request, key: str, fid: str):
        require(request, "settle", "settle the session notes")
        settle_call(lambda: settled.remove_fact(key, fid))
        return settled_view(request)

    @app.delete("/api/settled/{key}/{cid}/{pid}")
    def settled_undo(request: Request, key: str, cid: str, pid: str):
        require(request, "settle", "settle the session notes")
        settle_call(lambda: settled.undo(key, cid, pid))
        return settled_view(request)

    @app.get("/api/recaps")
    def recaps_list(request: Request):
        return recaps_view(request)

    @app.post("/api/recaps/write")
    def recaps_write(request: Request, session: str = ""):
        """The AI writes the recaps still missing, oldest first, one session after another; `session`: that
        one again (its recordings changed since, and the DM had written over it)."""
        require(request, "recaps", "write the recaps")
        if recap_job["running"]:
            raise HTTPException(409, "already writing the recaps")
        if session:
            todo = [s for s in story_sessions(engine.party.sessions()) if s["key"] == session and s["segments"]]
        else:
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

    @app.put("/api/sessions/{session_id}/number")
    def number_session(request: Request, session_id: str, req: SessionNumberRequest):
        """Admins and the DM number the sessions; the archive renames it at once (the next full re-index embeds it so)."""
        require(request, "sessions", "number the sessions")
        root = config.path(config.sources.transcripts)
        folder = (root / session_id).resolve() if root else None
        if folder is None or folder.parent != root.resolve() or not (folder / "transcript.json").is_file():
            raise HTTPException(404, "no such session")
        try:
            info = set_session_number(folder, parse_number(req.number))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return site._after_change({"session": session_id, "number": session_number(info),
                              "title": session_title(folder, info)})

    def _speaker_names():
        """
        Who a transcript's speaker is, as config/speaker_map.txt calls them now: an old
        transcript can still say "venom6469" or "Vaylor". None for a track the map skips.
        """
        path = default_speaker_map()
        names = load_speaker_map(path) if path else {}

        @functools.cache        # asked for every line of every session, and there are only a few speakers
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
        rulings = {s["id"]: s["rules"] for s in site.rules.sessions()}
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
                lines.append({"start_s": start, "clock": fmt_clock(start), "speaker": who, "text": seg.get("text", ""),
                              "key": _line_key(seg)})
        length = max((float(seg["end_s"]) for seg in session["segments"]), default=0.0)
        return {"session": session_id, "title": session["title"], "at": at, "until": min(at + span, length),
                "length_s": round(length), "lines": lines}

    # -- a line a player says is wrong, and the DM's say on it (line_fixes.py) ---------------------

    def _line_key(seg: dict) -> str | None:
        """What a line is found by when it's corrected: its track and chunk (none for one brought in without)."""
        if seg.get("track_index") is None or seg.get("chunk_id") is None or not seg.get("track_index"):
            return None
        return f"{seg['track_index']}:{seg['chunk_id']}"

    def _fix_view(request: Request, session_id: str) -> dict:
        me = site.who(request)
        return {"fixes": [f for f in line_fixes.of(session_id) if f["status"] == "waiting" or f["by"] == me],
                "can_approve": can(request, "line_fixes")}

    @app.get("/api/fixes")
    def fixes_waiting(request: Request):
        """How many corrections wait in each session, for whoever approves them."""
        if not can(request, "line_fixes"):
            return {"waiting": {}, "can_approve": False}
        waiting: dict[str, int] = {}
        for f in line_fixes.waiting():
            waiting[f["session"]] = waiting.get(f["session"], 0) + 1
        return {"waiting": waiting, "can_approve": True}

    @app.get("/api/sessions/{session_id}/fixes")
    def session_fixes(request: Request, session_id: str):
        return _fix_view(request, session_id)

    @app.post("/api/sessions/{session_id}/fixes")
    def suggest_fix(request: Request, session_id: str, req: LineFix):
        """A player says a line is wrong: what was said instead. It waits for the DM."""
        by = site.who(request) or "someone"
        session = next((s for s in engine.party.sessions() if s["id"] == session_id), None)
        seg = next((x for x in session["segments"] if _line_key(x) == req.key), None) if session else None
        if seg is None:
            raise HTTPException(404, "no such line in that session")
        line = {"session": session_id, "key": req.key, "at": float(seg["start_s"]), "clock": fmt_clock(float(seg["start_s"])),
                "speaker": _speaker_names()(seg.get("speaker", "")) or seg.get("speaker", ""), "text": seg.get("text", "")}
        try:
            line_fixes.suggest(line, req.text, req.why, by)
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return _fix_view(request, session_id)

    @app.post("/api/fixes/{fix_id}")
    def decide_fix(request: Request, fix_id: str, req: LineFixDecision):
        """Approved: written into the transcript (and kept when it's corrected again); or declined."""
        by = require(request, "line_fixes", "approve corrections to the transcripts")
        try:
            fix = line_fixes.decide(fix_id, req.approve, by)
        except KeyError as exc:
            raise HTTPException(404, "no such correction") from exc
        except ValueError as exc:
            raise HTTPException(409, sentence(str(exc))) from exc
        if req.approve:
            _write_fix(fix, by)
        return _fix_view(request, fix["session"])

    def _write_fix(fix: dict, by: str) -> None:
        folder = config.path(config.sources.transcripts) / fix["session"]
        kept = folder / PLAYER_FIXES_FILE
        fixes = json.loads(kept.read_text(encoding="utf-8")) if kept.is_file() else {}
        fixes[fix["key"]] = {"text": fix["text"], "was": fix["was"], "by": fix["by"], "approved_by": by,
                             "when": time.strftime("%Y-%m-%d %H:%M")}
        tmp = kept.with_name(kept.name + ".tmp")
        tmp.write_text(json.dumps(fixes, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(kept)
        jsonl = folder / "segments.jsonl"
        if jsonl.is_file():               # written again from the model's lines, as `scribe correct` writes it
            info = json.loads((folder / "recording.json").read_text(encoding="utf-8")) if (folder / "recording.json").is_file() else {}
            with contextlib.redirect_stdout(io.StringIO()):
                rewrite(folder, list(load_done(jsonl).values()), info)
        else:                             # brought in without them: the line changed where it is
            transcript = folder / "transcript.json"
            data = json.loads(transcript.read_text(encoding="utf-8"))
            for seg in data.get("segments", []):
                if _line_key(seg) == fix["key"]:
                    seg["original_text"] = seg.get("original_text") or seg.get("text", "")
                    seg["text"] = fix["text"]
            tmp = transcript.with_name("transcript.json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(transcript)
        site._reindex_soon()              # the chats search the line as it was said; nobody waits on it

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
        return site._after_change(result) if {"number", "date", "name"} & sent else result | {"indexed": True}

    # -- a session's notes changed by hand, and a session taken off --------------------------

    def notes_file(path: str) -> Path:
        """A session's notes file, from its path as the site shows it."""
        folder = (site.docs_dir / "sessions").resolve() if site.docs_dir else None
        target = (config.root / path).resolve()
        if folder is None or target.parent != folder or not target.is_file():
            raise HTTPException(404, f"{path} isn't a session's notes file")
        return target

    def rel(p: Path) -> str:
        return p.resolve().relative_to(config.root.resolve()).as_posix()

    @app.get("/api/session-notes")
    def notes_text(request: Request, path: str):
        """The words of a session's notes, to change: a text file as it is, another as the site reads it."""
        require(request, "sessions", "change the session notes")
        target = notes_file(path)
        if target.suffix.lower() in EDITABLE:
            return {"path": path, "text": target.read_text(encoding="utf-8-sig", errors="replace"), "as_is": True}
        note = next((n for n in engine.party.session_notes() if n["path"] == path), None)
        return {"path": path, "text": note["text"] if note else "", "as_is": False,
                "becomes": rel(target.with_suffix(".txt"))}

    @app.put("/api/session-notes")
    def notes_change(request: Request, req: NotesText):
        """A session's notes changed. A text file is saved over; a PDF, Word or HTML file can't be, so the words
        become a text file by its name, and the original is kept in data/documents/.deleted."""
        require(request, "sessions", "change the session notes")
        target = notes_file(req.path)
        text = req.text.replace("\r\n", "\n").strip()
        if not text:
            raise HTTPException(422, "The notes are empty: to take them off, delete the session or the file.")
        if target.suffix.lower() in EDITABLE:
            target.write_text(text + "\n", encoding="utf-8")
            saved = target
        else:
            saved = target.with_suffix(".txt")
            if saved.exists():
                raise HTTPException(409, f"There's {saved.name} already: change that one, or delete one of the two first.")
            saved.write_text(text + "\n", encoding="utf-8")
            site.put_aside(target)
            settled.moved(req.path, rel(saved))
        return {"saved": rel(saved), "replaced": "" if saved == target else req.path, **site._reindex()}

    @app.post("/api/sessions/delete")
    def delete_session(request: Request, req: SessionDelete):
        """What was found in a session taken off; the session itself stays, its recordings and notes as they
        are. Its moments go from the NPC, place and item pages and from the links, and a page or link only it
        had, that nobody edited, ranked or starred, with them (as when it's read again); its recap (and the
        DM's reading of it), what was settled from its notes, the rulings found in it and how far each reading
        of it got go too, so reading it again starts over. Nothing is erased: the files go to
        data/.deleted/sessions/<when> <title>, each where it was under there, with the pages and links as they
        were before (pages-before/), to bring back by hand."""
        by = require(request, "delete_sessions", "delete what was found in sessions")
        with reset_turn:
            _not_while_reading("deleting what was found")
            out = _take_off(req, by)
        return {k: v for k, v in out.items() if k not in ("keys", "ids")} | site._reindex()

    # -- a session reset: what was found taken off (as above), then read again from the start ---------
    reset_job: dict = {"running": False, "title": "", "step": "", "done": [], "error": None}
    reset_turn = threading.Lock()        # one reset or delete at a time, from the check to what's taken off
    READ_AGAIN = (("npcs", "the NPCs"), ("places", "the places"), ("items", "the items"), ("links", "the links"),
                  ("days", "the days"), ("rules", "the rulings"), ("recap", "the recap"), ("details", "the details"))

    def _not_while_reading(doing: str) -> None:
        """A reading going on could write into the session while what was found in it is taken off: 409 until it ends."""
        going = [what for what, status in (
            (f"{reset_job.get('title') or 'a session'} is being reset", reset_job),
            ("the NPCs are being found", lore.extraction), ("the places are being found", lore.place_extraction),
            ("the items are being found", lore.item_extraction), ("the links are being found", lore.link_extraction),
            ("the days are being counted", lore.day_extraction), ("the rulings are being found", site.rules.extraction),
            ("the recaps are being written", recap_job)) if status.get("running")]
        if any(c.get("status") == "running" for s in settled.all() for c in s.get("compares", [])):
            going.append("a session's notes are being compared")
        if going:
            raise HTTPException(409, f"Not {doing} while {going[0]}: try again when that's done.")

    def _wait(status: dict) -> None:
        while status.get("running"):
            time.sleep(0.5)

    def _read_again(keys: list[str], ids: list[str], only: list[str] | None = None) -> None:
        """One reading after another (one AI at a time), each for this session alone; a reading someone
        else started is waited for, then this one goes. `only`: these readings (by label), and the recap
        written again though it has one (its lines changed since)."""
        unread: list[str] = []
        try:
            try:              # the chats stop finding what was taken off, even if nothing is read again
                engine.reindex(progress=lambda _msg: None)
            except RuntimeError:   # someone else's re-index: go in after it
                site._reindex_soon()
            for what, label in READ_AGAIN:
                if only is not None and label not in only:
                    continue
                reset_job["step"] = label
                if what == "rules":
                    if not ids or not site.rules.dir:
                        continue
                    _wait(site.rules.extraction)
                    if site._start_rules(ExtractRequest(sessions=ids))["started"]:
                        _wait(site.rules.extraction)
                        if site.rules.extraction.get("error"):
                            raise RuntimeError(f"{label}: {site.rules.extraction['error']}")
                        if site.rules.extraction.get("missed"):
                            unread.append(f"{label}: {site.rules.extraction['missed']}")
                elif what == "recap":
                    todo = plan_recaps(recaps, engine.party.sessions(), only=ids) if ids else []
                    if only is not None:        # told from other lines now: written again
                        todo = [st for st in story_sessions(engine.party.sessions())
                                if set(st["parts"]) & set(ids) and st["segments"]]
                    if not todo:
                        continue
                    _wait(recap_job)
                    recap_job.update(running=True, done=0, total=len(todo), errors=[])
                    _write_recaps(todo)
                    if recap_job["errors"]:          # the writer keeps going past a failure: it isn't done
                        raise RuntimeError(f"{label}: {recap_job['errors'][0]}")
                elif what == "details":
                    plans = [p for st in engine.party.sessions() if st["id"] in ids and (p := lore.details.plan(st))]
                    if not plans:
                        continue
                    roster = "\n".join(x for x in (engine.party.describe(lore.titles()),
                                                   lore.levels.describe(engine.party.characters)) if x)
                    for p in plans:
                        if missed := lore.details.read(engine.story_llm, p, party=party, roster=roster,
                                                       glossary=engine.glossary.current.text):
                            unread.append(f"{label}: part {', '.join(map(str, missed))} of {p['session']['title']} "
                                          "couldn't be read; scribe details read tries it again.")
                else:
                    status = {"npcs": lore.extraction, "places": lore.place_extraction, "items": lore.item_extraction,
                              "links": lore.link_extraction, "days": lore.day_extraction}[what]
                    _wait(status)
                    if site._start_finding(what, ExtractRequest(sessions=keys))["started"]:
                        _wait(status)
                        if status.get("error"):
                            raise RuntimeError(f"{label}: {status['error']}")
                        if status.get("missed"):     # a part the AI's answer couldn't be read for: go on, and say so
                            unread.append(f"{label}: {status['missed']}")
                reset_job["done"].append(label)
            if unread:
                reset_job["error"] = sentence(" ".join(unread))
        except Exception as exc:  # noqa: BLE001 -- shown on the page
            traceback.print_exc()
            reset_job["error"] = str(exc.detail) if isinstance(exc, HTTPException) else sentence(str(exc))
        finally:
            reset_job.update(running=False, step="", finished=time.strftime("%H:%M"))

    @app.post("/api/sessions/reset")
    def reset_session(request: Request, req: SessionDelete):
        """A session read again from the start: what was found in it taken off (kept, as a delete keeps it),
        then its NPCs, places, items, links, days, rulings, recap and details found anew in the background."""
        by = require(request, "reset_sessions", "reset sessions")
        with reset_turn:                     # two presses at once: the second finds the first running
            _not_while_reading("resetting")
            out = _take_off(req, by)
            reset_job.clear()
            reset_job.update(running=True, title=out["deleted"], step="", done=[], error=None,
                             started=time.strftime("%H:%M"))
        threading.Thread(target=_read_again, args=(out["keys"], out["ids"]), daemon=True).start()
        return {k: v for k, v in out.items() if k not in ("keys", "ids")} | {"reset": dict(reset_job)}

    @app.get("/api/sessions/reset")
    def reset_status():
        return reset_job

    # -- what was read from a session before its transcript was corrected (or its notes changed) --------

    hashed: dict[str, tuple[tuple, str]] = {}

    def _hash(path):
        """A file's hash, worked out again only when the file changes."""
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if hashed.get(str(path), (None,))[0] != stamp:
            hashed[str(path)] = (stamp, file_hash(path))
        return hashed[str(path)][1]

    def _stale() -> dict[str, list[str]]:
        """Each session (as it was read: a recording's id, or notes-<n>) with what was read from it as it
        was before: each reading whose lines (or notes) changed since, and a recap written from other lines."""
        out: dict[str, list[str]] = {}
        full = {s["id"]: s for s in lore.reading_sessions()}
        for what, label in READ_AGAIN:
            if what in ("rules", "recap", "details"):
                continue
            for s in lore.sessions_read(what):
                if not s["done"] or not s["sha"] or s["id"] not in full or (s["path"] and not s["path"].is_file()):
                    continue
                if s["sha"] != reading_hash(full[s["id"]], s["path"], _hash):
                    out.setdefault(s["id"], []).append(label)
        if site.rules.dir:
            for s in site.rules.sessions():
                if s["batches_done"] and s["transcript_sha256"] and s["path"].is_file() \
                        and s["transcript_sha256"] != _hash(s["path"]):
                    out.setdefault(s["id"], []).append("the rulings")
        for st in engine.party.sessions():
            if lore.details.stale(st):
                out.setdefault(st["id"], []).append("the details")
        for st in story_sessions(engine.party.sessions()):
            r = recaps.get(st["key"])
            if r and retold(r, st):
                for part in st["parts"]:
                    # one the DM corrected by hand isn't written over: they say so on its page
                    out.setdefault(part, []).append("the recap, corrected by hand" if r.get("edited_by") else "the recap")
        return out

    @app.get("/api/sessions/stale")
    def sessions_stale(request: Request):
        return {"stale": _stale(), "can_read": can(request, "reset_sessions")}

    @app.post("/api/sessions/reread")
    def reread_session(request: Request, req: SessionDelete):
        """Only what was read from the session's older lines, read again: nothing else is taken off (each
        reading puts what it finds in place of its own as it goes)."""
        require(request, "reset_sessions", "read sessions again")
        ids, keys, title = _which(req)
        stale = _stale()
        todo = [label for label in dict.fromkeys(x for k in keys for x in stale.get(k, [])) if "by hand" not in label]
        if not todo:
            raise HTTPException(422, f"Nothing in {title} was read from older lines.")
        with reset_turn:
            _not_while_reading("reading it again")
            reset_job.clear()
            reset_job.update(running=True, title=title, step="", done=[], error=None, started=time.strftime("%H:%M"))
        threading.Thread(target=_read_again, args=(keys, ids, todo), daemon=True).start()
        return {"reread": todo, "reset": dict(reset_job)}

    def _which(req: SessionDelete) -> tuple[list[str], list[str], str]:
        """The session asked for: its recordings' ids, the keys it was read under, and its title."""
        root = config.path(config.sources.transcripts)
        ids = []
        for rid in dict.fromkeys(req.recordings):
            folder = (root / rid).resolve() if root else None
            if folder is None or folder.parent != root.resolve() or not (folder / "transcript.json").is_file():
                raise HTTPException(404, f"no recording {rid}")
            ids.append(folder.name)
        notes = [notes_file(p) for p in dict.fromkeys(req.notes)]       # each one there, or a 404
        if not ids and not notes:
            raise HTTPException(422, "Say which session: its recordings or its notes.")
        by_id = {s["id"]: s for s in engine.party.sessions()}
        number = next((by_id[i]["number"] for i in ids if by_id.get(i, {}).get("number")), None)
        of_notes = [n for n in engine.party.session_notes() if n["path"] in req.notes]
        if number is None:
            number = next((n["number"] for n in of_notes if n["number"]), None)
        title = (f"Session {number}" if number else by_id[ids[0]]["title"] if ids else notes[0].stem)
        # what it was read as: its recordings, or with notes alone notes-<number> (notes-<date>)
        day = next((n["date"] for n in of_notes if n["date"]), "")
        keys = ids or ([f"notes-{number if number is not None else day}"] if number is not None or day else [])
        return ids, keys, title

    @app.post("/api/sessions/reset/cost")
    def reset_cost(request: Request, req: SessionDelete):
        """About how many AI calls a reset of this session takes: each reading of it from the start, and its recap."""
        require(request, "reset_sessions", "reset sessions")
        ids, keys, title = _which(req)
        calls = lambda plan: sum(len(p["todo"]) for p in plan)  # noqa: E731
        each = {what: calls(planner(lore, keys, True)) if keys else 0
                for what, planner in (("npcs", plan_npc_search), ("places", plan_place_search), ("items", plan_item_search),
                                      ("links", plan_link_search), ("days", plan_day_search))}
        each["rules"] = calls(plan_extraction(site.rules, ids, True)) if ids and site.rules.dir else 0
        each["recap"] = 1 if ids else 0                  # one recap for the session, its parts together
        each["details"] = sum(len(p["todo"]) for st in engine.party.sessions() if st["id"] in ids
                              if (p := lore.details.plan(st, redo=True)))
        return {"title": title, "calls": sum(each.values()), "each": each}

    def _take_off(req: SessionDelete, by: str) -> dict:
        ids, keys, title = _which(req)
        aside = config.root / "data" / ".deleted" / "sessions" / safe_name(f"{time.strftime('%Y-%m-%d %H%M%S')} {title}")
        before = aside / "pages-before"
        for folder in ("npcs", "notes"):
            if (lore.dir / folder).is_dir():
                shutil.copytree(lore.dir / folder, before / folder)
        for name in ("links.json", "days.json"):
            if (lore.dir / name).is_file():
                before.mkdir(parents=True, exist_ok=True)
                shutil.copy2(lore.dir / name, before / name)
        pages = {"npcs": len(lore.npcs()), "places": len(lore.places()), "items": len(lore.items())}
        for k in keys:
            lore.forget_session(k)
            lore.forget_places(k, "Place")
            lore.forget_places(k, "Item")
            lore.links.forget_session(k)
            lore.days.forget_session(k)
        gone = {what: n - len(getattr(lore, what)()) for what, n in pages.items()}
        found = [*(p for k in keys for p in (recaps.dir / f"{k}.json", recaps.dir / f"{k}.mp3", settled.dir / f"{k}.json",
                                            lore.details.dir / f"{k}.json",
                                            *(lore.dir / folder / f"{k}.json" for folder in FOUND.values()))),
                 *((site.rules.dir / "sessions" / f"{i}.json") for i in ids if site.rules.dir)]
        found += [redo_path(p) for p in found if p.suffix == ".json"]       # and a reading of it again, under way
        moved = []
        for p in (p for p in found if p.exists()):
            where = rel(p)
            to = aside / where
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), to)
            moved.append(where)
        aside.mkdir(parents=True, exist_ok=True)           # nothing found in it to move: still a record of the delete
        (aside / "deleted.json").write_text(json.dumps({"title": title, "by": by, "when": time.strftime("%Y-%m-%d %H:%M"),
                                                        "sessions": keys, "moved": moved, "pages_gone": gone},
                                                       ensure_ascii=False, indent=1), encoding="utf-8")
        return {"deleted": title, "kept": rel(aside), "moved": moved, "pages_gone": gone, "keys": keys, "ids": ids}

    site.keep(_talked_about=_talked_about, compare_note=compare_note, settled=settled, _speaker_names=_speaker_names)
