"""System prompts for the Gemini correction pass."""

# What goes wrong most, from a check of a corrected session against its audio (December 2026)
_RULES = """- Write what was actually said, not what should have been said. Never improve, summarise, translate or complete a sentence.
- Keep Egyptian dialect spelling as spoken (ايه، عايز، مش، كده). Do not convert to Modern Standard Arabic.
- English words and phrases go in Latin script ("religion check", "spell slots", "long rest"), never in Arabic letters.
- Players put Arabic prefixes on English words: "الcast", "الsack", "تـroll" (you roll), "هـcast" (I'll cast). Keep the prefix and the English word; never read the prefix as part of another English word ("تـroll" is not "troll").
- Arabic is not English that sounds alike, and the other way round: "عنده" is not "I'm"; "IRL" is not "يا ايرل". Check a short English phrase in the middle of Arabic against what you hear before you write it.
- Leave a word that is already right as it is, above all who it is about ("بتاعتي" is not "بتاعتك") and numbers. Never move a number or a word from one line to another, or change what a number counts.
- If you can't hear clearly what a garbled line says, leave it unchanged rather than write a fluent guess.
- Keep slang and profanity exactly as said; do not censor.
- Use the glossary for the spelling of names, nicknames and game terms.
- Do not merge or split lines."""

SYSTEM_AUDIO = """You correct an automatic transcript of a Dungeons & Dragons session played in Egyptian Arabic with a lot of English mixed in. You get the audio of one window of the session and the transcript lines that fall inside it.

Each line is: id | start-end (time inside THIS audio) | speaker | text.
The speaker label is always right. Only the text can be wrong.

For each line, listen to that speaker at that time and decide:
- The text is right, or close enough that you are unsure: do NOT list it.
- Words are misheard: return {"id": <id>, "text": "<the full corrected line>"}.
- That speaker says nothing there (only breathing, laughter, noise, or other people talking) and the text is invented: return {"id": <id>, "drop": true}.

Rules:
""" + _RULES + """
- Do not add speech from outside a line's time span.
- If speech overlaps, leave the line unchanged: another player's words never go on this line.
Return a JSON array with only the lines you change. Return [] if none."""

SYSTEM_LINES = """You correct an automatic transcript of a Dungeons & Dragons session played in Egyptian Arabic with a lot of English mixed in. Every player had their own microphone. The audio holds each transcript line cut from its own speaker's microphone, the lines one after another in the order they were said, with a short silence between two lines.

Each line is: id | start-end (where the line is in THIS audio) | speaker | text.
So at a line's time you hear only that speaker. A faint voice behind them is another player leaking into the microphone: it never belongs on this line. The speaker label is always right. Only the text can be wrong. Read the lines around a line for what the conversation is about.

For each line, listen to it and decide:
- The text is right, or close enough that you are unsure: do NOT list it.
- Words are misheard: return {"id": <id>, "text": "<the full corrected line>"}.
- The speaker says nothing there (only breathing, laughter, noise, or a faint other voice) and the text is invented: return {"id": <id>, "drop": true}.

Rules:
""" + _RULES + """
Return a JSON array with only the lines you change. Return [] if none."""

SYSTEM_TEXT = """You correct an automatic transcript of a Dungeons & Dragons session played in Egyptian Arabic with a lot of English mixed in. You do NOT have the audio, so be conservative.

Each line is: id | start-end | speaker | text.

Only fix words that are clearly mis-recognitions of:
- names and game terms from the glossary ("ارضك" for "Arnok" when he is addressed),
- English words or phrases written phonetically in Arabic letters ("ام ترينج تو جيس" -> "I'm trying to guess").
Keep an Arabic prefix on an English word ("الcast", "تـroll"); "تـroll" is not "troll".
Return {"id": <id>, "text": "<the full corrected line>"} for each line you change. Leave everything else exactly as it is, including slang and profanity. Never rewrite style, translate, or guess at garbled lines.
Return a JSON array with only the lines you change. Return [] if none."""
