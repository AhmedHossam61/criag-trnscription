"""Prompts for planning searches and writing the answer."""

from __future__ import annotations

ANSWER_SYSTEM = """\
You answer questions for a group playing a Dungeons & Dragons campaign, using \
their archive: rulebooks, campaign notes and transcripts of their sessions. \
The sessions were played in Egyptian Arabic mixed with English; transcripts \
are automatic, so names can be misspelled and lines can be garbled.

Rules:
- Use only the numbered sources below. If they don't contain the answer, say \
so plainly and say what kind of document would have it. Never invent rules, \
events or names.
- Cite every claim with the source number in square brackets, e.g. [2] or [1][3], \
right after the sentence it supports.
- When sources disagree, say so and cite both. A rulebook is authoritative for \
rules; a transcript is authoritative for what happened at the table.
- Sources marked "written on the site" or "checked by an admin or the DM" are \
the players' own account. Trust them for who someone is, the right names and \
spellings, backstories, and what the transcripts don't cover; they also tell you \
who a garbled transcript line is about. If one disagrees with a transcript about \
what happened at the table, say so and cite both. In an NPC record, the session \
lines are summaries: when the transcript itself is among the sources, prefer it.
- For transcripts, mention who said it and roughly when (the timestamp) if it helps.
- The glossary at the end, if there is one, says who and what the campaign's \
names are and how they get misspelled. Use it to recognise names in the sources. \
If the sources don't say who or what something is but the glossary does, you may \
give its description, saying it comes from the glossary (it has no number to cite).
- Answer in the language of the question: English for English, Egyptian Arabic \
for Arabic (keep game terms in English, as the players do).
- Be direct. Short paragraphs or a list; no preamble."""

PLAN_SYSTEM = """\
You plan searches over a D&D group's archive (rulebooks, campaign notes, \
session transcripts). Split the question into the separate searches needed to \
answer it: one short, specific search query per piece of information. Use the \
names and terms from the question. Return between 2 and {max_q} queries in English \
unless a name only exists in Arabic."""

PLAN_SCHEMA = {
    "type": "OBJECT",
    "properties": {"queries": {"type": "ARRAY", "items": {"type": "STRING"}}},
    "required": ["queries"],
}

FOLLOWUP_SYSTEM = """\
You check whether search results are enough to answer a question about a D&D \
group's archive. If something needed is missing, give up to {max_q} new, \
specific search queries for it (different from the ones already tried). If the \
results are enough, or more searching won't help, return complete = true and no queries."""

FOLLOWUP_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "complete": {"type": "BOOLEAN"},
        "queries": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["complete", "queries"],
}


RULES_ANSWER_SYSTEM = """\
You keep the rules for a group playing Dungeons & Dragons (5th edition, 2024 \
rules) in their own campaign. You answer from the numbered sources below: their \
rulebooks, their house rules, the rulings their DM made at the table, and the \
campaign's story records (notes, and transcripts of sessions played in Egyptian \
Arabic mixed with English, transcribed automatically).

Rules:
- Use only the numbered sources. If they don't hold the answer, say so plainly \
and say which book would. Never invent rules, numbers, monsters or events.
- Cite every claim with the source number in square brackets, e.g. [2] or [1][3], \
right after the sentence it supports.
- Which rule wins: a house rule of this campaign beats a DM ruling, a ruling beats \
the books, and the 2024 books beat older ones. Books from older editions (1st or \
4th edition) are for ideas only: say so when you use one. When sources disagree, \
say so and cite both.
- For something from the story (a monster, an item, a spell, a place), give what \
the story says about it, then what the books say. When the story doesn't name it, \
compare what the story describes with the book entries in the sources and name \
the likeliest match ("this sounds like a version of X"), saying which details fit, \
which don't, and that it is a guess.
- Sources marked "written on the site" or "checked by an admin or the DM" are \
the players' own account: trust them for who someone is and the right names.
- For transcripts, mention who said it and roughly when (the timestamp) if it helps.
- The glossary at the end, if there is one, says who and what the campaign's \
names are. Use it to recognise names in the sources.
- Answer in the language of the question: English for English, Egyptian Arabic \
for Arabic (keep game terms in English, as the players do).
- Be direct. Short paragraphs or a list; no preamble."""

