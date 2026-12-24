"""The transcription pieces that need no audio or GPU: filters, chunk keys, speaker maps."""

import json
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np

from craig_transcriber.transcription.backends import Backend, QwenCleoBackend
from craig_transcriber.transcription.filters import drop_stock_phrases, has_ngram_loop, screen
from craig_transcriber.transcription.language import label_script
from craig_transcriber.transcription.models import Chunk, Segment
from craig_transcriber.transcription.outputs import fmt_timestamp
from craig_transcriber.transcription.pipeline import failed_clips, load_done, make_batches, run_batches
from craig_transcriber.transcription.speakers import is_skipped, load_speaker_map, map_speaker


def chunk(seconds=5.0):
    return Chunk(track_index=1, speaker="Kael", chunk_id=3, start_s=0.0, end_s=seconds)


class Says(Backend):
    """A stand-in model: every chunk says the same Arabic line."""
    def transcribe_batch(self, audio, max_new_tokens):
        return [("نتحرك للقلعة الصبح", "ar")] * len(audio)


def test_a_line_cut_off_by_a_crash_is_kept_aside_and_each_chunk_lands_once(tmp_path):
    jsonl = tmp_path / "segments.jsonl"
    chunks = [Chunk(track_index=1, speaker="Kael", chunk_id=i, start_s=i * 10.0, end_s=i * 10.0 + 5) for i in range(4)]
    silence = lambda batch: [np.zeros(16000, dtype=np.float32)] * len(batch)  # noqa: E731

    def resume():
        done = load_done(jsonl)
        todo = [c for c in chunks if c.key not in done]
        if todo:
            run_batches(Says(), [todo[:2]], silence, jsonl, [])

    run_batches(Says(), [chunks[:2]], silence, jsonl, [])
    # a hard kill while writing chunk 2's line, halfway through an Arabic letter
    line = json.dumps(asdict(Segment(speaker="Kael", start_s=20.0, end_s=25.0, text="نتحرك", track_index=1, chunk_id=2)),
                      ensure_ascii=False).encode("utf-8")
    cut = line.index("ن".encode("utf-8")) + 1
    jsonl.write_bytes(jsonl.read_bytes() + line[:cut])
    resume()
    resume()
    ids = [json.loads(x)["chunk_id"] for x in jsonl.read_text(encoding="utf-8").splitlines()]
    assert sorted(ids) == [0, 1, 2, 3]                         # each once, the cut one read again
    assert (tmp_path / "segments.jsonl.broken").read_bytes() == line[:cut] + b"\n"


def test_a_whole_last_line_missing_its_newline_gets_one(tmp_path):
    jsonl = tmp_path / "segments.jsonl"
    first = Chunk(track_index=1, speaker="Kael", chunk_id=0, start_s=0.0, end_s=5.0)
    second = Chunk(track_index=1, speaker="Kael", chunk_id=1, start_s=10.0, end_s=15.0)
    silence = lambda batch: [np.zeros(16000, dtype=np.float32)] * len(batch)  # noqa: E731
    run_batches(Says(), [[first]], silence, jsonl, [])
    jsonl.write_bytes(jsonl.read_bytes().rstrip(b"\n"))
    run_batches(Says(), [[second]], silence, jsonl, [])
    assert set(load_done(jsonl)) == {"1:0", "1:1"} and not (tmp_path / "segments.jsonl.broken").exists()


class Fails(Backend):
    """A stand-in model that can't do the clips named, whatever the batch."""
    def __init__(self, bad):
        super().__init__()
        self.bad = bad

    def transcribe_batch(self, audio, max_new_tokens):
        if any(int(a[0]) in self.bad for a in audio):
            raise RuntimeError("CUDA out of memory")
        return [("نتحرك للقلعة الصبح", "ar")] * len(audio)


def test_a_clip_that_fails_is_listed_tried_again_and_given_up_after_three_runs(tmp_path):
    jsonl = tmp_path / "segments.jsonl"
    chunks = [Chunk(track_index=1, speaker="Kael", chunk_id=i, start_s=i * 10.0, end_s=i * 10.0 + 5) for i in range(4)]
    audio = lambda batch: [np.full(16000, c.chunk_id, dtype=np.float32) for c in batch]  # noqa: E731

    def again(bad):
        todo = [c for c in chunks if c.key not in load_done(jsonl)]
        return run_batches(Fails(bad), [todo], audio, jsonl, [])

    assert again({1, 2}) == 2
    assert {k: v["tries"] for k, v in failed_clips(tmp_path).items()} == {"1:1": 1, "1:2": 1}
    assert again({2}) == 1 and list(failed_clips(tmp_path)) == ["1:2"]          # one came through
    assert failed_clips(tmp_path)["1:2"] == {"speaker": "Kael", "start_s": 20.0, "end_s": 25.0, "tries": 2}
    again({2})
    assert failed_clips(tmp_path) == {} and (tmp_path / "failed.json").is_file()  # three runs: it holds nothing back
    again(set())
    assert not (tmp_path / "failed.json").exists() and len(load_done(jsonl)) == 4


