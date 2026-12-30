"""
`scribe update` -- everything after a session, in one command.

Usage:
    scribe update --dry-run          # what it would do, and how many LLM calls: nothing runs
    scribe update                    # bring everything up to date
    scribe update data/recordings/craig-XYZ.sesx.zip --session 20   # that recording, numbered 20
    scribe update PART1.sesx.zip PART2.sesx.zip --session 21        # one evening in two recordings
    scribe update --skip correct     # leave a step out (may be repeated: --skip rules --skip stories)

The steps, in order, each doing only what's new:

    transcribe  each Craig zip in data/recordings with no transcript yet,
                and the clips an earlier run failed on                   (scribe craig)
    correct     each session not fully corrected, with its recording     (scribe correct)
    rules       the rules in the sessions not read yet                    (scribe rules extract)
    npcs        the NPCs in them                                          (scribe npcs find)
    places      the places in them                                        (scribe places find)
    items       the items in them                                         (scribe items find)
    links       the links between the party, NPCs, places and items       (scribe links find)
    recaps      a "Previously on..." for each session without one, or
                whose lines changed since (not one corrected by hand)    (scribe recaps write)
    stories     the characters' stories not read yet, or changed          (scribe stories read)
    levels      the class and level of a character without one yet       (scribe levels read)
    knowledge   the newest session (or those since the last one read), read in full for
                what to ask you and propose on the Knowledge page       (scribe knowledge read)
    details     the deals, items, places, NPCs, clues and loot of each session
                in full, for the summaries to download: the most calls, so last   (scribe details read)
    index       new or changed files and all of the above, for the chats  (scribe rag ingest)

Run it again any time: what's done is skipped. When the daily Gemini quota runs
out, a step stops and the next run carries on where it stopped. When Google is too
busy to answer, the recaps, stories, levels, knowledge and details still to come are
left for the next run: every try uses up one of the day's calls. A session whose
correction isn't finished isn't read for rules, NPCs or places yet: read before
its names are fixed, it would have to be read again. The same goes for one with
clips that failed to transcribe: they're tried again each run, and given up after
three. A phone recording needs `scribe phone` first (it asks how many speakers);
`scribe update` then does the rest.
"""

from __future__ import annotations

import argparse
import gc
import re
import socket
import sys
import traceback
import zipfile
from pathlib import Path

from ..llm.base import BUSY_EXIT
from ..rag.config import DEFAULT_CONFIG, load_config

STEPS = ("transcribe", "correct", "rules", "npcs", "places", "items", "links", "recaps", "stories", "levels",
         "knowledge", "details", "index")
READERS = ("recaps", "stories", "levels", "knowledge", "details")    # by the stronger models, which have few calls a day
TITLES = {"transcribe": "Transcribe new recordings", "correct": "Correct them with Gemini",
          "rules": "Find the rules in the sessions", "npcs": "Find the NPCs", "places": "Find the places", "items": "Find the items",
          "links": "Find the links between them", "recaps": "Write the recaps", "details": "Read the sessions in detail",
          "stories": "Read the characters' stories", "levels": "Read the classes and levels", "knowledge": "Read the new session for the Knowledge page", "index": "Index it all for the chats"}
CRAIG_ZIP = re.compile(r"craig-([A-Za-z0-9]+)-.*\.zip$", re.IGNORECASE)


def craig_id(path: Path) -> str | None:
    """
    A Craig zip's recording id: from its name (craig-ID-key.sesx.zip), else from the info.txt
    inside it, since Craig also names its downloads by the key alone. None: not a Craig zip.
    """
    m = CRAIG_ZIP.match(path.name)
    if m:
        return m.group(1)
    first = ""
    try:
        with zipfile.ZipFile(path) as z:
            info = next((n for n in z.namelist() if n.rsplit("/", 1)[-1] == "info.txt"), None)
            if info:
                first = (z.read(info).decode("utf-8", "replace").splitlines() or [""])[0]
    except (OSError, zipfile.BadZipFile):
        pass
    m = re.match(r"Recording\s+(\S+)", first)
    return m.group(1) if m else None


def recording_id(path: Path) -> str:
    """The folder a Craig zip is transcribed into: its recording id, else its file name."""
    return craig_id(path) or path.name.split(".")[0]


