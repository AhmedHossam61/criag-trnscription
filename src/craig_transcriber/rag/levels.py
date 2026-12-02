"""
The party's classes and levels, with milestones, not XP.

The AI reads each character's class, subclass and level from their sheet once
(the Level up box on Home, or `scribe levels read`). After that the DM raises
everyone together with "Level up the party": each character goes up one level
in a class, a new one for a multiclass, and picks a subclass when they reach
it. Every level-up names the session it happened in, so the session's card and
the character's page show it, and the last one can be undone.

    data/lore/levels.json
    {"characters": {"kael": {"classes": [{"name": "Wizard", "subclass": "Bladesinging", "level": 5}],
                             "by": "Rica", "updated": "2026-12-01", "from": "sheet"}},
     "history": [{"id": "a1b2c3", "session": "2026-11-21", "when": "2026-12-01", "by": "Rica",
                  "changes": [{"character": "kael", "class": "Wizard", "level": 6, "class_level": 6, "subclass": ""}],
                  "before": {"kael": [...the classes before...]}}]}

The chats get every character's classes and levels with each question, so
"can we take on a young red dragon?" is weighed against its challenge rating.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path

from .rules import _read_json, _write_json

CLASSES = ("Artificer", "Barbarian", "Bard", "Blood Hunter", "Cleric", "Druid", "Fighter", "Monk", "Paladin",
           "Ranger", "Rogue", "Sorcerer", "Warlock", "Wizard")
MAX_LEVEL = 20


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _line(text, limit: int = 60) -> str:
    return " ".join(str(text or "").split())[:limit]


def class_name(name) -> str:
    """One of the classes, spelled the book's way ("wizard" -> "Wizard"); another name is kept, tidied."""
    name = _line(name)
    known = {c.lower(): c for c in CLASSES}
    return known.get(name.lower(), name[:1].upper() + name[1:])


def clean_classes(raw) -> list[dict]:
    """[{name, subclass, level}], one entry for each class, levels 1..20 in all. ValueError when it can't be."""
    out: dict[str, dict] = {}
    for item in raw or []:
        name = class_name(item.get("name") or item.get("class"))
        if not name:
            continue
        try:
            level = int(item.get("level") or 0)
        except (TypeError, ValueError):
            raise ValueError(f"{name}'s level must be a number") from None
        if level < 1:
            continue
        entry = out.setdefault(name.lower(), {"name": name, "subclass": "", "level": 0})
        entry["level"] += level
        entry["subclass"] = _line(item.get("subclass")) or entry["subclass"]
    classes = list(out.values())
    if sum(c["level"] for c in classes) > MAX_LEVEL:
        raise ValueError(f"a character's levels add up to {MAX_LEVEL} at most")
    return classes


def total(classes: list[dict]) -> int:
    return sum(c["level"] for c in classes)


def describe_classes(classes: list[dict]) -> str:
    """"Rogue 5 (Arcane Trickster)", or "Fighter 2 / Wizard 5 (Bladesinging)" for a multiclass."""
    return " / ".join(f"{c['name']} {c['level']}" + (f" ({c['subclass']})" if c.get("subclass") else "")
                      for c in sorted(classes, key=lambda c: -c["level"]))


