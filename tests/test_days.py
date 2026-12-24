"""The days the story covers: each new day a session's reading finds, counted up across the sessions."""

import json
from types import SimpleNamespace

from craig_transcriber.rag.days import Days
from craig_transcriber.rag.lore import plan_search


class Lock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def days(tmp_path):
    return Days(tmp_path / "days.json", SimpleNamespace(_lock=Lock()))


def session(sid, title=None):
    return {"id": sid, "title": title or sid}


def test_the_days_add_up_in_the_order_played(tmp_path):
    d = days(tmp_path)
    lines = [{"start_s": 100.0}, {"start_s": 3600.0}]
    assert d.add({"days": 1, "what": "They sleep at the Silver Drop.", "at": "01:00:00", "quote": "ننام"}, session("A"), lines) == "new"
    assert d.add({"days": 3, "what": "Three days on the road.", "at": "00:01:40", "quote": "3 ايام"}, session("A"), lines) == "new"
    assert d.add({"days": 0, "what": "nothing", "at": "", "quote": ""}, session("A"), lines) is None       # no day passes
    assert d.add({"days": "x", "what": "nothing", "at": "", "quote": ""}, session("A"), lines) is None
    d.add({"days": 1, "what": "The next morning.", "at": "", "quote": "الصبح"}, session("notes-5"), {"note": "Session 5", "text": ""})
    v = d.view([session("A"), session("B"), session("notes-5")], read={"A", "notes-5"})
    a, b, n = v["sessions"]
    assert [m["what"] for m in a["moments"]] == ["Three days on the road.", "They sleep at the Silver Drop."]   # by time
    assert (a["days"], a["first"], a["last"]) == (5, 1, 5)             # played on day 1, then 1 and 3 more days
    assert b["days"] is None and not b["counted"] and (b["first"], b["last"]) == (5, 5)   # not read: no count
    assert n["about"] and (n["first"], n["last"], n["days"]) == (5, 6, 2) and n["moments"][0]["clock"] == ""
    assert v["day"] == 6 and v["about"]


def test_a_count_set_by_hand_stays_when_the_session_is_read_again(tmp_path):
    d = days(tmp_path)
    d.add({"days": 1, "what": "Sleep.", "at": "", "quote": ""}, session("A"), [{"start_s": 5.0}])
    d.set("A", 4, "Ahmed")
    d.forget_session("A")                                   # read again from the start
    [a] = d.view([session("A")], read=set())["sessions"]
    assert a["moments"] == [] and a["days"] == 4 and a["last"] == 4 and a["set_by"] == "Ahmed" and a["counted"]
    d.set("A", None, "Ahmed")
    assert d.view([session("A")], read={"A"})["sessions"][0]["days"] == 1
    assert json.loads((tmp_path / "days.json").read_text(encoding="utf-8"))["set"] == {}


def test_the_days_are_read_from_the_transcript_or_else_the_notes_never_both(tmp_path, monkeypatch):
    # the notes and the transcript tell of the same nights: one counted twice would add a day
    lines = [{"speaker": "DM", "start_s": float(i), "end_s": i + 1.0, "text": "كلام " * 50} for i in range(3)]
    note = {"path": "data/documents/sessions/Session 4.txt", "text": "They slept. " * 10, "name": "Session 4"}
    both = {"id": "A", "title": "A", "date": "", "notes": [note], "segments": lines, "recording": True}
    notes_only = {"id": "notes-5", "title": "Session 5", "date": "", "notes": [note], "segments": [], "recording": False}
    lore = SimpleNamespace(dir=tmp_path, config=SimpleNamespace(lore=SimpleNamespace(session_words=6000)),
                           reading_sessions=lambda: [both, notes_only],
                           sessions_read=lambda what: [{"id": s["id"], "path": None, "sha": "", "batch_words": 6000,
                                                        "done": 0, "total": 0} for s in (both, notes_only)])
    import craig_transcriber.rag.lore as lore_mod
    monkeypatch.setattr(lore_mod, "note_pieces", lambda notes, words: [{"note": n["name"], "text": n["text"]} for n in notes])
    plan = {p["session"]["id"]: p["batches"] for p in plan_search(lore, "days")}
    assert all(not isinstance(b, dict) for b in plan["A"])               # the transcript's lines only
    assert plan["notes-5"] == [{"note": "Session 4", "text": note["text"]}]
    npcs = {p["session"]["id"]: p["batches"] for p in plan_search(lore, "npcs")}
    assert isinstance(npcs["A"][0], dict) and len(npcs["A"]) == len(plan["A"]) + 1   # the NPCs: notes, then lines


