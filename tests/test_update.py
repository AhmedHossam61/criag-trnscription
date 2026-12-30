"""`scribe update`: every step after a session, in order, each doing only what's new."""

import json
import shutil
import zipfile

import pytest

from craig_transcriber.cli import correct as correct_cli
from craig_transcriber.cli import craig as craig_cli
from craig_transcriber.cli import knowledge as knowledge_cli
from craig_transcriber.cli import levels as levels_cli
from craig_transcriber.cli import npcs as npcs_cli
from craig_transcriber.cli import places as places_cli
from craig_transcriber.cli import rag as rag_cli
from craig_transcriber.cli import details as details_cli
from craig_transcriber.cli import recaps as recaps_cli
from craig_transcriber.cli import rules as rules_cli
from craig_transcriber.cli import stories as stories_cli
from craig_transcriber.cli import update as update_cli
from craig_transcriber.llm.base import BUSY_EXIT


@pytest.fixture
def steps(archive, monkeypatch):
    """The other commands, recorded instead of run; ABC123 is a Craig session with its zip, NEW1 a new zip."""
    root = archive.root
    (root / "data" / "transcripts" / "ABC123" / "segments.jsonl").write_text("", encoding="utf-8")
    recordings = root / "data" / "recordings"
    recordings.mkdir(parents=True)
    for name in ("craig-ABC123-key.sesx.zip", "craig-NEW1-key.sesx.zip", "notes.zip"):
        (recordings / name).write_bytes(b"zip")
    calls, left = [], {"ABC123": 1, "NEW1": 3}

    def recorder(name, then=None):
        def main(argv):
            calls.append((name, list(argv)))
            if then:
                then(argv)
        return main

    def transcribe(argv):                        # what scribe craig leaves behind
        out = root / "data" / "transcripts" / "NEW1"
        out.mkdir()
        shutil.copy(root / "data" / "transcripts" / "ABC123" / "transcript.json", out / "transcript.json")
        (out / "segments.jsonl").write_text("", encoding="utf-8")

    def correct(argv):                           # ABC123 finishes; NEW1 runs out of quota
        if "--dry-run" not in argv and argv[1].endswith("ABC123"):
            left["ABC123"] = 0

    monkeypatch.setattr(update_cli, "load_config", lambda _path: archive)
    monkeypatch.setattr(update_cli, "server_running", lambda _config: False)
    monkeypatch.setattr(craig_cli, "main", recorder("craig", transcribe))
    monkeypatch.setattr(correct_cli, "main", recorder("correct", correct))
    monkeypatch.setattr(correct_cli, "windows_left", lambda d: left[d.name])
    for module, name in ((rules_cli, "rules"), (npcs_cli, "npcs"), (places_cli, "places"),
                         (recaps_cli, "recaps"), (details_cli, "details"), (stories_cli, "stories"), (levels_cli, "levels"),
                         (knowledge_cli, "knowledge"), (rag_cli, "rag")):
        monkeypatch.setattr(module, "main", recorder(name))
    return calls


def run(*argv):
    with pytest.raises(SystemExit) as stopped:
        update_cli.main(list(argv))
    return stopped.value.code


def test_a_dry_run_runs_nothing(steps, capsys):
    assert run("--dry-run") == 0
    out = capsys.readouterr().out
    assert "craig-NEW1-key.sesx.zip" in out and "After transcribing: NEW1." in out
    assert [name for name, _ in steps] == ["correct", "rules", "npcs", "places", "recaps", "stories", "levels", "knowledge", "details"]   # no craig, no index
    assert all("--dry-run" in argv for _, argv in steps)
    correct = dict(steps)["correct"]
    assert correct[:4] == ["-o", str(update_cli.Path(correct[1])), "--audio", correct[3]]
    assert correct[1].endswith("ABC123") and correct[3].endswith("craig-ABC123-key.sesx.zip")


