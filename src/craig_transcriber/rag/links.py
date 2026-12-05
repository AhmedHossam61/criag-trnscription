"""
The links between the things of the campaign: the party, the NPCs, the places and
the items. Kael *carries* the iron key; the Stone Armor *guards* the crypt; Dharak
*belongs to* the Hidden Library. Each link is read from the sessions (`scribe links
find`, as the NPCs, places and items are), with every moment it comes up, or added
by hand; it shows at once, and someone checks it (`kept`), changes what it says, or
takes it off. One taken off is remembered, so reading the sessions again doesn't
bring it back; one whose words were changed keeps the old words, so it isn't found
again under them.

    data/lore/links.json
    {"links": [{"id": "k-1a2b3c", "from": "npc:kael", "to": "item:iron-key", "says": "carries",
                "former": ["has"], "seen": [{"session", "session_title", "at", "clock", "what", "quote"}],
                "found": true, "kept": "Ahmed", "by": "", "added": "2026-12-05"}],
     "not_links": [{"from", "to", "says", "date", "by"}]}

A thing is "kind:id": pc:<character>, npc:<id>, place:<note>, item:<note>. A link
whose end is gone (deleted) goes with it; one merged into another moves there.

The chats get, besides the passages the search finds, what is one or two links
from the things a question names (describe_for), each with its session. It is all
kept here, in one place, so the links could move to a graph database one day with
a script; at a campaign's size (some thousands of links) walking them takes about a
millisecond, and the site logs a warning if it ever takes longer than SLOW.
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from pathlib import Path

from .rules import _read_json, _write_json

STORE = "links.json"
KINDS = ("pc", "npc", "place", "item")
SAYS = 40            # how long what a link says may be
SLOW = 0.05          # seconds: walking the links slower than this is logged
PARTY_SAYS = "travels with"   # the party's own ties, from config/party.toml: nobody says them at the table
# what a found link's words say its second thing is: one "lives in" a place, "carries" an item (or a creature
# among the NPCs: a familiar, a pet), never a place or one of the party
TO_PLACE = ("lives in", "lives at", "is in", "hides in", "comes from", "is from", "rules")
TO_ITEM = ("carries", "owns", "made", "forged", "sold", "wields", "wears")
log = logging.getLogger(__name__)


def _fits(says: str, to: str) -> bool:
    """Whether the words suit the second thing: nobody "lives in" an NPC, or "carries" a place."""
    kind = to.split(":", 1)[0]
    return kind == "place" if says in TO_PLACE else kind in ("item", "npc") if says in TO_ITEM else True


def _norm(name: str) -> str:
    from .lore import _norm as norm          # lore.py keeps the one way names are compared
    return norm(name)


def _says(text) -> str:
    """What a link says, as one short lower-case phrase: "carries", "is a member of"."""
    return " ".join(str(text or "").split()).strip(" .,;:").lower()[:SAYS]


def _today() -> str:
    return time.strftime("%Y-%m-%d")


class Links:
    def __init__(self, folder: Path, lore):
        self.path = folder / STORE
        self.lore = lore

    # -- the file -----------------------------------------------------------------

    def _read(self) -> dict:
        data = _read_json(self.path)
        return {"links": data.get("links", []), "not_links": data.get("not_links", [])}

    def _save(self, data: dict) -> None:
        _write_json(self.path, data)

    # -- the things that can be linked ---------------------------------------------

    def nodes(self) -> dict[str, dict]:
        """Every thing, by its "kind:id": {ref, kind, id, name, names (as compared), about, rank, seen (sessions)}."""
        lore = self.lore
        out: dict[str, dict] = {}
        for c in lore.party.characters:
            out[f"pc:{c.id}"] = {"ref": f"pc:{c.id}", "kind": "pc", "id": c.id, "name": c.name,
                                 "names": {_norm(t) for t in c.terms} - {""}, "about": c.title or "", "seen": []}
        for n in lore.npcs():
            out[f"npc:{n['id']}"] = {"ref": f"npc:{n['id']}", "kind": "npc", "id": n["id"], "name": n["name"],
                                     "names": {_norm(t) for t in [n["name"], *n.get("aliases", []), *n.get("former", [])]} - {""},
                                     "about": n.get("summary", ""), "rank": n.get("rank", ""),
                                     "seen": [s.get("session") for s in n.get("seen", [])]}
        notes = lore.notes()                     # read once, for the places and the items both
        for kind, topic in (("place", "Place"), ("item", "Item")):
            for n in (n for n in notes if n.get("topic") == topic):
                out[f"{kind}:{n['note']}"] = {"ref": f"{kind}:{n['note']}", "kind": kind, "id": n["note"], "name": n["title"],
                                              "names": {_norm(t) for t in [n["title"], *n.get("aliases", []), *n.get("former", [])]} - {""},
                                              "about": n.get("kind", ""), "seen": [s.get("session") for s in n.get("seen", [])]}
        return out

    def resolve(self, name: str, nodes: dict[str, dict] | None = None) -> str | None:
        """The thing a name means: one of the party first, then an NPC, a place, an item."""
        wanted = _norm(name)
        if not wanted:
            return None
        nodes = nodes if nodes is not None else self.nodes()
        for kind in KINDS:
            for ref, n in nodes.items():
                if n["kind"] == kind and wanted in n["names"]:
                    return ref
        return None

    # -- reading -------------------------------------------------------------------

    def all(self, nodes: dict[str, dict] | None = None) -> list[dict]:
        """Every link whose two ends are still there, and the party's own."""
        nodes = nodes if nodes is not None else self.nodes()
        links = [k for k in self._read()["links"] if k["from"] in nodes and k["to"] in nodes]
        return links + self._party(nodes, links)

    def _party(self, nodes: dict[str, dict], links: list[dict]) -> list[dict]:
        """Each of the party's main characters travels with the others: known from config/party.toml, not
        found in a session, so not checked, changed or taken off. Two a session links already need none."""
        joined = {frozenset((k["from"], k["to"])) for k in links}
        main = [f"pc:{c.id}" for c in self.lore.party.characters if c.role == "main" and f"pc:{c.id}" in nodes]
        return [{"id": f"party-{a[3:]}-{b[3:]}", "from": a, "to": b, "says": PARTY_SAYS, "party": True,
                 "seen": [], "found": False, "kept": "", "by": ""}
                for i, a in enumerate(main) for b in main[i + 1:] if frozenset((a, b)) not in joined]

    def of(self, ref: str) -> list[dict]:
        """The links of one thing, each with which end it is."""
        return [k for k in self.all() if ref in (k["from"], k["to"])]

    def around(self, refs: set[str], steps: int, links: list[dict]) -> set[str]:
        """The things within `steps` links of `refs` (themselves too)."""
        near: dict[str, set[str]] = {}
        for k in links:
            near.setdefault(k["from"], set()).add(k["to"])
            near.setdefault(k["to"], set()).add(k["from"])
        seen, edge = set(refs), set(refs)
        for _ in range(steps):
            edge = {m for r in edge for m in near.get(r, ())} - seen
            seen |= edge
        return seen

    def graph(self) -> dict:
        """For the Connections page: every thing, every link, and the sessions in order (for "as of")."""
        nodes, sessions = self.nodes(), self.lore.reading_sessions()
        t0 = time.perf_counter()                 # the walk, not the reading of the files
        order = {s["id"]: n for n, s in enumerate(sessions)}
        first = lambda ids: min((order[i] for i in ids if i in order), default=-1)   # noqa: E731
        links = self.all(nodes)
        out = {
            "nodes": [{"ref": r, "kind": n["kind"], "id": n["id"], "name": n["name"], "about": n["about"][:200],
                       "rank": n.get("rank", ""), "first": first(n["seen"])} for r, n in nodes.items()],
            "links": [{"id": k["id"], "from": k["from"], "to": k["to"], "says": k["says"], "found": bool(k.get("found")),
                       "party": bool(k.get("party")),
                       "kept": k.get("kept", ""), "by": k.get("by", ""), "first": first(s.get("session") for s in k.get("seen", [])),
                       "seen": [{"session_title": s.get("session_title", ""), "clock": s.get("clock", ""),
                                 "what": s.get("what", ""), "session": s.get("session", "")} for s in k.get("seen", [])]}
                      for k in links],
            "sessions": [{"id": s["id"], "title": s["title"]} for s in sessions],
        }
        took = time.perf_counter() - t0
        if took > SLOW:
            log.warning("the links took %.0f ms to walk (%d things, %d links): time to look again", took * 1000,
                        len(nodes), len(links))
        return out

    # -- found in the sessions -----------------------------------------------------

    def _taken_off(self, data: dict, frm: str, to: str, says: str) -> bool:
        return any(x["from"] == frm and x["to"] == to and _says(x.get("says")) in ("", says)
                   for x in data["not_links"])

    def add_found(self, raw: dict, moment: dict, nodes: dict[str, dict] | None = None) -> str | None:
        """One link the LLM found in a part of a session: a new one, or one more moment on it. "new"/"seen"."""
        nodes = nodes if nodes is not None else self.nodes()
        frm, to = self.resolve(str(raw.get("from", "")), nodes), self.resolve(str(raw.get("to", "")), nodes)
        says = _says(raw.get("says"))
        if not frm or not to or frm == to or not says or not _fits(says, to):
            return None                       # a name that's nobody we know, a link to itself, or words that don't fit
        with self.lore._lock:
            data = self._read()
            if self._taken_off(data, frm, to, says):
                return None                   # someone took it off
            moment = {k: moment[k] for k in ("session", "session_title", "at", "clock", "notes", "what", "quote")
                      if k in moment}
            for k in data["links"]:
                # the same link, or the same words the other way round ("Hareedy serves Chris" for "Chris serves
                # Hareedy"): one link, with one more moment
                if {k["from"], k["to"]} == {frm, to} and says in {k["says"], *k.get("former", [])}:
                    k["seen"] = [*k.get("seen", []), moment]
                    self._save(data)
                    return "seen"
            data["links"].append({"id": "k-" + secrets.token_hex(4), "from": frm, "to": to, "says": says,
                                  "seen": [moment], "found": True, "kept": "", "by": "", "added": _today()})
            self._save(data)
            return "new"

    def forget_session(self, session_id: str) -> None:
        """Before a session is read again: its moments go; links only it had, that nobody kept or changed, too."""
        with self.lore._lock:
            data = self._read()
            out = []
            for k in data["links"]:
                k["seen"] = [s for s in k.get("seen", []) if s.get("session") != session_id]
                if k["seen"] or not k.get("found") or k.get("kept") or k.get("edited_by"):
                    out.append(k)
            data["links"] = out
            self._save(data)

    # -- by hand -------------------------------------------------------------------

    def _locate(self, data: dict, link_id: str) -> dict:
        found = next((k for k in data["links"] if k["id"] == link_id), None)
        if found is None:
            raise KeyError(link_id)
        return found

    def add(self, frm: str, to: str, says: str, by: str) -> dict:
        """A link someone adds: kept from the start. One taken off before is let back."""
        says = _says(says)
        nodes = self.nodes()
        if frm not in nodes or to not in nodes:
            raise KeyError(frm if frm not in nodes else to)
        if frm == to:
            raise ValueError("a link goes between two different things")
        if not says:
            raise ValueError('say what the link is: "carries", "guards", "serves"')
        with self.lore._lock:
            data = self._read()
            if any(k["from"] == frm and k["to"] == to and k["says"] == says for k in data["links"]):
                raise ValueError(f"{nodes[frm]['name']} already {says} {nodes[to]['name']}")
            data["not_links"] = [x for x in data["not_links"]
                                 if not (x["from"] == frm and x["to"] == to and _says(x.get("says")) in ("", says))]
            link = {"id": "k-" + secrets.token_hex(4), "from": frm, "to": to, "says": says, "seen": [],
                    "found": False, "kept": by, "by": by, "added": _today()}
            data["links"].append(link)
            self._save(data)
            return link

    def change(self, link_id: str, by: str, says: str | None = None, kept: bool | None = None) -> dict:
        """Say a link is right (kept), or change what it says: the old words stay, so it isn't found again under them."""
        with self.lore._lock:
            data = self._read()
            k = self._locate(data, link_id)
            if says is not None:
                says = _says(says)
                if not says:
                    raise ValueError("say what the link is, or take it off")
                if says != k["says"]:
                    k["former"] = [f for f in dict.fromkeys([*k.get("former", []), k["says"]]) if f != says]
                    k["says"], k["edited_by"], k["edited"] = says, by, _today()
                    k["kept"] = k.get("kept") or by
            if kept is not None:
                k["kept"] = by if kept else ""
            self._save(data)
            return k

    def delete(self, link_id: str, by: str) -> dict:
        """Take a link off; reading the sessions again won't bring it back (under any of its words)."""
        with self.lore._lock:
            data = self._read()
            k = self._locate(data, link_id)
            data["links"].remove(k)
            for says in dict.fromkeys([k["says"], *k.get("former", [])]):
                data["not_links"].append({"from": k["from"], "to": k["to"], "says": says, "date": _today(), "by": by})
            self._save(data)
            return k

    def removed(self) -> list[dict]:
        """The links taken off, newest first, by name, each with its place in the list (`n`)."""
        nodes = self.nodes()
        name = lambda r: nodes[r]["name"] if r in nodes else r.split(":", 1)[-1]   # noqa: E731
        gone = self._read()["not_links"]
        return [x | {"n": n, "from_name": name(x["from"]), "to_name": name(x["to"])} for n, x in enumerate(gone)][::-1]

    def allow_again(self, n: int, frm: str, to: str) -> dict:
        """A link taken off may be found again. `frm` and `to` must still be the n-th's."""
        with self.lore._lock:
            data = self._read()
            if not 0 <= n < len(data["not_links"]) or (data["not_links"][n]["from"], data["not_links"][n]["to"]) != (frm, to):
                raise KeyError(n)
            back = data["not_links"].pop(n)
            self._save(data)
            return back

    def gone(self, ref: str, into: str = "") -> None:
        """A thing deleted (its links go) or merged into another (they move there, and join its own)."""
        with self.lore._lock:
            data = self._read()
            if not any(ref in (k["from"], k["to"]) for k in data["links"]) and not into:
                return
            out: list[dict] = []
            for k in data["links"]:
                if ref in (k["from"], k["to"]):
                    if not into:
                        continue
                    k = k | {"from": into if k["from"] == ref else k["from"], "to": into if k["to"] == ref else k["to"]}
                    if k["from"] == k["to"]:
                        continue
                same = next((o for o in out if (o["from"], o["to"], o["says"]) == (k["from"], k["to"], k["says"])), None)
                if same:
                    same["seen"] = [*same.get("seen", []), *k.get("seen", [])]
                    same["kept"] = same.get("kept") or k.get("kept", "")
                else:
                    out.append(k)
            data["links"] = out
            if into:
                for x in data["not_links"]:
                    x["from"], x["to"] = (into if x["from"] == ref else x["from"]), (into if x["to"] == ref else x["to"])
            self._save(data)

    # -- for the chats -------------------------------------------------------------

    def named_in(self, text: str, nodes: dict[str, dict]) -> set[str]:
        """The things a text names, by any of their names (whole words)."""
        words = f" {_norm(text)} "
        return {ref for ref, n in nodes.items() if any(len(x) > 2 and f" {x} " in words for x in n["names"])}

    def describe_for(self, text: str, steps: int = 2, limit: int = 40) -> str:
        """What is one or two links from the things a question names, one line each, with where it was said."""
        nodes = self.nodes()
        t0 = time.perf_counter()
        named = self.named_in(text, nodes)
        if not named:
            return ""
        links = self.all(nodes)
        near = self.around(named, steps, links)
        # the links of the things named first, then those a step further
        picked = sorted((k for k in links if k["from"] in near and k["to"] in near),
                        key=lambda k: (not ({k["from"], k["to"]} & named), not k.get("kept")))[:limit]
        if time.perf_counter() - t0 > SLOW:
            log.warning("the links took %.0f ms to walk for a question", (time.perf_counter() - t0) * 1000)
        if not picked:
            return ""
        lines = []
        for k in picked:
            when = list(dict.fromkeys(s.get("session_title", "") for s in k.get("seen", []) if s.get("session_title")))
            said = (f" ({', '.join(when[:3])})" if when else " (the party)" if k.get("party")
                    else " (added on the site)")
            lines.append(f"- {nodes[k['from']]['name']} {k['says']} {nodes[k['to']]['name']}{said}")
        return ("How the things this question names are linked (from the sessions; each line reads "
                "first thing, link, second thing):\n" + "\n".join(lines))
