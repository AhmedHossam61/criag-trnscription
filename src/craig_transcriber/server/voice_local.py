"""
The voice on this PC: free, and nothing leaves the computer. VoiceTut-TTS
(Egyptian Arabic and English, built on OmniVoice) runs in its own venv,
.venv-voice (scripts/setup_voice.cmd), as a worker the site starts on the first
phrase (server/voice_worker.py); it leaves after a few idle minutes, so the GPU
is free again. To the site it is one more key (server/voice_clone.py), "this
PC", tried first or last ([voices] local in config/rag.toml).

It learns a voice from one sample, not all of them: the newest one whose words
are typed in (What it says), 2 to 20 seconds long; 5 to 10 is best. ffmpeg turns
that sample into the WAV the model reads, and what it says into an MP3.

    data/art/_local/local-<id>.wav    the sample a voice was learned from
    data/art/_local/local-<id>.json   its words, and which sample it was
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


class LocalVoice:
    """The voice on this PC, as one more key's account. Every refusal is about it, so the next key may do it."""

    label = "this PC"
    fingerprint = "this-pc"             # a voice made here lives in data/art/_local/, whichever model speaks

    def __init__(self, python: Path, model: str, folder: Path, steps: int = 32, idle: float = 300,
                 timeout: float = 900, env: dict | None = None):
        self.python, self.model, self.folder = Path(python), model, Path(folder)
        self.steps, self.idle, self.timeout = steps, idle, timeout
        self.env = env or {}            # tests bring a fake model
        self.log = self.folder / "worker.log"
        self._lock = threading.Lock()   # one phrase at a time: the GPU holds one model
        self._proc: subprocess.Popen | None = None
        self._answers: queue.Queue | None = None
        atexit.register(self.stop)

    def ready(self) -> bool:
        """
        Whether scripts/setup_voice.cmd finished with this model: it lists each model
        it downloaded in .venv-voice/voice-ready.txt. A venv left half made isn't enough.
        """
        try:
            listed = (self.python.parent.parent / "voice-ready.txt").read_text(encoding="utf-8").split()
        except OSError:
            return False
        return self.python.is_file() and self.model in listed

    def _files(self, voice_id: str) -> tuple[Path, Path]:
        if not re.fullmatch(r"local-[0-9a-f]+", voice_id):
            raise VoiceCloneError("that isn't a voice made on this PC", account=True)
        return self.folder / f"{voice_id}.wav", self.folder / f"{voice_id}.json"

    # -- a key's account, as server/voice_clone.py has it ------------------------------

    def clone(self, name: str, samples: list[Path], clean: bool = False, notes: list[dict] | None = None) -> dict:
        """The newest sample with its words typed in and the right length becomes the voice; nothing runs yet."""
        notes = notes or [{} for _ in samples]
        self.folder.mkdir(parents=True, exist_ok=True)
        lengths = []
        for path, note in reversed(list(zip(samples, notes))):
            words, title = (note.get("text") or "").strip(), note.get("name") or path.name
            if not words:
                continue
            voice_id = f"local-{secrets.token_hex(6)}"
            wav, about = self._files(voice_id)
            _ffmpeg("-i", str(path), "-ac", "1", "-ar", "24000", *(["-af", "afftdn"] if clean else []), str(wav))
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

    def say(self, voice_id: str, text: str) -> bytes:
        """The voice says it, as an MP3."""
        wav, about = self._files(voice_id)
        if not (wav.is_file() and about.is_file()):
            raise VoiceCloneError("it doesn't have that voice any more: make it again", account=True)
        words = json.loads(about.read_text(encoding="utf-8"))["text"]
        out = self.folder / f"{voice_id}-{secrets.token_hex(4)}.wav"
        mp3 = out.with_suffix(".mp3")
        try:
            self._ask({"text": text, "ref_audio": str(wav), "ref_text": words, "out": str(out)})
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
        self.folder.mkdir(parents=True, exist_ok=True)
        command = [str(self.python), str(WORKER), "--model", self.model, "--steps", str(self.steps),
                   "--idle", str(self.idle)]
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
                    break               # (a running one may have left for being idle, as the phrase came)
            raise VoiceCloneError(f"it stopped (see {self.log})", account=True)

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
