"""
The voice on this PC: free, and nothing leaves the computer. OmniVoice says
English (and the rest), and VoiceTut-TTS, its Egyptian Arabic fine-tune, says
phrases with Arabic letters; with only one of them downloaded, it says
everything. They run in their own venv, .venv-voice (scripts/setup_voice.cmd),
as a worker the site starts on the first phrase (server/voice_worker.py), one
model on the GPU at a time; the site lets it go after a few idle minutes, so the
GPU is free again. To the site it is one more key (server/voice_clone.py), "this
PC", tried first or last ([voices] local in config/rag.toml).

Chatterbox is a second one (scripts/setup_chatterbox.cmd, .venv-chatterbox), to
compare: never tried in turn, it says a phrase only when chosen for it. It
says English only, from the same sample, and takes turns with the first on
the GPU.

It learns a voice from one sample, not all of them: the newest one whose words
are typed in (What it says), 2 to 20 seconds long; 5 to 10 is best. One without a
mood comes first: that's how they usually sound. ffmpeg turns that sample into
the WAV the model reads, and what it says into an MP3. A line in a mood is said
from the sample with that mood instead (rag/art.py chooses it), made into a WAV
the first time.

    data/art/_local/local-<id>.wav    the sample a voice was learned from
    data/art/_local/local-<id>.json   its words, and which sample it was
    data/art/_local/ref-<who>-<sample>.wav   a sample a line in its mood was said from
    data/art/_local/worker.log        what the worker printed
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import wave
from pathlib import Path

from .voice_clone import VoiceCloneError

WORKER = Path(__file__).with_name("voice_worker.py")
SHORTEST, LONGEST = 2.0, 20.0           # seconds of the sample it learns from


def _ffmpeg(*args: str) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise VoiceCloneError("ffmpeg isn't installed (winget install Gyan.FFmpeg)", account=True)
    try:
        done = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise VoiceCloneError("ffmpeg took too long", account=True) from exc
    if done.returncode:
        raise VoiceCloneError(f"ffmpeg couldn't read it ({done.stderr.decode(errors='replace').strip()[-200:]})",
                              account=True)


def _seconds(wav: Path) -> float:
    with wave.open(str(wav)) as w:
        return w.getnframes() / w.getframerate()


def _wav(source: Path, wav: Path, clean: bool) -> None:
    """A sample as the WAV the model reads: one channel, 24 kHz; `clean` takes the background noise out."""
    _ffmpeg("-i", str(source), "-ac", "1", "-ar", "24000", *(["-af", "afftdn"] if clean else []), str(wav))


def usual(mood: str) -> bool:
    """A sample said the way they usually talk: no mood typed for it, or a plain one ("calm")."""
    return not set(re.findall(r"[a-z]+", (mood or "").lower())) - {"calm", "neutral", "normal", "usual", "plain",
                                                                    "natural", "default", "everyday"}


# The sounds OmniVoice makes itself. Any other [direction], like ElevenLabs' [calm], it
# would read out: the mood comes from the sample instead.
SOUNDS = ("laughter", "sigh", "confirmation-en", "question-en", "question-ah", "question-oh", "question-ei",
          "question-yi", "surprise-ah", "surprise-oh", "surprise-wa", "surprise-yo", "dissatisfaction-hnn")
TAG = re.compile(r"\[([^\[\]\n]{1,80})\]")
# A direction that only says how long to wait: "[Brief pause, slightly amused]" has a mood too, "[long pause]" doesn't
_TIMING = {"pause", "paused", "pausing", "brief", "briefly", "short", "small", "slight", "slightly", "quick", "long",
           "longer", "beat", "silence", "silent", "moment", "a", "an", "the", "and", "then", "with", "of"}


def script(text: str, moods: bool = False) -> list[list]:
    """
    What the model is given, as [[words, seconds of silence after], ...]. A [pause]
    ("[Brief pause, dry and condescending]" too) ends a part; [laughs] and [sighs] are
    its [laughter] and [sigh]; other directions ([Calm, composed]) are left out.
    With `moods`, each part also says the mood it's in, [words, pause, mood]: a new
    mood ends a part too, and lasts until the next one.
    """
    parts, at = [["", 0.0, ""]], 0
    for m in TAG.finditer(text):
        parts[-1][0] += text[at:m.start()]
        at, tag = m.end(), m.group(1).strip().lower()
        mood = tag if moods and set(re.findall(r"[a-z]+", tag)) - _TIMING else ""
        if tag in SOUNDS:
            parts[-1][0] += f" [{tag}]"
        elif re.search(r"laugh|chuckl|giggl", tag):
            parts[-1][0] += " [laughter]"
        elif re.search(r"\bsigh", tag):
            parts[-1][0] += " [sigh]"
        elif re.search(r"\bpause|\bsilen|\bbeat\b", tag):
            parts[-1][1] = (0.4 if re.search(r"brief|short|small|slight|quick", tag)
                            else 1.2 if re.search(r"long", tag) else 0.7)
            parts.append(["", 0.0, mood or parts[-1][2]])
        elif mood and mood != parts[-1][2]:
            if parts[-1][0].strip():
                parts.append(["", 0.0, mood])
            else:
                parts[-1][2] = mood
    parts[-1][0] += text[at:]
    said = []
    for words, pause, mood in parts:
        words = " ".join(words.split())
        if words:
            said.append([words, pause, mood] if moods else [words, pause])
        elif said:              # a pause right after another one
            said[-1][1] = round(said[-1][1] + pause, 2)
    if said:
        said[-1][1] = 0.0
    return said


class LocalVoice:
    """The voice on this PC, as one more key's account. Every refusal is about it, so the next key may do it."""

    label = "this PC"
    fingerprint = "this-pc"             # a voice made here lives in data/art/_local/, whichever model speaks
    per_line = True                     # each line may be said from another sample: the one in its mood
    choice = ""                         # "chatterbox": says a phrase only when chosen for it, never in turn
    english_only = False

    def __init__(self, python: Path, model: str, folder: Path, steps: int = 32, idle: float = 300,
                 timeout: float = 300, env: dict | None = None, arabic_model: str = "", label: str = "",
                 choice: str = "", english_only: bool = False, shares: LocalVoice | None = None):
        self.python, self.model, self.folder = Path(python), model, Path(folder)
        self.arabic_model = arabic_model or model
        self.steps, self.idle, self.timeout = steps, idle, timeout
        self.env = env or {}            # tests bring a fake model
        self.log = self.folder / "worker.log"
        self.label = label or self.label
        self.choice, self.english_only = choice, english_only
        # One phrase at a time, and one worker, among the models that `shares` the GPU with this one
        self._gpu = shares._gpu if shares else {"lock": threading.Lock(), "voices": []}
        self._gpu["voices"].append(self)
        self._lock = self._gpu["lock"]
        self._proc: subprocess.Popen | None = None
        self._answers: queue.Queue | None = None
        self._idle_timer: threading.Timer | None = None
        atexit.register(self.stop)

    def _downloaded(self) -> list[str]:
        """The models scripts/setup_voice.cmd finished with: it lists them in .venv-voice/voice-ready.txt."""
        try:
            listed = (self.python.parent.parent / "voice-ready.txt").read_text(encoding="utf-8").split()
        except OSError:
            return []
        return [m for m in (self.model, self.arabic_model) if m in listed]

    def ready(self) -> bool:
        """Whether setup finished with one of its models: a venv left half made isn't enough."""
        return self.python.is_file() and bool(self._downloaded())

    def models(self) -> tuple[str, str]:
        """Which model says English, and which says Arabic: one says both if the other isn't downloaded."""
        have = self._downloaded() or [self.model]
        english = self.model if self.model in have else have[0]
        return english, self.arabic_model if self.arabic_model in have else english

    def _files(self, voice_id: str) -> tuple[Path, Path]:
        if not re.fullmatch(r"local-[0-9a-f]+", voice_id):
            raise VoiceCloneError("that isn't a voice made on this PC", account=True)
        return self.folder / f"{voice_id}.wav", self.folder / f"{voice_id}.json"

    # -- a key's account, as server/voice_clone.py has it ------------------------------

    def clone(self, name: str, samples: list[Path], clean: bool = False, notes: list[dict] | None = None) -> dict:
        """
        The newest sample with its words typed in and the right length becomes the
        voice, one without a mood first; nothing runs yet.
        """
        notes = notes or [{} for _ in samples]
        self.folder.mkdir(parents=True, exist_ok=True)
        lengths = []
        newest = reversed(list(zip(samples, notes)))
        for path, note in sorted(newest, key=lambda sample: not usual(sample[1].get("mood", ""))):
            # Only what's said: a [direction] typed in with it isn't in the sound, and would mislead the model
            words = " ".join(said for said, _ in script(note.get("text") or ""))
            title = note.get("name") or path.name
            if not words:
                continue
            voice_id = f"local-{secrets.token_hex(6)}"
            wav, about = self._files(voice_id)
            _wav(path, wav, clean)
            seconds = _seconds(wav)
            if SHORTEST <= seconds <= LONGEST:
                about.write_text(json.dumps({"text": words, "sample": title, "seconds": round(seconds, 1), "name": name},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
                return {"voice_id": voice_id, "requires_verification": False,
                        "note": f"learned from {title} ({seconds:.0f} s)"}
            wav.unlink(missing_ok=True)
            lengths.append(f"{title} is {seconds:.0f} s")
        why = f"; {', '.join(lengths)}" if lengths else ": type in what one of them says"
        raise VoiceCloneError(f"it learns from one sample of {SHORTEST:.0f} to {LONGEST:.0f} seconds with its words "
                              f"typed in{why}", account=True)

    def _reference(self, sample: dict) -> tuple[Path, str]:
        """
        A sample a line is said from, as the WAV the model reads (made the first time),
        and its words. `sample`: {"path", "text", "name", "clean"}, from rag/art.py.
        """
        name = sample.get("name") or Path(sample["path"]).name
        words = " ".join(said for said, _ in script(sample.get("text") or ""))
        if not words:
            raise VoiceCloneError(f"type in what {name} says: a line is said from a sample with its words", account=True)
        source = Path(sample["path"])
        clean = bool(sample.get("clean"))
        wav = self.folder / f"ref-{source.parent.name}-{source.stem}{'-clean' if clean else ''}.wav"
        if not wav.is_file():           # a sample's file never changes: made once
            self.folder.mkdir(parents=True, exist_ok=True)
            making = wav.with_name(f"{wav.stem}-{secrets.token_hex(3)}.wav")
            _wav(source, making, clean)
            making.replace(wav)
        seconds = _seconds(wav)
        if not SHORTEST <= seconds <= LONGEST:
            raise VoiceCloneError(f"{name} is {seconds:.0f} s: a line is said from a sample of {SHORTEST:.0f} to "
                                  f"{LONGEST:.0f} seconds", account=True)
        return wav, words

    def say(self, voice_id: str, text: str, sample: dict | None = None, moods=None) -> bytes:
        """
        The voice says it, as an MP3: from the sample it was made from, or from `sample`,
        the one in the line's mood. With `moods` instead (rag/art.py: a mood -> the sample
        that suits it, or None), each part is said from the sample in its own mood, and
        the parts are joined: "[Dry] Well... [amused] I trust" changes sample halfway.
        """
        wav, about = self._files(voice_id)
        if not (wav.is_file() and about.is_file()):
            raise VoiceCloneError("it doesn't have that voice any more: make it again", account=True)
        parts = script(text, moods=True)
        if not parts:
            raise VoiceCloneError("there's nothing to say once the [directions] are out", account=True)
        if sample:
            wav, words = self._reference(sample)
        else:
            words = json.loads(about.read_text(encoding="utf-8"))["text"]
        usual = (str(wav), words)
        asked = []
        for said, pause, mood in parts:
            found = moods(mood) if moods and mood and not sample else None
            ref = tuple(map(str, self._reference(found))) if found else usual
            if asked and asked[-1][2:] == list(ref) and not asked[-1][1]:   # the same sample on: one part
                asked[-1][0] += f" {said}"
                asked[-1][1] = pause
            else:
                asked.append([said, pause, *ref])
        out = self.folder / f"{voice_id}-{secrets.token_hex(4)}.wav"
        mp3 = out.with_suffix(".mp3")
        try:
            self._ask({"parts": asked, "ref_audio": usual[0], "ref_text": usual[1], "out": str(out)})
            if not out.is_file():
                raise VoiceCloneError("it said nothing", account=True)
            _ffmpeg("-i", str(out), "-codec:a", "libmp3lame", "-b:a", "128k", str(mp3))
            return mp3.read_bytes()
        finally:
            out.unlink(missing_ok=True)
            mp3.unlink(missing_ok=True)

    def forget(self, voice_id: str) -> None:
        try:
            for path in self._files(voice_id):
                path.unlink(missing_ok=True)
        except VoiceCloneError:
            pass

    # -- the worker ------------------------------------------------------------------

    def _running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _start(self) -> queue.Queue:
        if self._running():
            return self._answers
        for other in self._gpu["voices"]:      # the other model makes way on the GPU
            if other is not self:
                other.stop()
        self.folder.mkdir(parents=True, exist_ok=True)
        english, arabic = self.models()
        command = [str(self.python), str(WORKER), "--model", english, "--arabic-model", arabic, "--steps",
                   str(self.steps), "--stuck", str(self.timeout * 0.6)]     # where it is goes to the log before it's stopped
        # Offline: setup downloaded the model, so nothing is fetched while a player waits
        env = os.environ | {"HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1"} | self.env
        with open(self.log, "ab") as log:
            try:
                proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, env=env,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                raise VoiceCloneError(f"it couldn't start ({exc})", account=True) from exc
        answers: queue.Queue = queue.Queue()

        def read():
            for line in iter(proc.stdout.readline, b""):
                answers.put(line.decode("utf-8", "replace"))
            answers.put(None)       # it left

        threading.Thread(target=read, daemon=True).start()
        self._proc, self._answers = proc, answers
        return answers

    def _ask(self, request: dict) -> dict:
        with self._lock:
            try:
                return self._send(request)
            finally:
                self._wait_idle()

    def _send(self, request: dict) -> dict:
        for _ in range(2):
            was_running = self._running()
            answers = self._start()
            try:
                self._proc.stdin.write((json.dumps(request) + "\n").encode("ascii"))
                self._proc.stdin.flush()
                line = answers.get(timeout=self.timeout)
            except OSError:
                line = None
            except queue.Empty:
                self.stop(kill=True)
                raise VoiceCloneError(f"it took more than {self.timeout:.0f} seconds", account=True) from None
            if line is not None:
                answer = json.loads(line)
                if "error" in answer:
                    raise VoiceCloneError(f"it failed ({answer['error']}; more in {self.log})", account=True)
                return answer
            self.stop()
            if not was_running:     # it had just started and left at once: no use starting it again
                break               # (a running one may have died between phrases)
        raise VoiceCloneError(f"it stopped (see {self.log})", account=True)

    def _wait_idle(self) -> None:
        """After `idle` seconds without a phrase, the worker goes and the GPU is free."""
        if self._idle_timer:
            self._idle_timer.cancel()
        self._idle_timer = threading.Timer(self.idle, self._let_go)
        self._idle_timer.daemon = True
        self._idle_timer.start()

    def _let_go(self) -> None:
        if self._lock.acquire(blocking=False):      # a phrase under way waits the idle time again when it's done
            try:
                self.stop()
            finally:
                self._lock.release()

    def stop(self, kill: bool = False) -> None:
        """Let the worker go (the site is closing, or it hung)."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        if not kill:
            try:
                proc.stdin.close()      # it leaves when the site does
                proc.wait(timeout=10)
                return
            except (OSError, subprocess.TimeoutExpired):
                pass
        proc.kill()
        proc.wait()
