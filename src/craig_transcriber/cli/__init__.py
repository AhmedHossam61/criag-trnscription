"""
`scribe` -- one command for the whole project.

    scribe update    everything after a session, in one command: transcribe, correct,
                     find the rules, NPCs, places, items and the links between them, read the stories, and index
    scribe craig     transcribe a Craig Bot recording (one track per player)
    scribe phone     transcribe one mixed recording (phone, Zoom), or --enroll voices
    scribe correct   fix misheard lines with Gemini, listening to the audio
    scribe import    add an old transcript.txt as a session
    scribe rag       build the document index and ask questions from the terminal
    scribe rules     the rulebooks, and finding the rules in the session transcripts
    scribe npcs      finding the NPCs the party has met in the session transcripts
    scribe places    finding the places the party has been or heard of in the transcripts
    scribe items     finding the items the party has found, been given, used or lost
    scribe links     the links between the party, NPCs, places and items (who carries, guards what)
    scribe stories   reading each character's story for their timeline and the people in it
    scribe levels    the party's classes and levels, read once from the sheets
    scribe recaps    a "Previously on..." for each session, for the site's Home
    scribe details   each session in detail (deals, items, places, NPCs, clues), for the summaries to download
    scribe knowledge what each session brings: findings, questions and changes, to answer and approve on the site
    scribe keys      try every Gemini key, and say what Google answers for each
    scribe serve     start the chat UI at http://127.0.0.1:8000
    scribe users     who can sign in to the site (needed before sharing it)

`scribe <command> --help` shows each command's options.
"""

from __future__ import annotations

import importlib
import sys

COMMANDS = {
    "update": "craig_transcriber.cli.update",
    "craig": "craig_transcriber.cli.craig",
    "phone": "craig_transcriber.cli.phone",
    "correct": "craig_transcriber.cli.correct",
    "import": "craig_transcriber.cli.importer",
    "rag": "craig_transcriber.cli.rag",
    "rules": "craig_transcriber.cli.rules",
    "npcs": "craig_transcriber.cli.npcs",
    "places": "craig_transcriber.cli.places",
    "items": "craig_transcriber.cli.items",
    "links": "craig_transcriber.cli.links",
    "stories": "craig_transcriber.cli.stories",
    "levels": "craig_transcriber.cli.levels",
    "recaps": "craig_transcriber.cli.recaps",
    "details": "craig_transcriber.cli.details",
    "knowledge": "craig_transcriber.cli.knowledge",
    "keys": "craig_transcriber.cli.keys",
    "serve": "craig_transcriber.cli.serve",
    "users": "craig_transcriber.cli.users",
}


def force_utf8_console() -> None:
    """
    Craig metadata carries Arabic (guild names, channel names, usernames) and
    transcripts obviously do. Windows CMD defaults to cp1252/cp437, where
    printing Arabic raises UnicodeEncodeError and kills the run. Files are
    always written as UTF-8; this fixes stdout/stderr too.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> None:
    force_utf8_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return
    command, rest = argv[0], argv[1:]
    if command in ("-V", "--version"):
        from .. import __version__
        print(__version__)
        return
    if command not in COMMANDS:
        sys.exit(f"unknown command '{command}'. Commands: {', '.join(COMMANDS)}")
    importlib.import_module(COMMANDS[command]).main(rest)