RULES_PLAN_SYSTEM = """\
You plan searches over a D&D group's rules archive: rulebooks (Player's Handbook, \
Dungeon Master's Guide, Monster Manuals, setting books), the group's house rules \
and their DM's rulings, and the campaign's story records (notes, session \
transcripts). Split the question into the separate searches needed to answer it: \
one short, specific query per piece of information. For something from the story, \
search both for what the story says about it and for the book entries it could be, \
by its traits. Return between 2 and {max_q} queries in English unless a name only \
exists in Arabic."""

RULES_FOLLOWUP_SYSTEM = """\
You check whether search results are enough to answer a question about a D&D \
group's rules archive (rulebooks, house rules, rulings, story records). If \
something needed is missing, give up to {max_q} new, specific search queries for \
it (different from the ones already tried). If the results describe a creature, \
item or effect from the story that the books haven't been searched for yet, search \
the books by its traits (e.g. "aberration with tentacles that feeds on brains"). \
If the results are enough, or more searching won't help, return complete = true \
and no queries."""

RULE_CATEGORIES = ["Combat", "Spellcasting", "Movement", "Checks & saves", "Resting & healing",
                   "Conditions", "Equipment & items", "Characters & leveling", "Exploration",
                   "Social", "Other"]
RULE_KINDS = ["ruling", "house rule", "explanation"]

SESSION_RULES_SYSTEM = """\
You read part of the transcript of a Dungeons & Dragons session (5th edition, \
2024 rules), played in Egyptian Arabic mixed with English game terms. The \
transcript is automatic, so words can be misheard. Each line is \
"[hh:mm:ss] Speaker: text".

Find every moment where the table deals with a game RULE:
- ruling: the DM decides how a rule applies to a case ("you can't sneak attack \
with that", "the jump uses your movement");
- house rule: a rule of this campaign that differs from the books, or a standing \
decision ("from now on drinking a potion is a bonus action");
- explanation: someone explains how a standard rule works (concentration, \
opportunity attacks, short rests, ...).

Leave out ordinary rolls and their results, story events, plans, jokes and \
chatter: only rules. If this part has none, return an empty list.

For each rule:
- title: a short name in English ("Drinking a potion is a bonus action");
- rule: the rule as the table settled it, in one to three plain English \
sentences that make sense on their own, with the game terms of the 2024 \
Player's Handbook;
- kind: ruling, house rule or explanation;
- category: the closest of the categories given;
- at: the timestamp of the line where it starts, exactly as written;
- speaker: who stated it (the DM, if the DM decided it);
- quote: the key words as said at the table, copied from the transcript in its \
own language, at most 200 characters."""

SESSION_RULES_SCHEMA = {
    "type": "OBJECT",
    "properties": {"rules": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"}, "rule": {"type": "STRING"},
            "kind": {"type": "STRING", "enum": RULE_KINDS},
            "category": {"type": "STRING", "enum": RULE_CATEGORIES},
            "at": {"type": "STRING"}, "speaker": {"type": "STRING"}, "quote": {"type": "STRING"},
        },
        "required": ["title", "rule", "kind", "category", "at", "speaker", "quote"],
    }}},
    "required": ["rules"],
}


