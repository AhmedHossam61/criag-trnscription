"""
The chat's answers read aloud: the Listen button under an answer. ElevenLabs reads
it with the player's own key (ELEVEN_API_KEY_<their character>, or _<their name>),
so it spends their own monthly characters and nobody else's, in the voice they
choose under Sound: one of their account's ready-made voices, or their character's
clone (which their account first learns from the samples: a paid plan).

What is read leaves out the citation marks, the markdown and links, and says names
the way the glossary's "sounds like" does. A long answer is read in parts, the
first one short so it starts soon. Each part is kept in data/.cache/readings by
what was read and in which voice, so hearing it again costs nothing.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from pathlib import Path

FIRST_PART = 400        # characters: the first part is short, so the reading starts soon
PART = 2000             # the others at most this (eleven_v3 takes 3,000 at a time)
KEEP = 400              # readings kept; the ones not heard for longest go first

_CITE = re.compile(r"\s*\[\d+(?:\s*[,،]\s*\d+)*\]")
_LINK = re.compile(r"\[([^\]]+)\]\(https?://[^\s)]+\)")
_URL = re.compile(r"https?://\S+")
_ITEM = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+)(.*)$")
_END = re.compile(r"[.!?:;…؟,،]$")


def _clean(text: str) -> str:
    text = _CITE.sub("", _URL.sub("", _LINK.sub(r"\1", text)))
    return " ".join(re.sub(r"[*`~]+", "", text).split())


def speakable(answer: str) -> str:
    """
    The answer as it's read: paragraphs, headings and list items each end like a
    sentence, without citation marks, markdown, links or code.
    """
    units, para, code = [], [], False

    def flush():
        if para:
            units.append(" ".join(para))
            para.clear()

    for line in answer.replace("\r", "").split("\n"):
        if line.lstrip().startswith("```"):
            flush()
            code = not code
        elif code:
            continue
        elif not line.strip():
            flush()
        elif m := _ITEM.match(line):
            flush()
            units.append(m.group(1))
        else:
            para.append(re.sub(r"^\s*>\s?", "", line))
    flush()
    said = [u for u in map(_clean, units) if u]
    return "\n".join(u if _END.search(u) else u + "." for u in said)


def _sentences(text: str):
    for chunk in re.split(r"(?<=[.!?؟…])\s+|\n+", text):
        chunk = chunk.strip()
        while len(chunk) > PART:              # one very long sentence: cut between words
            cut = chunk.rfind(" ", 0, PART)
            cut = cut if cut > PART // 2 else PART
            yield chunk[:cut].strip()
            chunk = chunk[cut:].strip()
        if chunk:
            yield chunk


def parts(text: str) -> list[str]:
    """The text in parts to read one after another, cut between sentences: a short first one, then up to PART."""
    out, now = [], ""
    for sentence in _sentences(text):
        if now and len(now) + 1 + len(sentence) > (PART if out else FIRST_PART):
            out.append(now)
            now = sentence
        else:
            now = f"{now} {sentence}" if now else sentence
    if now:
        out.append(now)
    return out


def read_with(accounts, call):
    """What the first of their keys gives; one out of credits (or refused) hands over to the next."""
    said_no = []
    for account in accounts:
        try:
            return call(account)
        except Exception as exc:               # VoiceCloneError; one not about the account stops here
            if not getattr(exc, "account", False):
                raise
            said_no.append(f"{account.label}: {exc}")
    raise ValueError(" ".join(said_no) or "no key to read with")


def reading_key(voice: str, model: str, text: str) -> str:
    """What a part is kept under: the same words in the same voice are the same reading."""
    return hashlib.sha256(f"{voice}\n{model}\n{text}".encode("utf-8")).hexdigest()[:32]


class Readings:
    """The parts read so far, as MP3s; a part being read is read once, however many ask."""

    def __init__(self, folder: Path, keep: int = KEEP):
        self.dir, self.keep = folder, keep
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def path(self, key: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", key):
            raise KeyError(key)
        return self.dir / f"{key}.mp3"

    def find(self, key: str) -> Path | None:
        path = self.path(key)
        if not path.is_file():
            return None
        try:
            os.utime(path)                    # heard again: kept longer
        except OSError:
            pass
        return path

    def get(self, key: str, read) -> Path:
        """The part kept under `key`, or read now (`read()` gives the MP3) and kept."""
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            if found := self.find(key):
                return found
            audio = read()
            self.dir.mkdir(parents=True, exist_ok=True)
            path = self.path(key)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_bytes(audio)
            tmp.replace(path)
        with self._guard:
            self._locks.pop(key, None)
        self._prune()
        return path

    def _prune(self) -> None:
        files = sorted(self.dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        for old in files[:max(0, len(files) - self.keep)]:
            old.unlink(missing_ok=True)


class Listening:
    """
    The answers being read: each reading's parts and voice, by an id the page asks
    for its parts with. Kept for a while in memory; the page asks again after a restart.
    """

    def __init__(self, most: int = 200):
        self.most = most
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def start(self, who: str, voice: dict, texts: list[str]) -> str:
        job_id = hashlib.sha256(f"{who}\n{voice}\n{texts}".encode("utf-8")).hexdigest()[:24]
        with self._lock:
            self._jobs.pop(job_id, None)
            self._jobs[job_id] = {"who": who, "voice": voice, "parts": texts, "at": time.time()}
            while len(self._jobs) > self.most:
                self._jobs.pop(next(iter(self._jobs)))
        return job_id

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            return self._jobs.get(job_id)
