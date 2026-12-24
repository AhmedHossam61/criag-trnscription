"""
Pictures and voices put up on the site, the voice clone, the lines said as a page opens, and
the sound settings with the chat's answers read aloud.
"""
from __future__ import annotations

import re
import threading
import time

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from ...rag.art import ANYONE, PAGES as ART_PAGES, TYPES as ART_TYPES
from ...rag.party import VIDEO_TYPES, image_version
from ..listen import Listening, Readings, parts, read_with, reading_key, speakable
from ..shared import (ArtChoice, ArtText, CloneRequest, LineChange, ListenRequest, SayRequest, SoundChanges, safe_name,
                      sentence)
from ..voice_clone import ElevenLabs, VoiceCloneError, find_keys, owns
from ..voice_local import LONGEST, LocalVoice, SHORTEST
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _character, art, can, config, dm_art = site._character, site.art, site.can, site.config, site.dm_art
    dm_file, engine, may_change_art, party = site.dm_file, site.engine, site.may_change_art, site.party
    require, send_image, sound, voice_maker = site.require, site.send_image, site.sound, site.voice_maker
    who = site.who

    # -- pictures and voices put up on the site, and the voice clone ----------------
    # A character's: their player, the DM or an admin. The DM's own ("dm"): the DM or an admin.

    local_python = config.path(config.voices.local_python)
    local_voice = (LocalVoice(local_python, config.voices.local_model, art.dir / "_local",
                              steps=config.voices.local_steps, idle=config.voices.local_idle,
                              arabic_model=config.voices.local_arabic_model)
                   if local_python and voice_maker is None else None)
    # The second model on this PC, to compare: it says a phrase only when chosen for it
    chatterbox_python = config.path(config.voices.chatterbox_python) if config.voices.chatterbox_python else None
    chatterbox = (LocalVoice(chatterbox_python, config.voices.chatterbox_model, art.dir / "_local",
                             idle=config.voices.local_idle, label="this PC · Chatterbox", choice="chatterbox",
                             english_only=True, shares=local_voice)
                  if local_voice and chatterbox_python else None)

    def voice_makers(names: list[str]) -> list:
        """
        What can make and speak a voice, in the order to try them: the ElevenLabs keys
        (theirs, everyone's, then the others'), and this PC first or last. Chatterbox
        comes after them all, only for when it's chosen.
        """
        keys = [ElevenLabs(key, config.voices.model, label=label) for label, key in find_keys(names)]
        if local_voice is None or config.voices.local == "off":
            return keys
        chosen = [chatterbox] if chatterbox and chatterbox.ready() else []
        if not local_voice.ready():
            return [*keys, *chosen]
        return ([local_voice, *keys] if config.voices.local == "first" else [*keys, local_voice]) + chosen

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

    def in_turn(accounts: list) -> list:
        """The ones tried in turn: not those that only say a phrase when chosen (unless nothing else can)."""
        return [a for a in accounts if not getattr(a, "choice", "")] or accounts

    def voice_for(o: dict, choice: str = "") -> list:
        accounts = make_voice(o["names"])
        if choice:
            chosen = [a for a in accounts if getattr(a, "choice", "") == choice]
            if not chosen:
                raise HTTPException(422, f"{choice.title()} isn't set up here: whoever runs the site runs "
                                         f"scripts\\setup_{choice}.cmd (free).")
            return chosen
        accounts = in_turn(accounts)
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
        accounts = make_voice(o["names"])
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
            "keys": [a.label for a in in_turn(accounts)], "clone_key": env_name(o),
            "choices": [{"id": a.choice, "label": a.label, "english_only": bool(getattr(a, "english_only", False))}
                        for a in accounts if getattr(a, "choice", "") and a not in in_turn(accounts)],
            "local": {"label": LocalVoice.label, "ready": bool(local_voice and local_voice.ready()),
                      "setup": "scripts\\setup_voice.cmd", "shortest": SHORTEST, "longest": LONGEST},
            "cloning": key in cloning, "max_phrase": config.voices.max_phrase,
            "pages": line_pages(key), "talk": talk(key), "line_types": ART_TYPES["line"]}

    def talk(key: str) -> dict[str, list[str]]:
        """Between `key` and the other characters: who speaks on `key`'s page (and so waits for an
        answer), and whose page answers `key` when they speak there."""
        try:
            others = [c.id for c in engine.party.characters if c.id != key]
        except ValueError:
            others = []
        return {"to_me": [] if key == "dm" else [i for i in [*others, "dm"] if art.has_line(i, f"to:{key}")],
                "answer_me": [i for i in others if art.pick_answer(i, key)]}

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
        accounts = voice_for(o, req.model)
        if any(getattr(a, "english_only", False) for a in accounts) and re.search(r"[\u0600-\u06ff]", text):
            raise HTTPException(422, f"{accounts[0].label} says English only: say a line with Arabic letters "
                                     "with the usual voice.")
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

    @app.get("/api/conversations")
    def conversations(request: Request):
        """
        The Voices page's grid: on each character's page, what each other one (and the DM) says
        there, and what the host answers. With "Hear every conversation", every square and line is
        heard (its words and sound). Without it, a line is heard by those who may change its speaker's
        voice, and an answer by them or whoever it answers; of the rest, only how many there are, and
        squares with neither side theirs are left out: a player sees their own.
        """
        try:
            people = [(c.id, c.name) for c in engine.party.characters]
        except ValueError:
            people = []
        hosts = [i for i, _ in people]
        may = {i: may_change_art(request, i) for i in hosts} | {"dm": can(request, "art")}
        mine = (played(request.state.user) or {}).get("key")
        everyone = can(request, "conversations")

        def shown(owner: str, line: dict, heard: bool, url: str) -> dict:
            if not heard:
                return {"id": line["id"]}
            return {"id": line["id"], "text": line.get("text") or "",
                    "url": f"{url}/{line['id']}?v={image_version(art.path(owner, line))}"}

        cells = []
        for by in [*hosts, "dm"]:
            for on in hosts:
                if by == on or not (everyone or may[by] or may[on]):
                    continue
                answers = art.lines_for(on, f"from:{by}")
                anyone = not answers
                answers = answers or art.lines_for(on, f"from:{ANYONE}")
                own = may[on] or mine == by          # an answer is heard by whoever it answers
                back = (f"/api/art/{on}/items" if may[on] else f"/api/lines/answer/{on}" if mine == by
                        else f"/api/conversations/{on}")
                says = f"/api/art/{by}/items" if may[by] else f"/api/conversations/{by}"
                cells.append({"by": by, "on": on, "anyone": anyone and bool(answers),
                              "says": [shown(by, i, may[by] or everyone, says) for i in art.lines_for(by, f"to:{on}")],
                              "answers": [shown(on, i, own or everyone, back) for i in answers]})
        return {"people": [{"id": i, "name": n} for i, n in people] + [{"id": "dm", "name": "the DM"}],
                "cells": cells, "may": [k for k, v in may.items() if v], "me": mine}

    @app.get("/api/conversations/{owner}/{item_id}", include_in_schema=False)
    def conversation_audio(request: Request, owner: str, item_id: str, v: str = ""):
        """A line in the conversations, for whoever may hear every conversation."""
        require(request, "conversations", "hear the other characters' conversations")
        if owner != "dm":
            _character(owner)
        return send_image(request, art_call(lambda: art.talk_file(owner, item_id)), None, v)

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
                raise HTTPException(422, f"{mine['name']}'s voice isn't made yet: make it on the Voices page "
                                         "(Party menu), or choose a ready-made voice under Sound.")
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

    site.keep(make_voice=make_voice, own_accounts=own_accounts, read_upload=read_upload)