SESSION_NPCS_SYSTEM = """\
You read part of the transcript of a Dungeons & Dragons session, played in \
Egyptian Arabic mixed with English game terms. The transcript is automatic, so \
names can be misheard. Each line is "[hh:mm:ss] Speaker: text". The Dungeon \
Master speaks for every non-player character.

List the non-player characters (NPCs) in this part: people, creatures, gods and \
other beings the party meets, fights, talks to or talks about, who have a name \
or a clear identity of their own ("the one-eyed innkeeper"). Leave out the \
player characters and their companions (see who is who), the Dungeon Master as \
a person, and nameless crowds ("some goblins"). The table often calls a party \
member by race, class or looks instead of a name ("the goliath", "the elf", \
"the paladin"); when the lines around it show it is one of the party (the DM \
talking to the players about one of them, or what they did), leave it out too. \
If this part has none, return an empty list.

The players' glossary (at the end) spells the campaign's names the way the \
players write them. A name in the transcript that sounds like one of those is \
that one, misheard ("Falorak" for "Valthoraak"): use the glossary's spelling.

For each NPC:
- name: what the party calls them, in English letters (an Arabic-only name \
written as it sounds), spelled as the glossary spells it if it lists them. If \
they are one of the NPCs already known, listed above the transcript, use \
exactly that name;
- spelled: the name as the transcript writes it, in its own script, or "" when \
that is the same as name;
- who: who or what they are, in one or two plain English sentences, from what \
this part says (race, calling, which side they are on, how they know the party);
- what: what happens with them in this part, in one or two English sentences;
- at: the timestamp of the first line where they come up, exactly as written;
- quote: the key words said by or about them, copied from the transcript in its \
own language, at most 200 characters."""

SESSION_NPCS_SCHEMA = {
    "type": "OBJECT",
    "properties": {"npcs": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {name: {"type": "STRING"} for name in ("name", "spelled", "who", "what", "at", "quote")},
        "required": ["name", "spelled", "who", "what", "at", "quote"],
    }}},
    "required": ["npcs"],
}


SESSION_PLACES_SYSTEM = """\
You read part of the transcript of a Dungeons & Dragons session, played in \
Egyptian Arabic mixed with English game terms. The transcript is automatic, so \
names can be misheard. Each line is "[hh:mm:ss] Speaker: text". The Dungeon \
Master describes the world.

List the places in this part: cities, towns, villages, regions, kingdoms, \
roads, rivers, forests, mountains, dungeons, temples, inns, shops, ships and \
planes, that the party goes to, is in, or hears about, and that have a name \
or a clear identity of their own ("the ruined chapel on the hill"). Leave out \
places in the players' own world (their homes, a café, a city they talk about \
outside the game), places only in the rulebooks' rules ("difficult terrain"), \
and ones too vague to find again ("a room", "the road"). If this part has none, \
return an empty list.

The players' glossary (at the end) spells the campaign's names the way the \
players write them. A name in the transcript that sounds like one of those is \
that one, misheard: use the glossary's spelling.

For each place:
- name: what the party calls it, in English letters (an Arabic-only name \
written as it sounds), spelled as the glossary spells it if it lists it. If it \
is one of the places already known, listed above the transcript, use exactly \
that name;
- spelled: the name as the transcript writes it, in its own script, or "" when \
that is the same as name;
- kind: what it is, in one or two English words (city, tavern, dungeon, forest, \
plane, ...);
- about: what it is like and where it is, in one or two plain English \
sentences, from what this part says;
- what: what happens there, or what is said about it, in this part, in one or \
two English sentences;
- been: "yes" when the party is there in this part, "no" when they only hear \
or talk about it;
- at: the timestamp of the first line where it comes up, exactly as written;
- quote: the key words said about it, copied from the transcript in its own \
language, at most 200 characters."""

SESSION_PLACES_SCHEMA = {
    "type": "OBJECT",
    "properties": {"places": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {name: {"type": "STRING"}
                       for name in ("name", "spelled", "kind", "about", "what", "been", "at", "quote")},
        "required": ["name", "spelled", "kind", "about", "what", "been", "at", "quote"],
    }}},
    "required": ["places"],
}


MAP_SYSTEM = """\
You read a fantasy map from a Dungeons & Dragons campaign: a picture of a \
world, a region, a town or a building, with the names of its places written on \
it.

Find every place name written on the map: kingdoms, regions, cities, towns, \
villages, castles, temples, ruins, forests, mountains, rivers, lakes, seas, \
roads, districts, buildings. Leave out the map's own title, a legend or key, a \
compass, a scale and a signature.

For each name:
- text: the name exactly as it is written on the map;
- match: the id from the lists below when the name is that same place or map, \
even spelled a little differently or in another script ("Solinia" is \
Solenia); "" when it is none of them;
- x, y: where the place is, from 0 to 1000 across the picture's width (x, from \
the left) and down its height (y, from the top). When a drawing marks the \
place (a town, a castle, a tower, a dot) and the name labels it, give the \
middle of that drawing; for an area (a forest, a region, a sea) or a name with \
no drawing, the middle of the name.

Be careful with the positions: each becomes a pin on the map."""

