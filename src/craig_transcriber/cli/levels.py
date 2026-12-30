"""
`scribe levels` -- the party's classes, subclasses and levels.

Usage:
    scribe levels read --dry-run       # whose sheets would be read, and by which model
    scribe levels read                 # read the class and level of those without one yet (LLM)
    scribe levels read kael --redo     # read one again
    scribe levels list                 # everyone's classes and levels, and the level-ups

Each character's sheet is read once, by the models under [stories] in rag.toml.
After that the levels go up on the site: "Level up the party" on Home, for the
DM. A level read wrong is corrected there too (Correct the levels).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config


def _setup(args):
    from ..rag.levels import Levels
    from ..rag.party import Party
    config = load_config(args.config)
    party = Party(config)
    levels = Levels((config.path(config.lore.store) or config.root / "data" / "lore") / "levels.json")
    return config, party, levels


def cmd_list(args) -> None:
    _config, party, levels = _setup(args)
    for c in party.characters:
        x = levels.get(c.id)
        print(f"  {c.name}: {x['text']}, level {x['level']}" if x else f"  {c.name}: no level yet")
    level = levels.party_level(c.id for c in party.characters if c.role == "main")
    if level:
        print(f"The party is level {level}.")
    for step in levels.history():
        names = ", ".join(f"{ch['character']} {ch['class']} {ch['class_level']}" for ch in step["changes"])
        print(f"  {step['when']}, session {step['session']}: {names} (by {step['by'] or 'someone'})")


def cmd_read(args) -> None:
    from ..llm.base import LLMUnavailable, exit_code
    from ..rag.details import Patient, say_waiting
    from ..rag.engine import build_story_llm
    from ..rag.levels import read_levels, sheet_text
    from .stories import _pick
    config, party, levels = _setup(args)
    plan = [c for c in _pick(party, args.names)
            if party.sheet_path(c) is not None and (args.redo or not levels.get(c.id))]
    if not plan:
        print("Every character with a sheet has a level. --redo reads them again.")
        return
    llm = Patient(build_story_llm(config), say_waiting)
    print(f"{len(plan)} sheet{'s' if len(plan) > 1 else ''}, one LLM call each: {', '.join(c.name for c in plan)}")
    print(f"Read by: {llm.describe()}")
    if args.dry_run:
        return
    for c in plan:
        print(f"Reading {c.name}'s sheet ...", flush=True)
        sheet = party.sheet(c)
        if not sheet or sheet.get("error"):
            print("  its sheet can't be read", file=sys.stderr)
            continue
        try:
            classes = read_levels(llm, sheet_text(sheet["sections"]), c.name)
        except LLMUnavailable as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("Stopped: no model could answer. The levels read so far are saved.", file=sys.stderr)
            sys.exit(exit_code(exc))
        except ValueError as exc:
            print(f"  error: {exc}", file=sys.stderr)
            continue
        if not classes:
            print("  the sheet doesn't say")
            continue
        x = levels.set(c.id, classes, "scribe levels", source="sheet")
        print(f"  {x['text']}, level {x['level']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe levels", description="The party's classes and levels.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="settings file (default config/rag.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="everyone's classes and levels").set_defaults(func=cmd_list)
    p = sub.add_parser("read", help="read the classes and levels from the sheets (LLM)")
    p.add_argument("names", nargs="*", help="only these characters (name or id); default: those without a level")
    p.add_argument("--redo", action="store_true", help="read them again even if they have a level")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, without calling the LLM")
    p.set_defaults(func=cmd_read)
    args = parser.parse_args(argv)
    args.func(args)