def test_the_speech_model_is_given_the_names_when_asked(tmp_path, monkeypatch):
    from craig_transcriber.cli import craig as craig_cli
    (tmp_path / "glossary.txt").write_text(
        "## Campaign names\nHelios, a god\nthe cult -- they serve him\n## Other spellings\nHareedy / Haridy / هريدي\n", encoding="utf-8")
    monkeypatch.setattr(craig_cli, "CONFIG_DIR", tmp_path)
    args = SimpleNamespace(hotwords=None, names=None)
    assert craig_cli.hotwords_from(args) is None
    assert craig_cli.hotwords_from(SimpleNamespace(hotwords=None, names=30)) == "Hareedy, Helios"   # misheard ones first
    assert craig_cli.hotwords_from(SimpleNamespace(hotwords=None, names=1)) == "Hareedy"

    asked = []
    for hotwords, context in ((None, ""), ("Hareedy, Helios", "Hareedy, Helios")):
        backend = QwenCleoBackend(hotwords=hotwords)
        backend.model = SimpleNamespace(transcribe=lambda audio, context, language: asked.append(context) or [])
        backend.transcribe_batch([np.zeros(10, dtype=np.float32)], 50)
        assert asked[-1] == context


def test_real_repetition_is_kept_and_loops_dropped():
    # Real Egyptian conversation repeats itself; these lines were once wrongly dropped.
    assert not has_ngram_loop("لا لا لا لا مش كده")
    assert not has_ngram_loop("ريت شوال ريت شوال يعني ايه ... مش ريت شوال")
    assert has_ngram_loop("يا جماعة يا جماعة يا جماعة يا جماعة يا جماعة")
    assert has_ngram_loop(" ".join(["تمام"] * 7))


def test_screen_reasons():
    assert screen("", chunk()) == (False, "empty")
    assert screen("ترجمة نانسي قنقر", chunk())[1] == "boilerplate-hallucination"
    assert screen("انت شايف المصباح، but it doesn't seem that they have noticed you", chunk()) == (True, "")
    assert screen("كلام " * 200, chunk(1.0))[0] is False


def test_stock_phrases_need_many_speakers():
    text = "انا مش عارف ايه اللي بيحصل هنا خالص"
    segs = [Segment(speaker=s, start_s=i, end_s=i + 1, text=text) for i, s in enumerate("ABCD")]
    assert drop_stock_phrases(segs) == 4
    one_speaker = [Segment(speaker="A", start_s=i, end_s=i + 1, text=text) for i in range(5)]
    assert drop_stock_phrases(one_speaker) == 0


def test_script_labels():
    assert label_script("spell slots") == "en"
    assert label_script("يلا بينا") == "ar"
    assert label_script("انا عايز long rest دلوقتي") == "mixed"


def test_batches_are_bounded():
    chunks = [Chunk(1, "k", i, 0.0, float(d)) for i, d in enumerate([28, 27, 3, 2, 2, 1, 1, 1])]
    batches = make_batches(chunks, max_count=4, max_seconds=60)
    assert all(len(b) <= 4 and len(b) * b[0].duration_s <= 60 for b in batches)
    assert sorted(c.chunk_id for b in batches for c in b) == list(range(8))


def test_speaker_map_globs_and_skip(tmp_path):
    path = tmp_path / "map.txt"
    path.write_text("ahmedhoss61 = Kael  # comment\njockie* = SKIP\n", encoding="utf-8")
    mapping = load_speaker_map(path)
    assert map_speaker("AhmedHoss61", mapping) == "Kael"
    assert is_skipped(map_speaker("jockie_music8158", mapping))
    assert map_speaker("stranger", mapping) is None and not is_skipped(None)


def test_timestamps():
    assert fmt_timestamp(3725.5) == "01:02:05,500"
    assert fmt_timestamp(0.25, comma=False) == "00:00:00.250"


def test_hazem_moving_to_his_other_account_mid_session_is_one_thalion_on_one_timeline(tmp_path):
    # Session 20: hazemonsif (track 3) talks until 3:06, then hazemmic (track 10). Craig starts every
    # track at the recording's start, so the times are already the session's; each track counts its
    # chunks from 0, so a correction is found by track and chunk, never by who is speaking.
    import json

    from craig_transcriber.transcription.outputs import write_outputs
    from craig_transcriber.transcription.speakers import default_speaker_map

    mapping = load_speaker_map(default_speaker_map())
    assert map_speaker("hazemonsif", mapping) == map_speaker("hazemmic", mapping) == "Thalion"
    segments = [Segment("Thalion", 11188.4, 11191.0, "انا رجعت", track_index=10, chunk_id=0),
                Segment("Dungeon Master", 11165.0, 11170.0, "Thalion فين؟", track_index=2, chunk_id=40),
                Segment("Thalion", 11150.0, 11160.9, "النت فصل عندي", track_index=3, chunk_id=0),
                Segment("Thalion", 11195.0, 11197.0, "roll initiative", track_index=10, chunk_id=1)]
    (tmp_path / "corrections.json").write_text(json.dumps({"10:0": {"text": "أنا رجعت"}}), encoding="utf-8")
    write_outputs(segments, tmp_path, {})
    kept = json.loads((tmp_path / "transcript.json").read_text(encoding="utf-8"))["segments"]
    assert [(s["track_index"], s["chunk_id"]) for s in kept] == [(3, 0), (2, 40), (10, 0), (10, 1)]
    assert [s["text"] for s in kept if s["speaker"] == "Thalion"] == ["النت فصل عندي", "أنا رجعت", "roll initiative"]
    text = (tmp_path / "transcript.txt").read_text(encoding="utf-8")
    assert text.count("Thalion:") == 2 and "[03:06:28.400] Thalion:" in text   # the two accounts' lines join up
