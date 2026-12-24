"""Reading a session part by part: what an answer points to, answers that can't be read, and a session read again."""

import json

import pytest
from conftest import FakeEmbedder, FakeLLM, FakeReranker

from craig_transcriber.llm.base import LLMUnavailable
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import FOUND, find_npcs, plan_npc_search
from craig_transcriber.rag.reading import (Garbled, ask_twice, evidence, numbered_lines, parts_left, plan_reading,
                                           read_list, redo_path, whole)
from craig_transcriber.rag.rules import extract_sessions, plan_extraction


def line(at, who, text):
    return {"start_s": float(at), "end_s": at + 4.0, "speaker": who, "text": text}


PART = [line(10, "Dungeon Master", "you reach the gate of the old mill"), line(20, "Kael", "تمام يلا بينا"),
        line(30, "Arnok", "I open the door slowly"), line(40, "Kael", "ok"), line(50, "Vaelor", "wait for me"),
        line(60, "Arnok", "no"), line(70, "Kael", "ok"),
        line(80, "Dungeon Master", "الراجل العجوز بيقولكم اسمي ثورين وانا الحداد")]


def test_a_line_is_pointed_to_by_its_number_and_quoted_from_the_transcript():
    assert numbered_lines(PART).splitlines()[1] == "[00:00:20] #2 Kael: تمام يلا بينا"
    got = evidence({"line": "3", "quote": "open the door", "speaker": "Kael"}, PART)
    assert got == {"line": 2, "at": 30.0, "speaker": "Arnok", "quote": "open the door", "sure": True}
    # a number a little off, or far off: the words say where; spelled a little differently, they're the transcript's
    assert evidence({"line": "#5", "quote": "I open the door"}, PART)["at"] == 30.0
    far = evidence({"line": "1", "quote": "إسمي ثورين وأنا الحداد"}, PART)
    assert far["at"] == 80.0 and far["speaker"] == "Dungeon Master" and "ثورين" in far["quote"]
    # words nobody said aren't kept: the line pointed to is quoted instead
    assert evidence({"line": 1, "quote": "the dragon burns the village"}, PART)["quote"] == "you reach the gate of the old mill"
    assert evidence({"line": 1, "quote": ""}, PART)["quote"] == ""
    # one short word is said everywhere: it doesn't move the moment
    assert evidence({"line": 1, "quote": "ok"}, PART)["at"] == 10.0 or evidence({"line": 1, "quote": "ok"}, PART)["line"] <= 3
    # the older way, by the time; and an answer that points nowhere, which is said
    assert evidence({"at": "00:00:31", "quote": ""}, PART)["at"] == 30.0
    lost = evidence({"line": "400", "quote": "nothing like it here at all"}, PART)
    assert lost["at"] == 10.0 and not lost["sure"] and lost["quote"] == ""


def test_an_answer_that_cant_be_read_isnt_nothing_found():
    assert read_list('{"npcs": []}', "npcs") == []
    for bad in ("", "sorry", "[]", '{"npcs": "none"}', '{"npcs": ["Thorin"]}', '{"places": []}', '{"npcs": [{"na'):
        with pytest.raises(Garbled):
            read_list(bad, "npcs")
    answers = ["half an ans", '{"npcs": [{"name": "Thorin"}]}']
    assert ask_twice(lambda: answers.pop(0), "npcs") == [{"name": "Thorin"}] and not answers
    assert ask_twice(lambda: "never", "npcs") is None


def test_which_parts_are_left():
    done = {"transcript_sha256": "a", "batch_words": 6, "batches_total": 4}
    plan = lambda found, staged=None, redo=False: plan_reading(found, staged or {}, "a", 6, 4, redo)   # noqa: E731
    assert plan(done | {"batches_done": 4}) is None
    assert plan({})["todo"] == [0, 1, 2, 3] and not plan({})["replaces"]
    # part 2 couldn't be read, and the quota ran out before part 4
    assert parts_left({"batches_done": 2, "missed": [1]}, 4) == [1, 3]
    assert plan(done | {"batches_done": 2, "missed": [1]})["start"] == 2
    # other lines now: from the start, beside what was found before; carried on where that one stopped
    old = done | {"transcript_sha256": "old", "batches_done": 4}
    assert plan(old)["replaces"] and plan(old)["todo"] == [0, 1, 2, 3]
    staged = done | {"batches_done": 1, "parts": {"0": []}}
    assert plan(old, staged)["todo"] == [1, 2, 3] and plan(old, staged, redo=True)["todo"] == [0, 1, 2, 3]
    assert plan(old, staged | {"transcript_sha256": "older"})["todo"] == [0, 1, 2, 3]
    # a part the model never answers holds the rest back once, not for good
    assert not whole({"0": [], "2": []}, 3, set()) and whole({"0": [], "2": []}, 3, {1})


