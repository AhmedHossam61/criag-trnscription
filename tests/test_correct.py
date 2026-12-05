"""`scribe correct` without Gemini or ffmpeg: a stand-in answers, and the mixing command is only looked at."""

import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from craig_transcriber.cli import correct
from craig_transcriber.correction import corrector
from craig_transcriber.correction.corrector import AudioSource, ask_gemini, build_prompt, load_json, save_json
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
    run(tmp_path, monkeypatch, Gemini([RuntimeError("503 overloaded"), []]))
    assert load_json(out / "llm_progress.json", {})["done"] == [1] and correct.windows_left(out) == 1
    gemini = Gemini([[]])
    run(tmp_path, monkeypatch, gemini)                    # only the one left
    assert len(gemini.sent) == 1 and correct.windows_left(out) == 0
    # another window size on the same folder: refused, so the two don't mix
    with pytest.raises(SystemExit):
        run(tmp_path, monkeypatch, Gemini([]), "--window-min", "10")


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
