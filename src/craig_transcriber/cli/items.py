"""
`scribe items` -- the Items page: what the party has found, been given, used or lost.

Usage:
    scribe items find --dry-run         # which sessions would be read, and how many LLM calls that takes
    scribe items find                   # find the items in sessions not read yet (Gemini), then re-index
    scribe items find --session v3owGZBtlLQA --redo    # read one session again
    scribe items list                   # every item, who has it, and the sessions it comes up in

Finding items costs one LLM call per [lore] session_words words of a session
(rag.toml), its notes first, then its transcript, as finding the NPCs and places
does, and is a separate run. A run stopped by the daily quota carries on where it
stopped the next time. What people wrote about an item on the site, and the
items they wrote by hand, are kept when a session is read again.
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
    from ..rag.lore import holder
    items = sorted(lore.items(), key=lambda n: n["title"].lower())
    if not items:
        print("No items yet. scribe items find reads the sessions for them.")
    for n in items:
        seen = n.get("seen", [])
        sessions = list(dict.fromkeys(s["session_title"] for s in seen))
        spelled = f" ({', '.join(n['aliases'])})" if n.get("aliases") else ""
        has = holder(seen)
        where = has and has["who"].split(" ", 1)[0].lower() in ("in", "at", "on", "under", "inside", "near", "by", "with")
        how = (has["who"] if where else f"{has['who']} has it") if has else "found in the sessions" if seen else "written by hand"
        print(f"  {n['title']}{spelled}: {n.get('kind') or 'an item'}, {how}, {len(sessions)} session(s)")
        if n.get("text"):
            print(f"      {n['text'][:110]}")
    read = lore.sessions_read("items")
    done = sum(bool(s["total"]) and s["done"] >= s["total"] for s in read)
    print(f"\n{done} of {len(read)} session(s) read for items.")


def cmd_find(args) -> None:
    from ..rag.lore import find_items, plan_item_search
    engine = _engine(args)
    plan = plan_item_search(engine.lore, args.session or None, args.redo)
    calls = sum(len(p["todo"]) for p in plan)
    if not plan:
        print("Every session has been read for items. --redo reads them again.")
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
                  f"  ({s['new']} new items so far)", flush=True)

    print()
    result = find_items(engine, args.session or None, args.redo, progress)
    print(f"\n{result['new']} new item(s), {result['found']} moment(s) in {result['calls_done']} call(s).")
    if result["error"]:
        print(f"error: {result['error']}", file=sys.stderr)
    if result["missed"]:
        print(f"note: {result['missed']}")
    if result["calls_done"] and not args.no_index:
        print("Indexing them, so the chats find them ...")
        print(engine.reindex(progress=lambda _msg: None).summary())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe items", description="The Items page.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every item, who has it, and the sessions it comes up in").set_defaults(func=cmd_list)
    p = sub.add_parser("find", help="find the items in the sessions, notes and transcripts (LLM)")
    p.add_argument("--session", action="append", help="only this session (folder name); may be repeated")
    p.add_argument("--redo", action="store_true", help="read sessions again even if they were read")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.add_argument("--no-index", action="store_true", help="don't re-index afterwards")
    p.set_defaults(func=cmd_find)
    args = parser.parse_args(argv)
    args.func(args)