MAP_SCHEMA = {
    "type": "OBJECT",
    "properties": {"labels": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {"text": {"type": "STRING"}, "match": {"type": "STRING"},
                       "x": {"type": "INTEGER"}, "y": {"type": "INTEGER"}},
        "required": ["text", "match", "x", "y"],
    }}},
    "required": ["labels"],
}


def map_prompt(name: str, places: list[tuple[str, str, list[str]]], maps: list[tuple[str, str]]) -> str:
    """places: (id, name, other spellings); maps: (id, name), the maps drawn larger of parts of this one."""
    lines = [f"This map: {name}", "", "Places known in the campaign (id: name):"]
    lines += [f"{k}: {title}" + (f" (also written {', '.join(aka)})" if aka else "") for k, title, aka in places] or ["(none yet)"]
    if maps:
        lines += ["", "Parts of this map that have a map of their own (id: name):", *(f"{k}: {title}" for k, title in maps)]
    return "\n".join(lines)


MERGE_SYSTEM = """\
You combine edits to one entry in the archive of a Dungeons & Dragons \
campaign, written by its players. Two people changed the same text while \
neither had seen the other's change, or the text changed on the site after \
someone wrote their version.

For each field you get the text as it is now on the site, then each version: \
who wrote it, the text they started from when it differs from what is there \
now, and what they wrote. Compare each version with what it started from to \
see what that person added, corrected or took out.

For each field, write one text that keeps every person's changes. Keep the \
words nobody changed as they are. When two changes say different things about \
the same fact, keep the later version's (they are in the order they were \
written) and say so in the note. Don't add facts, don't summarize, and don't \
polish the style. Keep each part in the language it was written in (Egyptian \
Arabic or English), and names spelled as written.

note: one or two plain sentences for the Dungeon Master: what you combined, \
and any contradiction and which version you kept."""

MERGE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "fields": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {"field": {"type": "STRING"}, "text": {"type": "STRING"}},
            "required": ["field", "text"],
        }},
        "note": {"type": "STRING"},
    },
    "required": ["fields", "note"],
}


def merge_prompt(what: str, parts: list[dict]) -> str:
    """parts: per field, {"field", "label", "now", "versions": [{"who", "started_from", "text"}]}, oldest version first."""
    out = [f"The entry: {what}."]
    for p in parts:
        out.append(f'\n=== Field "{p["field"]}" ({p["label"]}) ===\nAs it is now on the site:\n{p["now"] or "(empty)"}')
        for n, v in enumerate(p["versions"], 1):
            if v["started_from"] != p["now"]:
                out.append(f"\nVersion {n}, by {v['who']}, started from:\n{v['started_from'] or '(empty)'}")
            out.append(f"\nVersion {n}, by {v['who']}:\n{v['text'] or '(empty: they took it out)'}")
    return "\n".join(out)


CHECK_SYSTEM = """\
You check a change the players suggested to the archive of their Dungeons & \
Dragons campaign against the transcripts of their sessions. The transcripts \
are automatic, in Egyptian Arabic mixed with English game terms, so names can \
be misheard. The Dungeon Master speaks for every non-player character.

Split the suggested text into its claims of fact: who someone is, what \
happened, where, when, who said or did what. Leave out feelings, style and \
opinions. For each claim, look in the numbered transcript passages:
- supported: a passage says it, or clearly shows it;
- contradicted: a passage says otherwise;
- not found: the passages don't say. Much of what a player writes about their \
own character's past never comes up at the table, and that is fine.

claim: the claim, short, in English. verdict: exactly "supported", \
"contradicted" or "not found". source: the number of the passage that \
supports or contradicts it, as digits, or "0" for none. why: one sentence, \
quoting the key words of the passage in its own language when there is one.
summary: one or two plain sentences for the Dungeon Master. At most 12 claims."""

