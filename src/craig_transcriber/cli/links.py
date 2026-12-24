"""
`scribe links` -- the links between the party, the NPCs, the places and the items:
who carries, guards, serves or belongs to what. The site draws them on the
Connections page, and the chats follow them.

Usage:
    scribe links find --dry-run         # which sessions would be read, and how many LLM calls that takes
    scribe links find                   # find the links in sessions not read yet (Gemini)
    scribe links find --session v3owGZBtlLQA --redo    # read one session again
    scribe links list                   # every link, and the sessions it comes up in
    scribe links list --of kael         # only those of one thing (any of its names)

Finding links costs one LLM call per [lore] session_words words of a session
(rag.toml), its notes first, then its transcript, as finding the NPCs, places
and items does, and is a separate run, best after them: a link joins two things
already found. A run stopped by the daily quota carries on where it stopped the
next time. Links someone kept, changed or added on the site stay when a session
is read again; those taken off don't come back. No re-index is needed: the chats
read the links as they are.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config


def cmd_list(args) -> None:
    from ..rag.lore import Lore
    from ..rag.party import Party
    config = load_config(args.config)
    lore = Lore(config, Party(config))
    nodes = lore.links.nodes()
    links = lore.links.all(nodes)
    if args.of:
        ref = lore.links.resolve(args.of, nodes)
        if ref is None:
            sys.exit(f"error: nothing called {args.of}")
        links = [k for k in links if ref in (k["from"], k["to"])]
    if not links:
        print("No links yet. scribe links find reads the sessions for them.")
    for k in sorted(links, key=lambda k: (nodes[k["from"]]["name"].lower(), k["says"])):
        sessions = list(dict.fromkeys(s.get("session_title", "") for s in k.get("seen", [])))
        how = f"{len(sessions)} session(s)" if sessions else "added on the site"
        mark = "" if not k.get("found") or k.get("kept") else "  (not checked yet)"
        print(f"  {nodes[k['from']]['name']} {k['says']} {nodes[k['to']]['name']}: {how}{mark}")
    read = lore.sessions_read("links")
    done = sum(bool(s["total"]) and s["done"] >= s["total"] for s in read)
    print(f"\n{len(links)} link(s). {done} of {len(read)} session(s) read for links.")


def cmd_find(args) -> None:
    from ..rag.engine import RagEngine
    from ..rag.lore import find_links, plan_link_search
    engine = RagEngine(load_config(args.config), use_reranker=False)
    plan = plan_link_search(engine.lore, args.session or None, args.redo)
    calls = sum(len(p["todo"]) for p in plan)
    if not plan:
        print("Every session has been read for links. --redo reads them again.")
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
                  f"  ({s['new']} new links so far)", flush=True)

    print()
    result = find_links(engine, args.session or None, args.redo, progress)
    print(f"\n{result['new']} new link(s), {result['found']} moment(s) in {result['calls_done']} call(s).")
    if result["error"]:
        print(f"error: {result['error']}", file=sys.stderr)
    if result["missed"]:
        print(f"note: {result['missed']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe links", description="The links between things.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="every link, and the sessions it comes up in")
    p.add_argument("--of", help="only the links of this thing (any of its names)")
    p.set_defaults(func=cmd_list)
    p = sub.add_parser("find", help="find the links in the sessions, notes and transcripts (LLM)")
    p.add_argument("--session", action="append", help="only this session (folder name); may be repeated")
    p.add_argument("--redo", action="store_true", help="read sessions again even if they were read")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.add_argument("--no-index", action="store_true", help="accepted for scribe update; links need no index")
    p.set_defaults(func=cmd_find)
    args = parser.parse_args(argv)
    args.func(args)
