"""`scribe correct` without Gemini or ffmpeg: a stand-in answers, and the mixing command is only looked at."""

import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from craig_transcriber.cli import correct
from craig_transcriber.correction import corrector
from craig_transcriber.correction.corrector import (AudioSource, CutShort, ask_gemini, borrowed, build_prompt, load_json,
                                                    save_json)
from craig_transcriber.llm.base import BUSY_EXIT
from craig_transcriber.transcription.models import Segment


def lines():
    return [Segment("Kael", 10.0, 13.0, "انا هعمل الريجيت شيك", "ar", 1, 1),
            Segment("Arnok", 20.0, 22.0, "تمام", "ar", 2, 1),
            Segment("Kael", 4000.0, 4003.0, "ham ham", "ar", 1, 2)]       # in the second hour


def transcript(tmp_path):
    out = tmp_path / "v3owGZBtlLQA"
    out.mkdir()
    (out / "segments.jsonl").write_text("\n".join(json.dumps(asdict(s), ensure_ascii=False) for s in lines()) + "\n",
                                        encoding="utf-8")
    (out / "recording.json").write_text(json.dumps({"Recording": "v3owGZBtlLQA"}), encoding="utf-8")
    return out


class Gemini:
    """What Google would answer, one window at a time; the prompts it was sent."""

    def __init__(self, answers):
        self.answers, self.sent = list(answers), []
        self.models = self

    def generate_content(self, model, contents, config):
        self.sent.append((model, contents, config.system_instruction))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=json.dumps(answer, ensure_ascii=False), candidates=[])


def run(tmp_path, monkeypatch, gemini, *args):
    monkeypatch.setattr(correct, "make_client", lambda key: gemini)
    glossary = tmp_path / "glossary.txt"
    glossary.write_text("Arnok\nreligion check", encoding="utf-8")
    speakers = tmp_path / "speaker_map.txt"
    speakers.write_text("", encoding="utf-8")
    correct.main(["-o", str(tmp_path / "v3owGZBtlLQA"), "--api-key", "test-key", "--glossary", str(glossary),
                  "--speaker-map", str(speakers), *args])


@pytest.fixture(autouse=True)
def own_usage_file(tmp_path, monkeypatch):
    """The keys' daily counts kept in the test's folder, not the real one."""
    real = correct.KeyPool
    monkeypatch.setattr(correct, "KeyPool", lambda *a, **k: real(*a, **k, usage_file=tmp_path / "usage.json"))


def test_text_corrections_are_kept_beside_the_transcript(tmp_path, monkeypatch, capsys):
    out = transcript(tmp_path)
    gemini = Gemini([[{"id": 1, "text": "انا هعمل religion check"}, {"id": 2, "text": "تمام"}, {"id": 9, "text": "made up"},
                      {"id": 2, "drop": True}],          # no audio: a drop isn't believed
                     []])
    run(tmp_path, monkeypatch, gemini)
    # two windows of an hour (text only): two calls, each with the glossary and its own lines
    assert len(gemini.sent) == 2
    model, contents, system = gemini.sent[0]
    assert system == correct.SYSTEM_TEXT and "Arnok" in contents[-1] and "1 | 00:00:10-00:00:13 | Kael |" in contents[-1]
    assert "ham ham" not in contents[-1] and "ham ham" in gemini.sent[1][1][-1]
    fixes = load_json(out / "corrections.json", {})
    assert fixes == {"1:1": {"text": "انا هعمل religion check", "was": "انا هعمل الريجيت شيك"}}
    assert load_json(out / "llm_progress.json", {})["done"] == [0, 1]
    assert "religion check" in (out / "transcript.txt").read_text(encoding="utf-8")
    assert "الريجيت" in (out / "transcript-uncorrected.txt").read_text(encoding="utf-8")
    assert correct.windows_left(out) == 0
    # the segments themselves are never touched
    assert "الريجيت" in (out / "segments.jsonl").read_text(encoding="utf-8")
    # --undo: back as it was
    correct.main(["-o", str(out), "--undo"])
    assert not (out / "corrections.json").exists() and "الريجيت" in (out / "transcript.txt").read_text(encoding="utf-8")


