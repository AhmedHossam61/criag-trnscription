"""
Comics: each a folder of pages, and what's written on them.
"""
from __future__ import annotations

import threading

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from pydantic import ValidationError

from ...rag.party import image_version
from ..comics import Rewritten, add_comic, cast, change_comic, delete_comic, load_comics, page_words, write_page
from ..shared import ComicChange, ComicWords
from . import Site


def install(app: FastAPI, site: Site) -> None:
    can, config, engine, require, send_image = site.can, site.config, site.engine, site.require, site.send_image
    changing = threading.Lock()        # one change to the comics at a time: a save numbers and swaps files

    def _comics():
        try:
            return load_comics(config.path(config.party.comics))
        except ValueError as exc:      # a mistake in a comic.toml
            raise HTTPException(422, str(exc)) from exc

    def _comic(comic) -> dict:
        try:
            roster = engine.party.characters
        except ValueError:
            roster = []
        return {"id": comic.id, "title": comic.title, "summary": comic.summary, "date": comic.date,
                "characters": cast(comic, roster), "draft": comic.draft,
                "pages": [f"/api/comics/{comic.id}/pages/{n}?v={image_version(p)}"
                          for n, p in enumerate(comic.pages, start=1)]}

    def makes_comics(request: Request) -> bool:
        """Whoever adds comics or writes on them sees the drafts; everyone else, the finished ones."""
        return can(request, "comics") or can(request, "write_comics")

    @app.get("/api/comics")
    def comics_list(request: Request):
        drafts = makes_comics(request)
        return {"comics": [_comic(c) for c in _comics() if drafts or not c.draft], "max_mb": config.server.max_upload_mb}

    comics_root = config.path(config.party.comics) or config.root / "assets" / "comics"

    def comic_call(change, folder: str | None = None) -> dict:
        """Run a change to the comics; the list after it, with the id of the comic in `folder` (titles make ids)."""
        try:
            with changing:
                folder = change() or folder
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        comics = _comics()
        made = next((c.id for c in comics if c.folder.name == folder), None)
        return {"comics": [_comic(c) for c in comics], "id": made, "max_mb": config.server.max_upload_mb}

    def comic_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
        try:
            return [site.read_upload(f) for f in files if f.filename]
        except ValueError as exc:
            raise HTTPException(413, str(exc)) from exc

    def find_comic(comic_id: str):
        comic = next((c for c in _comics() if c.id == comic_id), None)
        if comic is None:
            raise HTTPException(404, "no such comic")
        return comic

    @app.post("/api/comics")
    def comics_add(request: Request, title: str = Form(""), summary: str = Form(""), date: str = Form(""),
                   characters: list[str] = Form([]), draft: bool = Form(False), files: list[UploadFile] = File(...)):
        """A new comic from its pages, in the order sent, or from one PDF. A draft isn't shown to everyone yet."""
        require(request, "comics", "add comics")
        uploads = comic_uploads(files)
        return comic_call(lambda: add_comic(comics_root, title, uploads, summary=summary, date=date,
                                            characters=characters, draft=draft))

    @app.put("/api/comics/{comic_id}")
    def comics_change(request: Request, comic_id: str, req: ComicChange):
        require(request, "comics", "change comics")
        comic = find_comic(comic_id)
        return comic_call(lambda: change_comic(comic, fields=req.model_dump(exclude_unset=True, exclude={"order"}),
                                               order=req.order), comic.folder.name)

    @app.post("/api/comics/{comic_id}/pages")
    def comics_add_pages(request: Request, comic_id: str, files: list[UploadFile] = File(...)):
        """More pages, after the last one."""
        require(request, "comics", "change comics")
        comic = find_comic(comic_id)
        uploads = comic_uploads(files)
        return comic_call(lambda: change_comic(comic, uploads=uploads), comic.folder.name)

    @app.delete("/api/comics/{comic_id}")
    def comics_delete(request: Request, comic_id: str):
        require(request, "comics", "delete comics")
        comic = find_comic(comic_id)
        return comic_call(lambda: delete_comic(comics_root, comic) and None)

    @app.get("/api/comics/{comic_id}/pages/{number}", include_in_schema=False)
    def comic_page(request: Request, comic_id: str, number: int, w: int | None = None, v: str = ""):
        comic = next((c for c in _comics() if c.id == comic_id), None)
        if comic is None or not 1 <= number <= len(comic.pages) or (comic.draft and not makes_comics(request)):
            raise HTTPException(404, "no such page")
        return send_image(request, comic.pages[number - 1], w, v)

    # -- writing on the pages (static/js/writer.js) -------------------------------------

    def written(comic, number: int) -> dict:
        """What's written on a page, and the address of the picture without it."""
        words = page_words(comic, comic.pages[number - 1])
        return words | {"n": number, "clean": f"/api/comics/{comic.id}/clean/{number}?v={image_version(words['clean'])}"}

    @app.get("/api/comics/{comic_id}/words")
    def comic_words(request: Request, comic_id: str):
        require(request, "write_comics", "write on the comics")
        comic = find_comic(comic_id)
        return {"pages": [written(comic, n) for n in range(1, len(comic.pages) + 1)]}

    @app.get("/api/comics/{comic_id}/clean/{number}", include_in_schema=False)
    def comic_clean_page(request: Request, comic_id: str, number: int, v: str = ""):
        """A page's picture without the words written on it."""
        require(request, "write_comics", "write on the comics")
        comic = find_comic(comic_id)
        if not 1 <= number <= len(comic.pages):
            raise HTTPException(404, "no such page")
        return send_image(request, page_words(comic, comic.pages[number - 1])["clean"], None, v)

    @app.post("/api/comics/{comic_id}/pages/{number}/words")
    def comic_write(request: Request, comic_id: str, number: int, words: str = Form(...), rev: str = Form(...),
                    picture: UploadFile | None = File(None)):
        """What's written on a page, and the page with it drawn on. No items: the clean picture is the page again."""
        who = require(request, "write_comics", "write on the comics")
        try:
            items = [i.model_dump(mode="json") for i in ComicWords.model_validate_json(words).items]
        except ValidationError as exc:
            raise HTTPException(422, "what's written on this page can't be read; reload the site and try again") from exc
        drawn = comic_uploads([picture]) if picture is not None else []
        with changing:
            comic = find_comic(comic_id)
            if not 1 <= number <= len(comic.pages):
                raise HTTPException(404, "no such page")
            try:
                write_page(comic, number, items, drawn[0][1] if drawn else None, rev=rev, by=who)
            except Rewritten as exc:
                raise HTTPException(409, "someone else wrote on this page since you opened it") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            comics = _comics()
        comic = next(c for c in comics if c.folder == comic.folder)
        return {"comics": [_comic(c) for c in comics], "id": comic.id, "max_mb": config.server.max_upload_mb,
                "page": written(comic, number)}

    site.keep(_comics=_comics, makes_comics=makes_comics)
