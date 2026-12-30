"""
`scribe correct` -- fix misheard words in a finished transcript with Gemini.

The speech model gets names, D&D terms and fast slang wrong ("religion check"
-> "الريجيت شيك", "Arnok" -> "ارضك"). This sends Gemini the audio of one window
at a time together with the transcript lines in it and a glossary of your
campaign's words, and asks it to correct only what it hears is wrong -- or to
mark lines where nobody actually spoke (laughs, breathing). From a Craig zip,
each line's audio comes from its own speaker's microphone, the lines played one
after another, so two players talking at once don't get each other's words;
a phone recording's window is sent as it is.

Corrections go to <outdir>/corrections.json. segments.jsonl is never touched;
transcript.txt shows the corrected text and transcript-uncorrected.txt the
original. Built for the free tier's ~20 calls/day: one call per window
(30 min by default, so 12 calls for a 6-hour session), progress is saved after
every call, and a re-run continues with the windows that are left. Lines
added to a window after it was corrected (a clip that failed to transcribe, and
came in later) reopen it: only those lines are corrected, with the ones around
them to go by.

API keys are read from .env in the project root (GEMINI_API=..., and
GEMINI_API_2=... etc. as spares that take over when one runs out of quota),
or from $GEMINI_API_KEY / --api-key.

Usage:
    scribe correct -o data/transcripts/v3owGZBtlLQA --audio data/recordings/craig-v3ow....sesx.zip
    scribe correct -o data/transcripts/phone-session1 --audio session.m4a
    scribe correct -o data/transcripts/v3owGZBtlLQA --dry-run       # plan only, no calls
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from ..correction.corrector import (
    PROGRESS_FILE, REDO, AudioSource, CutShort, ask_gemini, borrowed, build_prompt, load_json, progress_file, rewrite, save_json,
    speaker_names,
)
from ..correction.prompts import SYSTEM_AUDIO, SYSTEM_LINES, SYSTEM_TEXT
from ..llm.base import BUSY_EXIT
from ..llm.gemini import DEFAULT_MODEL, is_quota_error, is_transient, make_client, swapped
from ..llm.keys import KeyPool, api_keys, is_bad_key, require_keys
from ..paths import CONFIG_DIR
from ..transcription.environment import require_ffmpeg
from ..transcription.filters import refresh_drops, too_long
from ..transcription.outputs import CORRECTIONS_FILE, fmt_timestamp
from ..transcription.pipeline import load_done
from ..transcription.speakers import default_speaker_map, load_speaker_map


AROUND = 4                # lines either side of a new one, sent with it for what the talk is about
BUSY_WAITS_S = (60, 240)   # Google busy (503 and the like): try the window again after these, then leave it for a re-run.
                           # Each try uses up one of the day's calls. Busy for the next window too: the run stops


def split_windows(kept: list, window_s: float) -> list[tuple[int, list]]:
    """The kept lines in windows of window_s seconds, one call each; empty windows are left out."""
    windows = []
    for w in range(int(kept[-1].start_s // window_s) + 1 if kept else 0):
        lines = [s for s in kept if w * window_s <= s.start_s < (w + 1) * window_s]
        if lines:
            windows.append((w, lines))
    return windows


def line_mark(seg) -> str:
    """A line's fingerprint: which clip it is, and its words as the speech model wrote them."""
    return hashlib.sha1(f"{seg.track_index}:{seg.chunk_id} {seg.text.strip()}".encode()).hexdigest()[:8]


def not_corrected(progress: dict, w: int, lines: list) -> list:
    """The window's lines Gemini hasn't seen: all of them, or, in one done already, those added or changed since
    (none in one corrected before the lines were kept track of: mark_windows takes those as they are)."""
    if w not in progress.get("done", []):
        return lines
    seen = progress.get("lines", {}).get(str(w))
    return [] if seen is None else [s for s in lines if line_mark(s) not in set(seen.split())]


def kept_lines(outdir: Path) -> list:
    segments = list(load_done(outdir / "segments.jsonl").values())
    refresh_drops(segments)
    return sorted((s for s in segments if not s.dropped), key=lambda s: s.start_s)