def test_a_failed_window_is_left_for_the_next_run(tmp_path, monkeypatch):
    out = transcript(tmp_path)
    waited = []
    monkeypatch.setattr(correct.time, "sleep", waited.append)
    busy = RuntimeError("503 UNAVAILABLE: overloaded")
    run(tmp_path, monkeypatch, Gemini([busy, busy, busy, []]))     # busy: tried again twice, then left
    assert waited == [60, 240]
    assert load_json(out / "llm_progress.json", {})["done"] == [1] and correct.windows_left(out) == 1
    gemini = Gemini([[]])
    run(tmp_path, monkeypatch, gemini)                    # only the one left
    assert len(gemini.sent) == 1 and correct.windows_left(out) == 0
    # another window size on the same folder: refused, so the two don't mix
    with pytest.raises(SystemExit):
        run(tmp_path, monkeypatch, Gemini([]), "--window-min", "10")


def test_a_google_busy_for_two_windows_stops_the_run(tmp_path, monkeypatch, capsys):
    out = transcript(tmp_path)
    waited = []
    monkeypatch.setattr(correct.time, "sleep", waited.append)
    gemini = Gemini([RuntimeError("503 UNAVAILABLE")] * 9)
    with pytest.raises(SystemExit) as stopped:
        run(tmp_path, monkeypatch, gemini)
    assert stopped.value.code == BUSY_EXIT and waited == [60, 240] and len(gemini.sent) == 4   # the second window: asked once
    assert correct.windows_left(out) == 2 and (out / "transcript.txt").exists()


def test_windows_skip_the_empty_hours():
    segs = [Segment("A", t, t + 1, "x") for t in (5.0, 7300.0)]
    assert [(w, len(ls)) for w, ls in correct.split_windows(segs, 3600.0)] == [(0, 1), (2, 1)]
    assert correct.split_windows([], 3600.0) == []


def test_the_prompt_and_an_answer_that_isnt_a_list():
    prompt = build_prompt("Valthoraak", ["Kael", "Rica"], ["1 | 00:00:01-00:00:02 | Kael | hi"], audio=True)
    assert prompt.startswith("Glossary") and "Speakers: Kael, Rica" in prompt and "the attached audio" in prompt
    assert "Glossary" not in build_prompt("", ["Kael"], [], audio=False)
    with pytest.raises(RuntimeError, match="not a JSON array"):
        ask_gemini(Gemini([{"id": 1}]), "m", "sys", "prompt", None)
    empty = Gemini([None])
    empty.generate_content = lambda **_: SimpleNamespace(text="", candidates=[SimpleNamespace(finish_reason="SAFETY")])
    with pytest.raises(RuntimeError, match="SAFETY"):
        ask_gemini(empty, "m", "sys", "prompt", None)


def test_the_tracks_are_mixed_each_at_its_own_start(tmp_path, monkeypatch):
    """Craig's tracks start at different times: each is cut and delayed to its place in the window."""
    src = AudioSource.__new__(AudioSource)
    src.scratch, src.inputs = tmp_path, [(tmp_path / "1-Kael.flac", 0.0), (tmp_path / "2-Arnok.flac", 1900.0),
                                         (tmp_path / "3-Late.flac", 4000.0)]
    ran = []
    monkeypatch.setattr(corrector.subprocess, "run", lambda cmd, check: ran.append(cmd))
    dest = src.cut(1800.0, 3600.0, 1)
    [cmd] = ran
    assert dest.name == "window001.mp3" and cmd[-1] == str(dest)
    assert cmd.count("-i") == 2                                   # the late track isn't in this window
    seeks = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-ss"]
    assert seeks == ["1800.000", "0.000"]
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "[0:a]adelay=0:all=1" in graph and "[1:a]adelay=100000:all=1" in graph and "amix=inputs=2" in graph


def test_progress_is_written_whole(tmp_path):
    path = tmp_path / "llm_progress.json"
    save_json(path, {"done": [0, 1]})
    assert load_json(path, {}) == {"done": [0, 1]} and not list(tmp_path.glob("*.tmp"))
    assert load_json(tmp_path / "none.json", {"x": 1}) == {"x": 1}