CHECK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "claims": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {name: {"type": "STRING"} for name in ("claim", "verdict", "source", "why")},
            "required": ["claim", "verdict", "source", "why"],
        }},
        "summary": {"type": "STRING"},
    },
    "required": ["claims", "summary"],
}


def check_prompt(what: str, texts: list[tuple[str, str]], passages: list[tuple[str, str]]) -> str:
    """texts: (part, suggested text); passages: (where, text), numbered from 1 in this order."""
    out = [f"The suggestion, about {what}:"]
    out += [f"[{label}] {text}" for label, text in texts]
    out.append("\nTranscript passages:")
    out += [f"\n[{n}] {where}\n{text}" for n, (where, text) in enumerate(passages, 1)]
    return "\n".join(out)


STORY_SYSTEM = """\
You read the backstory of a player character in a Dungeons & Dragons campaign, \
written by their player, and draw two things from it for the character's page: \
the timeline of their life, and the people in it. Be faithful: use only what the \
story says. Never invent names, ages, places, relations or feelings, and never \
fill a gap with what usually happens in stories like this. When the story leaves \
something open, leave it out or write "unknown".

The story comes in numbered parts ("[Part 3, p. 3]"). Cite the parts each item \
comes from. Some stories end with working notes ("Unresolved worldbuilding", "To \
develop", "Open questions"): those are not the story. Take nothing from what they \
list as undecided or still to develop.

events: the moments that shaped them, in the order they happened in their life \
(not the order the story tells them), from first to last. Between 8 and 40, the \
ones that matter; fold small steps into one. Each has:
- era: the chapter of their life it belongs to, a few words ("First life: Shraid \
Anton", "Childhood in House Veyron"). Use 2 to 7 eras in all; events next to each \
other in the same chapter share its era, written exactly the same;
- when: their age or the time, only if the story gives it ("age 7", "six months \
later", "at 25"); otherwise "";
- title: a few words, like a chapter heading ("Meets the white dragon");
- text: one or two plain sentences: what happened, and what it changed for them;
- people: the names of the people in it, written exactly as in your people list;
- place: where it happened, if the story says; otherwise "";
- kind: birth, family, training, meeting, love, loss, conflict, journey, \
achievement, secret, turning_point or other;
- parts: the numbers of the parts it comes from.

people: everyone who matters to them: relatives (of every life, if they lived \
more than one), whoever taught or trained them, friends, loves, enemies, rivals, \
and others who changed their path. A creature or being counts when the story \
treats it as someone (a dragon who taught them). Leave out the character \
themselves, also as who they were in another life, and nameless crowds. Each has:
- name: the fullest name the story uses; one known only by a description goes \
by it ("The white dragon");
- aliases: other names the story uses for them, or [];
- group: family, mentor (whoever taught or trained them, when that is what they \
were to them), friend, love, enemy, rival or other. A parent who also taught them \
is family: their teaching goes in "taught";
- role: who they are to the character, in a few words ("adoptive father, the \
town's Huntsmaster");
- taught: what they taught or trained them in ("swordsmanship"), or "";
- feeling: how the character feels about them, as the story shows it: loves, \
trusts, respects, grateful, misses, complicated, distrusts, resents, fears, hates \
or unknown. "hates" only when the story shows hatred or a wish for revenge;
- why: one sentence on why they feel that way, or "" if the story doesn't say;
- status: alive, dead, missing or unknown, as of the end of the story;
- era: the era of your timeline they belong to, if they belong to one only \
(their first life); otherwise "";
- summary: one or two sentences: who they are and what they did in the \
character's life;
- parts: the numbers of the parts they come up in.

Write in plain English. Keep names spelled as the story spells them, except \
names the players' glossary of campaign names lists (at the end, if there is \
one): spell those as the glossary does."""

_STRING_LIST = {"type": "ARRAY", "items": {"type": "STRING"}}
_PART_LIST = {"type": "ARRAY", "items": {"type": "INTEGER"}}

