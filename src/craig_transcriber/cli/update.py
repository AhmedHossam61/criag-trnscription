"""
`scribe update` -- everything after a session, in one command.

Usage:
    scribe update --dry-run          # what it would do, and how many LLM calls: nothing runs
    scribe update                    # bring everything up to date
    scribe update data/recordings/craig-XYZ.sesx.zip --session 20   # that recording, numbered 20
    scribe update --skip correct     # leave a step out (may be repeated: --skip rules --skip stories)

The steps, in order, each doing only what's new:

    transcribe  each Craig zip in data/recordings with no transcript yet   (scribe craig)
    correct     each Craig session not fully corrected, with its zip     (scribe correct)
    rules       the rules in the sessions not read yet                    (scribe rules extract)
    npcs        the NPCs in them                                          (scribe npcs find)
    places      the places in them                                        (scribe places find)
    items       the items in them                                         (scribe items find)
    links       the links between the party, NPCs, places and items       (scribe links find)
    recaps      a "Previously on..." for each session without one         (scribe recaps write)
    stories     the characters' stories not read yet, or changed          (scribe stories read)
    levels      the class and level of a character without one yet       (scribe levels read)
    index       new or changed files and all of the above, for the chats  (scribe rag ingest)

Run it again any time: what's done is skipped. When the daily Gemini quota runs
out, a step stops and the next run carries on where it stopped. A session whose
correction isn't finished isn't read for rules, NPCs or places yet: read before
its names are fixed, it would have to be read again. A phone recording needs
`scribe phone` first (it asks how many speakers); `scribe update` then does the rest.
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

from ..rag.config import DEFAULT_CONFIG, load_config

STEPS = ("transcribe", "correct", "rules", "npcs", "places", "items", "links", "recaps", "stories", "levels", "index")
TITLES = {"transcribe": "Transcribe new recordings", "correct": "Correct them with Gemini",
          "rules": "Find the rules in the sessions", "npcs": "Find the NPCs", "places": "Find the places", "items": "Find the items",
          "links": "Find the links between them", "recaps": "Write the recaps",
          "stories": "Read the characters' stories", "levels": "Read the classes and levels", "index": "Index it all for the chats"}
CRAIG_ZIP = re.compile(r"craig-([A-Za-z0-9]+)-.*\.zip$", re.IGNORECASE)


def recording_id(path: Path) -> str:
    """A Craig zip's recording id: from its name, else from the info.txt inside it."""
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
    return m.group(1) if m else path.name.split(".")[0]


def server_running(config) -> bool:
    """Whether something answers on the site's port (scribe serve, most likely)."""
    try:
        with socket.create_connection(("127.0.0.1", config.server.port), timeout=0.5):
            return True
    except OSError:
        return False


def run(main, argv: list[str]) -> bool:
    """One of the other commands, as if typed. False when it stopped with an error."""
    try:
        main(argv)
    except SystemExit as exc:
        if exc.code not in (None, 0):
            if isinstance(exc.code, str):
                print(exc.code, file=sys.stderr)
            return False
    except Exception:  # noqa: BLE001 -- one step failing shouldn't stop the others
        traceback.print_exc()
        return False
    return True


def still_to_do(config, steps: list[str], craig: list[tuple[Path, Path]]) -> list[str]:
    """What a next run would still do: corrections and LLM calls a quota (or an error) cut short."""
    from ..rag.lore import Lore, plan_item_search, plan_link_search, plan_npc_search, plan_place_search
    from ..rag.party import Party
    from ..rag.rules import Rules, plan_extraction
    from .correct import windows_left
    calls = lambda plan: sum(len(p["batches"]) - p["start"] for p in plan)   # noqa: E731
    party = Party(config)
    lore = Lore(config, party)
    left = []
    if "correct" in steps:
        left += [f"correcting {d.name} ({n} window{'s' if n > 1 else ''})" for d, _ in craig if (n := windows_left(d))]
    for step, what, count in (("rules", "rules", lambda: calls(plan_extraction(Rules(config, party)))),
                              ("npcs", "NPCs", lambda: calls(plan_npc_search(lore))),
                              ("places", "places", lambda: calls(plan_place_search(lore))),
                              ("items", "items", lambda: calls(plan_item_search(lore))),
                              ("links", "links", lambda: calls(plan_link_search(lore)))):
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
    from ..correction.corrector import PROGRESS_FILE, load_json
    progress = load_json(outdir / PROGRESS_FILE, {})
    argv = ["-o", str(outdir)]
    if progress.get("mode") != "text":
        argv += ["--audio", str(audio)]
    if progress.get("window_s"):
        argv += ["--window-min", f"{progress['window_s'] / 60:g}"]
    return argv