def test_a_night_told_across_two_parts_is_counted_once(tmp_path):
    # Session 20: the camp at 01:24 in one part, "a new day dawns" and the breakfast in the next
    from craig_transcriber.rag.prompts import day_prompt
    d = days(tmp_path)
    d.add({"days": 1, "what": "The party sets up camp for the night.", "at": "01:24:37", "quote": "sit camp"},
          session("S20"), [{"start_s": 5077.0}])
    d.add({"days": 1, "what": "Another session's night.", "at": "00:10:00", "quote": "x"}, session("S19"), [{"start_s": 600.0}])
    counted = [f"[{m['clock']}] {m['what']}" for m in d.moments("S20")]
    assert counted == ["[01:24:37] The party sets up camp for the night."]          # this session's alone
    prompt = day_prompt("[01:43:23] DM: مع إشراقة يوم جديد", counted)
    assert prompt.index("[01:24:37] The party sets up camp") < prompt.index("01:43:23") and "not a new day" in prompt
    assert day_prompt("[00:00:01] DM: x", []) == day_prompt("[00:00:01] DM: x")     # the first part: nothing before it


def test_a_day_ends_in_the_dms_words_and_one_night_is_counted_once(tmp_path):
    # Session 20: the camp at 01:23:50; the DM tells the same night's dawn at 01:43:23; Vaelor says
    # good night at the end of the evening; and a reading quoting a line from somewhere else
    line = lambda at, who, text: {"start_s": float(at), "end_s": at + 4.0, "speaker": who, "text": text}  # noqa: E731
    lines = [line(5030, "Dungeon Master", "انتوا ممكن توصلوا على نهايه اليوم بالليل جدا فيو كان sit camp"),
             line(5040, "Kael", "تمام"),
             line(6203, "Dungeon Master", "مع إشراقة يوم جديد رجالة تعمل long rest"),
             line(11577, "Dungeon Master", "Immediately you notice إن في كذا حد واقفين قدام مدخل الكابري bodyguards"),
             line(17312, "Vaelor", "يا الله good night")]
    d, s20 = days(tmp_path), session("S20")
    assert d.add({"days": 1, "what": "Camp.", "at": "01:23:50", "quote": "توصلوا على نهايه اليوم بالليل sit camp"}, s20, lines) == "new"
    assert d.add({"days": 1, "what": "Dawn.", "at": "01:43:23", "quote": "مع إشراقة يوم جديد رجالة تعمل long rest"}, s20, lines) is None
    assert d.add({"days": 1, "what": "Carriages.", "at": "03:12:57", "quote": "بتركبوا الكاريج بتاعتكم وبتبربوا"}, s20, lines) is None
    assert d.add({"days": 1, "what": "Good night.", "at": "04:48:32", "quote": "يا الله good night"}, s20, lines) is None
    assert d.view([s20], {"S20"})["sessions"][0]["days"] == 2
    # nobody speaks as the DM (another speaker map): the transcript alone can't say, so it isn't held to it
    other = [line(100, "geniusgamerm", "you all go to sleep for the night")]
    assert d.add({"days": 1, "what": "Sleep.", "at": "00:01:40", "quote": "go to sleep"}, session("X"), other) == "new"


def test_a_moment_that_isnt_a_day_end_stays_off_when_counted_again(tmp_path):
    from craig_transcriber.rag.days import Days

    class Lore:
        import threading
        _lock = threading.RLock()

    days = Days(tmp_path / "days.json", Lore())
    s = {"id": "S20", "title": "Session 20"}
    dm = [{"start_s": 600.0, "speaker": "Dungeon Master", "text": "you sleep at the inn until morning"},
          {"start_s": 4000.0, "speaker": "Kael", "text": "good night everyone"}]
    nobody = [{"start_s": 9000.0, "speaker": "Kael", "text": "we camp here"}]
    assert days.add({"at": "00:10:00", "days": 1, "what": "They sleep at the inn.", "quote": "sleep at the inn until morning"}, s, dm)
    assert days.add({"at": "02:30:00", "days": 1, "what": "They camp.", "quote": "we camp here"}, s, nobody)
    view = days.view([s], {"S20"})["sessions"][0]
    assert view["days"] == 3 and [m.get("unchecked") for m in view["moments"]] == [None, "no_dm"]

    days.not_a_day({"session": "S20", "at": 9000.0, "quote": "we camp here"}, True, "Rica")
    assert days.view([s], {"S20"})["sessions"][0]["days"] == 2
    # counted again: found a little off where it was, it's the same moment, and stays off
    days.forget_session("S20")
    days.add({"at": "00:10:00", "days": 1, "what": "They sleep.", "quote": "sleep at the inn until morning"}, s, dm)
    days.add({"at": "02:31:30", "days": 1, "what": "They make camp.", "quote": "we camp here"}, s, nobody)
    view = days.view([s], {"S20"})["sessions"][0]
    assert view["days"] == 2 and [m["not"] for m in view["moments"]] == [False, True]
    days.not_a_day({"session": "S20", "at": 9090.0}, False, "Rica")           # a day-end after all
    assert days.view([s], {"S20"})["sessions"][0]["days"] == 3


