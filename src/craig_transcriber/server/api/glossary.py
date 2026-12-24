"""
The glossary: everyone reads it; the DM and admins add to it.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request

from ...rag.glossary import add_line, add_spelling, glossary_sections, name_sections, rename_in_glossary, write_glossary
from ...rag.party import image_version
from ...rag.rules import _read_json, _write_json
from ..shared import GlossaryLine, GlossaryNpcs, GlossaryRename, GlossaryText
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _after_change, can, config, engine, lore = site._after_change, site.can, site.config, site.engine, site.lore
    require = site.require

    # -- what the players write -------------------------------------------------

    # -- the glossary: everyone reads it; the DM and admins add to it -------------

    glossary_meta = lore.dir / "glossary.json"       # who changed it last; NPCs someone said aren't the glossary's
    glossary_lock = threading.Lock()

    def glossary_count() -> int | None:
        try:
            return len(engine.glossary.current.names) if engine.glossary.path else None
        except (OSError, ValueError):
            return None

    def glossary_file() -> Path:
        if engine.glossary.path is None:
            raise HTTPException(404, "no glossary file is set: [party] glossary in rag.toml")
        return engine.glossary.path

    def glossary_view() -> dict:
        """The glossary as its editors see it: every change to it answers with this."""
        path = glossary_file()
        raw = path.read_text(encoding="utf-8") if path.is_file() else ""
        meta = _read_json(glossary_meta)
        skipped = {tuple(x) for x in meta.get("skipped", [])}
        try:
            label = path.resolve().relative_to(config.root.resolve()).as_posix()
        except ValueError:
            label = path.name
        glossary = engine.glossary.current
        renames = [x for x in lore.glossary_names(glossary) if (x["npc"], x["to"]) not in skipped]
        return {"text": raw, "version": image_version(path) if path.is_file() else "", "file": label,
                "sections": glossary_sections(raw), "name_sections": name_sections(raw), "changed": meta.get("changed"),
                "renames": renames, "missing": lore.not_in_glossary(glossary, skip={x["npc"] for x in renames}),
                "left_out": glossary.left_out, "can_edit": True}

    def glossary_changed(path: Path, by: str, before: bytes | None = None) -> None:
        """Keep the version being replaced (the last 30), and say who changed it.
        before: that version, when the file is written already."""
        old = before if before is not None else path.read_bytes() if path.is_file() else b""
        if old:
            versions = lore.dir / "glossary-versions"
            versions.mkdir(parents=True, exist_ok=True)
            kept = versions / f"{time.strftime('%Y%m%d-%H%M%S')}.txt"
            if not kept.exists():          # several changes in one second: the version before all of them
                kept.write_bytes(old)
            for gone in sorted(versions.glob("*.txt"))[:-30]:
                gone.unlink()
        meta = _read_json(glossary_meta)
        meta["changed"] = {"by": by, "when": time.strftime("%Y-%m-%d %H:%M")}
        _write_json(glossary_meta, meta)

    def glossary_follows(old: str, new: str, by: str) -> list[dict]:
        """An NPC renamed on the site: the glossary calls them that too, when it named them at all."""
        path = engine.glossary.path
        if path is None or not path.is_file():
            return []
        with glossary_lock:
            before = path.read_bytes()
            changed = rename_in_glossary(path, old, new)
            if changed:
                glossary_changed(path, by, before)
        return changed

    lore.on_rename = glossary_follows

    def glossary_line(npc: dict) -> str:
        """An NPC as a glossary line: "Name, the first sentence of their summary"."""
        about = re.split(r"(?<=[.!?])\s", " ".join(npc.get("summary", "").split()), maxsplit=1)[0].rstrip(".")
        if re.match(r"(A|An|The) ", about):         # "Thorin, a dwarf smith", as a glossary line reads
            about = about[0].lower() + about[1:]
        return f"{npc['name']}, {about[:140]}" if about else npc["name"]

    @app.get("/api/glossary")
    def glossary_get(request: Request):
        """The glossary for everyone; what the NPC pages name differently is for whoever can change it."""
        if can(request, "glossary"):
            return glossary_view()
        return glossary_view() | {"can_edit": False, "renames": [], "missing": []}

    @app.post("/api/glossary/lines")
    def glossary_add(request: Request, req: GlossaryLine):
        by = require(request, "glossary", "add to the glossary")
        line = " ".join(req.line.split())
        if not line or line.startswith("#"):
            raise HTTPException(422, "write the name, then what it is or how it gets misheard")
        with glossary_lock:
            path = glossary_file()
            glossary_changed(path, by)
            add_line(path, req.section, line)
        return glossary_view()

    @app.put("/api/glossary")
    def glossary_put(request: Request, req: GlossaryText):
        by = require(request, "glossary", "change the glossary")
        with glossary_lock:
            path = glossary_file()
            if req.version != (image_version(path) if path.is_file() else ""):
                raise HTTPException(409, "someone changed the glossary while you were editing it. "
                                         "Copy what you wrote, then open it again")
            glossary_changed(path, by)
            write_glossary(path, req.text)
        return glossary_view()

    @app.post("/api/glossary/renames")
    def glossary_rename(request: Request, req: GlossaryRename):
        by = require(request, "glossary", "rename NPCs to the glossary's spelling")
        change = next((x for x in lore.glossary_names(engine.glossary.current)
                       if x["npc"] == req.npc and x["to"] == req.to), None)
        if change is None:
            raise HTTPException(404, "that NPC is spelled as the glossary spells them already")
        if req.skip:
            with glossary_lock:
                meta = _read_json(glossary_meta)
                meta["skipped"] = [*meta.get("skipped", []), [change["npc"], change["to"]]]
                _write_json(glossary_meta, meta)
            return glossary_view()
        if req.keep == "page":
            changed = glossary_follows(change["to"], change["name"], by)
            if not changed:
                raise HTTPException(422, f"no line of the glossary starts with {change['to']}: change it with Edit as text")
            return glossary_view() | {"glossary_lines": changed}
        lore.rename_to_glossary(change, by)
        if not change["sure"]:             # so `scribe correct` and the search know that spelling too
            with glossary_lock:
                add_spelling(glossary_file(), change["to"], change["name"])
        return _after_change(glossary_view() | {"renamed": change})

    @app.post("/api/glossary/sync")
    def glossary_sync(request: Request):
        """Make the clear differences match: the glossary takes the names people gave on the NPC
        pages, and NPCs found under a misheard name take the glossary's. The rest wait for a person."""
        by = require(request, "glossary", "sync the glossary and the NPC pages")
        into_glossary, onto_pages = [], []
        for x in glossary_view()["renames"]:
            if x["advice"] == "page" and glossary_follows(x["to"], x["name"], by):
                into_glossary.append(x["name"])
            elif x["advice"] == "glossary" and not x["into"]:      # merging two pages is for a person to decide
                lore.rename_to_glossary(x, by)
                onto_pages.append(x["to"])
        view = glossary_view() | {"synced": {"glossary": into_glossary, "pages": onto_pages}}
        return _after_change(view) if onto_pages else view

    @app.post("/api/glossary/npcs")
    def glossary_add_npcs(request: Request, req: GlossaryNpcs):
        """NPCs the glossary doesn't have yet: a line each in the section chosen, and their other spellings."""
        by = require(request, "glossary", "add to the glossary")
        if not req.section.strip() or req.section.strip().lower().startswith("other spellings"):
            raise HTTPException(422, "choose a section for names, not Other spellings")
        found = [site._npc(i) for i in dict.fromkeys(req.npcs)]
        if not found:
            raise HTTPException(422, "choose an NPC to add")
        with glossary_lock:
            path = glossary_file()
            before = path.read_bytes() if path.is_file() else b""
            for npc in found:
                add_line(path, req.section, glossary_line(npc))
                for alias in npc.get("aliases", []):
                    add_spelling(path, npc["name"], alias)
            glossary_changed(path, by, before)
        return glossary_view() | {"added": [n["name"] for n in found]}

    def require_reviewer(request: Request) -> None:
        require(request, "review", "accept or decline suggestions")

    site.keep(glossary_count=glossary_count, require_reviewer=require_reviewer)