def update(args) -> int:
    from . import correct as correct_cli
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

    config = load_config(args.config)
    skip = {s for x in args.skip or [] for s in x.split(",") if s}
    if skip - set(STEPS):
        sys.exit(f"error: no step called {', '.join(sorted(skip - set(STEPS)))}. The steps: {', '.join(STEPS)}")
    steps = [s for s in STEPS if s not in skip]
    dry = ["--dry-run"] if args.dry_run else []
    conf = ["--config", str(args.config)]
    transcripts = config.path(config.sources.transcripts)
    recordings = config.root / "data" / "recordings"

    zips = {recording_id(p): p for p in sorted(recordings.glob("*.zip")) if CRAIG_ZIP.match(p.name)}
    for given in args.recordings:
        if given.suffix.lower() != ".zip":
            sys.exit(f"error: {given} isn't a Craig zip. For a phone recording, run scribe phone first "
                     "(it asks how many speakers), then scribe update.")
        if not given.is_file():
            sys.exit(f"error: {given} not found")
        zips[recording_id(given)] = given
    new = [(rid, z) for rid, z in zips.items() if not (transcripts / rid / "transcript.json").is_file()]
    if args.session is not None and len(new) != 1:
        sys.exit("error: --session numbers the one new recording, but there "
                 + (f"are {len(new)}: give the zip too, as in scribe update ZIP --session N" if new
                    else "is none: number a session on the site's Sessions page instead"))

    def craig_sessions() -> list[tuple[Path, Path]]:
        """The transcribed Craig sessions with their zip, which can be corrected."""
        return [(d, zips[d.name]) for d in (sorted(transcripts.iterdir()) if transcripts.is_dir() else [])
                if (d / "segments.jsonl").is_file() and d.name in zips]

    trouble: list[str] = []
    held: list[str] = []          # sessions still being corrected: not read for rules, NPCs or places yet
    if args.dry_run:
        print("A dry run: nothing is transcribed, corrected or sent to a language model.")
    up = server_running(config)

    for n, step in enumerate(steps, 1):
        print(f"\n== {n}/{len(steps)}  {TITLES[step]} ==", flush=True)

        if step == "transcribe":
            if not new:
                print(f"Nothing new: every Craig zip in {recordings} has its transcript.")
                continue
            if up:
                print("Note: scribe serve is running and shares the GPU, so transcribing is slower. "
                      "Stop it (Ctrl+C in its window) for a long recording.")
            for rid, z in new:
                outdir = transcripts / rid
                print(f"{z.name} -> {outdir}")
                if args.dry_run:
                    continue
                argv = [str(z), "-o", str(outdir)] + (["--session", str(args.session)] if args.session is not None else [])
                if not run(craig_cli.main, argv):
                    print("\nTranscribing stopped, so nothing after it runs. Fix what it says, then run "
                          "scribe update again: it carries on where it stopped.", file=sys.stderr)
                    return 1
            free_gpu()

        elif step == "correct":
            todo = [(d, z) for d, z in craig_sessions() if correct_cli.windows_left(d)]
            if args.dry_run and new and "transcribe" in steps:
                print(f"After transcribing: {', '.join(rid for rid, _ in new)}.")
            if not todo:
                print("Every Craig session transcribed so far is corrected.")
                continue
            for d, z in todo:
                print(f"{d.name}:")
                if not run(correct_cli.main, correct_args(d, z) + dry):
                    trouble.append(f"correcting {d.name}")
            if args.dry_run:
                print("Once corrected, a session already read for rules, NPCs or places is read again, so the "
                      "names are right (what was edited on the site is kept). The steps below don't count those calls yet.")
            if not args.dry_run:
                held = [d.name for d, _ in todo if correct_cli.windows_left(d)]
                if held:
                    print(f"\nNot finished: {', '.join(held)}. Those sessions are read for rules, NPCs and places "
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
                    print("Every session is still being corrected: nothing to read yet.")
                    continue
            only = [x for sid in sessions for x in ("--session", sid)]
            main, command = {"rules": (rules_cli.main, "extract"), "npcs": (npcs_cli.main, "find"),
                             "places": (places_cli.main, "find"), "items": (items_cli.main, "find"),
                             "links": (links_cli.main, "find")}[step]
            if not run(main, conf + [command, "--no-index", *only, *dry]):
                trouble.append(TITLES[step].lower())

        elif step == "recaps":     # a session still being corrected waits, like the finders
            only = []
            if held:
                from ..rag.party import Party
                only = [x for s in Party(config).sessions() if s["id"] not in held for x in ("--session", s["id"])]
                if not only:
                    print("Every session is still being corrected: nothing to recap yet.")
                    continue
            if not run(recaps_cli.main, conf + ["write", *only, *dry]):
                trouble.append("writing the recaps")

        elif step == "stories":
            if not run(stories_cli.main, conf + ["read", *dry]):
                trouble.append("reading the stories")

        elif step == "levels":     # once each: after that they go up on the site, by milestones
            if not run(levels_cli.main, conf + ["read", *dry]):
                trouble.append("reading the levels")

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
    left = still_to_do(config, steps, craig_sessions())
    if trouble:
        print(f"These had an error (see above): {'; '.join(trouble)}.")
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
                        help="the campaign's session number, for the one new recording")
    parser.add_argument("--skip", action="append", metavar="STEP", help=f"leave a step out: {', '.join(STEPS)}")
    parser.add_argument("--dry-run", action="store_true", help="say what it would do, without doing it")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sys.exit(update(parser.parse_args(argv)))
