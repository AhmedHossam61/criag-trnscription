"""
A session's whole summary in one file, to keep or give to another AI (a GPT, say): its recap, then
everything the site has found in it, moment by moment, with who and what was there, how the days
went, the rulings, the settled facts and the notes written about it. One session or several go in
one file, oldest first, as Markdown or plain text. It's put together from what's there already: the
AI isn't asked anything.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .documents import fmt_clock
from .levels import describe_classes
from .recaps import story_sessions

# what a detailed reading of the session gives (details.py), in the order it's told: the heading, its kinds,
# and whether one thing named twice is told once
DETAILED = (("The session in detail", ("scene", "fight"), False), ("Deals and trades", ("deal",), False),
            ("Promises, debts and plans", ("promise",), False), ("What the party learned", ("lore",), False),
            ("Items, as described", ("item",), True), ("Places, as described", ("place",), True),
            ("The NPCs who mattered", ("npc",), True), ("Rewards and costs", ("reward",), False))
FORMATS = {"md": "text/markdown", "txt": "text/plain"}


@dataclass
class Block:
    """A heading and what's under it. Points are (lead, text): the lead stands out where the format can."""
    level: int
    heading: str
    text: list[str] = field(default_factory=list)
    points: list[tuple[str, str]] = field(default_factory=list)
    quoted: str = ""         # someone's own pages, as they wrote them


def _line(text) -> str:
    return " ".join(str(text or "").split())


def _when(m: dict) -> str:
    return ("after " if m.get("unsure") else "") + (m.get("clock") or "from the notes")


def _unique(texts) -> list[str]:
    return list(dict.fromkeys(t for t in map(_line, texts) if t))


def sessions_to_tell(lore) -> list[dict]:
    """Every session, in the order played: {key, title, parts (recordings), notes, keys}. A session recorded
    in parts is one; `keys` is all it may have been read under (its recordings, and its notes alone)."""
    recordings = lore.party.sessions()
    by_part = {p: g for g in story_sessions(recordings) for p in g["parts"]}
    out: dict[str, dict] = {}
    for s in lore.reading_sessions():
        group = by_part.get(s["id"])
        key = group["key"] if group else s["id"]
        told = out.setdefault(key, {"key": key, "title": group["title"] if group else s["title"],
                                    "parts": [], "notes": [], "keys": []})
        if s["recording"]:
            told["parts"].append(s)
        told["notes"] += s["notes"]
        told["keys"].append(s["id"])
        if s["number"] and f"notes-{s['number']}" not in told["keys"]:
            told["keys"].append(f"notes-{s['number']}")
    return list(out.values())


def pick(lore, keys: list[str]) -> list[dict]:
    """The sessions asked for, in the order played, each once. KeyError for one there isn't."""
    every = sessions_to_tell(lore)
    for key in keys:
        if not any(key in s["keys"] for s in every):
            raise KeyError(key)
    return [s for s in every if set(keys) & set(s["keys"])]