def test_each_line_is_cut_from_its_own_microphone(tmp_path, monkeypatch):
    """A Craig window: each line from its speaker's track, a clip of its own."""
    import numpy as np
    from craig_transcriber.transcription.audio import write_wav
    from craig_transcriber.transcription.settings import SR

    decoded = []

    def decode(path, seek, length, dest):           # each track a steady tone of its own loudness
        decoded.append((path.name, round(seek, 2), round(length, 2)))
        return write_wav(np.full(int(length * SR), 0.1 * int(path.stem[0]), dtype=np.float32), dest)

    monkeypatch.setattr(corrector, "decode_span", decode)
    src = AudioSource.__new__(AudioSource)
    src.scratch, src.tracks = tmp_path, {1: (tmp_path / "1-Kael.flac", 0.0), 2: (tmp_path / "2-Arnok.flac", 5.0)}
    talk = [Segment("Kael", 10.0, 13.0, "a", "ar", 1, 1), Segment("Arnok", 11.0, 12.0, "b", "ar", 2, 1),   # at once
            Segment("Kael", 20.0, 21.0, "c", "ar", 1, 2), Segment("Ghost", 30.0, 31.0, "d", "ar", 9, 1)]
    pieces = src.line_pieces(talk, 4)
    # each track decoded once, from just before its first line to just after its last (Arnok's starts at 5 s)
    assert sorted(decoded) == [("1-Kael.flac", 9.85, 11.3), ("2-Arnok.flac", 5.85, 1.3)]
    assert [round(len(p) / SR, 2) for p in pieces] == [3.3, 1.3, 1.3, 1.3]       # each line, a little wider
    level = lambda p: round(float(np.abs(p).mean()), 1)   # noqa: E731
    assert [level(p) for p in pieces] == [0.1, 0.2, 0.1, 0.0]                   # Arnok's line is Arnok's alone
    clips = src.cut_each(talk, 4)                                               # and each an MP3 of its own
    assert len(clips) == 4 and all(c[:3] == b"ID3" or c[:1] == b"\xff" for c in clips)


class OwnMics:
    """AudioSource without ffmpeg: what it was asked for."""

    def __init__(self, *args):
        self.asked = []

    def cut_each(self, lines, index):
        self.asked.append(("lines", index))
        return [b"clip%d" % i for i in range(len(lines))]

    def cut(self, start, end, index):
        self.asked.append(("mix", index))


def test_a_craig_zip_is_corrected_line_by_line(tmp_path, monkeypatch):
    out = transcript(tmp_path)
    made = []
    monkeypatch.setattr(correct, "AudioSource", lambda *a: made.append(OwnMics()) or made[-1])
    monkeypatch.setattr(correct, "require_ffmpeg", lambda: None)
    gemini = Gemini([[{"id": 1, "text": "انا هعمل religion check"}], [], []])
    run(tmp_path, monkeypatch, gemini, "--audio", str(tmp_path / "craig-x.zip"), "--max-calls", "1")
    model, contents, system = gemini.sent[0]
    assert system == correct.SYSTEM_LINES and "Arabic prefixes" in system
    # each line, then its own clip: Gemini never finds a line by its time
    assert contents[0].endswith("each followed by its own audio clip:") and "| Kael |" not in contents[0]
    assert contents[1].startswith("1 | Kael | ") and contents[2].inline_data.data == b"clip0"
    assert contents[3].startswith("2 | Arnok | ") and contents[4].inline_data.data == b"clip1"
    assert made[0].asked == [("lines", 0)] and load_json(out / "llm_progress.json", {})["mode"] == "lines"

    # one begun with everyone mixed is finished that way, so the two don't mix
    progress = load_json(out / "llm_progress.json", {})
    save_json(out / "llm_progress.json", progress | {"mode": "audio"})
    run(tmp_path, monkeypatch, gemini, "--audio", str(tmp_path / "craig-x.zip"))
    assert made[1].asked == [("mix", 2)] and gemini.sent[1][2] == correct.SYSTEM_AUDIO    # the second hour's
    assert "1 | 00:06:40-00:06:43 | Kael | ham ham" in gemini.sent[1][1][-1]                 # at its time in the window


def test_google_busy_once_is_tried_again(tmp_path, monkeypatch, capsys):
    out = transcript(tmp_path)
    waited = []
    monkeypatch.setattr(correct.time, "sleep", waited.append)
    gemini = Gemini([RuntimeError("503 UNAVAILABLE"), [{"id": 1, "text": "انا هعمل religion check"}], []])
    run(tmp_path, monkeypatch, gemini)
    assert waited == [60] and len(gemini.sent) == 3 and correct.windows_left(out) == 0
    assert "trying again in 60 s" in capsys.readouterr().out
    # not Google being busy: not tried again, it would fail the same way
    out.joinpath("llm_progress.json").unlink()
    run(tmp_path, monkeypatch, Gemini([RuntimeError("bad answer"), []]), "--redo")
    assert waited == [60] and correct.windows_left(out) == 1