def server_running(config) -> bool:
    """Whether something answers on the site's port (scribe serve, most likely)."""
    try:
        with socket.create_connection(("127.0.0.1", config.server.port), timeout=0.5):
            return True
    except OSError:
        return False


def run(main, argv: list[str]) -> bool:
    """One of the other commands, as if typed. False when it stopped with an error."""
    return run_code(main, argv) == 0


def run_code(main, argv: list[str]) -> int:
    """`run`, giving the command's exit code: 0, or BUSY_EXIT when a busy Google stopped it, or another."""
    try:
        main(argv)
    except SystemExit as exc:
        if exc.code not in (None, 0):
            if isinstance(exc.code, str):
                print(exc.code, file=sys.stderr)
                return 1
            return exc.code
    except Exception:  # noqa: BLE001 -- one step failing shouldn't stop the others
        traceback.print_exc()
        return 1
    return 0


def phone_audio(outdir: Path, recordings: Path) -> Path | None:
    """The recording a phone transcript was made from: where scribe phone read it, or in data/recordings."""
    from ..correction.corrector import load_json
    from ..transcription.phone import AUDIO_FILE
    info = load_json(outdir / "recording.json", {})
    size = str(info.get("Size bytes", ""))
    where = load_json(outdir / AUDIO_FILE, {}).get("path")
    for path in ([Path(where)] if where else []) + ([recordings / info["Source"]] if info.get("Source") else []):
        if path.is_file() and (not size or str(path.stat().st_size) == size):
            return path
    return None


def min_gap_of(outdir: Path) -> list[str]:
    """The --min-gap a folder was transcribed with: scribe craig goes on with that one only."""
    from ..correction.corrector import load_json
    from ..transcription.pipeline import LEGACY_MIN_GAP_S
    return ["--min-gap", str(load_json(outdir / "recording.json", {}).get("Min gap s", f"{LEGACY_MIN_GAP_S:g}"))]


def rewrite_overlong(outdir: Path, dry_run: bool) -> int:
    """The transcript written again when it carries corrections with more words than their audio could hold
    (outputs.turned_away), from before they were checked: no AI. Returns how many lines."""
    from ..correction.corrector import load_json, rewrite
    from ..transcription.outputs import needs_rewriting
    from ..transcription.pipeline import load_done
    segments = list(load_done(outdir / "segments.jsonl").values())
    lines = needs_rewriting(segments, outdir)
    if lines and not dry_run:
        rewrite(outdir, segments, load_json(outdir / "recording.json", {}))
    return lines


def reading_calls(config, session_id: str) -> int:
    """The LLM calls reading one session again takes: its rules, NPCs, places, items and links."""
    from ..rag.lore import Lore, plan_item_search, plan_link_search, plan_npc_search, plan_place_search
    from ..rag.party import Party
    from ..rag.rules import Rules, plan_extraction
    party = Party(config)
    lore = Lore(config, party)
    plans = [plan(lore, [session_id], True) for plan in (plan_npc_search, plan_place_search, plan_item_search, plan_link_search)]
    return sum(len(p["todo"]) for plan in [*plans, plan_extraction(Rules(config, party), [session_id], True)] for p in plan)


def still_to_do(config, steps: list[str], craig: list[tuple[Path, Path]]) -> list[str]:
    """What a next run would still do: corrections and LLM calls a quota (or an error) cut short."""
    from ..rag.lore import Lore, plan_item_search, plan_link_search, plan_npc_search, plan_place_search
    from ..rag.party import Party
    from ..rag.rules import Rules, plan_extraction
    from ..transcription.pipeline import failed_clips
    from .correct import windows_left
    calls = lambda plan: sum(len(p["todo"]) for p in plan)   # noqa: E731
    party = Party(config)
    lore = Lore(config, party)
    left = []
    if "transcribe" in steps:
        left += [f"{n} clip{'s' if n > 1 else ''} of {d.name} that failed to transcribe" for d, _ in craig
                 if (n := len(failed_clips(d)))]
    if "correct" in steps:
        left += [f"correcting {d.name} ({n} window{'s' if n > 1 else ''})" for d, _ in craig if (n := windows_left(d))]
    for step, what, count in (("rules", "rules", lambda: calls(plan_extraction(Rules(config, party)))),
                              ("npcs", "NPCs", lambda: calls(plan_npc_search(lore))),
                              ("places", "places", lambda: calls(plan_place_search(lore))),
                              ("items", "items", lambda: calls(plan_item_search(lore))),
                              ("links", "links", lambda: calls(plan_link_search(lore))),
                              ("details", "details", lambda: calls(p for s in party.sessions() if (p := lore.details.plan(s))))):
        if step in steps and (n := count()):
            left.append(f"finding the {what} ({n} call{'s' if n > 1 else ''})")
    return left