def test_sessions_nobody_recorded_leave_a_gap_the_dm_can_fill(tmp_path):
    d = days(tmp_path)
    d.add({"days": 1, "what": "Sleep.", "at": "", "quote": ""}, session("S8"), [{"start_s": 5.0}])
    played = [session("S8") | {"number": 8}, session("S12a") | {"number": 12}, session("S12b") | {"number": 12}, session("S14") | {"number": 14}]
    read = {s["id"] for s in played}
    v = d.view(played, read)
    assert [(g["id"], g["title"], g["before"], g["days"]) for g in v["gaps"]] == [
        ("gap-1-7", "Sessions 1 to 7", "S8", None), ("gap-9-11", "Sessions 9 to 11", "S12a", None), ("gap-13-13", "Session 13", "S14", None)]
    assert v["day"] == 2 and v["about"]                              # day 2 at the least
    d.set("gap-1-7", 0, "Rica")                                      # still the same day: 0 is an answer
    d.set("gap-9-11", 3, "Rica")
    v = d.view(played, read)
    assert [(s["first"], s["last"], s["about"]) for s in v["sessions"]] == [(1, 2, False), (5, 5, False), (5, 5, False), (5, 5, True)]
    d.set("gap-13-13", 1, "Rica")
    v = d.view(played, read)
    assert v["day"] == 6 and not v["about"] and v["gaps"][1]["set_by"] == "Rica"
    d.set("S8", 0, "Rica")                                           # a session itself is a day at least
    assert d.view(played, read)["sessions"][0]["days"] == 1
    assert d.view([session("A"), session("B")], {"A", "B"})["gaps"] == []      # no numbers, nothing to miss


def test_a_numbered_session_with_no_day_goes_by_its_number():
    # Session 12's first part, imported from text with no date, was counted before Session 7
    from craig_transcriber.sessions import in_order
    s = lambda sid, number, date: {"id": sid, "number": number, "date": date, "order": (date, "", sid)}   # noqa: E731
    got = in_order([s("12a", 12, ""), s("16", 16, "2026-10-24"), s("7", 7, "2026-06-27"), s("12b", 12, "2026-08-29"),
                    s("9", 9, ""), s("loose", None, ""), s("20", 20, ""), s("12a2", 12, "")])
    assert [x["id"] for x in got] == ["loose", "7", "9", "12a", "12a2", "12b", "16", "20"]


def test_a_session_is_told_the_night_the_one_before_ended_on():
    from craig_transcriber.rag.prompts import SESSION_DAYS_SYSTEM, day_prompt
    first = day_prompt("[00:12:43] DM: الليل عدى", before="The party sleeps in the temple.")
    assert first.index("The party sleeps in the temple.") < first.index("counted already") < first.index("00:12:43")
    assert "temple" not in day_prompt("[01:00:00] DM: x", ["[00:20:00] They camp."], before="The party sleeps in the temple.")
    assert "not once for each character" in SESSION_DAYS_SYSTEM.replace("\n", " ")


def test_the_night_before_is_looked_for_past_a_part_where_no_day_ended(tmp_path):
    # Session 19 opens at dawn in the temple; they went to sleep there in part 1 of Session 18, and part 2 has no night
    from craig_transcriber.rag.lore import Lore
    d = days(tmp_path)
    d.add({"days": 1, "what": "They camp on the road.", "at": "", "quote": ""}, session("18a"), [{"start_s": 5.0}])
    d.add({"days": 1, "what": "They sleep in the temple.", "at": "03:00:00", "quote": ""}, session("18a"), [{"start_s": 10800.0}])
    played = [session(i) | {"number": n} for i, n in (("18a", 18), ("18b", 18), ("19", 19), ("22", 22))]
    lore = SimpleNamespace(days=d, reading_sessions=lambda: played)
    assert Lore.last_night_before(lore, "19") == Lore.last_night_before(lore, "18b") == "They sleep in the temple."
    assert Lore.last_night_before(lore, "18a") == Lore.last_night_before(lore, "nope") == ""
    assert Lore.last_night_before(lore, "22") == ""                 # sessions 20 and 21 weren't recorded