def test_an_answer_cut_short_is_asked_for_again(tmp_path, monkeypatch, capsys):
    """Session 21: seven of twelve windows came back empty, cut off in the middle, or not at all."""
    cut = Gemini([None])
    cut.generate_content = lambda **_: SimpleNamespace(text='[{"id": 1, "text": "ha', candidates=[SimpleNamespace(finish_reason="STOP")])
    with pytest.raises(CutShort, match="stopped after 22 characters .STOP"):
        ask_gemini(cut, "m", "sys", "prompt", None)

    out = transcript(tmp_path)
    waited = []
    monkeypatch.setattr(correct.time, "sleep", waited.append)
    gemini, thinking = Gemini([CutShort("the answer stopped"), TimeoutError("timed out"), [], []]), []
    answer = gemini.generate_content
    gemini.generate_content = lambda **kw: thinking.append(kw["config"].thinking_config) or answer(**kw)
    run(tmp_path, monkeypatch, gemini)
    assert waited == [] and correct.windows_left(out) == 0
    assert "trying again with less thinking" in capsys.readouterr().out
    # the rest of that window with less thinking; the next window as usual, unless asked for
    assert [bool(t) for t in thinking] == [False, True, True, False] and thinking[1].thinking_level == "LOW"
    thinking.clear()
    gemini.answers = [[], []]
    run(tmp_path, monkeypatch, gemini, "--redo", "--think-less")
    assert all(thinking) and len(thinking) == 2


def test_a_correction_that_is_another_lines_words_is_turned_away():
    """Session 20's sample: Gemini lost its place after a long line and put lines' words a few lines late."""
    window = ["ام درس يبصلك كده واضح ان البارتي بتاعتك كلها لحته كدة حوالين the camp fire اللي هما عاملينها وبيقعد",
              "اه بص لهم كده هلمس نفسي واروح اقعد", "مشكلة حاضر حد اسمها", "انا هروح اتجيب تيزلارس ده فاهم",
              "الارس بيطلع من شنطه جنبه كده يعني ازايص وبيديها لكم يعني"]
    others = lambda own: [w for w in window if w != own]   # noqa: E731
    assert borrowed("لحته كدة حوالين", "مشكلة حاضر حد اسمها", others("مشكلة حاضر حد اسمها"))
    assert borrowed("ألمس نفسي", window[4], others(window[4]))
    # real corrections: some words of the line itself, even when another line is a little alike
    assert not borrowed("لو حد دخل مشغل قرآن هتعمله ايه", "لو حد دخل مشغل كورونا هتعمله بيه", window)
    assert not borrowed("ايه بقى كده ترسيني", "ايه بقى كده نسمته", window + ["ترسيتني على طقطقة بقى افكار"])
    assert not borrowed("I nod", "هي نضض", window)                     # rewritten whole, but no one else's


