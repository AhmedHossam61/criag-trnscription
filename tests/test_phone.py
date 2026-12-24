"""`scribe phone`: names given by hand stay, and a trial of the first minutes isn't taken for the whole recording."""

import json

import pytest

from craig_transcriber.cli import phone as phone_cli
from craig_transcriber.correction.corrector import speaker_names
from craig_transcriber.transcription.phone import check_source, choose_names, display_names, set_trial_aside

LINE = {"speaker": "SPEAKER_01", "start_s": 1.0, "end_s": 3.0, "text": "يلا بينا على القلعة", "language": "ar",
        "track_index": 0, "chunk_id": 1}


def folder(tmp_path, limit="absent", **info):
    out = tmp_path / "phone-game"
    out.mkdir()
    (out / "segments.jsonl").write_text(json.dumps(LINE, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "speakers.json").write_text(json.dumps({"SPEAKER_00": {"name": "Arnok"}, "SPEAKER_01": {"name": None}}), encoding="utf-8")
    (out / "diarization.json").write_text(json.dumps({"diarizer": "basic", "turns": []} | ({} if limit == "absent" else {"limit_s": limit})),
                                          encoding="utf-8")
    (out / "recording.json").write_text(json.dumps({"Source": "game.m4a", "Size bytes": "5", "Min gap s": "0.6"} | info), encoding="utf-8")
    return out


def test_names_given_by_hand_stay_for_the_next_command(tmp_path):
    out = folder(tmp_path)
    names = tmp_path / "names.txt"
    names.write_text("SPEAKER_01 = Vaelor\nArnok = Seif's Arnok\n", encoding="utf-8")
    phone_cli.main(["--rewrite-outputs", "-o", str(out), "--speaker-map", str(names)])
    assert "Vaelor:" in (out / "transcript.txt").read_text(encoding="utf-8")
    # scribe correct writes the transcript with no --speaker-map: once it put "Speaker 2" back
    assert speaker_names(out) == {"SPEAKER_00": "Seif's Arnok", "SPEAKER_01": "Vaelor"}
    phone_cli.main(["--rewrite-outputs", "-o", str(out)])
    assert "Vaelor:" in (out / "transcript.txt").read_text(encoding="utf-8")
    # transcribing again matches the voices anew: the names given stay; another map changes them
    saved = json.loads((out / "speakers.json").read_text(encoding="utf-8"))
    again = choose_names({"SPEAKER_00": {"name": "Kael"}, "SPEAKER_01": {"name": "Kael"}}, None, saved)
    assert display_names(again, None) == {"SPEAKER_00": "Seif's Arnok", "SPEAKER_01": "Vaelor"}
    assert display_names(choose_names(again, {"speaker_01": "Thalion"}), None)["SPEAKER_01"] == "Thalion"


def test_a_trial_isnt_taken_for_the_whole_recording(tmp_path):
    out = folder(tmp_path, limit=300.0)
    assert set_trial_aside(out, 300.0) is None and (out / "segments.jsonl").exists()     # the same trial goes on
    aside = set_trial_aside(out, None)                                                   # the whole recording now
    assert aside.name == "trial-300s" and (aside / "segments.jsonl").is_file() and (aside / "diarization.json").is_file()
    assert not (out / "segments.jsonl").exists() and (out / "recording.json").is_file()
    assert set_trial_aside(out, None) is None                                            # nothing there yet


def test_an_older_trial_is_known_by_its_details_and_a_whole_one_isnt_replaced(tmp_path):
    out = folder(tmp_path, **{"Limit s": "600"})
    assert set_trial_aside(out, None).name == "trial-600s"
    info = {"Source": "game.m4a", "Size bytes": "5", "Min gap s": "0.6"}
    check_source(out, info)
    assert "Limit s" not in json.loads((out / "recording.json").read_text(encoding="utf-8"))   # not a trial any more
    (out / "diarization.json").write_text(json.dumps({"diarizer": "basic", "limit_s": None, "turns": []}), encoding="utf-8")
    with pytest.raises(SystemExit, match="holds the whole recording"):
        set_trial_aside(out, 60.0)
    with pytest.raises(SystemExit, match="Source"):
        check_source(out, info | {"Source": "other.m4a"})
