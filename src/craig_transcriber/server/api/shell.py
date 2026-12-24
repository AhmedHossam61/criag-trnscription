"""
The site around the pages: its status, and the pictures for its bar and a phone's home screen.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ...rag.documents import DOCUMENT_TYPES
from ..images import ICON_SIZES, app_icon
from ..privileges import PRIVILEGES
from . import Site


def install(app: FastAPI, site: Site) -> None:
    auth, banner, banner_url, can, config = site.auth, site.banner, site.banner_url, site.can, site.config
    dm_art, emblem, emblem_url, engine = site.dm_art, site.emblem, site.emblem_url, site.engine
    glossary_count, icon_version, image_cache = site.glossary_count, site.icon_version, site.image_cache
    lore, own_accounts, party, plans, reviewer = site.lore, site.own_accounts, site.party, site.plans, site.reviewer
    send_image, settled, sound, state, tasks = site.send_image, site.settled, site.sound, site.state, site.tasks
    usage, viewer, who = site.usage, site.viewer, site.who

    @app.get("/banner", include_in_schema=False)
    def banner_file(request: Request, w: int | None = None, v: str = ""):
        if not banner:
            raise HTTPException(404, "no party picture")
        return send_image(request, banner, w, v)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        """What a phone needs to put the site on its home screen and open it full screen."""
        icons = [{"src": f"/app-icon?size={n}&v={icon_version}", "sizes": f"{n}x{n}", "type": "image/png",
                  "purpose": "any maskable"} for n in ICON_SIZES if n != 180]
        return JSONResponse({"name": f"{party} Lore", "short_name": party, "description": config.party.tagline or None,
                             "start_url": "/", "scope": "/", "display": "standalone", "orientation": "any",
                             "background_color": "#121419", "theme_color": "#121419", "icons": icons},
                            media_type="application/manifest+json")

    @app.get("/app-icon", include_in_schema=False)
    def app_icon_file(size: int = 192, v: str = ""):
        try:
            path = app_icon(emblem, size, image_cache, party)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        if path is None:
            if not emblem:
                raise HTTPException(404, "no icon: Pillow isn't installed and there's no emblem")
            path = emblem
        cache = "public, max-age=31536000, immutable" if v else "no-cache"
        return FileResponse(path, media_type="image/png" if path.suffix == ".png" else None, headers={"Cache-Control": cache})

    @app.get("/emblem", include_in_schema=False)
    def emblem_file(request: Request, w: int | None = None, v: str = ""):
        if not emblem:
            raise HTTPException(404, "no emblem")
        return send_image(request, emblem, w, v)

    @app.get("/api/status")
    def status(request: Request):
        user = request.state.user
        others = {n for n in site.presence.now() if n != user.name} if user and can(request, "see_online") else set()
        return engine.status() | {"warmup_error": state["warmup_error"],
                                  "upload_types": sorted(DOCUMENT_TYPES), "emblem": emblem_url, "banner": banner_url,
                                  "dm": dm_art() if user and user.role == "dm" else None,
                                  "login": auth.enabled,
                                  "user": {"name": user.name, "admin": user.admin, "role": user.role,
                                           "character": user.character or None, "email": user.email} if user else None,
                                  "here": len(others),       # how many others are on the site now
                                  "tasks": {"open": tasks.open_for(user.name) if user else 0},
                                  "questions": usage.mine(user.name, can(request, "ask_more")) if user else None,
                                  "can": [k for k in PRIVILEGES if can(request, k)],
                                  "sound": sound.get(who(request)),
                                  "listen": can(request, "listen") and bool(own_accounts(user)),
                                  "lore": lore.counts(who(request)) | {"review": reviewer(request)},
                                  "plans": plans.counts(viewer(request)),
                                  "settle": settled.waiting() if can(request, "settle") else 0,
                                  "glossary": glossary_count()}
