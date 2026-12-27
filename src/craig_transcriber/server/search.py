"""
One search box for the whole site (the top bar, or Ctrl+K). Every word typed
must be there; a word in a name or title counts most. It looks through the
characters, NPCs, places, lore notes, maps, comics, the glossary, every line
of the sessions, the rules and, for roles that see them, the guild's plans.
No LLM: it answers at once and costs nothing. The chat is one click away for
questions it can't answer with a page.
"""

from __future__ import annotations

from ..rag.documents import fmt_clock
from ..rag.rules import _norm, _snippet, _terms

PER_GROUP = 6          # results shown under each heading; the rest are counted
LINES = 3              # lines shown for each session that says the words


def _score(terms: list[str], title: str, *more: str) -> int:
    """0 unless every word is somewhere; then more when the words are in the title, most when it starts with one."""
    head = _norm(title)
    rest = _norm(" ".join(m for m in more if m))
    if not all(t in head or t in rest for t in terms):
        return 0
    return 1 + sum(3 + 3 * head.startswith(t) for t in terms if t in head)


def _group(kind: str, label: str, found: list[tuple[int, dict]]) -> dict | None:
    if not found:
        return None
    found.sort(key=lambda f: -f[0])
    return {"kind": kind, "label": label, "total": len(found), "items": [f[1] for f in found[:PER_GROUP]]}


def _about(terms: list[str], text: str) -> str:
    return _snippet(text, _norm(text), terms) if text else ""


def other_spellings(terms: list[str], spellings) -> list[set[str]]:
    """
    Each word with the other spellings of a name it starts ("klif" -> klifra, كليفرا, كليفره), so the
    sessions, written mostly in Arabic letters, are found from a name typed in Latin ones and back.
    """
    groups = [[_norm(s) for s in group if s.strip()] for group in spellings]
    out = []
    for t in terms:
        alts = {t}
        if len(t) >= 3:
            for group in groups:
                if any(s.startswith(t) or any(w.startswith(t) for w in s.split()) for s in group):
                    alts |= set(group)
        out.append(alts)
    return out


def search(query: str, *, characters=(), titles: dict | None = None, npcs=(), notes=(), maps=(), comics=(),
           glossary: str = "", sessions=(), rules=None, plans=(), spellings=()) -> dict:
    """The groups of results for `query`, in the order the box shows them. spellings: each name's spellings."""
    terms = _terms(query)
    if not terms:
        return {"q": query, "groups": []}
    alts = other_spellings(terms, spellings)
    groups = []

    found = []
    for c in characters:
        title = (titles or {}).get(c.id) or c.title
        if s := _score(terms, c.name, " ".join(c.terms), title, c.player):
            found.append((s, {"title": c.name, "sub": title or ("Companion" if c.role == "companion" else "Player character"),
                              "href": f"#{c.id}"}))
    groups.append(_group("character", "The party", found))

    found = []
    for n in npcs:
        if s := _score(terms, n["name"], " ".join(n.get("aliases", [])), n.get("summary", ""), n.get("details", "")):
            found.append((s, {"title": n["name"], "sub": _about(terms, n.get("summary") or n.get("details", "")),
                              "href": f"#npcs/{n['id']}"}))
    groups.append(_group("npc", "NPCs", found))

    places, items, lore = [], [], []
    for n in notes:
        topic = n.get("topic")
        if s := _score(terms, n.get("title", ""), " ".join(n.get("aliases", [])), n.get("kind", ""), n.get("text", "")):
            (places if topic == "Place" else items if topic == "Item" else lore).append((s, {
                "title": n.get("title", ""), "sub": _about(terms, n.get("text", "")) or n.get("kind", ""),
                "href": {"Place": "#places", "Item": "#items"}.get(topic, "#lore"), "query": n.get("title", "")}))
    groups += [_group("place", "Places", places), _group("item", "Items", items), _group("note", "Lore notes", lore)]

    found = []
    for m in maps:
        if s := _score(terms, m["name"], m.get("about", "")):
            found.append((s, {"title": m["name"], "sub": m.get("about", "") or "A map", "href": f"#maps/{m['id']}"}))
    groups.append(_group("map", "Maps", found))

    found = []
    for c in comics:
        said = c.said()
        if s := _score(terms, c.title, c.summary, " ".join(c.characters), said):
            told = _score(terms, c.title, c.summary, " ".join(c.characters))      # or only in its bubbles
            found.append((s, {"title": c.title, "sub": (c.summary or c.date) if told else _about(terms, said),
                              "href": f"#comics/{c.id}"}))
    groups.append(_group("comic", "Comics", found))

    found = []
    for line in glossary.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and (s := _score(terms, line.split(",")[0].split(" -- ")[0], line)):
            found.append((s, {"title": line[:120], "sub": "", "href": "#glossary"}))
    groups.append(_group("glossary", "Glossary", found))

    found = []
    for session in sessions:
        hits = []
        for seg, text in zip(session["segments"], session["norm"]):
            low = text.lower()
            if all(any(a in low for a in alt) for alt in alts):
                hits.append((seg, low))
        if hits:
            said = lambda low: [next(a for a in alt if a in low) for alt in alts]    # noqa: E731 -- the spellings it used
            lines = [{"at": float(seg.get("start_s", 0)), "clock": fmt_clock(float(seg.get("start_s", 0))),
                      "speaker": seg.get("speaker", ""), "text": _about(said(low), seg.get("text", ""))} for seg, low in hits[:LINES]]
            found.append((len(hits), {"title": session["title"], "sub": f"{len(hits)} line{'s' if len(hits) > 1 else ''}",
                                      "href": f"#sessions/{session['id']}", "session": session["id"], "lines": lines}))
    groups.append(_group("session", "In the sessions", found))

    found = []
    for n, hit in enumerate(rules or []):
        if hit["type"] == "rule":
            r = hit["rule"]
            found.append((-n, {"title": r.get("title") or r.get("text", "")[:80], "sub": _about(terms, r.get("text", "")),
                               "href": "#rules/sessions" if r.get("page") == "sessions" else "#rules"}))
        else:
            found.append((-n, {"title": hit["heading"].split(" > ")[-1] or hit["book_title"], "sub": hit["book_title"],
                               "href": f"#rules/book/{hit['book']}/{hit['n']}"}))
    groups.append(_group("rule", "Rules", found))

    found = []
    for p in plans:
        if s := _score(terms, p.get("title", ""), p.get("text", ""), p.get("details", "")):
            found.append((s, {"title": p.get("title", ""), "sub": _about(terms, p.get("text", "") or p.get("details", "")),
                              "href": f"#plans/{p['id']}"}))
    groups.append(_group("plan", "Plans", found))

    return {"q": query, "groups": [g for g in groups if g]}
