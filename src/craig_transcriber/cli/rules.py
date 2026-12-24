"""
`scribe rules` -- the rules the Rules page shows.

Usage:
    scribe rules books                  # the rulebooks in data/Books and how each was read
    scribe rules extract --dry-run      # which sessions would be read, and how many LLM calls that takes
    scribe rules extract                # find the rules in sessions not read yet (Gemini), then re-index
    scribe rules extract --session v3owGZBtlLQA --redo   # read one session again
    scribe rules list                   # house rules, and the rules found in each session

Finding rules costs one LLM call per [rules] session_words words of transcript
(rag.toml). A run stopped by the daily quota carries on where it stopped the
next time; rules edited on the site are kept when a session is read again.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config


def _engine(args):
    from ..rag.engine import RagEngine
    return RagEngine(load_config(args.config), use_reranker=False)


def cmd_books(args) -> None:
    engine = _engine(args)
    books = engine.rules.books(engine.index)
    if not books:
        folders = ", ".join(str(p) for p in engine.config.rules_folders())
        print(f"No rulebooks yet. Put PDFs in {folders} and run scribe rag ingest.")
    for b in books:
        state = f"{b['entries']:>5} rules  {b['passages']:>5} passages" if b["entries"] else b["note"]
        print(f"{b['title'][:48]:<48}  {b['size_mb']:>6} MB  {state}")


def cmd_list(args) -> None:
    engine = _engine(args)
    stored = engine.rules.stored()
    house = [r for r in stored if r.get("page", "books") == "books"]
    print(f"House rules added on the site: {len(house)}")
    for r in house:
        print(f"  - {r.get('title') or r['text'][:60]}  ({r.get('category') or r['kind']})")
    print()
    for s in engine.rules.sessions():
        found = [r for r in stored if r.get("page") == "sessions" and r.get("session") == s["id"]]
        read = (f"read {s['extracted']}" if s["batches_done"] >= s["batches_total"] > 0
                else f"read {s['batches_done']}/{s['batches_total']}" if s["batches_total"] else "not read yet")
        print(f"{s['title']}: {len(found)} rules ({read})")
        for r in found:
            print(f"  {r.get('clock', ''):>8}  [{r['kind']}] {r.get('title') or r['text'][:60]}")


def cmd_extract(args) -> None:
    from ..rag.rules import extract_sessions, plan_extraction
    engine = _engine(args)
    plan = plan_extraction(engine.rules, args.session or None, args.redo)
    calls = sum(len(p["todo"]) for p in plan)
    if not plan:
        print("Every session has been read. --redo reads them again.")
        return
    print(f"{len(plan)} session(s), {calls} LLM call(s) ({engine.config.rules.session_words} words each):")
    for p in plan:
        resume = f" ({p['start']} of {len(p['batches'])} parts read already)" if p["start"] else ""
        print(f"  {p['session']['title']}: {len(p['todo'])} call(s){resume}")
    if args.dry_run:
        print(f"\nAnswers come from: {engine.llm.describe()}")
        return

    def progress(s: dict) -> None:
        if s.get("batch"):
            print(f"  [{s['calls_done'] + 1}/{s['calls']}] {s['session']} part {s['batch']}/{s['batches']}"
                  f"  ({s['found']} rules so far)", flush=True)

    print()
    result = extract_sessions(engine, args.session or None, args.redo, progress)
    print(f"\nFound {result['found']} rule(s) in {result['calls_done']} call(s).")
    if result["error"]:
        print(f"error: {result['error']}", file=sys.stderr)
    if result["missed"]:
        print(f"note: {result['missed']}")
    if result["calls_done"] and not args.no_index:
        print("Indexing them, so the rules chat finds them ...")
        print(engine.reindex(progress=lambda _msg: None).summary())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe rules", description="The rules on the Rules page.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("books", help="the rulebooks and how each was read").set_defaults(func=cmd_books)
    sub.add_parser("list", help="house rules and the rules found in each session").set_defaults(func=cmd_list)
    p = sub.add_parser("extract", help="find the rules in the session transcripts (LLM)")
    p.add_argument("--session", action="append", help="only this session (folder name); may be repeated")
    p.add_argument("--redo", action="store_true", help="read sessions again even if they were read")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.add_argument("--no-index", action="store_true", help="don't re-index afterwards")
    p.set_defaults(func=cmd_extract)
    args = parser.parse_args(argv)
    args.func(args)
