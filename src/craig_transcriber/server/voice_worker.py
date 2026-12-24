"""
The voice on this PC, which server/voice_local.py starts: OmniVoice for English
(--model), and VoiceTut-TTS, its Egyptian Arabic fine-tune, for phrases with
Arabic letters (--arabic-model). One is on the GPU at a time: the other loads
when a phrase needs it. It runs with .venv-voice's Python
(scripts/setup_voice.cmd), never the site's, so it imports nothing from this
project. With .venv-chatterbox's (scripts/setup_chatterbox.cmd) and
--model ResembleAI/chatterbox, it is Chatterbox instead: English only, the
second model a phrase can be said with, to compare.

One request per line on stdin, one answer per line on stdout, both JSON:
    {"parts": [[words, pause, ref_audio, ref_text], ...], "ref_audio", "ref_text", "out"}
        ->  {"ok": true, "seconds": 4.2} | {"error": "..."}
ref_audio is a WAV (the site turns the sample into one with ffmpeg) and the
answer is written to "out", a WAV too. A part may bring its own sample (a line
whose mood changes halfway); one without says it from the request's. A model loads on the first request; the
worker leaves when the site closes stdin (idle for a few minutes, or closing), so
the GPU is free again. Whatever the libraries print goes to stderr, the site's log.

    python voice_worker.py --check --model k2-fsa/OmniVoice
loads a model (downloading it the first time) and says a line into
data/art/_local/voice-check.wav: scripts/setup_voice.cmd runs it for each.
"""

from __future__ import annotations

import argparse
import faulthandler
import json
import os
import re
import sys
import time
import traceback

DEFAULT_MODEL = "k2-fsa/OmniVoice"
CHECK_LINES = {"en": "Hello there, the voice on this PC works.", "arz": "أهلا يا جماعة، the voice on this PC works."}


def language(text: str) -> str:
    """Egyptian Arabic if it has Arabic letters (English words in it are fine), else English.
    Unsaid, VoiceTut reads everything as Egyptian Arabic, English with that accent too."""
    return "arz" if re.search(r"[\u0621-\u064a\u0671-\u06d3]", text) else "en"


def joined(out: str, pieces: list, rate: int) -> None:
    """The parts one after another, with the silence asked for after each, as a WAV."""
    import numpy as np
    import soundfile

    audio = [np.concatenate([np.asarray(wav, dtype=np.float32).reshape(-1), np.zeros(int(rate * pause), np.float32)])
             for wav, pause in pieces]
    soundfile.write(out, np.concatenate(audio), rate)


def each(parts: list, ref_audio, ref_text):
    """Each part as (words, pause, its sample's WAV, its words): its own sample, else the request's."""
    for words, pause, *ref in parts:
        yield (words, pause, *(ref if len(ref) == 2 else (ref_audio, ref_text)))


def load(model: str, steps: int):
    """
    The model, as speak(parts, ref_audio, ref_text, out), and where it runs. parts are
    [[words, seconds of silence after, its sample, its words], ...]: the site's reading of its [tags].
    """
    import torch

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    half = device != "cpu"
    if "voicetut" in model.lower():
        # VoiceTut wraps OmniVoice with its Egyptian Arabic text normalizer (numbers, dates, ...)
        from voicetut_tts import VoiceTutTTS

        tts = VoiceTutTTS.from_pretrained(model, device=device, dtype="float16" if half else "float32")

        def speak(parts, ref_audio, ref_text, out):
            said = language(" ".join(words for words, *_ in parts))
            joined(out, [(tts.synthesize(words, ref_audio=audio, ref_text=heard, num_step=steps, language=said), pause)
                         for words, pause, audio, heard in each(parts, ref_audio, ref_text)], tts.sampling_rate)
        return speak, device

    if "chatterbox" in model.lower():
        # Chatterbox learns from the sample's sound alone, and has no [laughter] or [sigh]: they're left out
        from chatterbox.tts import ChatterboxTTS

        tts = ChatterboxTTS.from_pretrained(device=device)

        def speak(parts, ref_audio, ref_text, out):
            pieces = []
            for words, pause, audio, _ in each(parts, ref_audio, ref_text):
                words = " ".join(re.sub(r"\[[^\[\]]*\]", " ", words).split())
                pieces.append((tts.generate(words, audio_prompt_path=audio) if words else [], pause))
            joined(out, pieces, tts.sr)
        return speak, device

    from omnivoice import OmniVoice

    voice = OmniVoice.from_pretrained(model, device_map=device, dtype=torch.float16 if half else torch.float32)

    def speak(parts, ref_audio, ref_text, out):
        said = language(" ".join(words for words, *_ in parts))
        joined(out, [(voice.generate(text=words, language=said, ref_audio=audio, ref_text=heard, num_step=steps)[0], pause)
                     for words, pause, audio, heard in each(parts, ref_audio, ref_text)], voice.sampling_rate)
    return speak, device