class Teller:
    """Puts the summaries together; what every session needs is read once."""

    def __init__(self, lore, rules: list[dict], facts: Callable[[str], list[dict]],
                 speaker: Callable[[str], str | None]):
        self.lore, self.facts, self.speaker = lore, facts, speaker
        self.rules = rules
        self.pages = [("NPC", lore.npcs()), ("Place", lore.places()), ("Item", lore.items())]
        self.important = set(lore.important())
        self.nodes = lore.links.nodes()
        self.links = lore.links.all(self.nodes)
        read = {s["id"] for s in lore.sessions_read("days") if s["total"] and s["done"] >= s["total"]}
        self.days = lore.days.view(lore.reading_sessions(), read)["sessions"]

    def session(self, s: dict) -> list[Block]:
        keys = s["keys"]
        blocks = [Block(2, s["title"], self._facts_line(s))]
        recap = self.lore.recaps.get(s["key"])
        if recap:
            blocks.append(Block(3, "What happened", [recap.get("happened", "")]))
            if recap.get("stopped"):
                blocks.append(Block(3, "Where they stopped", [recap["stopped"]]))
            if recap.get("open"):
                blocks.append(Block(3, "Still open", points=[("", o) for o in recap["open"]]))
        else:
            blocks.append(Block(3, "What happened", ["No recap has been written for this session yet."]))
        blocks.append(Block(3, "Settled facts (the group's final word, over anything else here)",
                            points=[("", f["text"]) for k in keys for f in self.facts(k) if f.get("text")]))
        blocks += self._detailed(s)
        blocks += self._moments(s)
        blocks += [Block(3, title, points=self._things(kind, keys))
                   for kind, title in (("NPC", "NPCs"), ("Place", "Places"), ("Item", "Items"))]
        blocks.append(Block(3, "Connections", points=self._links(keys)))
        blocks.append(self._days(keys))
        blocks.append(Block(3, "Level ups", points=self._levels(keys)))
        blocks.append(Block(3, "Rules and rulings", points=[
            (r.get("title", ""), r.get("text", "")) for r in self.rules if r.get("session") in keys]))
        blocks += [Block(3, f"Notes: {n['title']}", quoted=n["text"].strip()) for n in s["notes"]]
        return [b for b in blocks if b.level < 3 or b.text or b.points or b.quoted]

    def _facts_line(self, s: dict) -> list[str]:
        talk: dict[str, float] = {}
        length = 0.0
        for part in s["parts"]:
            ends = [float(seg["end_s"]) for seg in part["segments"]]
            length += max(ends, default=0.0)
            for seg in part["segments"]:
                if who := self.speaker(seg.get("speaker", "")):
                    talk[who] = talk.get(who, 0.0) + max(0.0, float(seg["end_s"]) - float(seg["start_s"]))
        dates = _unique([*(p["date"] for p in s["parts"]), *(n["date"] for n in s["notes"])])
        return [x for x in (
            f"Played: {', '.join(dates)}" if dates else "",
            f"Length: {fmt_clock(length)}" if length else "",
            f"At the table: {', '.join(sorted(talk, key=lambda w: -talk[w]))}" if talk else "",
            "" if s["parts"] else "From the notes: there is no recording.") if x]

    def _seen(self, page: dict, keys: list[str]) -> list[dict]:
        return [m for m in page.get("seen", []) if m.get("session") in keys]

    def _detailed(self, s: dict) -> list[Block]:
        """The deals, items, places, NPCs and the rest in full. Things described come weightiest first."""
        many = len(s["parts"]) > 1
        found = [(f"[{f'part {n}, ' if many else ''}{_when(e)}]", e)
                 for n, part in enumerate(s["parts"], 1) for e in self.lore.details.entries(part["id"])]
        out = []
        for heading, kinds, once in DETAILED:
            mine = [(when, e) for when, e in found if e["kind"] in kinds]
            told: dict = {}
            for n, (when, e) in enumerate(mine):
                told.setdefault(_line(e["title"]).lower() if once and e["title"] else n, []).append((when, e))
            things = list(told.values())
            if once:
                things.sort(key=lambda x: -max(e["weight"] for _, e in x))
            out.append(Block(3, heading, points=[
                (f"{x[0][0]} {x[0][1]['title']}" + (" (important)" if max(e["weight"] for _, e in x) >= 3 else ""),
                 " ".join(_unique(e["text"] for _, e in x))) for x in things]))
        return out

    def _moments(self, s: dict) -> list[Block]:
        """What everyone and everything did, in the order it happened, a list for each recording."""
        out = []
        ids = [p["id"] for p in s["parts"]]
        for key in [*(k for k in s["keys"] if k not in ids), *ids]:
            found = [(m, page.get("name") or page.get("title", "")) for _kind, pages in self.pages
                     for page in pages for m in self._seen(page, [key]) if m.get("what")]
            found.sort(key=lambda x: x[0].get("at") or 0)
            part = f", part {ids.index(key) + 1}" if key in ids and len(ids) > 1 else ""
            points = [(f"[{_when(m)}] {name}", m["what"]) for m, name in found]
            out.append(Block(3, f"Moment by moment{part}", points=points))
        return out

    def _things(self, kind: str, keys: list[str]) -> list[tuple[str, str]]:
        out = []
        for page in next(pages for k, pages in self.pages if k == kind):
            seen = self._seen(page, keys)
            if not seen:
                continue
            if kind == "NPC":
                name, about = page["name"], [page.get("summary"), page.get("details")]
                tags = [page.get("rank")]
            else:
                name, about = page["title"], [page.get("text")]
                holders = [m["holder"] for m in seen if m.get("holder")]
                tags = [page.get("kind")]
                tags += [("the party was there" if any(m.get("been") for m in seen) else "only heard of")] if kind == "Place" \
                    else [page.get("got"), f"{holders[-1]} has it" if holders else ""]
            looks = _unique(m.get("looks") for m in seen)
            detail = max((int(m.get("detail") or 0) for m in seen), default=0)
            tags += ["important" if page.get("id") in self.important else "", "described in detail" if detail >= 3 else ""]
            tags = [t for t in tags if t]
            weight = (page.get("id") in self.important or bool(page.get("rank")), detail, len(seen))
            out.append((weight, name + (f" ({'; '.join(tags)})" if tags else ""),
                        " ".join([*_unique(about), *(["Looks: " + " ".join(looks)] if looks else [])])))
        out.sort(key=lambda p: ([-int(w) for w in p[0]], p[1].lower()))      # those who matter most first
        return [p[1:] for p in out]

    def _links(self, keys: list[str]) -> list[tuple[str, str]]:
        return [(f"{self.nodes[k['from']]['name']} {k['says']} {self.nodes[k['to']]['name']}",
                 " ".join(_unique(m.get("what") for m in seen)))
                for k in self.links if (seen := self._seen(k, keys))]

    def _days(self, keys: list[str]) -> Block:
        mine = [d for d in self.days if d["id"] in keys]
        if not mine or not all(d["counted"] for d in mine):
            return Block(3, "Days")
        first, last = mine[0]["first"], mine[-1]["last"]
        n = last - first + 1
        span = f"day {first}" if n == 1 else f"days {first} to {last}"
        return Block(3, "Days", [f"{n} day{'' if n == 1 else 's'}: {'about ' if mine[0]['about'] else ''}{span} of the story."],
                     [(f"[{_when(m)}]", m["what"]) for d in mine for m in d["moments"] if not m["not"]])

    def _levels(self, keys: list[str]) -> list[tuple[str, str]]:
        names = {c.id: c.name for c in self.lore.party.characters}
        return [(names.get(c["character"], c["character"]),
                 f"reached level {c['level']} "
                 f"({describe_classes([{'name': c['class'], 'subclass': c.get('subclass', ''), 'level': c['class_level']}])})")
                for h in reversed(self.lore.levels.history()) if h.get("session") in keys for c in h["changes"]]


