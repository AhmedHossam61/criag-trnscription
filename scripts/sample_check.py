"""
A 5-minute transcription check for Gemini to judge: the five players' microphones mixed into one
mp3, and a prompt with what the speech model wrote (VERSION A), what Gemini's correction made of it
(VERSION B), the lines the filters dropped, and the glossary.

    .venv-qwencleo\\Scripts\\python scripts\\sample_check.py data\\experiments\\s20-greedy ^
        --beams data\\experiments\\s20-beams4 --session 20 --start 7680

The first folder is a `scribe craig --start S --limit S+300` run that `scribe correct` has been
over; --beams adds a second, uncorrected run of the same stretch (VERSION A4, --beams 4) so Gemini
can say whether the slower setting is worth it. It writes into data/experiments/gemini-check:
sessionN_HH-MM-SS_to_HH-MM-SS.mp3 (when --audio gives the Craig zip and the mp3 isn't there yet)
and sessionN_HH-MM-SS_check.txt. Give Gemini both, and bring its answer back.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "experiments" / "gemini-check"
LENGTH = 300
PLAYERS = ("Dungeon Master", "Kael", "Vaelor", "Arnok", "Thalion", "Riven")

HEAD = """# Transcription check: a 5-minute sample

You are checking the quality of an automatic transcription system. Attached is the audio:
{clip}, five minutes of a Dungeons & Dragons game played on Discord in
Egyptian Arabic mixed with English game terms (spells, items, "cast", "roll", "initiative"...).
It is {t0} to {t1} of Session {session}; times below count from the start of the clip.

How the system works:
1. Each player has their own microphone track (Discord bot "Craig"); the clip mixes the five players'
   tracks so you hear them together. Speaker names come from the track, so they should be right
   unless a voice leaks into another's microphone.
2. Each track is cut into stretches of speech and transcribed locally by QwenCleo-ASR (Qwen3-ASR
   1.7B fine-tuned on Egyptian Arabic and Arabic/English code-switching; it should keep English
   words in Latin letters): that is VERSION A below.{a4}
3. {model} then corrects the text in 30-minute windows, hearing each line from that speaker's own
   microphone, with the campaign's glossary (at the end): that is VERSION B, what the players
   actually read and what the search and chats use.
4. Filters drop lines that look like invented speech (DROPPED LINES).

Please listen to the whole clip and compare it with {versions}, line by line. Be strict and
concrete; quote exactly; if a part is too unclear to judge, say so rather than guess.

Return, in English (quoting the Arabic as it is):

1. Scores, for {each} separately: overall accuracy from 1 to 10, and a rough word
   error rate in percent.
2. A table of every error you find in VERSION B, and the ones in VERSION A that B didn't fix:
   | time | speaker | what was actually said | what we wrote | kind | serious? |
   Kinds: misheard word; misheard name (character, NPC, place, item); English game term written
   wrong or in Arabic letters; line missing (speech with no line at all); invented line (text
   nobody said); wrong speaker; split or merged wrongly; Gemini changed the meaning
   (over-correction); dropped line that was real speech.
   "Serious" means it changes who did what, a name, a number, or a game fact.
