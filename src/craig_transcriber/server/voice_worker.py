"""
The voice on this PC, which server/voice_local.py starts: VoiceTut-TTS (Egyptian
Arabic and English, built on OmniVoice), or OmniVoice itself. It runs with
.venv-voice's Python (scripts/setup_voice.cmd), never the site's, so it imports
nothing from this project.

One request per line on stdin, one answer per line on stdout, both JSON:
    {"text", "ref_audio", "ref_text", "out"}  ->  {"ok": true, "seconds": 4.2} | {"error": "..."}
ref_audio is a WAV (the site turns the sample into one with ffmpeg) and the
answer is written to "out", a WAV too. The model loads on the first request; the
worker leaves after --idle seconds without one, or when the site goes, so the GPU
is free again. Whatever the libraries print goes to stderr, the site's log.

    python voice_worker.py --check [--model k2-fsa/OmniVoice]
loads the model (downloading it the first time) and says a line into
data/art/_local/voice-check.wav: scripts/setup_voice.cmd runs it once.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
import traceback

DEFAULT_MODEL = "mohammedaly22/VoiceTut-TTS"
CHECK_LINE = "أهلا يا جماعة، the voice on this PC works."


def load(model: str, steps: int):
    """The model, as speak(text, ref_audio, ref_text, out), and where it runs."""
    import torch

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    half = device != "cpu"
    if "voicetut" in model.lower():
        # VoiceTut wraps OmniVoice with its Egyptian Arabic text normalizer (numbers, dates, ...)
        from voicetut_tts import VoiceTutTTS

        tts = VoiceTutTTS.from_pretrained(model, device=device, dtype="float16" if half else "float32")

        def speak(text, ref_audio, ref_text, out):
            tts.synthesize(text, ref_audio=ref_audio, ref_text=ref_text, output=out, num_step=steps)
        return speak, device

    import soundfile
    from omnivoice import OmniVoice

    voice = OmniVoice.from_pretrained(model, device_map=device, dtype=torch.float16 if half else torch.float32)

    def speak(text, ref_audio, ref_text, out):
        audio = voice.generate(text=text, ref_audio=ref_audio, ref_text=ref_text, num_step=steps)
        soundfile.write(out, audio[0], voice.sampling_rate)
    return speak, device


def check(args) -> int:
    """For setup: load it (downloading it the first time) and say a line without a sample."""
    started = time.time()
    speak, device = load(args.model, args.steps)
    print(f"{args.model} loaded on {device} in {time.time() - started:.0f} s", flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    started = time.time()
    speak(CHECK_LINE, None, None, args.out)
    print(f"Said a line in {time.time() - started:.0f} s: {os.path.abspath(args.out)}", flush=True)
    if device == "cpu":
        print("No GPU for it: it works, but slowly.", flush=True)
    return 0


def serve(args) -> int:
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)                   # print() in the libraries, and anything else on stdout, goes to the log
    sys.stdout = sys.stderr
    requests: queue.Queue = queue.Queue()

    def read():
        for line in iter(sys.stdin.readline, ""):
            requests.put(line)
        requests.put(None)          # the site went

    threading.Thread(target=read, daemon=True).start()
    speak = None
    while True:
        try:
            line = requests.get(timeout=args.idle)
        except queue.Empty:
            print(f"{args.idle:.0f} s without a phrase: letting go of the GPU", flush=True)
            return 0
        if line is None:
            return 0
        if not line.strip():
            continue
        try:
            asked = json.loads(line)
            if speak is None:
                started = time.time()
                speak, device = load(args.model, args.steps)
                print(f"{args.model} loaded on {device} in {time.time() - started:.0f} s", flush=True)
            started = time.time()
            speak(asked["text"], asked.get("ref_audio"), asked.get("ref_text"), asked["out"])
            answer = {"ok": True, "seconds": round(time.time() - started, 1)}
        except Exception as exc:    # the site says why; the worker stays for the next one
            traceback.print_exc()
            answer = {"error": f"{type(exc).__name__}: {exc}"[:500]}
        answers.write(json.dumps(answer) + "\n")
        answers.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The voice on this PC, for the lore site's voice clones.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="a Hugging Face repo in OmniVoice's format")
    parser.add_argument("--steps", type=int, default=32, help="diffusion steps: fewer is faster, more is cleaner")
    parser.add_argument("--idle", type=float, default=300, help="seconds without a request before it leaves")
    parser.add_argument("--check", action="store_true", help="load the model (downloading it) and say a line")
    parser.add_argument("--out", default=os.path.join("data", "art", "_local", "voice-check.wav"),
                        help="where --check puts the line it says")
    args = parser.parse_args(argv)
    return check(args) if args.check else serve(args)


if __name__ == "__main__":
    sys.exit(main())
