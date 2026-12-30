"""
`scribe stories` -- each character's timeline and the people in their story.

Usage:
    scribe stories read --dry-run       # whose stories would be read, how long they are, which model
    scribe stories read                 # read the stories not read yet, or changed since (LLM)
    scribe stories read kael --redo     # read one again, even if it hasn't changed
    scribe stories list                 # whose story has been read, when, and by which model

Each character's sheet (data/documents/characters, or `sheet` in config/party.toml)
is read whole, in one LLM call, by the models under [stories] in rag.toml, the
strongest first. The site shows the result on their page, and has a button there
for the same thing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config


def _setup(args):
    from ..rag.party import Party
    from ..rag.stories import Stories
    config = load_config(args.config)
    party = Party(config)
    store = Stories((config.path(config.lore.store) or config.root / "data" / "lore") / "stories")
    return config, party, store


def _pick(party, names: list[str]):
    if not names:
        return party.characters
    picked = []
    for name in names:
        c = party.get(name.lower()) or next((x for x in party.characters
                                             if name.lower() in (t.lower() for t in x.terms)), None)
        if c is None:
            sys.exit(f"error: no character called {name!r} in the roster")
        picked.append(c)
    return picked


def cmd_list(args) -> None:
    from ..rag.stories import story_status
    _config, party, store = _setup(args)
    for c in party.characters:
        saved = store.get(c.id)
        status = story_status(party, c, saved)
        if status == "none":
            print(f"  {c.name}: no sheet")
        elif status == "unread":
            print(f"  {c.name}: not read yet")
        else:
            note = " (the sheet has changed since)" if status == "changed" else ""
            print(f"  {c.name}: {len(saved['events'])} events, {len(saved['people'])} people;"
                  f" read {saved['read']} by {saved['model']}{note}")


def cmd_read(args) -> None:
    from ..llm.base import LLMUnavailable, exit_code
    from ..rag.details import Patient, say_waiting
    from ..rag.engine import build_story_llm
    from ..rag.glossary import GlossaryFile
    from ..rag.stories import read_story, story_parts, story_status
    config, party, store = _setup(args)
    glossary = GlossaryFile(config.path(config.party.glossary)).current.text
    plan = []
    for c in _pick(party, args.names):
        status = story_status(party, c, store.get(c.id))
        if status == "none":
            if args.names:
                print(f"  {c.name}: no sheet to read")
            continue
        if status == "read" and not args.redo:
            if args.names:
                print(f"  {c.name}: read already, and the sheet hasn't changed (--redo reads it again)")
            continue
        words = sum(len(p["text"].split()) for p in story_parts(party, c) or [])
        plan.append((c, words, status))
    if not plan:
        print("Every story has been read. --redo reads them again.")
        return
    llm = Patient(build_story_llm(config), say_waiting)
    print(f"{len(plan)} stor{'y' if len(plan) == 1 else 'ies'}, one LLM call each:")
    for c, words, status in plan:
        why = {"unread": "not read yet", "changed": "the sheet has changed"}.get(status, "read again")
        print(f"  {c.name}: {words:,} words ({why})")
    print(f"Read by: {llm.describe()}")
    if args.dry_run:
        return
    print()
    for c, words, _status in plan:
        print(f"Reading {c.name}'s story ...", flush=True)
        try:
            story = read_story(llm, party, c, by="scribe stories", glossary=glossary)
        except LLMUnavailable as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("Stopped: no model could answer. The stories read so far are saved.", file=sys.stderr)
            sys.exit(exit_code(exc))
        except ValueError as exc:
            print(f"  error: {exc}", file=sys.stderr)
            continue
        store.save(c.id, story)
        left_out = f"; left out, not named in the story: {', '.join(story['dropped'])}" if story["dropped"] else ""
        print(f"  {len(story['events'])} events, {len(story['people'])} people, by {story['model']}{left_out}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe stories", description="Each character's timeline and people.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="whose story has been read, and by which model").set_defaults(func=cmd_list)
    p = sub.add_parser("read", help="read the characters' stories (LLM)")
    p.add_argument("names", nargs="*", help="only these characters (name or id); default: every one with a sheet")
    p.add_argument("--redo", action="store_true", help="read them again even if the sheet hasn't changed")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.set_defaults(func=cmd_read)
    args = parser.parse_args(argv)
    args.func(args)
