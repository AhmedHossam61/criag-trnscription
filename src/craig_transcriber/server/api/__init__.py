"""
The site's API, a file per part (party, voices, maps, ...). create_app makes the app and what all of
them share, then installs each part in turn: install(app, site) adds the part's routes. A part reads
what create_app and the parts before it keep in `site` as plain names; one installed after it, as
site.<name>, looked up when a request comes.
"""
from __future__ import annotations

from importlib import import_module

# in the order they install: where two routes could take the same address, the first one does
PARTS = (
    "party", "comics", "voices", "sessions", "summaries", "admin", "library", "rules", "news", "glossary", "origins",
    "lore", "tasks", "plans", "knowledge", "maps", "npcs", "links", "chat", "here", "shell",
)


class Site:
    """What create_app and the parts share."""

    def __init__(self, **names):
        self.__dict__.update(names)

    def keep(self, **names) -> None:
        """A part's names that other parts read."""
        self.__dict__.update(names)


def install(app, site: Site) -> None:
    for name in PARTS:
        import_module(f".{name}", __name__).install(app, site)
