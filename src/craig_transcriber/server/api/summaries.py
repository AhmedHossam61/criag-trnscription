"""
The sessions' summaries to download: one session or several, in one Markdown or text file.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Response

from ...rag.summaries import FORMATS, Teller, pick, tell
from ..shared import safe_name
from . import Site


def install(app: FastAPI, site: Site) -> None:
    lore, party = site.lore, site.party

    @app.get("/api/summaries/detailed")
    def summaries_detailed():
        """The recordings read in detail, all of each (rag/details.py): the rest have shorter summaries."""
        return {"recordings": [s["id"] for s in lore.party.sessions() if lore.details.whole(s["id"])]}

    @app.get("/api/summaries")
    def summaries_download(session: list[str] = Query(default=[]), format: str = "md"):
        """All the site knows of these sessions (rag/summaries.py), as a file. It holds only what every
        page shows everyone, and asks the AI nothing."""
        if format not in FORMATS:
            raise HTTPException(422, f"A summary is one of: {', '.join(FORMATS)}.")
        if not session:
            raise HTTPException(422, "Say which sessions.")
        try:
            sessions = pick(lore, session)
        except KeyError as exc:
            raise HTTPException(404, "no such session") from exc
        teller = Teller(lore, site.rules.stored(), lambda key: site.settled.get(key)["facts"], site._speaker_names())
        text = tell(teller, sessions, format, party)
        name = f"{sessions[0]['title']} summary" if len(sessions) == 1 else f"{len(sessions)} session summaries"
        name = safe_name(" - ".join(x for x in (party, name.replace(": ", " - ").replace("/", "-")) if x)) + f".{format}"
        return Response(text, media_type=f"{FORMATS[format]}; charset=utf-8", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"})
