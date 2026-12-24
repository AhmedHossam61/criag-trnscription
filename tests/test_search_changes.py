"""What makes the search find the right lines: how sessions are cut, what the reranker reads, words joined in Arabic,
which questions lean on the last one, and what is embedded again when."""

import json
from datetime import datetime, timezone

import pytest

from craig_transcriber.llm import keys
from craig_transcriber.rag import glossary
from craig_transcriber.rag.chunking import chunk_transcript
from craig_transcriber.rag.config import ChunkingConfig
from craig_transcriber.rag.documents import Section, SourceFile
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.followup import leans, resolve
from craig_transcriber.rag.keyword import tokenize
from craig_transcriber.sessions import set_session_number

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def cut(lines, tmp_path, **settings):
    src = SourceFile("data/transcripts/A/transcript.json", tmp_path / "transcript.json", "transcript", "Session 1")
    sections = [Section(text, location=f"00:00:{int(at):02d}", start_s=at, end_s=at + 1, speaker=who) for at, who, text in lines]
    return chunk_transcript(src, sections, ChunkingConfig(**settings))


# -- how a session is cut -------------------------------------------------------

def test_a_passage_can_start_with_the_last_lines_of_the_one_before(tmp_path):
    lines = [(i, "Kael", f"word{i} " * 10) for i in range(10)]
    passages = cut(lines, tmp_path, transcript_words=40, transcript_overlap_lines=2)
    for one, two in zip(passages, passages[1:]):
        assert two.text.splitlines()[0] in one.text and two.start_s < one.end_s
    assert all(any(f"word{i} " in p.text for p in passages) for i in range(10))
    assert len(cut(lines, tmp_path, transcript_words=40)) == 3                                   # none unless asked: 4, 4, 2


def test_nothing_is_said_again_across_a_long_silence_nor_a_long_line(tmp_path):
    far = cut([(0, "Kael", "before the break"), (1, "Arnok", "ok"), (900, "Kael", "after it")], tmp_path,
              transcript_overlap_lines=2)
    assert [p.text.count("\n") for p in far] == [1, 0]
    long = cut([(0, "Kael", "a b c"), (1, "Arnok", "x " * 60), (2, "Kael", "a question"), (3, "DM", "y " * 50)],
               tmp_path, transcript_words=60, transcript_overlap_lines=2)
    assert all(len(p.text.split()) <= 66 for p in long)          # the line of 60 words isn't carried on


def test_one_line_longer_than_a_passage_is_cut_with_its_time(tmp_path):
    passages = cut([(10, "DM", " ".join(f"w{i}" for i in range(500)))], tmp_path, transcript_words=200)
    assert len(passages) == 3 and all(len(p.text.split()) <= 202 for p in passages)
    assert passages[0].start_s == 10 and 10 < passages[1].start_s < passages[2].start_s < 11
    assert passages[2].text.endswith("w499")


def test_the_reranker_reads_a_transcript_without_its_clocks(tmp_path):
    p = cut([(5, "Kael", "I open the door")], tmp_path)[0]
    assert "[00:00:05] Kael: I open" in p.embed_text() and p.rerank_text().endswith("\nKael: I open the door")


# -- words ----------------------------------------------------------------------

def test_words_joined_in_arabic_are_found_apart():
    assert tokenize("القلعة") == tokenize("قلعة")
    assert tokenize("الcast بالspell") == ["cast", "spell"] == tokenize("cast spells")
    assert tokenize("الم") == ["الم"]                             # too short to be "the" and a word


# -- questions that lean on the last one ------------------------------------------

NAMES = ("kael", "arnok", "regulus", "klifra", "كايل")


def known(text):
    return min((text.lower().find(n) for n in NAMES if n in text.lower()), default=None)


@pytest.mark.parametrize("question", [
    "What about him?", "why?", "And Kael?", "What did he give Kael?", "Where does she live?", "How much did it cost?",
    "tell me more", "What happened there?", "طب وليه؟", "وايه رأيه في كايل؟", "ده حصل امتى؟", "هو فين دلوقتي؟", "كمل"])
def test_leans_on_the_last_question(question):
    assert leans(question, known)


@pytest.mark.parametrize("question", [
    "What does Kael think of him?", "Is it possible to jump twice in one turn?", "Is there a shop in Klifra?",
    "What did the smith find in his shop?", "When a creature is grappled, can it still attack?", "Who is Regulus?",
    "مين هو Regulus؟", "هو احنا رحنا فين؟", "ايه هي قواعد الـ grapple؟", "كايل اشترى كام ورقة وبكام؟"])
def test_stands_alone(question):
    assert not leans(question, known)


def test_a_second_follow_up_goes_back_to_the_question_both_lean_on():
    said = [{"role": "user", "content": "Who is Regulus?"}, {"role": "assistant", "content": "A guard [1]."},
            {"role": "user", "content": "Where does he live?"}, {"role": "assistant", "content": "In Klifra [1]."}]
    assert resolve("and why?", said, known) == ("Who is Regulus? and why?", True)
    assert resolve("Who is Arnok?", said, known) == ("Who is Arnok?", False)
    assert resolve("and why?", [], known) == ("and why?", False)


