"""
The days the story covers. Reading a session (lore._find_in_sessions, as for the NPCs) the
language model lists each moment the story moves on to a new day: the party sleeps the night
or takes a long rest overnight, "the next morning", or a time skip ("three days later", a
journey of a week). Kept in data/lore/days.json, each with the moment it happens:

    {"moments": [{"session": "QSNx84W0HKep", "at": 5400.2, "clock": "01:30:00", "days": 1,
                  "what": "The party sleeps at the inn.", "quote": "...", "unchecked": "no_dm"}],
     "set": {"QSNx84W0HKep": {"days": 3, "by": "Ahmed", "when": "2026-12-13"}},
     "not": [{"session": "QSNx84W0HKep", "at": 5400.2, "quote": "...", "by": "Ahmed", "when": "2026-12-14"}]}

A moment the DM says isn't a day-end ("not") isn't counted, and stays so when the session is read
again: a moment found near the same time (or, read from notes, with the same words) is the same one.
"unchecked" says a moment's words couldn't be held to the DM's: "notes" (read only from the session
notes) or "no_dm" (nobody in that stretch is named the DM).

A session's days are the days it is played on: 1, and one more for each day it moves on
(a skip of three days moves it three). The DM can say how many by hand ("set"); that count
stays when the session is read again. The campaign's day comes from adding them up in the
order the sessions were played, a session taking up where the one before stopped.

A session with no recording and no notes (the numbers skip from 8 to 12) has days nobody can count:
view() lists those as "gaps", and the DM can say how many days passed in them ("set", by the gap's
id, "gap-9-11"; 0 when none did). Until then the campaign's day is at least what it says.
"""

from __future__ import annotations

import re
import time

from .reading import evidence
from .rules import _read_json, _write_json

MOST = 365        # a skip longer than a year is a misreading
SAME_NIGHT_S = 30 * 60      # two day-ends this close in play are one night told twice (the camp, then the dawn)
NEAR = 3                    # lines either side of the one a reading points to that may hold its words
DM = {"dungeon master", "dm"}
SAME_MOMENT_S = 5 * 60      # a moment found this near one marked "not a day-end" when read again is that one


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _words(text: str) -> list[str]:
    text = re.sub(r"[ً-ْـ]", "", str(text).lower())                 # Arabic marks, tatweel
    text = text.translate(str.maketrans("أإآةى", "اااهي"))
    return re.findall(r"\w+", text)


