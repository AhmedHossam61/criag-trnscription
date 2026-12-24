"""
`scribe npcs` -- the NPCs page: everyone the party has met.

Usage:
    scribe npcs find --dry-run          # which sessions would be read, and how many LLM calls that takes
    scribe npcs find                    # find the NPCs in sessions not read yet (Gemini), then re-index
    scribe npcs find --session v3owGZBtlLQA --redo   # read one session again
    scribe npcs list                    # every NPC, with the sessions they come up in
    scribe npcs names                   # NPCs not spelled as config/glossary.txt spells them
    scribe npcs names --apply           # rename them (--skip NAME leaves one as it is)

Finding NPCs costs one LLM call per [lore] session_words words of transcript
(rag.toml). A run stopped by the daily quota carries on where it stopped the
next time. What people wrote about an NPC on the site is kept when a session
is read again.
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
    engine = _engine(args)
    lore = engine.lore
    important = set(lore.important())
    npcs = sorted(lore.npcs(), key=lambda n: n["name"].lower())
    if not npcs:
        print("No NPCs yet. scribe npcs find reads the sessions for them.")
    for n in npcs:
        sessions = list(dict.fromkeys(s["session_title"] for s in n.get("seen", [])))
        spelled = f" ({', '.join(n['aliases'])})" if n.get("aliases") else ""
        print(f"{'*' if n['id'] in important else ' '} {n['name']}{spelled}: {len(sessions)} session(s)")
        if n.get("summary"):
            print(f"      {n['summary'][:110]}")
    read = lore.sessions_read()
    done = sum(bool(s["total"]) and s["done"] >= s["total"] for s in read)
    print(f"\n{done} of {len(read)} session(s) read for NPCs. * marks the important ones.")


def cmd_find(args) -> None:
    from ..rag.lore import find_npcs, plan_npc_search
    engine = _engine(args)
    plan = plan_npc_search(engine.lore, args.session or None, args.redo)
    calls = sum(len(p["todo"]) for p in plan)
    if not plan:
        print("Every session has been read for NPCs. --redo reads them again.")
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
                  f"  ({s['new']} new NPCs so far)", flush=True)

    print()
    result = find_npcs(engine, args.session or None, args.redo, progress)
    print(f"\n{result['new']} new NPC(s), {result['found']} moment(s) in {result['calls_done']} call(s).")
    if result["error"]:
        print(f"error: {result['error']}", file=sys.stderr)
    if result["missed"]:
        print(f"note: {result['missed']}")
    if result["calls_done"] and not args.no_index:
        print("Indexing them, so the chats find them ...")
        print(engine.reindex(progress=lambda _msg: None).summary())


def cmd_names(args) -> None:
    from ..rag.glossary import GlossaryFile, add_spelling
    from ..rag.lore import Lore
    from ..rag.party import Party
    config = load_config(args.config)
    path = config.path(config.party.glossary)
    glossary = GlossaryFile(path).current
    if not glossary.names:
        print(f"No campaign names in {path}: nothing to match the NPCs to.")
        return
    lore = Lore(config, Party(config))
    skip = {s.lower() for s in args.skip or []}
    changes = [x for x in lore.glossary_names(glossary) if x["name"].lower() not in skip]
    if not changes:
        print(f"Every NPC is spelled as {path.name} spells them ({len(glossary.names)} names in it).")
        return
    for sure, head in ((True, f"{path.name} lists these as other spellings:"),
                       (False, "These sound like a name in the glossary. Check them; --skip NAME leaves one as it is:")):
        rows = [x for x in changes if x["sure"] == sure]
        if rows:
            print(head)
            for x in rows:
                merge = "  (merged with the NPC already called that)" if x["into"] else ""
                print(f"  {x['name']}  ->  {x['to']}{merge}")
                if not sure and x["line"]:
                    print(f"      the glossary: {x['line']}")
    if not args.apply:
        print("\n--apply renames them. The old name stays as another spelling, so the transcripts still match;"
              " each rename can be undone on the NPC's page.")
        return
    print()
    for x in changes:
        lore.rename_to_glossary(x, "the glossary")
        if not x["sure"]:
            add_spelling(path, x["to"], x["name"])   # so `scribe correct` and the search know it too
        print(f"  renamed {x['name']} to {x['to']}")
    if any(not x["sure"] for x in changes):
        print(f"Added the old spellings to \"Other spellings\" in {path.name}.")
    print("Re-index (scribe rag ingest, or Re-index in the Library) so the chats use the new names.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe npcs", description="The NPCs page.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every NPC and the sessions they come up in").set_defaults(func=cmd_list)
    p = sub.add_parser("names", help="spell the NPCs' names as config/glossary.txt does")
    p.add_argument("--apply", action="store_true", help="rename them (without it, only list them)")
    p.add_argument("--skip", action="append", help="leave this NPC's name as it is; may be repeated")
    p.set_defaults(func=cmd_names)
    p = sub.add_parser("find", help="find the NPCs in the session transcripts (LLM)")
    p.add_argument("--session", action="append", help="only this session (folder name); may be repeated")
    p.add_argument("--redo", action="store_true", help="read sessions again even if they were read")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.add_argument("--no-index", action="store_true", help="don't re-index afterwards")
    p.set_defaults(func=cmd_find)
    args = parser.parse_args(argv)
    args.func(args)
