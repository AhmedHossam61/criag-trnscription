"""
The Library: the documents the chats read, and filing an upload in its place.
"""
from __future__ import annotations

import secrets
import shutil
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile

from ...rag.documents import DOCUMENT_TYPES
from ...rag.party import slug as name_slug
from ...sessions import notes_session, parse_date
from ..shared import ClassifyRequest, FileKind, LIBRARY_KINDS, ReindexRequest, safe_name
from . import Site


def install(app: FastAPI, site: Site) -> None:
    can, compare_note, config, docs_dir, engine = site.can, site.compare_note, site.config, site.docs_dir, site.engine
    require = site.require

    @app.get("/api/documents")
    def documents():
        return {"documents": engine.documents(), "documents_dir": str(docs_dir)}

    def _reindex(rebuild: bool = False, full: bool = False) -> dict:
        try:
            report = engine.reindex(rebuild=rebuild, full=full, progress=lambda _msg: None)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"summary": report.summary(), "added": report.added, "updated": report.updated,
                "removed": report.removed, "failed": report.failed, "passages": report.passages}

    def file_place(kind: str, name: str, session: int | None, date: str, character: str) -> tuple[Path, Path | None]:
        """Where a Library file of this kind goes, under a name that ties it to its session or character
        (party.session_notes and party.sheet_path read them by name), and the file it stands in for there,
        if any: one by that name, or the character's sheet now."""
        if kind not in LIBRARY_KINDS:
            raise HTTPException(422, f"A file is one of: {', '.join(LIBRARY_KINDS)}.")
        suffix = Path(name).suffix.lower()
        if kind == "book":
            target = docs_dir / name
        elif kind == "lore":
            target = docs_dir / "lore" / name
        elif kind == "rules":
            folders = config.rules_folders()
            inside = [f for f in folders if f.resolve().is_relative_to(docs_dir.resolve())]
            if not (inside or folders):
                raise HTTPException(400, "No rules books folder: set books under [rules] in config/rag.toml.")
            target = (inside or folders)[0] / name
        elif kind == "session":
            said_n, said_d = notes_session(Path(name).stem)
            if date:
                try:
                    date = parse_date(date)
                except ValueError as exc:
                    raise HTTPException(422, f"{date} isn't a date: write it like 2026-03-14.") from exc
            if session is not None and not 1 <= session <= 9999:
                raise HTTPException(422, "A session's number is 1 to 9999.")
            if session is None and not date and said_n is None and not said_d:
                raise HTTPException(422, f"Say which session {name} is: its number, or the day it was played.")
            if (session is None or session == said_n) and (not date or date == said_d):
                target = docs_dir / "sessions" / name          # its name says it already
            else:
                n = session if session is not None else said_n
                stem = (f"Session {n}" if n is not None else "Notes") + (f" - {date or said_d}" if date or said_d else "")
                target = docs_dir / "sessions" / f"{stem}{suffix}"
        else:
            c = next((c for c in engine.party.characters if c.id == character), None)
            if c is None:
                raise HTTPException(422, f"Say whose character sheet {name} is.")
            sheet = engine.party.sheet_path(c)
            folder = docs_dir / "characters"
            if sheet and sheet.resolve().parent == folder.resolve():
                return folder / f"{sheet.stem}{suffix}", sheet           # in place of the sheet there now
            stem = c.name if name_slug(c.name) in ({name_slug(t) for t in c.terms if t.isascii()} | {c.id}) else c.id
            target = folder / f"{stem}{suffix}"
        return target, (target if target.exists() else None)

    def sheet_of(path: Path):
        """The character whose sheet this file is now, if it's one."""
        here = path.resolve()
        for c in engine.party.characters:
            sheet = engine.party.sheet_path(c)
            if sheet and sheet.resolve() == here:
                return c
        return None

    def guard_sheet(request: Request, c, target: Path | None = None) -> None:
        """A Library change that touches a character's sheet checks what their page checks: the player's
        own, or a role with Replace any character's sheet; and a new sheet where config/party.toml says it is."""
        if not site.may_replace_sheet(request, c.id):
            raise HTTPException(403, f"only {c.name}'s player, or a role that may replace any sheet, can change {c.name}'s sheet")
        if target is not None and c.sheet and target.resolve() != config.path(c.sheet).resolve():
            raise HTTPException(422, f"{c.name}'s sheet is set to {c.sheet} in config/party.toml: add a "
                                     f"{Path(c.sheet).suffix} file, or have an admin change that line.")

    def compare_added(request: Request, paths: list[Path]) -> dict:
        """Session notes just added: each one for a session the site has already is compared with it."""
        if not paths or not can(request, "settle"):
            return {}
        out = []
        for path in paths:
            try:
                rel = path.resolve().relative_to(config.root.resolve()).as_posix()
                out.append({"note": rel} | compare_note(rel))
            except HTTPException as exc:
                out.append({"note": path.name, "started": False, "why": exc.detail})
        return {"compared": out}

    def put_aside(target: Path) -> Path:
        """A library file out of the way, not erased: data/documents/.deleted, out of the index, to bring back by hand."""
        aside = docs_dir / ".deleted" / target.resolve().relative_to(docs_dir.resolve())
        if aside.exists():
            aside = aside.with_name(f"{aside.stem}-{secrets.token_hex(3)}{aside.suffix}")
        aside.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), aside)
        return aside

    def beside(target: Path, data: bytes) -> Path:
        """Where a file kept beside one by its name goes: "name (2)", or the copy with these contents there already."""
        n, first = 1, target
        while target.exists() and target.read_bytes() != data:
            n += 1
            target = first.with_name(f"{first.stem} ({n}){first.suffix}")
        return target

    @app.post("/api/documents")
    def upload(request: Request, files: list[UploadFile] = File(...), same_name: str = Form("ask"),
               kind: str = Form("book"), session: int | None = Form(None), date: str = Form(""),
               character: str = Form("")):
        """Files for the library, of one `kind` (file_place): a book, a session's notes or write-up (its
        number or date), a character's sheet (whose), lore or a rules book. One called like a file there,
        or a second sheet for a character, with other contents: with same_name "ask" it isn't saved but
        listed in `same`, for the page to ask; "replace" puts the old one aside (.deleted) and saves
        this; "keep" keeps both, this one as "name (2)"."""
        require(request, "library", "change the library")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured in rag.toml")
        if same_name not in ("ask", "replace", "keep"):
            raise HTTPException(422, "same_name is ask, replace or keep")
        whose = next((c for c in engine.party.characters if c.id == character), None) if kind == "character" else None
        if whose is not None:
            guard_sheet(request, whose)                    # before anything is saved
        docs_dir.mkdir(parents=True, exist_ok=True)
        limit = config.server.max_upload_mb * 1024 * 1024
        saved, rejected, same, replaced = [], {}, [], []
        for upload_file in files:
            name = safe_name(upload_file.filename or "")
            if Path(name).suffix.lower() not in DOCUMENT_TYPES:
                rejected[name] = f"unsupported type (use {', '.join(sorted(DOCUMENT_TYPES))})"
                continue
            data = upload_file.file.read(limit + 1)
            if len(data) > limit:
                rejected[name] = f"larger than {config.server.max_upload_mb} MB"
                continue
            target, clash = file_place(kind, name, session, date.strip(), character)
            if whose is not None:
                try:
                    guard_sheet(request, whose, target)
                except HTTPException as exc:
                    rejected[name] = exc.detail
                    continue
            if clash is not None and clash.read_bytes() != data:
                if same_name == "ask":
                    same.append(upload_file.filename or name)      # as sent, so the page knows which file
                    continue
                if same_name == "replace":
                    put_aside(clash)
                    replaced.append(clash.name)
                else:                               # both: this one is "name (2)"
                    target = beside(target, data)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            saved.append(target.name)
        result = _reindex() if saved else {}
        return {"saved": saved, "rejected": rejected, "same": same, "replaced": replaced, **result,
                **compare_added(request, [docs_dir / "sessions" / n for n in saved] if kind == "session" else [])}

    @app.post("/api/documents/kind")
    def document_kind(request: Request, req: FileKind):
        """A Library file moved to where its kind goes, renamed to say its session or whose sheet it is. A
        session's notes renumbered or redated this way is numbering the sessions, which the DM may do from the
        Sessions page. A file there already by the new name, with other contents: with same_name "ask" nothing
        moves, and `same` names it for the page to ask; "replace" puts it aside (.deleted); "keep" keeps both,
        this one as "name (2)". One with the same contents is this file already: this copy is put aside."""
        sessions_dir = (docs_dir / "sessions").resolve() if docs_dir else None
        source = (config.root / req.path).resolve()
        if not (req.kind == "session" and sessions_dir and source.parent == sessions_dir and can(request, "sessions")):
            require(request, "library", "change the library")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured")
        if req.same_name not in ("ask", "replace", "keep"):
            raise HTTPException(422, "same_name is ask, replace or keep")
        if not source.is_relative_to(docs_dir.resolve()) or not source.is_file():
            raise HTTPException(404, f"{req.path} isn't a file in the Library")
        target, clash = file_place(req.kind, source.name, req.session, req.date.strip(), req.character)
        rel = lambda p: p.resolve().relative_to(config.root.resolve()).as_posix()  # noqa: E731
        if target.resolve() == source:
            return {"moved": rel(source)}
        if (was := sheet_of(source)) is not None:            # a sheet moved away: its character is left without
            guard_sheet(request, was)
        if req.kind == "character":                         # a file made someone's sheet
            guard_sheet(request, next(c for c in engine.party.characters if c.id == req.character), target)
        other = clash if clash is not None else target if target.exists() else None
        replaced = ""
        if other is not None:
            data = source.read_bytes()
            if other.read_bytes() == data:                  # a copy of it there already
                put_aside(source)
                site.settled.moved(req.path, rel(other))
                return {"moved": rel(other), "duplicate": True, **_reindex()}
            if req.same_name == "ask":
                return {"same": rel(other)}
            if req.same_name == "replace":
                replaced = rel(other)
                put_aside(other)
            else:
                target = beside(target, data)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), target)
        site.settled.moved(req.path, rel(target))
        return {"moved": rel(target), "replaced": replaced, **_reindex(),
                **compare_added(request, [target] if req.kind == "session" else [])}

    @app.delete("/api/documents")
    def delete_document(request: Request, path: str):
        require(request, "library", "change the library")
        if docs_dir is None:
            raise HTTPException(400, "no documents folder configured")
        target = (config.root / path).resolve()
        if not target.is_relative_to(docs_dir.resolve()):
            raise HTTPException(403, "only files in the documents folder can be deleted here")
        if not target.is_file():
            raise HTTPException(404, f"{path} not found")
        if (c := sheet_of(target)) is not None:
            guard_sheet(request, c)
        aside = put_aside(target)
        return {"deleted": path, "kept": aside.resolve().relative_to(config.root.resolve()).as_posix(), **_reindex()}

    @app.post("/api/reindex")
    def reindex(request: Request, req: ReindexRequest | None = None):
        require(request, "library", "change the library")
        return _reindex(bool(req and req.rebuild), full=True)

    @app.get("/api/passages/{passage_id}")
    def passage(passage_id: str):
        found = engine.passage(passage_id)
        if found is None:
            raise HTTPException(404, "passage not found (the index may have changed)")
        return found

    @app.post("/api/classify")
    def classify(req: ClassifyRequest):
        return engine.classify(req.question).as_dict()

    site.keep(_reindex=_reindex, file_place=file_place, put_aside=put_aside)