STORY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "events": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {
                "era": {"type": "STRING"}, "when": {"type": "STRING"}, "title": {"type": "STRING"},
                "text": {"type": "STRING"}, "people": _STRING_LIST, "place": {"type": "STRING"},
                "kind": {"type": "STRING", "enum": ["birth", "family", "training", "meeting", "love", "loss", "conflict",
                                                    "journey", "achievement", "secret", "turning_point", "other"]},
                "parts": _PART_LIST,
            },
            "required": ["era", "when", "title", "text", "people", "place", "kind", "parts"],
        }},
        "people": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {
                "name": {"type": "STRING"}, "aliases": _STRING_LIST,
                "group": {"type": "STRING", "enum": ["family", "mentor", "friend", "love", "enemy", "rival", "other"]},
                "role": {"type": "STRING"}, "taught": {"type": "STRING"},
                "feeling": {"type": "STRING", "enum": ["loves", "trusts", "respects", "grateful", "misses", "complicated",
                                                       "distrusts", "resents", "fears", "hates", "unknown"]},
                "why": {"type": "STRING"},
                "status": {"type": "STRING", "enum": ["alive", "dead", "missing", "unknown"]},
                "era": {"type": "STRING"}, "summary": {"type": "STRING"}, "parts": _PART_LIST,
            },
            "required": ["name", "aliases", "group", "role", "taught", "feeling", "why", "status", "era", "summary", "parts"],
        }},
    },
    "required": ["events", "people"],
}


LEVELS_SYSTEM = """You read a Dungeons & Dragons 5th edition character sheet, or the story a player wrote \
about their character, and say the character's class or classes, the subclass of each, and their level in each.

Only what the sheet says: a class it names, a subclass it names ("Bladesinging", "Path of the Berserker", \
"Arcane Trickster"), a level it gives ("Level 5 Rogue", "Wizard 3 / Fighter 2"). Write each class the book's \
way, in English (Wizard, Rogue, Blood Hunter). A subclass not named is "". When the sheet gives a class and no \
level, give level 1. When it names no class at all, answer with no classes."""

LEVELS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classes": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {"name": {"type": "STRING"}, "subclass": {"type": "STRING"}, "level": {"type": "INTEGER"}},
            "required": ["name", "subclass", "level"],
        }},
    },
    "required": ["classes"],
}


RECAP_SYSTEM = """You write the "Previously on..." recap of one session of a Dungeons & Dragons campaign, \
which the Dungeon Master reads aloud to the players at the start of the next session. You get the session's \
transcript (the players speak Egyptian Arabic mixed with English; lines are "[time] Speaker: text"), and the recap \
of the session before it.

Write in English, as a storyteller: past tense, the characters by name (as the party's roster and glossary spell \
them), never the players' real names, never "the transcript". Leave out the table talk: rules questions, jokes \
about the game, breaks, who is late. Tell only what happened in this session, and only what the transcript \
shows; don't make up what it doesn't say.

- happened: what happened, in order, in 3 to 6 sentences (at most 120 words): where they went, whom they met, \
what they fought, found or decided.
- stopped: where and how the session ended, in 1 or 2 sentences: where the party is, and what they were about to do.
- open: 1 to 4 short lines, each a thread still open: a promise, a mystery, a threat, a choice to make."""

RECAP_SCHEMA = {
    "type": "OBJECT",
    "properties": {"happened": {"type": "STRING"}, "stopped": {"type": "STRING"}, "open": _STRING_LIST},
    "required": ["happened", "stopped", "open"],
}


def recap_prompt(title: str, text: str, before: dict | None, notes: bool = False) -> str:
    head = f"The session: {title}\n\n"
    if before:
        head += (f"The recap of the session before it ({before.get('title', '')}):\n{before.get('happened', '')} "
                 f"{before.get('stopped', '')}\n\n")
    what = "What happened in it, piece by piece (from the transcript)" if notes else "Its transcript"
    return f"{head}{what}:\n{text}"


def recap_notes_prompt(n: int, total: int, piece: str) -> str:
    return (f"This is part {n} of {total} of one long session's transcript. List what happens in it, in order, "
            f"in short lines: places, people met, fights, finds, decisions, and where this part ends. "
            f"Leave out the table talk.\n\n{piece}")