def tell(teller: Teller, sessions: list[dict], fmt: str, party: str = "") -> str:
    """The file: who the party is, then each session."""
    of = sessions[0]["title"] if len(sessions) == 1 else f"{len(sessions)} sessions"
    lore = teller.lore
    titles = lore.titles()
    blocks = [Block(1, f"{party + ': ' if party else ''}summary of {of}",
                    ["A Dungeons & Dragons campaign. Times in [brackets] are from the start of the session's recording."]),
              Block(2, "The party", points=[(c.name, titles.get(c.id) or c.title) for c in lore.party.characters])]
    if not blocks[1].points:
        blocks.pop()
    if len(sessions) > 1:
        blocks.append(Block(2, "Sessions in this file", points=[("", s["title"]) for s in sessions]))
    for s in sessions:
        blocks += teller.session(s)
    return "\n\n".join((_markdown if fmt == "md" else _plain)(b) for b in blocks) + "\n"


def _markdown(b: Block) -> str:
    out = [f"{'#' * b.level} {_line(b.heading)}", *(_line(t) for t in b.text)]
    if b.points:
        out.append("\n".join("- " + ": ".join(x for x in (f"**{_line(lead)}**" if lead else "", _line(text)) if x)
                             for lead, text in b.points))
    if b.quoted:         # quoted, so a heading in the notes isn't one of the file's
        out.append("\n".join(f"> {x}".rstrip() for x in b.quoted.splitlines()))
    return "\n\n".join(out)


def _plain(b: Block) -> str:
    heading = _line(b.heading)
    if b.level < 3:
        heading = heading.upper() + "\n" + "=" * min(len(heading), 70)
    out = [heading if b.level < 3 else f"{heading}\n{'-' * min(len(heading), 70)}"]
    if b.text:
        out.append("\n".join(_line(t) for t in b.text))
    if b.points:
        out.append("\n".join("- " + ": ".join(x for x in (_line(lead), _line(text)) if x) for lead, text in b.points))
    if b.quoted:
        out.append(b.quoted)
    return "\n\n".join(out) if b.level > 1 else "\n".join(out)
