"""
`scribe places` -- the Places page: where the party has been or heard of.

Usage:
    scribe places find --dry-run        # which sessions would be read, and how many LLM calls that takes
    scribe places find                  # find the places in sessions not read yet (Gemini), then re-index
    scribe places find --session v3owGZBtlLQA --redo   # read one session again
    scribe places list                  # every place, with the sessions it comes up in

Finding places costs one LLM call per [lore] session_words words of transcript
(rag.toml), as finding the NPCs does, and is a separate run. A run stopped by
the daily quota carries on where it stopped the next time. What people wrote
about a place on the site, and the places they wrote by hand, are kept when a
session is read again.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config


def _engine(args):
    from ..rag.engine import RagEngine
    return RagEngine(load_config(args.config), use_reranker=False)


def cmd_list(args) -> None:
    from ..rag.lore import Lore
    from ..rag.party import Party
    config = load_config(args.config)
    lore = Lore(config, Party(config))
    places = sorted(lore.places(), key=lambda n: n["title"].lower())
    if not places:
        print("No places yet. scribe places find reads the sessions for them.")
    for n in places:
        seen = n.get("seen", [])
        sessions = list(dict.fromkeys(s["session_title"] for s in seen))
        spelled = f" ({', '.join(n['aliases'])})" if n.get("aliases") else ""
        how = "been there" if any(s.get("been") for s in seen) else "heard of" if seen else "written by hand"
        print(f"  {n['title']}{spelled}: {how}, {len(sessions)} session(s)")
        if n.get("text"):
            print(f"      {n['text'][:110]}")
    read = lore.sessions_read("places")
    done = sum(bool(s["total"]) and s["done"] >= s["total"] for s in read)
    print(f"\n{done} of {len(read)} session(s) read for places.")


def cmd_find(args) -> None:
    from ..rag.lore import find_places, plan_place_search
    engine = _engine(args)
    plan = plan_place_search(engine.lore, args.session or None, args.redo)
    calls = sum(len(p["todo"]) for p in plan)
    if not plan:
        print("Every session has been read for places. --redo reads them again.")
        return
    print(f"{len(plan)} session(s), {calls} LLM call(s) ({engine.config.lore.session_words} words each):")
    for p in plan:
        resume = f" ({p['start']} of {len(p['batches'])} parts read already)" if p["start"] else ""
        print(f"  {p['session']['title']}: {len(p['todo'])} call(s){resume}")
    if args.dry_run:
        print(f"\nAnswers come from: {engine.llm.describe()}")
        return

    def progress(s: dict) -> None:
        if s.get("batch"):
            print(f"  [{s['calls_done'] + 1}/{s['calls']}] {s['session']} part {s['batch']}/{s['batches']}"
                  f"  ({s['new']} new places so far)", flush=True)

    print()
    result = find_places(engine, args.session or None, args.redo, progress)
    print(f"\n{result['new']} new place(s), {result['found']} moment(s) in {result['calls_done']} call(s).")
    if result["error"]:
        print(f"error: {result['error']}", file=sys.stderr)
    if result["missed"]:
        print(f"note: {result['missed']}")
    if result["calls_done"] and not args.no_index:
        print("Indexing them, so the chats find them ...")
        print(engine.reindex(progress=lambda _msg: None).summary())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe places", description="The Places page.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every place and the sessions it comes up in").set_defaults(func=cmd_list)
    p = sub.add_parser("find", help="find the places in the session transcripts (LLM)")
    p.add_argument("--session", action="append", help="only this session (folder name); may be repeated")
    p.add_argument("--redo", action="store_true", help="read sessions again even if they were read")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.add_argument("--no-index", action="store_true", help="don't re-index afterwards")
    p.set_defaults(func=cmd_find)
    args = parser.parse_args(argv)
    args.func(args)