# -- several searches at once -----------------------------------------------------

def test_several_searches_at_once_find_what_each_finds_alone(archive):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    asked = ["What do the guardians protect?", "How long is a long rest?", "Who checks the altar?"]
    for scope in ("story", "rules", None):
        r = engine.retriever()
        engine.embedder.calls = 0
        together = r.search_many(asked, 3, scope)
        assert engine.embedder.calls == 1                          # embedded in one go
        assert [[h.passage.id for h in hits] for hits in together] == \
            [[h.passage.id for h in r.search(q, 3, scope=scope)] for q in asked]


def test_the_planner_reads_the_question_it_leans_on(archive):
    llm = FakeLLM(plan=["cult"])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    list(engine.ask("and why?", history=[{"role": "user", "content": "What does the cult want?"}], mode="multi"))
    assert "What does the cult want?" in llm.prompts[0][1]


# -- what is embedded again ---------------------------------------------------------

def test_a_new_title_or_cut_is_embedded_by_a_full_re_index_only(archive):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    set_session_number(archive.root / "data" / "transcripts" / "ABC123", 7)
    archive.chunking.transcript_overlap_lines = 1
    engine.embedder.texts_encoded = 0
    engine.reindex(progress=lambda _: None)                        # a change on the site: named, not embedded
    assert engine.embedder.texts_encoded == 0
    session = lambda: next(p for p in engine.index.passages if p.kind == "transcript")   # noqa: E731
    assert session().title.startswith("Session 7")

    report = engine.reindex(full=True, progress=lambda _: None)    # `scribe rag ingest`: that file, no other
    assert report.updated == ["data/transcripts/ABC123/transcript.json"] and not report.rebuilt
    engine.embedder.texts_encoded = 0
    assert engine.reindex(full=True, progress=lambda _: None).updated == [] and engine.embedder.texts_encoded == 0


# -- the glossary, and the day Gemini's calls start again -------------------------------

def test_a_long_glossary_is_cut_between_lines_and_says_so(monkeypatch):
    raw = "## Campaign names\nKlifra, a city\nRegulus, a guard\n\n## Egyptian expressions that get misheard\nيا عم\n"
    whole = glossary.parse_glossary(raw)
    assert whole.left_out == 0 and "Klifra" in whole.text and "يا عم" not in whole.text and "expressions" not in whole.text
    monkeypatch.setattr(glossary, "MAX_CHARS", 40)
    part = glossary.parse_glossary(raw)
    assert part.text == "## Campaign names\nKlifra, a city" and part.left_out == 1
    assert set(part.names) == {"Klifra", "Regulus"}                 # the names still count everywhere else


@pytest.mark.parametrize("utc, there", [
    ("2026-01-15 07:59", "2026-01-14 23:59"), ("2026-07-01 07:00", "2026-07-01 00:00"),
    ("2026-03-08 09:59", "2026-03-08 01:59"), ("2026-03-08 10:00", "2026-03-08 03:00"),
    ("2026-11-01 08:59", "2026-11-01 01:59"), ("2026-11-01 09:00", "2026-11-01 01:00")])
def test_the_time_in_california(utc, there):
    now = datetime.strptime(utc, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    assert keys.pacific(now).strftime("%Y-%m-%d %H:%M") == there


def test_the_search_questions_can_be_read():
    from craig_transcriber.paths import CONFIG_DIR
    lines = (CONFIG_DIR / "search_questions.jsonl").read_text(encoding="utf-8").splitlines()
    asked = [json.loads(x) for x in lines if x.strip() and not x.startswith("//")]
    assert len(asked) >= 40 and all(q["q"] and all("says" in p or p["from"] < p["to"] for p in q["in"]) for q in asked)


def test_the_answer_is_written_with_the_lines_around_each_passage(archive):
    folder = archive.root / "data" / "transcripts" / "ABC123"
    lines = [("Kael", "who holds the key"), ("DM", "the smith of Klifra holds it"), ("Arnok", "we rest"), ("Kael", "long rest")]
    (folder / "transcript.json").write_text(json.dumps({"segments": [
        {"speaker": who, "start_s": 100.0 * i, "end_s": 100.0 * i + 1, "text": text} for i, (who, text) in enumerate(lines)]}),
        encoding="utf-8")
    archive.chunking.transcript_window_s, archive.retrieval.final_k = 60, 1
    llm = FakeLLM()
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    events = list(engine.ask("the smith of Klifra holds", mode="single"))
    shown = next(e for e in events if e["type"] == "sources")["sources"]
    assert [s["text"] for s in shown] == ["[00:01:40] DM: the smith of Klifra holds it"]      # the page shows the passage
    asked = llm.prompts[-1][1]
    assert "Kael: who holds the key\n[00:01:40] DM: the smith" in asked and "Arnok: we rest\n[00:05:00] Kael: long" not in asked