def free_gpu() -> None:
    """Hand back what transcribing held on the GPU, before the index needs it."""
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def correct_args(outdir: Path, audio: Path) -> list[str]:
    """`scribe correct` for a folder, carrying on as it was started (with the audio or not, same windows)."""
    from ..correction.corrector import load_json, progress_file
    progress = load_json(progress_file(outdir), {})
    argv = ["-o", str(outdir)]
    if progress.get("mode") != "text":
        argv += ["--audio", str(audio)]
    if progress.get("window_s"):
        argv += ["--window-min", f"{progress['window_s'] / 60:g}"]
    return argv


def update(args) -> int:
    from . import correct as correct_cli
    from . import details as details_cli
    from . import knowledge as knowledge_cli
    from . import levels as levels_cli
    from . import craig as craig_cli
    from . import npcs as npcs_cli
    from . import items as items_cli
    from . import links as links_cli
    from . import places as places_cli
    from . import rag as rag_cli
    from . import recaps as recaps_cli
    from . import rules as rules_cli
    from . import stories as stories_cli
    from ..transcription.phone import limit_of
    from ..transcription.pipeline import failed_clips

    config = load_config(args.config)
    skip = {s for x in args.skip or [] for s in x.split(",") if s}
    if skip - set(STEPS):
        sys.exit(f"error: no step called {', '.join(sorted(skip - set(STEPS)))}. The steps: {', '.join(STEPS)}")
    steps = [s for s in STEPS if s not in skip]
    dry = ["--dry-run"] if args.dry_run else []
    conf = ["--config", str(args.config)]
    transcripts = config.path(config.sources.transcripts)
    recordings = config.root / "data" / "recordings"

    zips = {rid: p for p in sorted(recordings.glob("*.zip")) if (rid := craig_id(p))}
    named: set[str] = set()       # the recordings given by name: --session numbers these
    for given in args.recordings:
        if given.suffix.lower() != ".zip":
            sys.exit(f"error: {given} isn't a Craig zip. For a phone recording, run scribe phone first "
                     "(it asks how many speakers), then scribe update.")
        if not given.is_file():
            sys.exit(f"error: {given} not found")
        zips[recording_id(given)] = given
        named.add(recording_id(given))
    new = [(rid, z) for rid, z in zips.items() if not (transcripts / rid / "transcript.json").is_file()]
    numbered = {rid for rid, _ in new if rid in named or not named} if args.session is not None else set()
    if args.session is not None and (not numbered or (not named and len(new) != 1)):
        sys.exit("error: --session numbers the one new recording, but there "
                 + (f"are {len(new)}: give the zip too, as in scribe update ZIP --session N "
                    "(both zips, when they are two parts of one session)" if new and not named
                    else "is none: number a session on the site's Sessions page instead"))

    def craig_sessions() -> list[tuple[Path, Path]]:
        """The transcribed Craig sessions with their zip, which can be corrected."""
        return [(d, zips[d.name]) for d in transcribed() if d.name in zips]

    def transcribed() -> list[Path]:
        return [d for d in (sorted(transcripts.iterdir()) if transcripts.is_dir() else []) if (d / "segments.jsonl").is_file()]

    def phone_sessions() -> list[tuple[Path, Path | None]]:
        """The transcribed phone recordings with their audio (None: not found), but for trials of the first minutes."""
        return [(d, phone_audio(d, recordings)) for d in transcribed()
                if (d / "diarization.json").is_file() and not limit_of(d)]

    busy = False                  # Google was too busy to answer: the readings after it wait for the next run
    waiting: list[str] = []

    def ask(main, argv: list[str]) -> bool:
        nonlocal busy
        code = run_code(main, argv)
        busy = busy or code == BUSY_EXIT
        return code == 0

    trouble: list[str] = []
    held: list[str] = []          # sessions still being transcribed or corrected: not read for rules, NPCs or places yet
    if args.dry_run:
        print("A dry run: nothing is transcribed, corrected or sent to a language model.")
    up = server_running(config)

    for n, step in enumerate(steps, 1):
        print(f"\n== {n}/{len(steps)}  {TITLES[step]} ==", flush=True)

        if busy and step in READERS:
            print("Left for the next run: Google is too busy, and every try uses up one of the day's calls.")
            waiting.append(TITLES[step].lower())
            continue

        if step == "transcribe":
            again = [(d, z, len(failed_clips(d))) for d, z in craig_sessions() if failed_clips(d)]
            on_phone = [(d, audio, len(failed_clips(d))) for d, audio in phone_sessions() if failed_clips(d)]
            for d, audio, n_failed in on_phone:
                print(f"{d.name}: {n_failed} clip(s) failed to transcribe. Run this to try them again:\n"
                      f'  scribe phone "{audio or "THE RECORDING"}" -o "{d}"')
            if not new and not again:
                print(f"Nothing new: every Craig zip in {recordings} has its transcript.")
                held += [d.name for d, _, _ in on_phone]
                continue
            if up:
                print("Note: scribe serve is running and shares the GPU, so transcribing is slower. "
                      "Stop it (Ctrl+C in its window) for a long recording.")
            for rid, z in new:
                outdir = transcripts / rid
                print(f"{z.name} -> {outdir}")
                if args.dry_run:
                    continue
                argv = [str(z), "-o", str(outdir)] + (["--session", str(args.session)] if rid in numbered else [])
                if not run(craig_cli.main, argv):
                    print("\nTranscribing stopped, so nothing after it runs. Fix what it says, then run "
                          "scribe update again: it carries on where it stopped.", file=sys.stderr)
                    return 1
            for d, z, n_failed in again:
                print(f"{d.name}: {n_failed} clip(s) failed to transcribe in an earlier run: trying them again")
                if not args.dry_run and not run(craig_cli.main, [str(z), "-o", str(d), *min_gap_of(d)]):
                    trouble.append(f"transcribing the clips of {d.name} that failed")
            if not args.dry_run:
                missing = [d.name for d, _ in craig_sessions() if failed_clips(d)]
                if missing:
                    print(f"\nClips still failing: {', '.join(missing)}. Those sessions are read for rules, NPCs and "
                          "places once every clip is in: run scribe update again. A clip that fails three times is given up.")
                held += missing + [d.name for d, _, _ in on_phone]
            free_gpu()

        elif step == "correct":
            for d in transcribed():
                lines = rewrite_overlong(d, args.dry_run)
                if not lines:
                    continue
                n_calls = reading_calls(config, d.name)
                print(f"{d.name}: {lines} line(s) had a correction with more words than anyone could say in that time. "
                      f"{'They go' if args.dry_run else 'They went'} back to the speech model's words, and the session "
                      f"is read again below ({n_calls} LLM call(s){', not counted there yet' if args.dry_run else ''}).")
            todo = [(d, z) for d, z in craig_sessions() if correct_cli.windows_left(d)]
            for d, audio in phone_sessions():
                if correct_cli.windows_left(d) and audio:
                    todo.append((d, audio))
                elif correct_cli.windows_left(d):
                    print(f"{d.name}: its recording isn't where it was, so it isn't corrected. To do it: "
                          f'scribe correct -o "{d}" --audio THE_RECORDING')
            if args.dry_run and new and "transcribe" in steps:
                print(f"After transcribing: {', '.join(rid for rid, _ in new)}.")
            if not todo:
                print("Every session transcribed so far is corrected.")
                continue
            for d, z in todo:
                if busy:
                    print("Google is too busy: the other sessions wait for the next run.")
                    break
                print(f"{d.name}:")
                if not ask(correct_cli.main, correct_args(d, z) + dry):
                    trouble.append(f"correcting {d.name}")
            if args.dry_run:
                print("Once corrected, a session already read for rules, NPCs or places is read again, so the "
                      "names are right (what was edited on the site is kept). The steps below don't count those calls yet.")
            if not args.dry_run:
                unfinished = [d.name for d, _ in todo if correct_cli.windows_left(d)]
                held += [name for name in unfinished if name not in held]
                if unfinished:
                    print(f"\nNot finished: {', '.join(unfinished)}. Those sessions are read for rules, NPCs and places "
                          "once they are, so their names are right: run scribe update again (tomorrow, if the "
                          "daily limit stopped it).")

        elif step in ("rules", "npcs", "places", "items", "links"):
            sessions: list[str] = []
            if held:
                from ..rag.lore import Lore
                from ..rag.party import Party
                party = Party(config)      # the finders read a session's notes too, and sessions with only notes
                every = party.sessions() if step == "rules" else Lore(config, party).reading_sessions()
                sessions = [s["id"] for s in every if s["id"] not in held]
                if not sessions:
                    print("Every session is still being transcribed or corrected: nothing to read yet.")
                    continue
            only = [x for sid in sessions for x in ("--session", sid)]
            main, command = {"rules": (rules_cli.main, "extract"), "npcs": (npcs_cli.main, "find"),
                             "places": (places_cli.main, "find"), "items": (items_cli.main, "find"),
                             "links": (links_cli.main, "find")}[step]
            if not run(main, conf + [command, "--no-index", *only, *dry]):
                trouble.append(TITLES[step].lower())

        elif step == "recaps":     # a session still being corrected waits, like the finders: all its recordings
            only = []
            if held:
                from ..rag.party import Party
                from ..rag.recaps import story_sessions
                only = [x for s in story_sessions(Party(config).sessions()) if not set(s["parts"]) & set(held)
                        for x in ("--session", s["key"])]
                if not only:
                    print("Every session is still being transcribed or corrected: nothing to recap yet.")
                    continue
            if not ask(recaps_cli.main, conf + ["write", *only, *dry]):
                trouble.append("writing the recaps")

        elif step == "details":
            only = []
            if held:
                from ..rag.party import Party
                only = [x for s in Party(config).sessions() if s["id"] not in held for x in ("--session", s["id"])]
                if not only:
                    print("Every session is still being transcribed or corrected: nothing to read yet.")
                    continue
            if not ask(details_cli.main, conf + ["read", *only, *dry]):
                trouble.append("reading the sessions in detail")

        elif step == "stories":
            if not ask(stories_cli.main, conf + ["read", *dry]):
                trouble.append("reading the stories")

        elif step == "levels":     # once each: after that they go up on the site, by milestones
            if not ask(levels_cli.main, conf + ["read", *dry]):
                trouble.append("reading the levels")

        elif step == "knowledge":
            hold = [x for name in held for x in ("--hold", name)]
            if not ask(knowledge_cli.main, conf + ["read", *hold, *dry]):
                trouble.append("reading the session for the Knowledge page")

        elif step == "index":
            if args.dry_run:
                print("New or changed files in data/documents and data/transcripts, and what the steps above "
                      "found. On this PC: no LLM calls.")
                continue
            if not run(rag_cli.main, conf + ["ingest"]):
                trouble.append("indexing")

    print()
    if args.dry_run:
        print("Run scribe update without --dry-run to do it.")
        return 0
    left = still_to_do(config, steps, craig_sessions() + [(d, a) for d, a in phone_sessions() if a])
    if trouble:
        print(f"These had an error (see above): {'; '.join(trouble)}.")
    if busy:
        print("Google was too busy, so it stopped asking to keep the calls you have left"
              + (f". Not tried: {'; '.join(waiting)}" if waiting else "") + ". Run scribe update again in an hour or so.")
    if left:
        print(f"Still to do: {'; '.join(left)}. Run scribe update again (tomorrow, if the daily quota stopped it): "
              "it carries on where it stopped.")
    elif not trouble:
        print("Everything is up to date.")
    if up and "index" in steps:
        print("scribe serve is running: restart it (Ctrl+C, then scribe serve) so the site's chats use the new index.")
    return 1 if trouble else 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe update", description="Everything after a session, in one command.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("recordings", nargs="*", type=Path,
                        help="Craig zips to transcribe (default: the new ones in data/recordings)")
    parser.add_argument("--session", type=int, default=None,
                        help="the campaign's session number, for the one new recording, or for the zips given")
    parser.add_argument("--skip", action="append", metavar="STEP", help=f"leave a step out: {', '.join(STEPS)}")
    parser.add_argument("--dry-run", action="store_true", help="say what it would do, without doing it")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sys.exit(update(parser.parse_args(argv)))