class Levels:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def _data(self) -> dict:
        data = _read_json(self.path)
        return {"characters": data.get("characters", {}), "history": data.get("history", [])}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.path, data)

    # -- reading ----------------------------------------------------------------

    def get(self, character_id: str) -> dict | None:
        """{classes, level, text, updated, by} or None when not known yet."""
        entry = self._data()["characters"].get(character_id)
        if not entry or not entry.get("classes"):
            return None
        return entry | {"level": total(entry["classes"]), "text": describe_classes(entry["classes"])}

    def all(self) -> dict[str, dict]:
        return {cid: self.get(cid) for cid in self._data()["characters"] if self.get(cid)}

    def history(self) -> list[dict]:
        """The level-ups, newest first, without what came before them."""
        return [{k: v for k, v in h.items() if k != "before"} for h in reversed(self._data()["history"])]

    def party_level(self, ids) -> int | None:
        """The party's level: the level most of them are at, the higher one on a tie."""
        levels = [x["level"] for cid in ids if (x := self.get(cid))]
        if not levels:
            return None
        return max(set(levels), key=lambda n: (levels.count(n), n))

    def describe(self, characters) -> str:
        """For the LLM: who is what, and how to weigh a fight."""
        rows = [f"{c.name}: {x['text']} (level {x['level']})" for c in characters if (x := self.get(c.id))]
        if not rows:
            return ""
        level = self.party_level(c.id for c in characters if c.role == "main")
        return ("The party's classes and levels (D&D 5th edition, levelled by milestones): " + "; ".join(rows) + "."
                + (f" The party is level {level}." if level else "")
                + " Asked whether the party can beat a creature, weigh its challenge rating (CR) from the Monster "
                  "Manual against these levels and the party's size, and say it is an estimate.")

    # -- changing ---------------------------------------------------------------

    def set(self, character_id: str, classes, by: str, source: str = "site") -> dict:
        """A character's classes, as read from their sheet or corrected by hand."""
        classes = clean_classes(classes)
        with self._lock:
            data = self._data()
            if classes:
                data["characters"][character_id] = {"classes": classes, "by": by, "updated": _today(), "from": source}
            else:
                data["characters"].pop(character_id, None)
            self._save(data)
        return self.get(character_id) or {}

    def level_up(self, ids: list[str], session: str, choices: dict[str, dict], by: str) -> dict:
        """
        Everyone in `ids` with levels goes up one: in choices[id]["name"] (a new class makes a multiclass),
        else in their only class; choices[id]["subclass"] names that class's subclass. Returns the entry.
        """
        if not session:
            raise ValueError("choose the session it happened in")
        with self._lock:
            data = self._data()
            before, changes = {}, []
            for cid in ids:
                entry = data["characters"].get(cid)
                if not entry or not entry.get("classes"):
                    continue
                classes = [dict(c) for c in entry["classes"]]
                if total(classes) >= MAX_LEVEL:
                    continue
                pick = choices.get(cid) or {}
                name = class_name(pick.get("name")) if pick.get("name") else ""
                if not name:
                    if len(classes) > 1:
                        raise ValueError(f"choose which class {cid} goes up in")
                    name = classes[0]["name"]
                target = next((c for c in classes if c["name"].lower() == name.lower()), None)
                if target is None:
                    target = {"name": name, "subclass": "", "level": 0}
                    classes.append(target)
                target["level"] += 1
                if sub := _line(pick.get("subclass")):
                    target["subclass"] = sub
                before[cid] = entry["classes"]
                entry |= {"classes": classes, "by": by, "updated": _today()}
                changes.append({"character": cid, "class": target["name"], "class_level": target["level"],
                                "level": total(classes), "subclass": sub})
            if not changes:
                raise ValueError("nobody has a level to raise yet: read them from the sheets first")
            step = {"id": secrets.token_hex(3), "session": session, "when": _today(), "by": by,
                    "changes": changes, "before": before}
            data["history"].append(step)
            self._save(data)
        return {k: v for k, v in step.items() if k != "before"}

    def undo(self, step_id: str) -> None:
        """Take back the last level-up (only the last: the ones after would be built on it)."""
        with self._lock:
            data = self._data()
            if not data["history"] or data["history"][-1]["id"] != step_id:
                raise ValueError("only the last level-up can be undone")
            step = data["history"].pop()
            for cid, classes in step.get("before", {}).items():
                if cid in data["characters"]:
                    data["characters"][cid]["classes"] = classes
            self._save(data)


# -- reading them from the sheets ----------------------------------------------------

def read_levels(llm, sheet_text: str, name: str) -> list[dict]:
    """A character's classes and levels from their sheet, by the LLM; [] when the sheet doesn't say."""
    from . import prompts
    raw = llm.complete(prompts.LEVELS_SYSTEM, prompts.levels_prompt(name, sheet_text),
                       schema=prompts.LEVELS_SCHEMA, temperature=0.0)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the model's answer wasn't JSON ({exc})") from exc
    return clean_classes(data.get("classes") if isinstance(data, dict) else [])


def sheet_text(sections: list[dict], limit: int = 40000) -> str:
    """The sheet as plain text, the start of it if it's long: class and level are near the top."""
    text = "\n\n".join(f"{s.get('heading') or ''}\n{s.get('text') or ''}".strip() for s in sections)
    return re.sub(r"\n{3,}", "\n\n", text)[:limit]