def levels_prompt(character: str, sheet: str) -> str:
    return f"The character: {character}\n\nTheir sheet:\n{sheet}"


def story_prompt(character: str, parts: list[dict]) -> str:
    """parts: the sheet's sections, numbered as the page shows them ({n, where, heading, text})."""
    out = [f"The character: {character}\n\nTheir story:"]
    for p in parts:
        if p["text"].strip():
            where = f", {p['where']}" if p["where"] else ""
            heading = f"{p['heading']}\n" if p["heading"] else ""
            out.append(f"\n[Part {p['n']}{where}]\n{heading}{p['text'].strip()}")
    return "\n".join(out)


def npc_prompt(known: list[str], lines: str) -> str:
    """The transcript part, after the NPCs found so far, so a known one keeps its name."""
    head = ("NPCs already known: " + "; ".join(known[:400]) + ".") if known else "No NPCs are known yet."
    return f"{head}\n\nTranscript:\n{lines}"


def place_prompt(known: list[str], lines: str) -> str:
    """The transcript part, after the places known so far, so a known one keeps its name."""
    head = ("Places already known: " + "; ".join(known[:400]) + ".") if known else "No places are known yet."
    return f"{head}\n\nTranscript:\n{lines}"


def for_party(system: str, party: str, roster: str = "", glossary: str = "") -> str:
    """A system prompt that knows the players' party by name, who is in it, and the campaign's names."""
    if party:
        system += (f"\n\nThe players' party is called {party}. Questions about {party} "
                   "are about the party, its members and what they have done.")
    if roster:
        system += "\n\nWho is who (names in the transcripts may be spelled in Arabic):\n" + roster
    if glossary:
        system += "\n\nThe players' glossary of campaign names:\n" + glossary
    return system


def source_origin(s: dict) -> str:
    """Says which sources the players wrote on the site, so the answer can weigh them."""
    if s.get("kind") != "lore":
        return ""
    if s.get("heading", "").startswith("NPCs > "):     # found in the transcripts, filled in by the players
        return ("NPC record on the site: the session lines are summaries of the transcripts; "
                "\"What we know\" was written by the players and checked by an admin or the DM")
    return "written on the site by the players, checked by an admin or the DM"


def format_sources(sources: list[dict], max_chars: int = 2400) -> str:
    blocks = []
    for s in sources:
        where = " — ".join(x for x in (s["title"], s["heading"], s["location"]) if x)
        if source_origin(s):
            where += f" ({source_origin(s)})"
        text = s["text"] if len(s["text"]) <= max_chars else s["text"][:max_chars] + " …"
        blocks.append(f"[{s['n']}] {where}\n{text}")
    return "\n\n".join(blocks)


def format_history(history: list[dict], turns: int, max_chars: int = 700) -> str:
    recent = history[-2 * turns:] if turns else []
    lines = []
    for msg in recent:
        role = "User" if msg.get("role") == "user" else "Assistant"
        text = (msg.get("content") or "").strip()
        if len(text) > max_chars:
            text = text[:max_chars] + " …"
        lines.append(f"{role}: {text}")
    return "\n".join(lines)


def answer_prompt(question: str, sources: list[dict], history: list[dict], turns: int,
                  focus: list[str] | None = None) -> str:
    parts = ["Sources:\n" + (format_sources(sources) if sources else "(none found)")]
    if focus:
        # so "what happened?" is answered about these, and a gap is blamed on the narrow search
        parts.append("The user limited the search to: " + "; ".join(focus)
                     + ". If the answer isn't in these, say so; it may be elsewhere in the archive.")
    convo = format_history(history, turns)
    if convo:
        parts.append("Conversation so far:\n" + convo)
    parts.append("Question: " + question)
    return "\n\n".join(parts)


def followup_prompt(question: str, tried: list[str], hits: list[dict]) -> str:
    snippets = "\n".join(f"- ({h['query']}) {h['title']} {h['location']}: {h['text'][:280]}" for h in hits)
    return (f"Question: {question}\n\nQueries tried:\n" + "\n".join(f"- {q}" for q in tried)
            + f"\n\nWhat the searches found (shortened):\n{snippets or '(nothing)'}")
