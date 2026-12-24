"""
Whether a question leans on the one before it: "what about him?", "why?", "وايه رأيه؟".

One that does is searched together with the question it leans on; one that stands
alone is searched as it is, whatever was asked before. Told by its words, on this
PC, at no cost:

- it starts as something carried on ("and ...", "what about ...", "why?", "طب و ..."), or
- it says he, she, they, it, there, ده, بتاعه ... with nobody named before that. "What did he
  give Kael?" leans; "What does Kael think of him?" doesn't, nor "Is it possible to jump twice?".
"""

from __future__ import annotations

import re
from typing import Callable

from ..transcription.filters import normalize_arabic

_STARTS = re.compile(
    r"^(ok(ay)?|so|hm+|wait|right)?[\s,]*("
    r"(and|but|or|also|then|what about|how about|tell me more|more about (that|it|him|her|them)|go on|continue|keep going|"
    r"(what|who|where|anything|anyone) else)\b"
    r"|(why|how|when|where|who|which( one)?|really|how (so|come|much|many|long)|why not|like what|such as)\W*$)", re.IGNORECASE)
_WHO = re.compile(r"\b(he|she|him|her|his|hers|himself|herself)\b", re.IGNORECASE)
# "it" and "that" are often about nothing said before ("is it possible", "the amulet that Kael wears")
_NOBODY_IT = re.compile(
    r"\b(is|was|would|will|does|did|can|could) it (possible|true|allowed|ok(ay)?|better|worth|matter|be|a|an|the|too|take to|cost to)\b"
    r"|\bit(\s+is|'s|\s+was|\s+takes?|\s+took)? (possible|true|allowed|ok(ay)?|better|worth|take|to|a|an|that)\b|\bwhat time\b", re.IGNORECASE)
# someone or something the question itself speaks of first: "What did the smith find in his shop?"
_THING = re.compile(r"\b(a|an|the|my|our|every|each|any|another)\s+(?!party|group|time|day|end|first|last|next|same|other|rest|hell)\w{3,}", re.IGNORECASE)
_THEY = re.compile(r"\b(they|them|their|theirs|themselves)\b", re.IGNORECASE)
_IT = re.compile(r"\b(it|its|itself)\b", re.IGNORECASE)
_THAT = re.compile(r"\b(that|this|those|these)\b(?=\W*$|\s+(is|was|were|one|ones|thing|things|place|guy|man|woman|person|people|"
                   r"happen|happened|mean|work|works|time|fight|battle|session|item|spell|rule)\b)", re.IGNORECASE)
_SAME = re.compile(r"\bthe same( one| thing| place| time| way)?\W*$", re.IGNORECASE)
_THERE = re.compile(r"(?<!is )(?<!are )(?<!was )(?<!were )(?<!be )\bthere\b(?!\s+(is|are|was|were|any|a|an)\b)(?!')", re.IGNORECASE)

_AR_STARTS = re.compile(
    r"^(طب|طيب|اوكي|ماشي)?\s*("
    r"و\s?(ايه|مين|فين|ليه|امتي|ازاي|بعدين|هو|هي|هم|هما|كمان|لو)\b"
    r"|و(\s+\S+|[A-Za-z]\S*)(\s+\S+)?\W*$"
    r"|(ليه|ازاي|امتي|فين|مين|ايه|بكام|يعني ايه|بعدين|كمل|زي ايه|غير كده|ايه تاني|مين تاني|فين تاني|احكيلي اكتر|قول اكتر|قولي اكتر)\W*$)")
# هو and هي also just open a question ("هو الكاست كان عايز ايه؟"): not followed by a noun with ال, a name in
# English letters, or someone else; nor after ايه or مين ("مين هو Regulus؟").
_AR_WHO = re.compile(r"\b(هو|هي)\b(?=\W*$)|(?<!ايه )(?<!مين )\b(هو|هي)\b(?!\s+(ال\w|[A-Za-z]|احنا|انا|انت|انتوا|في\b|فيه\b|ممكن|ينفع|اللي|ايه\b|مين\b|لو\b))|\b(هم|هما)\b(?!\s+ال\w)")
_AR_THAT = re.compile(r"\b(ده|دي|دول|دا|كده|كدا|هناك(?!\s+في\b)|بتاعه|بتاعته|بتاعها|بتاعتها|بتاعهم|عنه|عنها|عنهم|معاه|معاها|معاهم|"
                      r"منه|منها|منهم|عليه|عليها|عليهم|قاله|قالها|قالهم|اسمه|اسمها|رايه|رايها)\b")


def leans(question: str, names_at: Callable[[str], int | None]) -> bool:
    """`names_at`: where in a text (as it is given) the first thing the campaign knows by name is, or None."""
    q = " ".join(question.split())
    arabic = normalize_arabic(q)
    if not q:
        return False
    if _STARTS.search(q) or _AR_STARTS.search(arabic):
        return True
    named = names_at(q)
    named_ar = names_at(arabic) if arabic != q else named
    first = lambda *found: min((m.start() for m in found if m), default=None)   # noqa: E731
    before = lambda at, name: at is not None and (name is None or at < name)    # noqa: E731: said before anyone is named
    thing = first(_THING.search(q))
    spoken_of = min((x for x in (thing, named) if x is not None), default=None)
    if before(first(_WHO.search(q), _SAME.search(q), _THAT.search(q), _THERE.search(q)), spoken_of):
        return True
    # "they" is mostly the party, and a long question about them says the rest itself
    if len(q.split()) <= 8 and before(first(_THEY.search(q)), spoken_of):
        return True
    if not _NOBODY_IT.search(q) and len(q.split()) <= 12 and before(first(_IT.search(q)), spoken_of):
        return True
    if before(first(_AR_WHO.search(arabic), _AR_THAT.search(arabic)), named_ar):
        return True
    return named is None and named_ar is None and len(q.split()) <= 2      # "the altar?": a word or two, not a question


def capital_at(text: str) -> int | None:
    """Where a word with a capital letter is, but for a sentence's first and "I": most likely a name."""
    m = re.search(r"(?<=[a-z,;:'\"\u0621-\u064a] )(?!I\b|I'|DM\b|D&D\b)[A-Z][\w'’-]+", text)
    return m.start() if m else None


def resolve(question: str, history: list[dict], names_at: Callable[[str], int | None]) -> tuple[str, bool]:
    """
    (the question as it can be searched alone, whether it was joined to an earlier one). "Where does he live?" and
    then "and why?" after "Who is Regulus?" both lean on that one: the last question asked that stands alone.
    """
    question = question.strip()
    if not leans(question, names_at):
        return question, False
    asked = [m.get("content", "").strip() for m in history if m.get("role") == "user" and m.get("content", "").strip()]
    if not asked:
        return question, False
    root = next((q for q in reversed(asked) if not leans(q, names_at)), asked[0])
    return f"{root} {question}", True
