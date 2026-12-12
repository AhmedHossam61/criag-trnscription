"""
Pictures and voices put up on the site: a character's full-body picture and
the voice that greets their player, and the DM's own (kept under "dm").

    data/art/<who>/art.json    what was put up, which picture and voice are in use, their voice clone
    data/art/<who>/<id>.<ext>  each file, as it came

Nothing in assets/ is touched: until something here is chosen, the picture and
voice there are used, as before, and choosing the original goes back to them.

Every voice put up is a sample for their voice clone (ElevenLabs makes it:
server/voice_clone.py, or this PC: server/voice_local.py), and what the clone
says is kept beside the samples, to hear again, download or greet with.
Deleting puts a file aside; Restore brings it back.

Lines for each page: what a character says when their player opens a page (any
of PAGES), a recording or something their clone said. One is picked at random
each time, never the same twice running; a line switched off stays, to switch on
again. On another character's page they speak to them ("to:thalion"), and that
character answers with one of their lines for them ("from:kael", else
"from:anyone").

A sample can have a mood ("angry", "gentle"). The voice on this PC says each
line from a sample, and takes its mood from it: a line with a mood in square
brackets ("[Quiet anger, firm voice]") is said from the sample whose mood suits
it best, and one without, from the voice's usual sample. A line whose mood
changes ("[Dry] Well... [amused] I trust") is said in parts, each from the sample
in its own mood, and joined.
"""

from __future__ import annotations

import random
import re
import secrets
import threading
import time
from pathlib import Path

from .rules import _read_json, _write_json

# What can be put up: a picture moves if it's a GIF or a video. A phrase is what the clone said.
TYPES = {"picture": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm"),
         "sample": (".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac"),
         "phrase": (".mp3",),
         "line": (".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac")}
WHAT = {"picture": "picture", "sample": "voice sample", "phrase": "phrase", "line": "line"}
# Every page of the site, in the menus' order (js/voice.js lineKey names the page open). Beside these,
# "to:<who>" is said on opening another character's page, and "from:<who>" (or "from:anyone") is
# their answer when <who> comes to theirs: a character, or "dm".
PAGES = {"home": "Home", "chat": "Questions (the chat)", "mine": "Their own page", "companions": "Companions",
         "recaps": "Recaps", "sessions": "Sessions", "comics": "Comics", "comic": "A comic",
         "npcs": "NPCs", "npc": "An NPC's page", "places": "Places", "items": "Items", "maps": "Maps",
         "map": "A map", "connections": "Connections", "rules": "Rules and books", "library": "Library",
         "glossary": "Glossary", "plans": "Plans", "tasks": "Tasks", "suggestions": "Suggestions",
         "art": "Picture and voice", "voice": "Voices", "people": "People (admins)",
         "privileges": "Privileges (admins)"}
ANYONE = "anyone"
MAX_SAMPLES = 25        # the newest ones go to the clone
MAX_MOOD = 60

# Words for much the same mood, so a line's "[Quiet anger, restrained frustration]" finds the sample marked "angry"
MOODS = [set(words.split()) for words in (
    "anger angry angrily furious fury rage raging enraged irritated annoyed frustrated frustration hostile heated "
    "firm stern harsh threatening menacing snarling",
    "cold colder coldly icy chilly detached flat dry dryly drily condescending contempt contemptuous disdain",
    "calm calmly composed controlled measured steady level neutral normal relaxed",
    "gentle gently soft softly softer tender warm warmly kind kindly caring reassuring",
    "sad sadly sorrow sorrowful grief grieving mournful melancholy weary tired regret regretful",
    "happy cheerful joyful excited amused amusement playful bright laughing delighted",
    "afraid scared fearful fear nervous anxious worried trembling panicked",
    "quiet quietly whisper whispering whispered hushed low murmur murmuring",
    "loud shout shouting shouted yelling yell booming",
    "proud confident commanding authoritative regal noble solemn grave serious",
    "curious fascinated intrigued wondering thoughtful pensive",
    "mocking sarcastic sarcasm teasing smug sly wry")]
_PLAIN = {"a", "an", "the", "and", "but", "with", "of", "voice", "tone", "slightly", "very", "bit", "little", "more", "less"}
_TAGS = re.compile(r"\[([^\[\]\n]{1,80})\]")