def test_everything_in_order_holding_back_what_isnt_corrected(steps, capsys):
    assert run("--session", "20") == 0
    out = capsys.readouterr().out
    names = [name for name, _ in steps]
    assert names == ["craig", "correct", "correct", "rules", "npcs", "places", "recaps", "stories", "levels", "knowledge", "details", "rag"]
    craig = steps[0][1]
    assert craig[0].endswith("craig-NEW1-key.sesx.zip") and craig[1:3] == ["-o", craig[2]] and craig[-2:] == ["--session", "20"]
    assert {argv[1].rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for name, argv in steps if name == "correct"} == {"ABC123", "NEW1"}
    # NEW1's correction stopped on the quota: the finders read ABC123 only, and leave NEW1 for the next run
    rules = dict(steps)["rules"]
    assert rules[-4:] == ["extract", "--no-index", "--session", "ABC123"] and "--dry-run" not in rules
    assert dict(steps)["places"][-4:] == ["find", "--no-index", "--session", "ABC123"]
    assert dict(steps)["recaps"][-3:] == ["write", "--session", "ABC123"]
    assert dict(steps)["knowledge"][-3:] == ["read", "--hold", "NEW1"]
    assert dict(steps)["rag"][-1] == "ingest"
    assert "Not finished: NEW1" in out and "Still to do: correcting NEW1 (3 windows)" in out


def test_a_session_with_clips_that_failed_waits_and_they_are_tried_again(steps, archive, capsys, monkeypatch):
    folder = archive.root / "data" / "transcripts" / "ABC123"
    (archive.root / "data" / "recordings" / "craig-NEW1-key.sesx.zip").unlink()
    failed = {"1:4": {"speaker": "Kael", "start_s": 40.0, "end_s": 44.0, "tries": 1}}
    (folder / "failed.json").write_text(json.dumps(failed), encoding="utf-8")
    (folder / "recording.json").write_text(json.dumps({"Recording": "ABC123", "Min gap s": "0.6", "Session": "20"}), encoding="utf-8")
    # the second recording of the same evening is whole; its session isn't
    other = folder.parent / "DEF456"
    shutil.copytree(folder, other, ignore=shutil.ignore_patterns("failed.json", "segments.jsonl"))
    (other / "recording.json").write_text(json.dumps({"Recording": "DEF456", "Session": "20"}), encoding="utf-8")
    monkeypatch.setattr(craig_cli, "main", lambda argv: steps.append(("craig", list(argv))))
    assert run() == 0
    out = capsys.readouterr().out
    craig = steps[0][1]
    assert craig[0].endswith("craig-ABC123-key.sesx.zip") and craig[-2:] == ["--min-gap", "0.6"]
    assert "Clips still failing: ABC123" in out and "1 clip of ABC123 that failed to transcribe" in out
    assert dict(steps)["rules"][-2:] == ["--session", "DEF456"]
    assert "recaps" not in dict(steps) and "nothing to recap yet" in out       # half a session has no recap

    steps.clear()
    failed["1:4"]["tries"] = 3                                                   # given up: nothing waits for it
    (folder / "failed.json").write_text(json.dumps(failed), encoding="utf-8")
    assert run() == 0 and [name for name, _ in steps][:2] == ["rules", "npcs"] and "--session" not in dict(steps)["rules"]


def test_a_phone_recording_is_corrected_when_its_file_is_found(steps, archive, capsys, monkeypatch):
    folder = archive.root / "data" / "transcripts" / "phone-game"
    folder.mkdir()
    audio = archive.root / "game.m4a"
    audio.write_bytes(b"sound")
    line = {"speaker": "SPEAKER_00", "start_s": 1.0, "end_s": 3.0, "text": "يلا بينا", "language": "ar", "track_index": 0, "chunk_id": 1}
    (folder / "segments.jsonl").write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / "diarization.json").write_text(json.dumps({"diarizer": "basic", "limit_s": None, "turns": []}), encoding="utf-8")
    (folder / "recording.json").write_text(json.dumps({"Source": "game.m4a", "Size bytes": "5"}), encoding="utf-8")
    (folder / "audio.json").write_text(json.dumps({"path": str(audio)}), encoding="utf-8")
    left = {"ABC123": 0, "NEW1": 0, "phone-game": 1}
    monkeypatch.setattr(correct_cli, "windows_left", lambda d: left[d.name])
    run("--skip", "transcribe")
    corrected = [argv for name, argv in steps if name == "correct"]
    assert [a[:4] for a in corrected] == [["-o", str(folder), "--audio", str(audio)]]
    audio.unlink()                                                               # moved away: it says how
    steps.clear()
    capsys.readouterr()
    run("--skip", "transcribe")
    assert not [1 for name, _ in steps if name == "correct"] and "--audio THE_RECORDING" in capsys.readouterr().out