def let_go() -> None:
    """The model before, off the GPU, so the next one fits."""
    import gc

    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()


def check(args) -> int:
    """For setup: load it (downloading it the first time) and say a line without a sample."""
    started = time.time()
    speak, device = load(args.model, args.steps)
    print(f"{args.model} loaded on {device} in {time.time() - started:.0f} s", flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    started = time.time()
    speak([[CHECK_LINES["arz" if "voicetut" in args.model.lower() else "en"], 0.0]], None, None, args.out)
    print(f"Said a line in {time.time() - started:.0f} s: {os.path.abspath(args.out)}", flush=True)
    if device == "cpu":
        print("No GPU for it: it works, but slowly.", flush=True)
    return 0


def serve(args) -> int:
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)                   # print() in the libraries, and anything else on stdout, goes to the log
    sys.stdout = sys.stderr
    # stdin is read here, between phrases, and never by a thread while the model works: on
    # Windows a read waiting on the pipe holds up whatever else touches it, and loading the
    # model stopped dead that way. The site lets it go when it's idle (it closes stdin).
    models = {"en": args.model, "arz": args.arabic_model or args.model}
    speak, loaded = None, None
    for line in iter(sys.stdin.readline, ""):
        if not line.strip():
            continue
        # Still at it after --stuck seconds: where it is goes to the log
        faulthandler.dump_traceback_later(args.stuck, repeat=True)
        try:
            asked = json.loads(line)
            parts = asked.get("parts") or [[asked["text"], 0.0]]     # "text": a site started before tags were read
            wanted = models[language(" ".join(words for words, *_ in parts))]
            if wanted != loaded:
                if speak is not None:
                    print(f"{loaded} makes way for {wanted}", flush=True)
                speak, loaded = None, None
                let_go()
                started = time.time()
                speak, device = load(wanted, args.steps)
                loaded = wanted
                print(f"{wanted} loaded on {device} in {time.time() - started:.0f} s", flush=True)
            started = time.time()
            speak(parts, asked.get("ref_audio"), asked.get("ref_text"), asked["out"])
            answer = {"ok": True, "seconds": round(time.time() - started, 1)}
        except Exception as exc:    # the site says why; the worker stays for the next one
            traceback.print_exc()
            answer = {"error": f"{type(exc).__name__}: {exc}"[:500]}
        finally:
            faulthandler.cancel_dump_traceback_later()
        answers.write(json.dumps(answer) + "\n")
        answers.flush()
    print("The site let go of the voice: the GPU is free", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The voice on this PC, for the lore site's voice clones.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="a Hugging Face repo in OmniVoice's format, or "
                                                                  "ResembleAI/chatterbox")
    parser.add_argument("--arabic-model", default="", help="the one for phrases with Arabic letters (else --model)")
    parser.add_argument("--steps", type=int, default=32, help="diffusion steps: fewer is faster, more is cleaner")
    parser.add_argument("--stuck", type=float, default=180, help="seconds into a phrase before the log shows where it is")
    parser.add_argument("--check", action="store_true", help="load the model (downloading it) and say a line")
    parser.add_argument("--out", default=os.path.join("data", "art", "_local", "voice-check.wav"),
                        help="where --check puts the line it says")
    args = parser.parse_args(argv)
    return check(args) if args.check else serve(args)


if __name__ == "__main__":
    sys.exit(main())