def test_a_correction_longer_than_its_audio_is_turned_away(tmp_path, monkeypatch, capsys):
    """One session's 3 words came back as 6,274 for 26 seconds of talk."""
    from craig_transcriber.cli.update import rewrite_overlong
    from craig_transcriber.transcription.outputs import needs_rewriting
    from craig_transcriber.transcription.pipeline import load_done
    out = transcript(tmp_path)
    long = "وبعدين " * 300
    run(tmp_path, monkeypatch, Gemini([[{"id": 1, "text": long}], []]))
    assert "1 turned away (more words than its audio could hold)" in capsys.readouterr().out
    assert load_json(out / "corrections.json", {}) == {} and long.strip() not in (out / "transcript.txt").read_text(encoding="utf-8")

    # one let in before this was checked: the transcript has it until it's written again, with no AI
    save_json(out / "corrections.json", {"1:1": {"text": long, "was": "انا هعمل الريجيت شيك"}})
    data = json.loads((out / "transcript.json").read_text(encoding="utf-8"))
    next(s for s in data["segments"] if s["chunk_id"] == 1 and s["track_index"] == 1)["text"] = long
    (out / "transcript.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    segments = list(load_done(out / "segments.jsonl").values())
    assert needs_rewriting(segments, out) == 1 and rewrite_overlong(out, dry_run=True) == 1
    assert rewrite_overlong(out, dry_run=False) == 1 and rewrite_overlong(out, dry_run=False) == 0
    assert "الريجيت" in (out / "transcript.txt").read_text(encoding="utf-8")
    # people do say a thing over and over: that alone isn't a reason
    from craig_transcriber.transcription.outputs import turned_away
    assert turned_away({"text": "يا رب يا رب يا رب يا رب يا رب", "was": "يا رب"}, Segment("Kael", 0.0, 4.0, "يا رب")) == ""


def test_a_clip_that_comes_in_later_is_corrected_with_the_lines_around_it(tmp_path, monkeypatch, capsys):
    out = transcript(tmp_path)
    run(tmp_path, monkeypatch, Gemini([[{"id": 1, "text": "انا هعمل religion check"}], []]))
    progress = load_json(out / "llm_progress.json", {})
    # corrected before the lines were kept track of: marked as they are when more come in
    save_json(out / "llm_progress.json", {k: v for k, v in progress.items() if k != "lines"})
    assert correct.windows_left(out) == 0
    correct.mark_windows(out)
    late = Segment("Kael", 16.0, 19.0, "نروح للقلعه بكره الصبح بدري", "ar", 1, 77)
    with (out / "segments.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(asdict(late), ensure_ascii=False) + "\n")
    assert correct.windows_left(out) == 1
    gemini = Gemini([[{"id": n, "text": "نروح القلعة بكرة"} for n in (1, 2, 3)]])
    run(tmp_path, monkeypatch, gemini)
    assert len(gemini.sent) == 1 and "1 new lines" in capsys.readouterr().out
    fixes = load_json(out / "corrections.json", {})
    assert fixes["1:1"]["text"] == "انا هعمل religion check"            # sent for what the talk is about, not changed
    assert [k for k, v in fixes.items() if v["text"] == "نروح القلعة بكرة"] == ["1:77"]
    assert correct.windows_left(out) == 0


def test_the_model_that_really_answered_is_kept_and_said(tmp_path, monkeypatch, capsys):
    from craig_transcriber.llm.gemini import swapped
    assert swapped("gemini-2.5-flash", "gemini-3.5-flash-lite") and not swapped("gemini-3.8-flash", "gemini-3.8-flash-001")
    assert not swapped("gemini-flash-latest", "gemini-3.8-flash") and not swapped("gemini-3.8-flash", "")
    out = transcript(tmp_path)
    gemini = Gemini([[], []])
    plain = gemini.generate_content
    gemini.generate_content = lambda **k: SimpleNamespace(**vars(plain(**k)), model_version="gemini-3.5-flash-lite")
    run(tmp_path, monkeypatch, gemini, "--model", "gemini-2.5-flash")
    said = capsys.readouterr().out
    assert said.count("gemini-3.5-flash-lite answered, not gemini-2.5-flash") == 1          # once, not every window
    assert load_json(out / "llm_progress.json", {})["answered"] == {"0": "gemini-3.5-flash-lite", "1": "gemini-3.5-flash-lite"}


class Refused(Exception):
    code = 400


def test_a_redo_keeps_the_old_corrections_until_it_is_done(tmp_path, monkeypatch):
    out = transcript(tmp_path)
    run(tmp_path, monkeypatch, Gemini([[{"id": 1, "text": "انا هعمل religion check"}], []]))
    before = {f: (out / f).read_bytes() for f in ("corrections.json", "llm_progress.json")}

    # a preview changes nothing
    run(tmp_path, monkeypatch, Gemini([]), "--redo", "--dry-run")
    assert {f: (out / f).read_bytes() for f in before} == before

    # a redo stopped before its first answer: the old corrections still load
    run(tmp_path, monkeypatch, Gemini([Refused("bad request")]), "--redo")
    assert {f: (out / f).read_bytes() for f in before} == before
    assert "religion check" in (out / "transcript.txt").read_text(encoding="utf-8")
    assert correct.windows_left(out) == 2                      # the redo's windows, not the old run's

    # carried on without --redo: the redo goes on, and its set takes the old one's place when it's done
    run(tmp_path, monkeypatch, Gemini([[{"id": 1, "text": "انا هعمل ريليجن تشيك"}], []]))
    assert load_json(out / "corrections.json", {})["1:1"]["text"] == "انا هعمل ريليجن تشيك"
    assert load_json(out / "llm_progress.json", {})["done"] == [0, 1]
    assert not list(out.glob("*.redo")) and correct.windows_left(out) == 0
