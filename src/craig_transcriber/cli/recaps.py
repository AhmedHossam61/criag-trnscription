"""
`scribe recaps` -- "Previously on...": a short recap of each session, for Home.

Usage:
    scribe recaps write --dry-run      # which sessions would get a recap, and how many LLM calls
    scribe recaps write                # every session without one, oldest first (LLM)
    scribe recaps write --session ID   # only that recording's session (may be repeated)
    scribe recaps write --redo         # write them all again (an edit on the site is lost)
    scribe recaps list                 # every session's recap

Each recap is written from the whole session, with the one before it, by the
models under [stories] in rag.toml, and goes on the site's Home at once. The DM
corrects it there; the DM's voice reads it when someone presses play.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config


def _setup(args):
    from ..rag.lore import Lore
    from ..rag.party import Party
    config = load_config(args.config)
    party = Party(config)
    return config, party, Lore(config, party)


def cmd_list(args) -> None:
    from ..rag.recaps import story_sessions
    _config, _party, lore = _setup(args)
    for s in story_sessions(lore.reading_sessions()):        # those with only the players' notes too
        r = lore.recaps.get(s["key"])
        if not r:
            print(f"\n{s['title']}: no recap yet")
            continue
        print(f"\n{s['title']}{' (edited by ' + r['edited_by'] + ')' if r.get('edited_by') else ''}")
        print(f"  {r['happened']}\n  {r['stopped']}")
        for o in r.get("open", []):
            print(f"  - {o}")


def cmd_write(args) -> None:
    from ..llm.base import LLMUnavailable, exit_code
    from ..rag.details import Patient, say_waiting
    from ..rag.engine import build_story_llm
    from ..rag.glossary import GlossaryFile
    from ..rag.recaps import plan_recaps, previous, split_lines, write_recap
    from ..rag.rules import transcript_lines
    config, party, lore = _setup(args)
    sessions = party.sessions()
    plan = plan_recaps(lore.recaps, sessions, only=args.session or None, redo=args.redo, changed=True)
    if not plan:
        print("Every session has its recap. --redo writes them again.")
        return
    calls = [(s, len(split_lines(transcript_lines(s["segments"])))) for s in plan]
    calls = [(s, n + (n > 1)) for s, n in calls]          # a long one: one call per piece, and one more
    llm = Patient(build_story_llm(config), say_waiting)
    print(f"{len(plan)} recap{'s' if len(plan) > 1 else ''}, {sum(n for _, n in calls)} LLM call(s):")
    for s, n in calls:
        print(f"  {s['title']}: {n} call{'s' if n > 1 else ''}")
    print(f"Written by: {llm.describe()}")
    if args.dry_run:
        return
    roster = "\n".join(x for x in (party.describe(lore.titles()), lore.levels.describe(party.characters)) if x)
    glossary = GlossaryFile(config.path(config.party.glossary)).current.text
    for s, _n in calls:
        print(f"\n{s['title']} ...", flush=True)
        try:
            recap = write_recap(llm, s, party=config.party.name, roster=roster, glossary=glossary,
                                before=previous(lore.recaps, sessions, s["key"]))
        except LLMUnavailable as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("Stopped: no model could answer. The recaps written so far are saved; run it again to go on.",
                  file=sys.stderr)
            sys.exit(exit_code(exc))
        except ValueError as exc:
            print(f"  error: {exc}", file=sys.stderr)
            continue
        lore.recaps.save(recap)
        print(f"  {recap['happened']}\n  {recap['stopped']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe recaps", description="A Previously on... for each session.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every session's recap").set_defaults(func=cmd_list)
    p = sub.add_parser("write", help="write the recaps still missing, or whose session's lines changed (LLM)")
    p.add_argument("--session", action="append", metavar="ID", help="only the session of this recording (repeatable)")
    p.add_argument("--redo", action="store_true", help="write them again, even those edited on the site")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.set_defaults(func=cmd_write)
    args = parser.parse_args(argv)
    args.func(args)
