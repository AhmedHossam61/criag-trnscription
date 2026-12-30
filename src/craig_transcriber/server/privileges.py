"""
What each role may do on the lore site, as the admins set it on the Privileges page.

Admins may do everything, always, so no switch can lock the admins out; People
and the Privileges page are theirs alone. For the DM, editors and members every
privilege is a switch. Until an admin turns one, a role keeps its defaults: what
the DM and members could do before the page existed, and for an editor the DM's
care of the lore without the DM's pictures and voices. The switches are kept
beside config/users.toml, in privileges.json, as each role's changes from its
defaults, so a privilege added later starts as its defaults say:

    {"dm": {"off": ["art"]}, "member": {"on": ["rules"]}}

A role the file doesn't name has its defaults. An older file listed all a role
had ({"dm": ["review", ...]}); it's read as changes to the privileges of then.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path

from .auth import ROLES


@dataclass(frozen=True)
class Privilege:
    group: str
    label: str
    about: str
    roles: tuple[str, ...]      # who has it until an admin says otherwise (admins always do)


PRIVILEGES = {
    "review": Privilege("Lore", "Review suggestions",
                        "Accept, decline and merge what others suggest, and undo accepted changes. "
                        "What they write themselves goes in without review.", ("dm", "editor")),
    "characters": Privilege("Lore", "Write about any character",
                            "Change any character's page, not only the one they play.", ("dm", "editor")),
    "sheets": Privilege("Lore", "Replace any character's sheet",
                        "Upload a new copy of any character's sheet (their story PDF); the old one is kept aside in "
                        "data/documents/.deleted. Players always replace their own.", ("dm", "editor")),
    "delete_notes": Privilege("Lore", "Delete places and items", "Take a place or an item off the site.", ()),
    "npcs": Privilege("World", "Manage the NPCs",
                      "Mark NPCs important for everyone, merge and delete them, and find them in the sessions.",
                      ("dm", "editor")),
    "bosses": Privilege("World", "Mark the bosses",
                        "Mark an NPC a boss or a mini boss the party faced, or a plain NPC again.", ("dm", "editor")),
    "places": Privilege("World", "Find the places in the sessions",
                        "Read the sessions for the places the party went to or heard of, merge one found under two "
                        "names, and take off one found by mistake.", ("dm", "editor")),
    "items": Privilege("World", "Find the items in the sessions",
                       "Read the sessions for the items the party comes across, merge one found under two names, "
                       "and take off one found by mistake.", ("dm", "editor")),
    "links": Privilege("World", "Manage the links",
                       "Find the links between the party, NPCs, places and items in the sessions (who carries, guards, "
                       "serves what); say one is right, change what it says, add one, and take one off. Everyone sees "
                       "them on the Connections page.", ("dm", "editor")),
    "routes": Privilege("World", "Edit the travel times",
                        "Add, change and remove how long or far the trip is between two places.", ("dm", "editor")),
    "maps": Privilege("World", "Edit the maps",
                      "Add maps, rename and delete them, drop, move and take off the pins on them, draw the "
                      "roads on them, say how wide they are (for the roads' lengths), and have the AI find the "
                      "places written on a map. "
                      "Everyone sees the maps and every pin.", ("dm", "editor")),
    "levels": Privilege("Chronicle", "Level up the party",
                        "Have the AI read the classes and levels from the sheets, level up the party (milestones) "
                        "in the session it happened, correct a level by hand, and undo the last level-up.", ("dm",)),
    "recaps": Privilege("Chronicle", "Edit the recaps",
                        "Correct the \"Previously on...\" recap the AI writes for each session (the DM's voice reads "
                        "it again), and have the AI write the ones still missing.", ("dm",)),
    "comics": Privilege("Chronicle", "Add comics",
                        "Add comics from pictures or a PDF, change their title, date, summary and characters, "
                        "put their pages in order, and delete them.", ("dm",)),
    "write_comics": Privilege("Chronicle", "Write on the comics",
                              "Put speech bubbles, narration and sound effects on a comic's pages, and change or take "
                              "off the ones there. The picture without them is always kept. Pages come from whoever "
                              "has Add comics.", ("dm", "editor", "member")),
    "settle": Privilege("Chronicle", "Settle session notes",
                        "Have a note added for a session compared with its recap, other notes and transcript, and "
                        "settle each point: add what's new, and say which is right where they disagree (or write "
                        "what really happened). The chats trust what's settled over the transcripts.", ("dm", "editor")),
    "knowledge": Privilege("Chronicle", "Manage the campaign's knowledge",
                           "The Knowledge page: have the AI read a whole session, answer what it asks, and approve, change or "
                           "reject what it would record. What's approved goes in under the approver's own privileges (Review "
                           "suggestions, Settle session notes, the plans'). What it says about the guild's plans is shown only to "
                           "who may see those, never to the DM.", ("dm", "editor")),
    "sessions": Privilege("Chronicle", "Number and name the sessions",
                          "Set a session's number, date, time and name, and change the text of its notes.",
                          ("dm", "editor")),
    "delete_sessions": Privilege("Chronicle", "Delete what was found in sessions",
                                 "Take off what was found in a session (its NPCs, places, items and links, recap, "
                                 "settled facts and rulings); its recordings and notes stay. Kept in "
                                 "data\\.deleted\\sessions to bring back by hand.",
                                 ("dm", "editor")),
    "reset_sessions": Privilege("Chronicle", "Reset sessions",
                                "Delete what was found in a session and have the AI read it again from the start "
                                "(its NPCs, places, items, links, days, rulings and recap). What was there is kept "
                                "in data\\.deleted\\sessions.", ("dm", "editor")),
    "line_fixes": Privilege("Chronicle", "Approve corrections to the transcripts",
                            "Approve or decline the corrections players suggest for a line of a transcript. An "
                            "approved one is written into the transcript, and kept when it's corrected again.",
                            ("dm",)),
    "count_days": Privilege("Chronicle", "Count the days",
                            "Have the AI count the days the story covers in each session (each night slept, next "
                            "morning or skip ahead), and set a session's days by hand.", ("dm", "editor")),
    "rules": Privilege("Reference", "Change the rules",
                       "Add, change and delete house rules, and find the rulings in the sessions.", ("dm", "editor")),
    "glossary": Privilege("Reference", "Change the glossary",
                          "Add names, edit it as text, and keep it in step with the NPC pages.", ("dm", "editor")),
    "origins": Privilege("Reference", "Check the names online",
                         "Have the AI search the web for the campaign's names (the party, NPCs, places, items and the "
                         "glossary's) and note any that match a character or place from an anime, game, film or book; "
                         "and say a note is wrong. Everyone sees the notes.", ("dm", "editor")),
    "library": Privilege("Reference", "Manage the Library",
                         "Upload and delete documents, and re-index the archive.", ()),
    "art": Privilege("Pictures and voices", "Change anyone's picture and voice",
                     "Every character's, and the DM's: the picture and greeting, and on the Voices page the samples, "
                     "the clone, the lines and every square of the conversations. Players always change their own "
                     "character's.", ("dm",)),
    "conversations": Privilege("Pictures and voices", "Hear every conversation",
                               "On the Voices page, every square of the conversations between the characters, to read "
                               "and hear, not only their own character's. Changing a line stays with its player (or "
                               "Change anyone's picture and voice).", ("dm", "editor", "member")),
    "listen": Privilege("Pictures and voices", "Hear answers read aloud",
                        "A Listen button under the chat's answers, read by ElevenLabs. Only for someone with a key "
                        "of their own in .env, which pays for it.", ("dm", "editor", "member")),
    "ask_more": Privilege("Questions", "Ask beyond the daily share",
                          "Ask the chats as many questions as they like, past the share of the day's AI calls "
                          "each player has (set by the admins on People).", ("dm",)),
    "strong_model": Privilege("Questions", "Ask the stronger model",
                              "A Stronger model switch under Advanced in the chat: the answer is written by Gemini Pro "
                              "(rag.toml [llm.gemini] strong_models), which thinks harder and is slower, and has less free "
                              "quota; when it's used up, the usual model answers.", ("dm", "editor", "member")),
    "see_online": Privilege("People", "See who's on the site",
                            "Who has the site open now, in the menu at the top right: whether they're using it, and "
                            "which part of it (NPCs, Chat, ...), never what they ask or which plan they read. Whoever "
                            "can't see the guild's plans isn't told that someone is on them.", ()),
    "see_plans": Privilege("Plans", "See the guild's plans",
                           "Read the guild's plans and take part in them. The chats never read them.",
                           ("editor", "member")),
    "plans": Privilege("Plans", "Run the guild's plans",
                       "Change guild plans directly, accept the changes players ask for, and bring deleted ones back.",
                       ()),
    "suggest_plans": Privilege("Plans", "Ask the AI for plan ideas",
                               "Suggest guild plans, and plans for your own character, on the Plans page, or ask for a "
                               "plan for something you want (\"500 gold in 10 days\"): one of your questions for the day "
                               "each time. Only you see them, and what you asked, until you post one. Gemini reads the "
                               "last sessions' recaps (as what every character knows), the facts the DM settled, the "
                               "plans carried out and what came of them, the titles of dropped ones and, for your "
                               "character, where your story meets the campaign; for something you ask, also the older "
                               "recaps, settled facts and NPC, place and item pages about it. Never a plan underway or an "
                               "idea, its comments or votes, the transcripts or the notes. Never the DM's, whatever is "
                               "switched on here.", ("editor", "member")),
    "categorize_plans": Privilege("Plans", "Sort guild plans",
                                  "Give a guild plan its category (Story & lore, Guild growth, Side job, Personal): on a "
                                  "new one directly, on one already posted as a change an admin accepts (directly, with "
                                  "Run the guild's plans). Everyone sorts their own plans.", ("editor", "member")),
    "tasks": Privilege("Plans", "Give tasks",
                       "Give players tasks on the Tasks page (to review a page of the site, or anything else), "
                       "emailed to them; change them, put them on hold and delete them, and see who has done what. Everyone sees and ticks "
                       "the tasks given to them.", ("dm",)),
}

ROLE_ABOUT = {
    "admin": "Can do everything, always, so their switches stay on. Only admins see People and this page.",
    "dm": "Runs the world: plays no one unless linked to a character, and greets with the DM's picture and voice.",
    "editor": "Helps keep the lore in order.",
    "member": "A player: reads, asks and suggests.",
}


# The privileges when privileges.json listed all a role had: what such a list leaves out is off.
FIRST = ("review", "characters", "delete_notes", "npcs", "sessions", "rules", "glossary", "library", "art",
         "see_plans", "plans")


def defaults(role: str) -> list[str]:
    return list(PRIVILEGES) if role == "admin" else [k for k, p in PRIVILEGES.items() if role in p.roles]


def _changes(saved) -> tuple[set, set]:
    """A role's entry in the file: what's on and off beyond its defaults."""
    if isinstance(saved, list):                 # the older file: everything the role had
        return set(saved), set(FIRST) - set(saved)
    if not isinstance(saved, dict):
        raise ValueError("expected each role's changes, as {\"on\": [...], \"off\": [...]}")
    return set(saved.get("on") or ()), set(saved.get("off") or ())


class Privileges:
    def __init__(self, path: Path):
        self.path = path
        self._saved: tuple[float, dict] | None = None
        self._lock = threading.Lock()

    def _read(self) -> dict:
        """Re-read when the file changes. Raises ValueError on a broken file."""
        mtime = self.path.stat().st_mtime if self.path.is_file() else 0.0
        if self._saved is None or self._saved[0] != mtime:
            data = {}
            if mtime:
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise ValueError(f"{self.path.name}: {exc}") from exc
                if not isinstance(data, dict):
                    raise ValueError(f"{self.path.name}: expected each role's privileges")
                try:
                    for saved in data.values():
                        _changes(saved)
                except ValueError as exc:
                    raise ValueError(f"{self.path.name}: {exc}") from exc
            self._saved = (mtime, data)
        return self._saved[1]

    def grid(self) -> dict[str, list[str]]:
        """What each role may do now, in the order of PRIVILEGES."""
        saved = self._read()
        grid = {}
        for role in ROLES:
            on, off = _changes(saved[role]) if role != "admin" and role in saved else (set(), set())
            have = (set(defaults(role)) | on) - off
            grid[role] = [k for k in PRIVILEGES if k in have]
        return grid

    def allows(self, role: str, key: str) -> bool:
        return role == "admin" or key in self.grid().get(role, [])

    def changed(self, role: str) -> bool:
        """Whether the role's privileges differ from its defaults."""
        return set(self.grid()[role]) != set(defaults(role))

    def turn(self, role: str, key: str, on: bool) -> None:
        if role == "admin":
            raise ValueError("admins can do everything, always")
        if role not in ROLES:
            raise KeyError(role)
        if key not in PRIVILEGES:
            raise KeyError(key)
        with self._lock:
            have = set(self.grid()[role])
            have = have | {key} if on else have - {key}
            self._write(role, [k for k in PRIVILEGES if k in have])

    def reset(self, role: str) -> None:
        """The role has its defaults again."""
        if role not in ROLES or role == "admin":
            raise KeyError(role)
        with self._lock:
            self._write(role, None)

    def _write(self, role: str, keys: list[str] | None) -> None:
        data = dict(self._read())
        usual = defaults(role)
        on, off = [k for k in keys or () if k not in usual], [k for k in usual if keys is not None and k not in keys]
        if not (on or off):
            data.pop(role, None)
        else:
            data[role] = {k: v for k, v in (("on", on), ("off", off)) if v}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        self._saved = None
