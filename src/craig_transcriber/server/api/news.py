"""
What's new since the last visit, and the one search box.
"""
from __future__ import annotations

from fastapi import FastAPI, Request

from ..comics import load_comics
from ..news import Visits, whats_new
from ..search import search as search_site
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _comics, auth, can, config, engine, lore = site._comics, site.auth, site.can, site.config, site.engine, site.lore
    rules, who = site.rules, site.who

    # -- what's new since your last visit (news.py) -------------------------------------

    visits = Visits(config.root / "data" / "visits.json")
    site.keep(visits=visits)

    def news_items() -> dict[str, list[dict]]:
        """Every session, NPC, place, comic, level-up and accepted suggestion there is, newest first."""
        order = site.session_order()
        notes = lore.notes()
        places = {n["note"]: n for n in notes if n.get("topic") == "Place"}
        items = {n["note"]: n for n in notes if n.get("topic") == "Item"}
        names = {c.id: c.name for c in engine.party.characters}
        npcs = sorted(lore.npcs(), key=lambda n: n.get("added", ""), reverse=True)

        def change_href(c):
            if c["kind"] == "npc":
                return f"#npcs/{c['target']}"
            if c["kind"] == "note":
                return "#places" if c["target"] in places else "#items" if c["target"] in items else "#lore"
            return f"#{c['target']}"

        return {
            "sessions": [{"id": i, "title": t, "sub": "", "href": f"#sessions/{i}"}
                         for i, (_n, t) in sorted(order.items(), key=lambda kv: -kv[1][0])],
            "npcs": [{"id": n["id"], "title": n["name"], "sub": n.get("summary", ""), "href": f"#npcs/{n['id']}"} for n in npcs],
            "places": [{"id": k, "title": n.get("title", ""), "sub": n.get("kind", ""), "href": "#places",
                        "query": n.get("title", "")} for k, n in places.items()],
            "items": [{"id": k, "title": n.get("title", ""), "sub": n.get("kind", ""), "href": "#items",
                       "query": n.get("title", "")} for k, n in items.items()],
            "comics": [{"id": c.id, "title": c.title, "sub": c.summary or c.date, "href": f"#comics/{c.id}"}
                       for c in reversed(_comics()) if not c.draft],
            "levels": [{"id": h["id"], "title": ", ".join(f"{names.get(x['character'], x['character'])} to level {x['level']}"
                                                       for x in h["changes"]),
                        "sub": f"After {order.get(h['session'], (0, h['session']))[1]}" if h.get("session") else "",
                        "href": f"#{h['changes'][0]['character']}"} for h in lore.levels.history() if h.get("changes")],
            "changes": [{"id": c["id"], "title": c.get("target_name", c["target"]),
                         "sub": ("New, " if c.get("new") else "") + ", ".join(c.get("fields", {})) + f" · by {c.get('by', '')}",
                         "href": change_href(c)} for c in reversed(lore.changes()) if c.get("suggestion")],
        }

    @app.get("/api/news")
    def news(request: Request):
        """What's new since their last visit; each look counts as being here (VISIT_GAP)."""
        items = news_items()
        fresh, before = visits.look(who(request) or "", {k: [i["id"] for i in v] for k, v in items.items()})
        return {"groups": whats_new(fresh, items), "since": before}

    @app.post("/api/news/seen")
    def news_seen(request: Request):
        items = news_items()
        visits.look(who(request) or "", {k: [i["id"] for i in v] for k, v in items.items()}, clear=True)
        return {"groups": [], "since": None}

    @app.get("/api/search")
    def search_everything(request: Request, q: str = ""):
        """The top bar's search: pages, glossary lines, session lines and rules with every word; no LLM."""
        q = q.strip()[:200]
        if len(q) < 2:
            return {"q": q, "groups": []}
        party = engine.party
        try:
            characters = party.characters
        except ValueError:
            characters = []
        try:
            drafts = site.makes_comics(request)
            comics = [c for c in load_comics(config.path(config.party.comics)) if drafts or not c.draft]
        except ValueError:
            comics = []
        gloss = engine.glossary.path
        found_rules = rules.search(engine.index, q, "books", limit=8) + rules.search(engine.index, q, "sessions", limit=4)
        return search_site(
            q, characters=characters, titles={c.id: lore.character(c.id)["fields"].get("title", "") for c in characters},
            npcs=lore.npcs(), notes=lore.notes(), maps=lore.maps.all(), comics=comics,
            glossary=gloss.read_text(encoding="utf-8") if gloss and gloss.is_file() else "",
            sessions=party.sessions(), rules=found_rules,
            spellings=[*engine.glossary.current.spellings, *(c.terms for c in characters),
                       *([n["name"], *n.get("aliases", [])] for n in lore.npcs()),
                       *([p["title"], *p.get("aliases", [])] for p in lore.places())],
            plans=site.plans.visible(site.viewer(request)) if can(request, "see_plans") or not auth.enabled else [])
