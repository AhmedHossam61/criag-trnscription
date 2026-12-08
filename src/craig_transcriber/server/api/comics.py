"""
Comics: each a folder of pages.
"""
from __future__ import annotations

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile

from ...rag.party import image_version
from ..comics import add_comic, cast, change_comic, delete_comic, load_comics
from ..shared import ComicChange
from . import Site


def install(app: FastAPI, site: Site) -> None:
    config, engine, require, send_image = site.config, site.engine, site.require, site.send_image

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
                "characters": cast(comic, roster),
                "pages": [f"/api/comics/{comic.id}/pages/{n}?v={image_version(p)}"
                          for n, p in enumerate(comic.pages, start=1)]}

    @app.get("/api/comics")
    def comics_list():
        return {"comics": [_comic(c) for c in _comics()], "max_mb": config.server.max_upload_mb}

    comics_root = config.path(config.party.comics) or config.root / "assets" / "comics"

    def comic_call(change, folder: str | None = None) -> dict:
        """Run a change to the comics; the list after it, with the id of the comic in `folder` (titles make ids)."""
        try:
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
                   characters: list[str] = Form([]), files: list[UploadFile] = File(...)):
        """A new comic from its pages, in the order sent, or from one PDF."""
        require(request, "comics", "add comics")
        uploads = comic_uploads(files)
        return comic_call(lambda: add_comic(comics_root, title, uploads, summary=summary, date=date, characters=characters))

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
        if comic is None or not 1 <= number <= len(comic.pages):
            raise HTTPException(404, "no such page")
        return send_image(request, comic.pages[number - 1], w, v)

    site.keep(_comics=_comics)