def windows_of(outdir: Path) -> list[tuple[int, list]]:
    """A transcript's windows, with their lines."""
    return split_windows(kept_lines(outdir), load_json(progress_file(outdir), {}).get("window_s", 30 * 60.0))


def windows_left(outdir: Path) -> int:
    """How many windows of a transcript still wait for Gemini: 0 once it's all corrected."""
    progress = load_json(progress_file(outdir), {})
    return sum(bool(not_corrected(progress, w, lines)) for w, lines in windows_of(outdir))


def mark_windows(outdir: Path) -> None:
    """Before more lines come into a transcript: the lines its done windows have now are the ones corrected."""
    path = progress_file(outdir)
    progress = load_json(path, {})
    marks = progress.setdefault("lines", {})
    unmarked = [w for w in progress.get("done", []) if str(w) not in marks]
    if not unmarked:
        return
    windows = dict(windows_of(outdir))
    for w in unmarked:
        marks[str(w)] = " ".join(line_mark(s) for s in windows.get(w, []))
    save_json(path, progress)


def with_neighbours(lines: list, wanted: list) -> list:
    """The wanted lines and those AROUND them, in order: what a new line is corrected with."""
    at = {i for i, s in enumerate(lines) if any(s is w for w in wanted)}
    return [s for i, s in enumerate(lines) if any(abs(i - a) <= AROUND for a in at)]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="scribe correct",
        description="Correct a finished transcript with Gemini (listens to the audio).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Usage:")[1],
    )
    parser.add_argument("-o", "--outdir", type=Path, required=False,
                        help="output folder of craig_transcribe.py or phone_transcribe.py")
    parser.add_argument("--audio", type=Path, default=None,
                        help=("the recording: the Craig zip, or the phone audio file. "
                              "Without it Gemini only sees text and fixes far less."))
    parser.add_argument("--speaker-map", type=Path, default=default_speaker_map(), metavar="FILE",
                        help=("Craig only: tracks mapped to SKIP are left out of the audio "
                              "(default config/speaker_map.txt)"))
    parser.add_argument("--glossary", type=Path, default=CONFIG_DIR / "glossary.txt", metavar="FILE",
                        help="names and terms of your campaign (default config/glossary.txt)")
    parser.add_argument("--window-min", type=float, default=None, metavar="MIN",
                        help="minutes of session per call (default 30 with audio, 60 without)")
    parser.add_argument("--model", default=os.environ.get("GEMINI_MODEL", DEFAULT_MODEL),
                        help=f"Gemini model (default {DEFAULT_MODEL}, or $GEMINI_MODEL)")
    parser.add_argument("--think-less", action="store_true",
                        help="ask for less thinking from the start, for a model whose answers come back cut off "
                             "(a window that was cut off is always tried again this way)")
    parser.add_argument("--api-key", default=None,
                        help="default: $GEMINI_API_KEY, then GEMINI_API, GEMINI_API_2, ... in .env")
    parser.add_argument("--daily-limit", type=int, default=20, metavar="N",
                        help="calls per day per key, across all folders (default 20)")
    parser.add_argument("--max-calls", type=int, default=None, metavar="N",
                        help="stop after N calls in this run, e.g. 1 to try it out")
    parser.add_argument("--redo", action="store_true",
                        help="discard earlier corrections and start over")
    parser.add_argument("--undo", action="store_true",
                        help="remove all corrections and restore the uncorrected transcript")
    parser.add_argument("--dry-run", action="store_true",
                        help="show the windows and calls needed; no calls")
    parser.add_argument("--list-models", action="store_true",
                        help="list the Gemini models your key can use, then exit")
    args = parser.parse_args(argv)

    if args.list_models:
        client = make_client(require_keys(args.api_key)[0])
        for m in client.models.list():
            if "generateContent" in (getattr(m, "supported_actions", None) or []):
                print(m.name.removeprefix("models/"))
        return
    if args.outdir is None:
        parser.error("-o/--outdir is required")

    outdir = args.outdir
    jsonl = outdir / "segments.jsonl"
    if not jsonl.exists():
        sys.exit(f"error: {jsonl} not found -- transcribe first")
    info = load_json(outdir / "recording.json", {})
    corrections_path = outdir / CORRECTIONS_FILE
    progress_path = outdir / PROGRESS_FILE
    # a --redo writes a new set here, corrections and progress together; the old set stays in use
    # (and safe from a redo stopped early) until every window is done, then it takes their place
    redo_corrections, redo_progress = outdir / (CORRECTIONS_FILE + REDO), outdir / (PROGRESS_FILE + REDO)

    segments = list(load_done(jsonl).values())
    if args.undo:
        if args.dry_run:
            print("--dry-run: nothing removed.")
            return
        for path in (corrections_path, progress_path, redo_corrections, redo_progress):
            path.unlink(missing_ok=True)
        (outdir / "transcript-uncorrected.txt").unlink(missing_ok=True)
        rewrite(outdir, segments, info)
        print("Corrections removed; transcript.txt is the uncorrected version again.")
        return

    refresh_drops(segments)
    names = speaker_names(outdir)
    kept = sorted((s for s in segments if not s.dropped), key=lambda s: s.start_s)
    if not kept:
        sys.exit("error: no transcribed lines to correct")

    use_audio = args.audio is not None
    window_s = (args.window_min or (30.0 if use_audio else 60.0)) * 60
    # a Craig zip (or its folder): each line from its own microphone ("lines"); a phone recording: as it is
    own_mics = use_audio and (args.audio.suffix.lower() == ".zip" or args.audio.is_dir())
    mode = "lines" if own_mics else "audio" if use_audio else "text"
    glossary = args.glossary.read_text(encoding="utf-8").strip() if args.glossary.exists() else ""

    redoing = args.redo or redo_progress.exists()
    progress = {} if args.redo else load_json(redo_progress if redoing else progress_path, {})
    if mode == "lines" and progress.get("mode") == "audio" and not args.redo:
        # begun before each line came from its own microphone: finished the same way, so the two don't mix
        own_mics, mode = False, "audio"
        print("note: this transcript was begun with everyone's microphones mixed; it's finished that way "
              "(--redo corrects it all again, each line from its own microphone).")
    if args.redo:
        pass                                      # a new set: nothing on disk changes until a window is done
    elif progress and (progress.get("window_s") != window_s or progress.get("mode") != mode):
        sys.exit(f"error: {outdir} was corrected with a different window or mode "
                 f"({progress.get('mode')}, {progress.get('window_s', 0) / 60:g} min). "
                 f"Use the same settings to continue, or --redo to start over.")
    progress.update({"window_s": window_s, "mode": mode, "model": args.model})
    marks, answered = progress.setdefault("lines", {}), progress.setdefault("answered", {})
    done = set(progress.get("done", []))
    corrections_out, progress_out = (redo_corrections, redo_progress) if redoing else (corrections_path, progress_path)
    corrections = {} if args.redo else load_json(corrections_out, {})

    def finish_redo() -> None:
        """Every window of the redo done: its set takes the old one's place, corrections first."""
        if redoing:
            save_json(redo_corrections, corrections)
            redo_corrections.replace(corrections_path)
            redo_progress.replace(progress_path)

    windows = split_windows(kept, window_s)
    for w, lines in windows:                       # corrected before the lines were kept track of
        if w in done:
            marks.setdefault(str(w), " ".join(line_mark(s) for s in lines))
    # each window to do: all its lines, and those Gemini hasn't seen
    pending = [(w, lines, new) for w, lines in windows if (new := not_corrected(progress, w, lines))]

    pool = KeyPool(lambda: api_keys(args.api_key), args.daily_limit, args.model, make_client)
    print(f"{len(kept)} lines in {len(windows)} window(s) of {window_s / 60:g} min "
          f"({mode}, model {args.model}); {len(pending)} still to do, "
          f"{len(pool.keys)} API key(s) with {pool.left_today()} call(s) left today.")
    if not glossary:
        print(f"  note: no glossary at {args.glossary} -- names and game terms will be guessed")
    if args.dry_run or not pending:
        if args.dry_run:
            print("--dry-run: nothing written.")
        else:
            save_json(progress_out, progress)
            finish_redo()
            rewrite(outdir, segments, info)
            print("All windows done.")
        return
    if args.redo:                                  # begun: the next run carries the redo on, even if none is done today
        save_json(redo_corrections, {})
        save_json(redo_progress, progress | {"done": []})
    require_keys(args.api_key)
    if pool.current() is None:
        sys.exit("Daily call limit reached on every key; run the same command again tomorrow.")

    if use_audio:
        require_ffmpeg()
    speaker_map = load_speaker_map(args.speaker_map) if args.speaker_map else None
    scratch = Path(tempfile.mkdtemp(prefix="llm_"))
    calls = 0
    out_of_calls = False
    too_busy = 0                                           # windows in a row Google was too busy for
    try:
        audio_src = AudioSource(args.audio, scratch, speaker_map, info) if use_audio else None
        for w, window_lines, new in pending:
            if out_of_calls or (args.max_calls and calls >= args.max_calls):
                print("Stopping here (call limit); run the same command again to continue.")
                break
            start = w * window_s
            end = start + window_s
            again = w in done                              # corrected before; lines came in since
            lines = with_neighbours(window_lines, new) if again else window_lines
            wanted = {f"{s.track_index}:{s.chunk_id}" for s in new}
            ids = {i: seg for i, seg in enumerate(lines, start=1)}
            speakers = sorted({names.get(s.speaker, s.speaker) for s in lines})
            clips = None
            if own_mics:                                   # each line, then its own clip: no times to go by
                audio = None
                clips = [(f"{i} | {names.get(seg.speaker, seg.speaker)} | {seg.text}", clip)
                         for (i, seg), clip in zip(ids.items(), audio_src.cut_each(lines, w))]
                prompt = build_prompt(glossary, speakers, [], use_audio, each=True)
            else:
                audio = audio_src.cut(start, end, w) if audio_src else None
                text_lines = [f"{i} | {fmt_timestamp(seg.start_s - start, comma=False)[:-4]}-"
                              f"{fmt_timestamp(seg.end_s - start, comma=False)[:-4]} | "
                              f"{names.get(seg.speaker, seg.speaker)} | {seg.text}" for i, seg in ids.items()]
                prompt = build_prompt(glossary, speakers, text_lines, use_audio)

            label = f"{fmt_timestamp(start, comma=False)[:-4]}-{fmt_timestamp(end, comma=False)[:-4]}"
            fixes = None
            busy = 0                                       # times Google was busy for this window
            think_less = args.think_less
            while fixes is None:
                picked = pool.current()
                if picked is None and (rest := pool.wait_s()) is not None:
                    print(f"  every key is at Google's per-minute limit; waiting {rest:.0f} s ...")
                    time.sleep(rest + 1)
                    continue
                if picked is None:
                    print("no key has calls left.")
                    out_of_calls = True
                    break
                key_label, client = picked
                print(f"  window {label}: {len(new)} {'new ' if again else ''}lines ({key_label}) ...", end=" ", flush=True)
                pool.count_call(key_label)
                calls += 1
                try:
                    fixes, model = ask_gemini(client, args.model,
                                              SYSTEM_LINES if own_mics else SYSTEM_AUDIO if use_audio else SYSTEM_TEXT,
                                              prompt, audio, clips, think_less)
                except Exception as exc:  # noqa: BLE001 -- keep what's done, report, move on
                    if is_quota_error(exc):
                        print(f"{key_label} was turned away (quota); trying the next key.")
                        pool.mark_exhausted(key_label, exc)
                        continue
                    if is_bad_key(exc):
                        print(f"{key_label} isn't accepted; trying the next key.")
                        pool.mark_exhausted(key_label, exc)
                        continue
                    print(f"failed.\n    {type(exc).__name__}: {str(exc)[:600]}")
                    unfinished = isinstance(exc, CutShort) or "Timeout" in type(exc).__name__
                    if (unfinished or is_transient(exc)) and busy < (len(BUSY_WAITS_S) if unfinished or not too_busy else 0):
                        if unfinished:                      # it thought for too long: waiting wouldn't help
                            think_less = True
                            print("    The answer did not come whole; trying again with less thinking.")
                        else:
                            print(f"    Google is busy; trying again in {BUSY_WAITS_S[busy]} s.")
                            time.sleep(BUSY_WAITS_S[busy])
                        busy += 1
                        continue
                    if is_transient(exc) and not unfinished:
                        too_busy += 1
                        if too_busy > 1:
                            print("    Google is still busy, and each try uses up one of the day's calls: stopping. "
                                  "Run the same command again later; it carries on.")
                            out_of_calls = True
                            break
                    code = getattr(exc, "code", None)
                    if isinstance(code, int) and 400 <= code < 500:
                        # Wrong model name, bad key, rejected request: every
                        # window would fail the same way, so don't spend more calls.
                        print("    This error won't go away by retrying; stopping. "
                              "Check --model (see --list-models) and the API key.")
                        out_of_calls = True
                    else:
                        print("    Probably temporary; this window will be retried on re-run.")
                    break
            if fixes is None:
                if out_of_calls:
                    break
                continue
            too_busy = 0

            if swapped(args.model, model) and model not in answered.values():
                print(f"\n    note: {model} answered, not {args.model}: Google may have retired it. "
                      "See --list-models, and --model to choose another.\n   ", end=" ")
            changed = dropped = turned_away = overlong = 0
            for key in wanted if again else ():             # a line whose words changed: what was made for the old ones goes
                corrections.pop(key, None)
            for fix in fixes:
                seg = ids.get(fix.get("id"))
                if seg is None:
                    continue  # an id Gemini made up
                key = f"{seg.track_index}:{seg.chunk_id}"
                if key not in wanted:
                    continue  # sent only for what the talk is about: corrected already
                text = (fix.get("text") or "").strip()
                if fix.get("drop") and use_audio:
                    corrections[key] = {"drop": True, "was": seg.text}
                    dropped += 1
                elif text and text != seg.text.strip():
                    if borrowed(text, seg.text, [s.text for s in lines if s is not seg]):
                        turned_away += 1               # another line's words: the line keeps its own
                        continue
                    if too_long(text, seg.end_s - seg.start_s):
                        overlong += 1                  # more than anyone could say in that time: made up
                        continue
                    corrections[key] = {"text": text, "was": seg.text}
                    changed += 1
            away = f", {turned_away} turned away (another line's words)" if turned_away else ""
            away += f", {overlong} turned away (more words than its audio could hold)" if overlong else ""
            print(f"{changed} corrected, {dropped} marked as no speech{away}")
            done.add(w)
            progress["done"] = sorted(done)
            marks[str(w)] = " ".join(line_mark(s) for s in window_lines)
            if model:
                answered[str(w)] = model
            save_json(corrections_out, corrections)
            save_json(progress_out, progress)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    remaining = sum(bool(not_corrected(progress, w, lines)) for w, lines in windows)
    if not remaining:
        finish_redo()
    elif redoing:
        print(f"The redo is kept in {redo_corrections.name} until every window is done; "
              "the transcript uses the corrections from before until then.")
    rewrite(outdir, segments, info)
    if corrections:
        print(f"\n{len(corrections)} correction(s) in {corrections_path}.")
        print("transcript.txt is corrected; transcript-uncorrected.txt is the original.")
    elif done:
        print("\nGemini found nothing to correct.")
    else:
        print("\nNo corrections yet -- no window was completed (see the error above).")
    if remaining:
        print(f"{remaining} window(s) left -- run the same command again (tomorrow if the "
              f"daily limit is reached) to continue.")
    if too_busy > 1:
        sys.exit(BUSY_EXIT)
