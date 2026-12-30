"""
`scribe details` -- each session in detail, for the summaries to download: the deals and their terms,
items, places and NPCs as described, promises, clues and loot.

Usage:
    scribe details read --dry-run      # which recordings would be read, and how many LLM calls
    scribe details read                # every recording not read yet, or whose lines changed (LLM)
    scribe details read --session ID   # only that recording (may be repeated)
    scribe details read --redo         # read them again from the start
    scribe details list                # what was read from each, by kind

When Google is busy (503, 504) it waits and asks again, for up to 5 minutes, then leaves that
piece for the next run and goes on. Every piece is saved as it comes: when the day's quota runs out, run it again and it carries on.
The models are those under [stories] in rag.toml.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG
from .recaps import _setup


def cmd_list(args) -> None:
    _config, party, lore = _setup(args)
    for s in party.sessions():
        kinds = Counter(e["kind"] for e in lore.details.entries(s["id"]))
        state = "" if lore.details.whole(s["id"]) else " (not all read yet)"
        print(f"{s['title']}: {', '.join(f'{n} {k}' for k, n in kinds.most_common()) or 'nothing'}{state}")


def cmd_read(args) -> None:
    from ..llm.base import LLMUnavailable, exit_code
    from ..rag.engine import build_story_llm
    from ..rag.glossary import GlossaryFile
    config, party, lore = _setup(args)
    plans = [p for s in party.sessions() if not args.session or s["id"] in args.session
             if (p := lore.details.plan(s, args.redo))]
    if not plans:
        print("Every session's details are read. --redo reads them again.")
        return
    llm = build_story_llm(config)
    print(f"The details of {len(plans)} recording{'s' if len(plans) > 1 else ''}, {sum(len(p['todo']) for p in plans)} LLM call(s):")
    for p in plans:
        print(f"  {p['session']['title']}: {len(p['todo'])} call{'s' if len(p['todo']) > 1 else ''}")
    print(f"Read by: {llm.describe()}")
    if args.dry_run:
        return
    roster = "\n".join(x for x in (party.describe(lore.titles()), lore.levels.describe(party.characters)) if x)
    glossary = GlossaryFile(config.path(config.party.glossary)).current.text
    unread = False
    for p in plans:
        title = p["session"]["title"]
        print(f"\n{title} ...", flush=True)
        try:
            missed = lore.details.read(llm, p, party=config.party.name, roster=roster, glossary=glossary,
                                       progress=lambda n, of: print(f"  part {n} of {of}", flush=True),
                                       waiting=lambda s: print(f"    Google is busy: trying again in {s} s", flush=True))
        except LLMUnavailable as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("Stopped: no model could answer. What was read so far is saved; run it again to go on.", file=sys.stderr)
            sys.exit(exit_code(exc))
        if missed:
            unread = True
            print(f"  Not in yet: part {', '.join(map(str, missed))} (Google was too busy, or its answer couldn't be read). Run it again, and only that is read.")
        else:
            print(f"  {len(lore.details.entries(p['session']['id']))} details")
    if unread:
        sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe details", description="Each session in detail, for the summaries to download.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="what was read from each session").set_defaults(func=cmd_list)
    p = sub.add_parser("read", help="read the sessions not read yet, or whose lines changed (LLM)")
    p.add_argument("--session", action="append", metavar="ID", help="only this recording (repeatable)")
    p.add_argument("--redo", action="store_true", help="read them again from the start")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.set_defaults(func=cmd_read)
    args = parser.parse_args(argv)
    args.func(args)