def told_by_dm(raw: dict, batch: list[dict]) -> bool:
    """A day that ends in the transcript ends in the DM's words, the quote among the lines the reading
    points to: a player's "good night" at the end of the evening is the real night, and a quote from
    somewhere else a misreading. A session with nobody speaking as the DM isn't held to it."""
    if not any(str(s.get("speaker", "")).strip().lower() in DM for s in batch):
        return True
    found = evidence(raw, batch)
    if not found["sure"]:
        return False
    i = found["line"]
    quote = set(_words(raw.get("quote", "")))
    for s in batch[max(0, i - NEAR): i + NEAR + 1]:
        if str(s.get("speaker", "")).strip().lower() in DM and quote:
            if len(quote & set(_words(s.get("text", "")))) >= max(2, len(quote) // 2):
                return True
    return False


class Days:
    def __init__(self, path, lore):
        self.path = path
        self.lore = lore

    def _read(self) -> dict:
        data = _read_json(self.path)
        return {"moments": data.get("moments", []), "set": data.get("set", {}), "not": data.get("not", [])}

    @staticmethod
    def _same(m: dict, n: dict) -> bool:
        """The same moment, read twice: near the same time, or, read from the notes, in the same words."""
        if m.get("session") != n.get("session"):
            return False
        if m.get("at") is not None and n.get("at") is not None:
            return abs(float(m["at"]) - float(n["at"])) < SAME_MOMENT_S
        return m.get("at") is None and n.get("at") is None and \
            _words(m.get("quote") or m.get("what", "")) == _words(n.get("quote") or n.get("what", ""))

    def not_a_day(self, moment: dict, wrong: bool, by: str) -> None:
        """The DM says a moment isn't a day-end (wrong), or is one after all."""
        with self.lore._lock:
            data = self._read()
            data["not"] = [n for n in data["not"] if not self._same(n, moment)]
            if wrong:
                data["not"].append({k: moment.get(k) for k in ("session", "at", "quote", "what")} |
                                   {"by": by, "when": time.strftime("%Y-%m-%d")})
            _write_json(self.path, data)

    @staticmethod
    def moment(raw: dict, session: dict, batch) -> dict | None:
        """One moment a batch says the story moves on to a new day, or None for one the transcript doesn't
        bear out (told_by_dm)."""
        from .lore import _moment
        days = min(_int(raw.get("days")), MOST)
        if days < 1:
            return None
        if not isinstance(batch, dict) and not told_by_dm(raw, batch):
            return None
        moment = {k: v for k, v in _moment(raw, session, batch).items() if k not in ("looks", "detail")}
        if isinstance(batch, dict):
            moment["unchecked"] = "notes"
        elif not any(str(x.get("speaker", "")).strip().lower() in DM for x in batch):
            moment["unchecked"] = "no_dm"
        return moment | {"days": days}

    def add(self, raw: dict, session: dict, batch) -> str | None:
        """A moment (above) kept. Returns "new"; None for none, or a night counted already a little before or
        after it."""
        moment = self.moment(raw, session, batch)
        if moment is None:
            return None
        with self.lore._lock:
            data = self._read()
            if moment["days"] == 1 and moment["at"] is not None and any(
                    m.get("session") == session["id"] and m.get("days") == 1 and m.get("at") is not None
                    and abs(m["at"] - moment["at"]) < SAME_NIGHT_S for m in data["moments"]):
                return None
            data["moments"].append(moment)
            _write_json(self.path, data)
        return "new"

    def moments(self, session_id: str) -> list[dict]:
        """A session's moments so far, in the order they happen."""
        return sorted((m for m in self._read()["moments"] if m.get("session") == session_id),
                      key=lambda m: (m.get("at") is None, m.get("at") or 0))

    def forget_session(self, session_id: str) -> None:
        """Before a session is read again: its moments go (a count someone set stays)."""
        with self.lore._lock:
            data = self._read()
            data["moments"] = [m for m in data["moments"] if m.get("session") != session_id]
            _write_json(self.path, data)

    def set(self, session_id: str, days: int | None, by: str) -> None:
        """The days a session is played on, as the DM says (None: as the reading found)."""
        with self.lore._lock:
            data = self._read()
            if days is None:
                data["set"].pop(session_id, None)
            else:
                least = 0 if session_id.startswith("gap-") else 1        # a gap: the days that passed in it
                data["set"][session_id] = {"days": max(least, min(int(days), MOST)), "by": by,
                                           "when": time.strftime("%Y-%m-%d")}
            _write_json(self.path, data)

    def view(self, sessions: list[dict], read: set[str]) -> dict:
        """Each session in the order played: its moments, its days, and the campaign's days it covers
        (first, last). `read`: the sessions read for days; one neither read nor set has no count, and
        those after it say so ("about"). "gaps": the numbers skipped between them, {id, title, before (the
        session they come before), days (None: nobody said)}."""
        data = self._read()
        day, unsure, out, gaps, reached = 1, False, [], [], 0
        for s in sessions:
            number = s.get("number") or 0
            if number > reached + 1:
                a, b = reached + 1, number - 1
                said = data["set"].get(f"gap-{a}-{b}")
                gaps.append({"id": f"gap-{a}-{b}", "title": f"Session {a}" if a == b else f"Sessions {a} to {b}",
                             "before": s["id"], "days": said["days"] if said else None, "set_by": said["by"] if said else ""})
                day += said["days"] if said else 0
                unsure = unsure or not said
            reached = max(reached, number)
            moments = [m | {"not": any(self._same(n, m) for n in data["not"])} for m in self.moments(s["id"])]
            hand = data["set"].get(s["id"])
            moves = hand["days"] - 1 if hand else sum(m["days"] for m in moments if not m["not"])
            counted = bool(hand) or s["id"] in read
            out.append({"id": s["id"], "title": s["title"], "counted": counted, "moments": moments,
                        "days": moves + 1 if counted else None, "first": day, "last": day + moves,
                        "about": unsure, "set": bool(hand), "set_by": hand["by"] if hand else ""})
            day += moves
            unsure = unsure or not counted
        return {"sessions": out, "day": day, "about": unsure, "gaps": gaps}