class Finder(FakeLLM):
    """Answers each part with what `say(part, prompt)` gives; a part is known by its first line's number of calls."""

    def __init__(self, say):
        super().__init__()
        self.say, self.asked = say, 0

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if "non-player characters" not in system and "Find every moment" not in system:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.asked += 1
        self.prompts.append((system, prompt))
        return self.say(self.asked, prompt)


def npc(name):
    return json.dumps({"npcs": [{"name": name, "spelled": "", "who": "Someone.", "what": "Speaks.", "line": "1", "quote": ""}]})


def reader(archive, llm):
    archive.lore.session_words = archive.rules.session_words = 6          # three parts
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    return engine


def names(engine):
    return {n["name"] for n in engine.lore.npcs()}


def test_a_garbled_part_is_asked_again_and_left_for_the_next_run(archive):
    llm = Finder(lambda n, _p: "I can't" if n in (2, 3) else npc(f"Npc{n}"))
    engine = reader(archive, llm)
    result = find_npcs(engine)
    assert llm.asked == 4 and names(engine) == {"Npc1", "Npc4"}                     # the second part twice, then the third
    assert not result["error"] and "part 2 of" in result["missed"] and result["calls_done"] == 3
    [left] = plan_npc_search(engine.lore)
    assert left["todo"] == [1] and left["start"] == 2 and not left["replaces"]      # only that part next time
    result = find_npcs(engine)
    assert llm.asked == 5 and names(engine) == {"Npc1", "Npc4", "Npc5"} and not result["missed"]
    assert not plan_npc_search(engine.lore)


def test_a_session_read_again_keeps_the_old_findings_until_it_is_whole(archive):
    llm = Finder(lambda n, _p: npc(f"Old{n}"))
    engine = reader(archive, llm)
    find_npcs(engine)
    old = {"Old1", "Old2", "Old3"}
    assert names(engine) == old
    engine.lore.suggest("npc", "old3", {"details": "Kind."}, "Seif")
    engine.lore.accept(engine.lore.suggestions()[-1]["id"], "Ahmed")

    def stops(n, _p):
        if n == 5:
            raise LLMUnavailable("daily limit reached")
        return npc(f"New{n}")
    llm.say = stops
    result = find_npcs(engine, redo=True)                     # one part, then the day's calls are used up
    assert "carry on" in result["error"] and names(engine) == old
    [found] = (engine.lore.dir / FOUND["npcs"]).glob("*.json")
    assert redo_path(found).is_file()

    llm.say = lambda n, _p: npc(f"New{n}")
    [left] = plan_npc_search(engine.lore)                     # the next run carries on with it, no --redo needed
    assert left["todo"] == [1, 2] and left["replaces"]
    result = find_npcs(engine)
    assert not result["error"] and names(engine) == {"New4", "New6", "New7", "Old3"}   # Old3: someone wrote about it
    assert not redo_path(found).exists() and not plan_npc_search(engine.lore)
    known = llm.prompts[-1][1].split("Transcript:")[0]
    assert "New4" in known and "New6" in known and "Old1" not in known and "Old3" in known


def test_rulings_read_again_stay_until_the_session_is_whole(archive):
    archive.rules.store = str(archive.root / "data" / "rules")
    rule = lambda n: json.dumps({"rules": [{"title": f"Rule {n}", "rule": f"Text {n}.", "kind": "ruling",   # noqa: E731
                                            "category": "Combat", "line": "1", "speaker": "x", "quote": ""}]})
    llm = Finder(lambda n, _p: rule(n))
    engine = reader(archive, llm)
    extract_sessions(engine)
    titles = lambda: [r["title"] for r in engine.rules.stored() if r.get("source") == "session"]   # noqa: E731
    assert titles() == ["Rule 1", "Rule 2", "Rule 3"]
    llm.say = lambda n, _p: "what?" if n > 5 else rule(n)
    result = extract_sessions(engine, redo=True)
    assert "part 3 of" in result["missed"] and titles() == ["Rule 1", "Rule 2", "Rule 3"]
    assert plan_extraction(engine.rules)[0]["todo"] == [2]
    extract_sessions(engine)                                 # never read, twice: the rest goes in without it
    assert titles() == ["Rule 4", "Rule 5"] and plan_extraction(engine.rules)[0]["todo"] == [2]
