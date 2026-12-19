from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.glossary import add_spelling, parse_glossary

from conftest import FakeEmbedder, FakeLLM, FakeReranker

GLOSSARY = """\
# Glossary for llm_correct.py -- notes for whoever edits it.

## Players and their characters
Arnok (player abdoo_) -- often misheard as ارضك / الارض

## Campaign names
master Hareedy هريدي, the most famous trader in Danafor

## Other spellings
# the first spelling is the one to use
Hareedy / Haridy / هريدي
Abo el Wafa / أبو الوفا -- Hareedy's front desk man
Raven / Riven
"""


def test_glossary_keeps_names_and_reads_spellings():
    g = parse_glossary(GLOSSARY)
    assert "notes for whoever" not in g.text and "the first spelling" not in g.text
    assert "## Campaign names" in g.text and "master Hareedy" in g.text
    # only the spellings section counts: "misheard as ارضك / الارض" is not a set of spellings
    assert g.spellings == [["Hareedy", "Haridy", "هريدي"], ["Abo el Wafa", "أبو الوفا"], ["Raven", "Riven"]]


def test_a_question_searches_every_spelling():
    g = parse_glossary(GLOSSARY)
    assert g.expand("Who is Haridy?") == "Who is Haridy? Hareedy هريدي"
    assert g.expand("مين هريدي ده") == "مين هريدي ده Hareedy Haridy"
    assert g.expand("what did abo el wafa say") == "what did abo el wafa say أبو الوفا"
    assert g.expand("the ravenous wolves") == "the ravenous wolves"      # whole words only
    assert g.expand("What is a long rest?") == "What is a long rest?"


def test_engine_searches_and_answers_with_the_glossary(archive):
    path = archive.root / "config" / "glossary.txt"
    path.parent.mkdir()
    path.write_text(GLOSSARY, encoding="utf-8")
    archive.party.glossary = "config/glossary.txt"
    llm = FakeLLM()
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    assert engine._expand("Who is Haridy?").endswith("Hareedy هريدي")
    list(engine.ask("Who is Haridy?", mode="single"))
    system = llm.prompts[-1][0]
    assert "glossary of campaign names" in system and "master Hareedy" in system

    path.unlink()                                   # no glossary: nothing breaks, nothing is added
    assert engine._expand("Who is Haridy?") == "Who is Haridy?"
    list(engine.ask("Who is Haridy?", mode="single"))
    assert "glossary of campaign names" not in llm.prompts[-1][0]


CAMPAIGN = """\
## Players and their characters
Arnok (player abdoo_) -- often misheard as ارضك

## Campaign names (NPCs, places, factions, items)
The Nameless Beyond -- misheard as "The Nihilist Beyond" / "The Nemesis Beyond"
Elena the bartender from the cruiser bar
the old man Jenkins, the party met him during their first journey
his sons, Aurelias and Malachar
master Hareedy هريدي, the most famous trader in Danafor
Edgar and Otto, both are some of Hareedy's employees
Valthoraak, the BBEG (probably)
Placcido (the Archmage of the veiled horizon)

## Game terms the players say in English
religion check

## Other spellings
Dharak / Dahrak
"""


def test_glossary_knows_the_campaigns_names():
    g = parse_glossary(CAMPAIGN)
    # the name each line starts with; not the players (config/party.toml has them), nor game terms
    assert list(g.names) == ["The Nameless Beyond", "Elena", "the old man Jenkins", "Aurelias", "Malachar",
                             "master Hareedy", "Edgar", "Otto", "Valthoraak", "Placcido", "Dharak"]
    assert g.names["Valthoraak"] == "Valthoraak, the BBEG (probably)"
    assert ["The Nameless Beyond", "The Nihilist Beyond", "The Nemesis Beyond"] in g.spellings


def test_a_name_is_said_as_the_table_says_it():
    g = parse_glossary("""\
## Players and their characters
Kael (player ahmedhoss61) -- sounds like "Kyle"

## Campaign names
Valthoraak, the BBEG -- sounds like "Val thor awk"
Ronald Raddish the Third -- said "Ronald Radish the Third"
Chrono'vael, the guardian of the shard -- misheard as "Chronovale"; sounds like "Krono vale"

## Other spellings
Valthoraak / Falorak
""")
    assert g.sounds == {"Kael": "Kyle", "Valthoraak": "Val thor awk", "Chrono'vael": "Krono vale",
                        "Chronovale": "Krono vale", "Falorak": "Val thor awk"}       # every spelling sounds the same
    assert ["Chrono'vael", "Chronovale"] in g.spellings                              # how it sounds isn't a spelling
    assert g.spoken("Valthoraak's tower, KAEL! Falorak and Kaelith, Chrono'vael.") == (
        "Val thor awk's tower, Kyle! Val thor awk and Kaelith, Krono vale.")
    assert parse_glossary("## Campaign names\nValthoraak\n").spoken("Valthoraak") == "Valthoraak"


def test_a_misheard_name_is_written_down_in_other_spellings(tmp_path):
    path = tmp_path / "glossary.txt"
    path.write_bytes(CAMPAIGN.replace("\n", "\r\n").encode("utf-8"))
    add_spelling(path, "Dharak", "Darak")
    add_spelling(path, "Valthoraak", "Falorak")
    raw = path.read_bytes().decode("utf-8")
    assert raw.endswith("Dharak / Dahrak / Darak\r\nValthoraak / Falorak\r\n") and "\n" not in raw.replace("\r\n", "")
    assert ["Valthoraak", "Falorak"] in parse_glossary(raw).spellings

    bare = tmp_path / "bare.txt"
    bare.write_text("## Campaign names\nValthoraak, the BBEG\n", encoding="utf-8")
    add_spelling(bare, "Valthoraak", "Falorak")
    assert parse_glossary(bare.read_text(encoding="utf-8")).spellings == [["Valthoraak", "Falorak"]]


def test_name_accuracy_counts_what_the_correction_mended_and_broke():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("name_accuracy", Path(__file__).parents[1] / "scripts" / "name_accuracy.py")
    na = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(na)
    from craig_transcriber.rag.glossary import parse_glossary
    glossary = parse_glossary("## Other spellings\nValthoraak / Falorak / فالوراك\nKlifra / Klifrah\n")
    rows = [
        {"session": "S20", "key": "2:7", "speaker": "Dungeon Master", "raw": "you reach Falorak's gate",
         "corrected": "you reach Valthoraak's gate", "checked": "you reach Valthoraak's gate", "checked_speaker": ""},
        {"session": "S20", "key": "3:1", "speaker": "Kael", "raw": "we go back to Klifra",
         "corrected": "we go back to Klifrah", "checked": "we go back to Klifra", "checked_speaker": "Arnok"},
        {"session": "S20", "key": "3:2", "speaker": "Kael", "raw": "يلا", "corrected": "يلا Valthoraak", "checked": "يلا",
         "checked_speaker": ""},
        {"session": "S20", "key": "3:3", "speaker": "Kael", "raw": "not checked yet", "corrected": "x", "checked": ""},
    ]
    s = na.score(rows, glossary)
    assert (s["lines"], s["names"], s["raw_right"], s["corrected_right"], s["mended"]) == (3, 2, 1, 1, 1)
    assert [b["name"] for b in s["broke"]] == ["Klifra"] and [a["name"] for a in s["added"]] == ["Valthoraak"]
    assert s["raw_speakers_wrong"] == 1
    assert "Names right, corrected:      1 of 2 (50%)" in na.report(s)