3. Did Gemini's correction (B) make things better or worse than the speech model (A), and where it went wrong.{a4ask}
4. Patterns: what goes wrong again and again, in order of how much it hurts.
5. Concrete fixes, most useful first: lines to add to the glossary (in its own style: "Term --
   what it is / how it gets misheard"), instructions to give the correcting model, and anything
   about the audio or the speech model's settings you can tell from the clip.
"""
A4 = """
   VERSION A4 is the same speech model run again with beam search (4 candidates, about 2-3 times
   slower), before any correction."""
A4ASK = """
   And is VERSION A4 better than VERSION A, by enough to be worth running three times slower?"""


def clock(t: float) -> str:
    t = int(t)
    return "%02d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


def segments(folder: Path, t0: float) -> list[dict]:
    data = json.loads((folder / "transcript.json").read_text(encoding="utf-8"))
    return sorted((s for s in data["segments"] if t0 <= s["start_s"] < t0 + LENGTH), key=lambda s: s["start_s"])


def lines(segs: list[dict], t0: float, field) -> str:
    rel = lambda s: "%02d:%02d" % divmod(int(s["start_s"] - t0), 60)
    out = [f"[{rel(s)}] {s['speaker']}: {field(s)}" for s in segs]
    return "\n".join(out) or "(none in this window)"


def mix(zip_path: Path, clip: Path, t0: float, speaker_map: dict[str, str]) -> None:
    """The players' tracks from the Craig zip, cut to the stretch and mixed into one mp3."""
    from craig_transcriber.transcription.speakers import map_speaker
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(zip_path) as z:
        tracks = []
        for name in z.namelist():
            if not name.endswith(".flac"):
                continue
            user = Path(name).stem.split("-", 1)[-1]
            if map_speaker(user, speaker_map) in PLAYERS:
                target = Path(tmp) / Path(name).name
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                tracks.append(target)
        if not tracks:
            sys.exit("error: none of the players' tracks are in that zip")
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        for t in tracks:
            cmd += ["-ss", str(t0), "-t", str(LENGTH), "-i", str(t)]
        cmd += ["-filter_complex", f"amix=inputs={len(tracks)}:normalize=0,loudnorm=I=-16",
                "-ac", "1", "-ar", "24000", "-b:a", "64k", str(clip)]
        subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="the corrected sample run (scribe craig --start ... then scribe correct)")
    parser.add_argument("--beams", type=Path, default=None, help="the same stretch run with --beams 4 (uncorrected)")
    parser.add_argument("--session", required=True, help="the campaign's session number, e.g. 20")
    parser.add_argument("--start", type=float, required=True, metavar="SECONDS", help="where the stretch starts")
    parser.add_argument("--audio", type=Path, default=None, help="the Craig zip, to make the mp3 if it isn't there")
    args = parser.parse_args()

    from craig_transcriber.transcription.speakers import default_speaker_map, load_speaker_map
    t0 = args.start
    stem = f"session{args.session}_{clock(t0).replace(':', '-')}"
    clip = OUT / f"{stem}_to_{clock(t0 + LENGTH).replace(':', '-')}.mp3"
    OUT.mkdir(parents=True, exist_ok=True)
    if not clip.exists():
        if not args.audio:
            sys.exit(f"error: {clip.name} isn't there yet: give --audio with the Craig zip to make it")
        speakers = default_speaker_map()
        mix(args.audio, clip, t0, load_speaker_map(speakers) if speakers else {})

    segs = segments(args.folder, t0)
    if not segs:
        sys.exit(f"error: {args.folder} has no lines between {clock(t0)} and {clock(t0 + LENGTH)}: is --start right?")
    progress = json.loads((args.folder / "llm_progress.json").read_text(encoding="utf-8")) \
        if (args.folder / "llm_progress.json").exists() else {}
    if not progress.get("done"):
        print(f"note: {args.folder} hasn't been corrected yet (scribe correct): VERSION B will be the same as A")
    kept = [s for s in segs if not s["dropped"]]
    model = " and ".join(sorted(set(progress.get("answered", {}).values()))) or progress.get("model", "Gemini")
    parts = [HEAD.format(clip=clip.name, t0=clock(t0), t1=clock(t0 + LENGTH), session=args.session, model=model,
                         a4=A4 if args.beams else "", a4ask=A4ASK if args.beams else "",
                         versions="all three versions" if args.beams else "both versions",
                         each="VERSION A, VERSION A4 and VERSION B" if args.beams else "VERSION A and VERSION B"),
             "=== VERSION B: the final transcript (after Gemini's correction) ===",
             lines(kept, t0, lambda s: s["text"]), "",
             "=== VERSION A: the speech model's transcript, before the correction ===",
             lines(kept, t0, lambda s: s.get("original_text") or s["text"]), ""]
    if args.beams:
        beam = [s for s in segments(args.beams, t0) if not s["dropped"]]
        parts += ["=== VERSION A4: the speech model with beam search (4), before any correction ===",
                  lines(beam, t0, lambda s: s.get("original_text") or s["text"]), ""]
    parts += ["=== DROPPED LINES (thrown away as likely hallucinations) ===",
              lines([s for s in segs if s["dropped"]], t0,
                    lambda s: f"{s.get('original_text') or s['text']}   (dropped: {s['drop_reason']})"), "",
              "=== THE GLOSSARY Gemini was given (config/glossary.txt) ===",
              (ROOT / "config" / "glossary.txt").read_text(encoding="utf-8").strip(), ""]
    check = OUT / f"{stem}_check.txt"
    check.write_text("\n".join(parts), encoding="utf-8")
    print(f"Give Gemini these two files:\n  {clip}\n  {check}")


if __name__ == "__main__":
    main()