def test_skipping_steps_and_asking_for_the_wrong_thing(steps, archive, capsys):
    assert run("--skip", "transcribe,correct", "--skip", "stories") == 0
    assert [name for name, _ in steps] == ["rules", "npcs", "places", "recaps", "levels", "knowledge", "details", "rag"]
    assert "--session" not in dict(steps)["rules"]                           # nothing held back
    assert "Still to do: finding the rules" in capsys.readouterr().out       # the recorders found nothing

    assert "no step called" in run("--skip", "lunch")
    assert "scribe phone first" in run(str(archive.root / "session.m4a"))
    (archive.root / "data" / "recordings" / "craig-NEW2-key.sesx.zip").write_bytes(b"zip")
    assert "there are 2" in run("--session", "21")                           # which one would be 21?


def craig_zip(path, recording: str) -> None:
    """A zip as Craig makes it: info.txt says which recording it is."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Extract before opening!.txt", "")
        z.writestr("info.txt", f"Recording {recording}\n\nGuild:\t\tVAKT (1)\n")


def test_craig_zips_named_by_their_key_alone_are_found(steps, archive, capsys):
    recordings = archive.root / "data" / "recordings"
    (recordings / "craig-NEW1-key.sesx.zip").unlink()
    craig_zip(recordings / "ys2wgC9BT_cMXYJtx-79Qf.sesx.zip", "NEW1")
    craig_zip(recordings / "holiday pictures.zip", "")                       # no recording inside: left alone
    assert update_cli.craig_id(recordings / "ys2wgC9BT_cMXYJtx-79Qf.sesx.zip") == "NEW1"
    assert run("--dry-run") == 0
    out = capsys.readouterr().out
    assert "ys2wgC9BT_cMXYJtx-79Qf.sesx.zip" in out and "After transcribing: NEW1." in out and "holiday" not in out


def test_one_session_in_two_recordings_is_numbered_in_one_go(steps, archive, monkeypatch, capsys):
    recordings = archive.root / "data" / "recordings"
    parts = [recordings / "ys2w.sesx.zip", recordings / "iSI3.sesx.zip"]
    for path, recording in zip(parts, ("PARTone", "PARTtwo")):
        craig_zip(path, recording)
    monkeypatch.setattr(craig_cli, "main", lambda argv: steps.append(("craig", list(argv))))
    assert "there are 3" in run("--session", "21")                           # not said which ones
    run(*map(str, parts), "--session", "21", "--skip", ",".join(s for s in update_cli.STEPS if s != "transcribe"))
    numbers = {argv[2].replace("\\", "/").rsplit("/", 1)[-1]: argv[3:] for name, argv in steps if name == "craig"}
    assert numbers == {"NEW1": [], "PARTone": ["--session", "21"], "PARTtwo": ["--session", "21"]}
    assert "is none" in run(str(recordings / "craig-ABC123-key.sesx.zip"), "--session", "21")   # transcribed already


def test_a_busy_google_stops_the_readings_but_not_the_rest(steps, monkeypatch, capsys):
    import sys
    ran = []

    def busy(argv):
        ran.append(argv)
        sys.exit(BUSY_EXIT)
    monkeypatch.setattr(levels_cli, "main", busy)
    assert run("--skip", "transcribe,correct") == 1
    names = [name for name, _ in steps]
    assert len(ran) == 1 and "stories" in names and "knowledge" not in names and "details" not in names and names[-1] == "rag"
    out = capsys.readouterr().out
    assert "Google was too busy" in out and "Not tried: read the new session for the knowledge page; read the sessions in detail" in out

    steps.clear()
    monkeypatch.setattr(levels_cli, "main", lambda argv: sys.exit(1))        # another error: the rest go on
    run("--skip", "transcribe,correct")
    assert "details" in [name for name, _ in steps]
