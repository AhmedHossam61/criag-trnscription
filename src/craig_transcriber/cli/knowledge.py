"""
`scribe knowledge` -- the AI reads whole sessions for what the campaign should remember, what has to be
asked, and what it would record. Nothing goes on the site from here: answer and approve on the Knowledge page.

Usage:
    scribe knowledge read --dry-run      # which sessions would be read, and about how many LLM calls
    scribe knowledge read                # the newest session, or those since the last one read; and any left unfinished
    scribe knowledge read --session 21   # that session (its number, or a recording's id; may be repeated)
    scribe knowledge read --all          # every session not read yet: many calls
    scribe knowledge read --session 21 --redo   # again from the start (answers and what was approved are kept)
    scribe knowledge list                # each session: read or not, questions open, changes waiting

It reads the transcript itself, in small pieces, twice each, so a session takes about 25 to 60 calls. Every
answer is saved as it comes: when the day's quota runs out, run it again and it carries on. The models are
those under [stories] in rag.toml.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG
from .recaps import _setup


def _store(config):
    from ..rag.knowledge import Knowledge
    return Knowledge(config.root / "data" / "knowledge")


def cmd_list(args) -> None:
    from ..rag.knowledge import sessions_to_read
    config, _party, lore = _setup(args)
    store = _store(config)
    says = {"new": "not read yet", "reading": "partly read", "sorting": "read, not all sorted", "ready": "read", "changed": "read before its lines changed"}
    for s in sessions_to_read(lore):
        d = store.get(s["key"])
        count = lambda key, status: sum(x["status"] == status for x in d.get(key, []))   # noqa: E731
        bits = [f"{n} {what}" for n, what in ((count("questions", "open"), "questions open"), (count("proposals", "pending"), "changes to review"),
                                              (count("proposals", "approved"), "approved"), (count("proposals", "applied"), "put in")) if n]
        print(f"{s['title']}: {', '.join([says[store.state(s)], *bits])}")


def cmd_read(args) -> None:
    from ..llm.base import LLMUnavailable, exit_code
    from ..rag.engine import build_story_llm
    from ..rag.glossary import GlossaryFile
    from ..rag.knowledge import next_sessions, sessions_to_read, system_for
    from ..rag.settle import Settled
    from ..server.plans import Plans
    config, _party, lore = _setup(args)
    store, every = _store(config), sessions_to_read(lore)
    if args.session:
        wanted = {str(x) for x in args.session}
        todo = [s for s in every if wanted & {str(s["number"]), s["key"], *s["parts"]}]
        if not todo:
            sys.exit("error: no such session")
    elif args.all:
        todo = [s for s in every if store.state(s) != "ready"]
    else:
        todo = next_sessions(store, every)
        todo = [s for s in todo if not set(s["parts"]) & set(args.hold or [])]
    todo = [s for s in todo if args.redo or store.state(s) != "ready"]
    if not todo:
        print("Nothing new to read. --session N --redo reads one again; --all reads the older ones.")
        return
    llm = build_story_llm(config)
    counts = [store.calls(s, "new" if args.redo else None) for s in todo]
    about = "" if all(exact for _, exact in counts) else "about "
    print(f"{len(todo)} session{'s' if len(todo) > 1 else ''}, {about}{sum(n for n, _ in counts)} LLM call(s):")
    for s, (n, exact) in zip(todo, counts):
        print(f"  {s['title']}: {'' if exact else 'about '}{n}")
    print(f"Read by: {llm.describe()}")
    if args.dry_run:
        return
    plans, settled = Plans(config.root / "data" / "plans"), Settled(lore.dir / "settled")
    glossary = GlossaryFile(config.path(config.party.glossary)).current
    system, spelled = system_for(config, lore, glossary)
    for s in todo:
        print(f"\n{s['title']} ...", flush=True)
        store.begin(s, args.redo)
        try:
            d = store.run(llm, s, lore, guild_plans=plans.snapshot, system=system, spelled=spelled,
                          facts=lambda: [f["text"] for x in settled.all() for f in x["facts"]],
                          progress=lambda step, n, of: print(f"  {step}, {n} of {of}", flush=True),
                          waiting=lambda sec: print(f"    Google is busy: trying again in {sec} s", flush=True))
        except (LLMUnavailable, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("Stopped. What was read so far is saved; run it again to go on.", file=sys.stderr)
            sys.exit(exit_code(exc))
        asked = sum(q["status"] == "open" for q in d["questions"])
        waiting = sum(p["status"] == "pending" for p in d["proposals"])
        print(f"  {len(store.findings(d))} findings, {asked} question(s) for you, {waiting} change(s) to review: open Knowledge on the site.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe knowledge", description="What each session brings, for you to answer and approve on the site.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="how far each session is").set_defaults(func=cmd_list)
    p = sub.add_parser("read", help="read the new session (LLM)")
    p.add_argument("--session", action="append", metavar="N", help="this session: its number, or a recording's id (repeatable)")
    p.add_argument("--all", action="store_true", help="every session not read yet")
    p.add_argument("--redo", action="store_true", help="read again from the start (with --session or --all)")
    p.add_argument("--hold", action="append", metavar="ID", help=argparse.SUPPRESS)      # scribe update: not corrected yet
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.set_defaults(func=cmd_read)
    args = parser.parse_args(argv)
    if getattr(args, "redo", False) and not (args.session or args.all):
        parser.error("--redo needs --session N (or --all)")
    args.func(args)
