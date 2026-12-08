"""
The links between things, for the Connections page.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request

from ..shared import AllowAgain, ExtractRequest, LinkChange, LinkFields, sentence
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _start_finding, can, lore, require = site._start_finding, site.can, site.lore, site.require

    # -- the links between things, and the Connections page (rag/links.py) --------------

    def link_call(call):
        try:
            return call()
        except KeyError as exc:
            raise HTTPException(404, "that isn't there any more") from exc
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc

    @app.get("/api/links")
    def links_view(request: Request):
        read = lore.sessions_read("links")
        return lore.links.graph() | {
            "can_edit": can(request, "links"), "removed": len(lore.links.removed()) if can(request, "links") else 0,
            "sessions_read": sum(bool(s["total"]) and s["done"] >= s["total"] for s in read), "sessions_all": len(read),
            "extraction": lore.link_extraction}

    @app.post("/api/links")
    def links_add(request: Request, req: LinkFields):
        by = require(request, "links", "add links")
        link = link_call(lambda: lore.links.add(req.from_, req.to, req.says, by))
        return {"link": link} | links_view(request)

    @app.put("/api/links/{link_id}")
    def links_change(request: Request, link_id: str, req: LinkChange):
        by = require(request, "links", "change links")
        link = link_call(lambda: lore.links.change(link_id, by, req.says, req.kept))
        return {"link": link} | links_view(request)

    @app.delete("/api/links/{link_id}")
    def links_delete(request: Request, link_id: str):
        by = require(request, "links", "take links off")
        link_call(lambda: lore.links.delete(link_id, by))
        return links_view(request)

    @app.get("/api/links/removed")
    def links_removed(request: Request):
        require(request, "links", "see the links taken off")
        return {"removed": lore.links.removed()}

    @app.post("/api/links/removed/{n}")
    def links_allow(request: Request, n: int, req: AllowAgain):
        require(request, "links", "let a link be found again")
        link_call(lambda: lore.links.allow_again(n, req.from_, req.to))
        return {"removed": lore.links.removed()}

    @app.get("/api/links/find")
    def links_find_status():
        return lore.link_extraction

    @app.post("/api/links/find")
    def links_find(request: Request, req: ExtractRequest | None = None):
        require(request, "links", "find the links in the sessions")
        return _start_finding("links", req)