def looks_like(suffix: str, head: bytes) -> bool:
    """Whether a file starts the way its type does, so a renamed one is caught."""
    frame = len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0      # an MPEG or ADTS audio frame
    riff = head[:4] == b"RIFF"
    return {".png": head.startswith(b"\x89PNG\r\n\x1a\n"), ".gif": head[:6] in (b"GIF87a", b"GIF89a"),
            ".jpg": head.startswith(b"\xff\xd8\xff"), ".jpeg": head.startswith(b"\xff\xd8\xff"),
            ".webp": riff and head[8:12] == b"WEBP", ".wav": riff and head[8:12] == b"WAVE",
            ".mp4": head[4:8] == b"ftyp", ".m4a": head[4:8] == b"ftyp", ".webm": head.startswith(b"\x1a\x45\xdf\xa3"),
            ".ogg": head.startswith(b"OggS"), ".opus": head.startswith(b"OggS"),
            ".mp3": head.startswith(b"ID3") or frame, ".aac": head.startswith(b"ADIF") or frame}[suffix]


def is_page(page: str) -> bool:
    """One of PAGES, or speaking to someone on their page ("to:thalion") or answering them ("from:kael")."""
    return page in PAGES or bool(re.fullmatch(r"(to|from):[a-z0-9_-]{1,64}", page or ""))


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _clean(text: str, limit: int) -> str:
    return str(text or "").strip()[:limit]


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")


def _mood_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", text.lower()) if w not in _PLAIN]


def mood_match(directions: str, mood: str) -> int:
    """How well a sample's mood suits a line's [directions]: the same word counts 2, a word for the same mood 1."""
    marked = set(_mood_words(mood))
    score = 0
    for word in _mood_words(directions):
        if word in marked:
            score += 2
        elif any(word in family and marked & family for family in MOODS):
            score += 1
    return score


def _has_words(item: dict) -> bool:
    """Whether a sample's words are typed in: the voice on this PC needs them."""
    return bool(_TAGS.sub(" ", item.get("text") or "").strip())


class Art:
    def __init__(self, folder: Path):
        self.dir = folder
        self._lock = threading.RLock()

    # -- storage ---------------------------------------------------------------

    def _folder(self, who: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", who):
            raise KeyError(who)
        return self.dir / who

    def _data(self, who: str) -> dict:
        return {"picture": "", "voice": "", "items": [], "clone": None} | _read_json(self._folder(who) / "art.json")

    def _save(self, who: str, data: dict) -> None:
        _write_json(self._folder(who) / "art.json", data)

    @staticmethod
    def _find(data: dict, item_id: str, deleted: bool = False) -> dict:
        item = next((i for i in data["items"] if i["id"] == item_id), None)
        if item is None or bool(item.get("deleted")) != deleted:
            raise KeyError(item_id)
        return item

    def path(self, who: str, item: dict) -> Path:
        return self._folder(who) / item["file"]

    def file(self, who: str, item_id: str) -> Path:
        """An item's file, deleted ones too (to hear before bringing one back)."""
        item = next((i for i in self._data(who)["items"] if i["id"] == item_id), None)
        if item is None or not self.path(who, item).is_file():
            raise KeyError(item_id)
        return self.path(who, item)

    # -- what is shown -----------------------------------------------------------

    def chosen(self, who: str, kind: str) -> Path | None:
        """The picture or voice chosen here; None for the original in assets/."""
        if not (self.dir / who / "art.json").is_file():
            return None
        data = self._data(who)
        try:
            path = self.path(who, self._find(data, data[kind])) if data[kind] else None
        except KeyError:
            return None
        return path if path and path.is_file() else None

    def view(self, who: str) -> dict:
        """Everything put up for them, the newest first, and their clone (whether the samples changed since)."""
        data = self._data(who)
        live = [i for i in data["items"] if not i.get("deleted")]
        of = lambda kind: [i for i in reversed(live) if i["kind"] == kind]   # noqa: E731
        clone = data["clone"]
        if clone:
            used = set(clone["samples"])
            clone = {k: clone.get(k, "") for k in ("made", "by", "verify", "key", "note")} | {
                "samples": len(used), "stale": used != {i["id"] for i in of("sample")[:MAX_SAMPLES]}}
        return {"picture": data["picture"], "voice": data["voice"], "pictures": of("picture"),
                "samples": of("sample"), "phrases": of("phrase"), "lines": of("line"), "clone": clone,
                "deleted": sorted((i for i in data["items"] if i.get("deleted")), key=lambda i: i["deleted"], reverse=True)}

    # -- changing it ---------------------------------------------------------------

    def add(self, who: str, kind: str, name: str, content: bytes, by: str, text: str = "", use: bool = False,
            key: str = "", like: str = "") -> dict:
        """
        A new picture, sample or phrase; `use` shows it (a picture) or greets with
        it (a voice) from now on. `key`: which ElevenLabs key said a phrase, and
        `like`, the sample's mood it was said in (on this PC).
        """
        suffix = Path(name).suffix.lower()
        if suffix not in TYPES[kind]:
            raise ValueError(f"{name or 'that file'}: a {WHAT[kind]} must be {', '.join(TYPES[kind])}")
        if not looks_like(suffix, content[:16]):
            raise ValueError(f"{name} isn't really a {suffix[1:].upper()} file")
        item = {"id": "a-" + secrets.token_hex(4), "kind": kind, "file": "", "name": _clean(name, 150),
                "text": _clean(text, 2000), "by": by, "added": _now()} | ({"key": key} if key else {}) | (
                {"like": like} if like else {})
        item["file"] = item["id"] + suffix
        with self._lock:
            folder = self._folder(who)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / item["file"]).write_bytes(content)
            data = self._data(who)
            data["items"].append(item)
            if use:
                data["picture" if kind == "picture" else "voice"] = item["id"]
            self._save(who, data)
        return item

    def choose(self, who: str, kind: str, item_id: str) -> None:
        """The picture or voice to use: one put up here, or "" for the original."""
        with self._lock:
            data = self._data(who)
            if item_id and (self._find(data, item_id)["kind"] == "picture") != (kind == "picture"):
                raise ValueError(f"that isn't a {kind}")
            data[kind] = item_id
            self._save(who, data)

    def describe(self, who: str, item_id: str, text: str | None = None, mood: str | None = None) -> dict:
        """What a sample says (the clone learns better with it) and its mood: what's None stays as it was."""
        with self._lock:
            data = self._data(who)
            item = self._find(data, item_id)
            if item["kind"] != "sample":
                raise ValueError("only a voice sample's words and mood can change")
            if text is not None:
                item["text"] = _clean(text, 2000)
            if mood is not None:
                item.pop("mood", None)
                if mood.strip():
                    item["mood"] = " ".join(mood.split())[:MAX_MOOD]
            self._save(who, data)
            return item

    # -- lines for each page ---------------------------------------------------------

    def add_line(self, who: str, page: str, name: str, content: bytes, by: str, text: str = "") -> dict:
        """A line said when their player opens `page`: a recording, or what their clone said."""
        if not is_page(page):
            raise ValueError(f"a line is for one of these pages: {', '.join(PAGES.values())}, or another character's")
        item = self.add(who, "line", name, content, by, text=text)
        with self._lock:
            data = self._data(who)
            self._find(data, item["id"])["page"] = page
            self._save(who, data)
        return item | {"page": page}

    def line_from(self, who: str, phrase_id: str, page: str, by: str) -> dict:
        """One of their clone's phrases as a line for that page (a copy: the phrase stays)."""
        phrase = self._find(self._data(who), phrase_id)
        if phrase["kind"] != "phrase":
            raise KeyError(phrase_id)
        return self.add_line(who, page, phrase["file"], self.path(who, phrase).read_bytes(), by, text=phrase.get("text", ""))

    def set_line(self, who: str, item_id: str, on: bool | None = None, page: str | None = None) -> dict:
        with self._lock:
            data = self._data(who)
            item = self._find(data, item_id)
            if item["kind"] != "line":
                raise KeyError(item_id)
            if on is not None:
                item.pop("off", None) if on else item.update(off=True)
            if page is not None:
                if not is_page(page):
                    raise ValueError("no such page")
                item["page"] = page
            self._save(who, data)
            return item

    def lines_for(self, who: str, page: str) -> list[dict]:
        """Their lines for that page that can be said: switched on, not deleted, with their file."""
        return [i for i in self._data(who)["items"] if i["kind"] == "line" and i.get("page") == page
                and not i.get("deleted") and not i.get("off") and self.path(who, i).is_file()]

    def pick_line(self, who: str, page: str, last: str = "") -> dict | None:
        """One of their lines for that page, switched on, at random; not `last` when there's another."""
        lines = self.lines_for(who, page)
        if len(lines) > 1:
            lines = [i for i in lines if i["id"] != last]
        return random.choice(lines) if lines else None

    def has_line(self, who: str, page: str) -> bool:
        return self.pick_line(who, page) is not None

    def pick_answer(self, who: str, visitor: str, last: str = "") -> dict | None:
        """What `who` says back when `visitor` comes to their page: a line for them, else one for anyone."""
        return self.pick_line(who, f"from:{visitor}", last) or self.pick_line(who, f"from:{ANYONE}", last)

    def answer_file(self, who: str, item_id: str, visitor: str) -> Path:
        """The file of an answer `visitor` may hear: one of `who`'s lines for them (or for anyone), nothing else of theirs."""
        item = self._find(self._data(who), item_id)
        if item["kind"] != "line" or item.get("page") not in (f"from:{visitor}", f"from:{ANYONE}"):
            raise KeyError(item_id)
        return self.path(who, item)

    def talk_file(self, who: str, item_id: str) -> Path:
        """The file of one of `who`'s lines in the conversations: said on another character's page, or an
        answer, switched on; nothing else of theirs."""
        item = self._find(self._data(who), item_id)
        if (item["kind"] != "line" or not str(item.get("page", "")).startswith(("to:", "from:"))
                or item.get("deleted") or item.get("off")):
            raise KeyError(item_id)
        return self.path(who, item)

    def delete(self, who: str, item_id: str, by: str) -> dict:
        with self._lock:
            data = self._data(who)
            item = self._find(data, item_id)
            if item_id in (data["picture"], data["voice"]):
                raise ValueError("it's in use: choose another one first")
            item["deleted"], item["deleted_by"] = _now(), by
            self._save(who, data)
            return item

    def restore(self, who: str, item_id: str) -> dict:
        with self._lock:
            data = self._data(who)
            item = self._find(data, item_id, deleted=True)
            item.pop("deleted")
            item.pop("deleted_by", None)
            self._save(who, data)
            return item

    # -- their voice clone -----------------------------------------------------------
    # `accounts` are ElevenLabs keys, and this PC, in the order to try them
    # (server/voice_clone.py, server/voice_local.py). A voice lives in the account
    # that made it: "voices" keeps its id in each account (by the key's
    # fingerprint), and another account learns it from the same samples.

    def _inputs(self, who: str, items: list[dict]) -> tuple[list[Path], list[dict]]:
        """The samples' files, and what each is: its name, the words typed for it (this PC needs them) and its mood."""
        return [self.path(who, i) for i in items], [{"name": i["name"], "text": i.get("text", ""),
                                                     "mood": i.get("mood", "")} for i in items]

    def _speaking(self, data: dict, text: str, chosen: str = "") -> dict | None:
        """
        The sample a line is said from on this PC: the one chosen, else the one whose
        mood suits the line's [directions] best (the newest of equals). None: the
        voice's usual sample.
        """
        if chosen:
            item = self._find(data, chosen)
            if item["kind"] != "sample":
                raise ValueError("that isn't a voice sample")
            return item
        directions = " ".join(m.group(1) for m in _TAGS.finditer(text))
        best, most = None, 0
        for item in data["items"]:          # oldest first: the newest of equals wins
            if item["kind"] == "sample" and not item.get("deleted") and item.get("mood") and _has_words(item):
                score = mood_match(directions, item["mood"]) if directions else 0
                if score and score >= most:
                    best, most = item, score
        return best

    @staticmethod
    def _voices(clone: dict, accounts) -> dict:
        """The voice's id in each account. One made before keys were tried in turn lives in the first key's."""
        if "voices" in clone:
            return dict(clone["voices"])
        return {accounts[0].fingerprint: clone["voice_id"]} if clone.get("voice_id") and accounts else {}

    @staticmethod
    def _first(accounts, call):
        """The first account that does it, and the ones before it that said no (out of credits, say)."""
        skipped = []
        for account in accounts:
            try:
                return call(account), account, skipped
            except Exception as exc:          # VoiceCloneError; others, and refusals not about the account, stop
                if not getattr(exc, "account", False):
                    raise
                skipped.append(f"{account.label}: {exc}")
        if len(skipped) == 1:
            raise ValueError(skipped[0])
        raise ValueError(" ".join(["None of them could do it.", *(_sentence(s) for s in skipped)]) if skipped
                         else "nothing to make the voice with")

    def make_clone(self, who: str, accounts, name: str, by: str, clean: bool = False) -> tuple[dict, list[str]]:
        """
        The first account that can makes their voice from the newest samples. A
        clone made before is let go in every account that has it.
        """
        samples = [i for i in self._data(who)["items"] if i["kind"] == "sample" and not i.get("deleted")][-MAX_SAMPLES:]
        if not samples:
            raise ValueError("put up a voice sample first")
        paths, notes = self._inputs(who, samples)
        made, account, skipped = self._first(accounts, lambda a: a.clone(name, paths, clean=clean, notes=notes))
        with self._lock:
            data = self._data(who)
            old = data["clone"]
            data["clone"] = {"voices": {account.fingerprint: made["voice_id"]}, "samples": [i["id"] for i in samples],
                             "clean": clean, "made": _now(), "by": by, "key": account.label,
                             "note": made.get("note", ""), "verify": bool(made.get("requires_verification"))}
            self._save(who, data)
        before = self._voices(old, accounts) if old else {}
        for a in accounts:
            if (voice_id := before.get(a.fingerprint)) and voice_id != made["voice_id"]:
                a.forget(voice_id)
        return data["clone"], skipped

    def say(self, who: str, accounts, text: str, by: str, name: str, sample: str = "",
            spoken: str = "") -> tuple[dict, list[str]]:
        """
        Their clone says it, in the first account with credits left; kept as a phrase.
        `spoken` is the text as the voice reads it (names written as they sound). On
        this PC it's said from the `sample` chosen, else each part from the one whose mood suits it.
        """
        audio, account, skipped, likes = self.speak(who, accounts, text, name, sample, spoken)
        mood = " then ".join(dict.fromkeys(i.get("mood") or i["name"] for i in likes)) \
            if getattr(account, "per_line", False) else ""
        return self.add(who, "phrase", "phrase.mp3", audio, by, text=text, key=account.label, like=mood), skipped

    def clone_made(self, who: str) -> str:
        """When their voice clone was made ("" without one): a new clone sounds different."""
        return (self._data(who)["clone"] or {}).get("made", "")

    def speak(self, who: str, accounts, text: str, name: str, sample: str = "", spoken: str = ""):
        """
        Their clone says it, as say() does, without keeping it: the audio, the account
        that said it, the ones that couldn't first, and the samples it was said from.
        On this PC each [mood] in it is said from its own sample, unless one was chosen.
        """
        data = self._data(who)
        clone = data["clone"]
        if not clone:
            raise ValueError("make the voice first")
        voices = self._voices(clone, accounts)
        like = self._speaking(data, text, sample)
        heard = lambda item: item and {"path": str(self.path(who, item)), "text": item.get("text", ""),  # noqa: E731
                                       "name": item["name"], "clean": bool(clone.get("clean"))}
        used: list[dict] = []

        def suiting(mood: str) -> dict | None:
            """The sample a part of the line in this mood is said from (None: the usual one)."""
            item = self._speaking(data, f"[{mood}]")
            if item and item not in used:
                used.append(item)
            return heard(item)

        def speak(account):
            if account.fingerprint not in voices:     # this account doesn't know the voice yet: it learns it
                made = [i for i in data["items"] if i["id"] in clone["samples"] and self.path(who, i).is_file()]
                if not made:
                    raise ValueError("the samples it was made from are gone: make it again")
                paths, notes = self._inputs(who, made)
                voices[account.fingerprint] = account.clone(name, paths, clean=clone.get("clean", False),
                                                             notes=notes)["voice_id"]
                self._keep_voices(who, voices)
            if getattr(account, "per_line", False) and not sample:
                used.clear()
                return account.say(voices[account.fingerprint], spoken or text, moods=suiting)
            return account.say(voices[account.fingerprint], spoken or text, sample=heard(like))

        audio, account, skipped = self._first(accounts, speak)
        per_part = getattr(account, "per_line", False) and not sample
        return audio, account, skipped, used if per_part else [like] if like else []

    def _keep_voices(self, who: str, voices: dict) -> None:
        with self._lock:
            data = self._data(who)
            if data["clone"]:
                data["clone"]["voices"] = data["clone"].get("voices", {}) | voices
                data["clone"].pop("voice_id", None)      # now in "voices"
                self._save(who, data)
