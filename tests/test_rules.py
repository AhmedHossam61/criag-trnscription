import json

import pytest
from fastapi.testclient import TestClient
from pypdf import PageObject, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, StreamObject

from craig_transcriber.llm.base import LLMUnavailable
from craig_transcriber.rag.books import book_title, drop_running_lines, nice_title, read_book_pdf, split_by_headings
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.rules import batches, extract_sessions, parse_clock, plan_extraction
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def make_pdf(path, pages, outline=()):
    """A PDF with real text on each page, and bookmarks: (title, page index, parent title)."""
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")}))
    for text in pages:
        page = PageObject.create_blank_page(width=612, height=792)
        esc = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in text.split("\n")]
        stream = StreamObject()
        stream.set_data(("BT /F1 11 Tf 14 TL 72 720 Td " + " ".join(f"({l}) Tj T*" for l in esc) + " ET").encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        writer.add_page(page)
    made = {}
    for title, page_no, parent in outline:
        made[title] = writer.add_outline_item(title=title, page_number=page_no, parent=made.get(parent))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        writer.write(fh)


PHB_PAGES = [
    "Chapter 1: Combat\nFights happen in rounds.\nGRAPPLING\nTo grapple, make an Unarmed Strike against the target.\n17",
    "The grappled creature's Speed is 0.\nCONCENTRATION\nSome spells require Concentration to last.\n18",
    "OPPORTUNITY ATTACKS\nYou can make an Opportunity Attack when a creature leaves your reach.\n19",
]
PHB_OUTLINE = [("Chapter 1: Combat", 0, None), ("Grappling", 0, "Chapter 1: Combat"),
               ("Concentration", 1, "Chapter 1: Combat"), ("Opportunity Attacks", 2, "Chapter 1: Combat")]


@pytest.fixture
def rules_archive(archive):
    """The tiny archive, plus a rulebook with bookmarks and a house-rules file."""
    books = archive.root / "data" / "Books"
    make_pdf(books / "_OceanofPDF.com_Players_Handbook_2024_-_Wizards.pdf", PHB_PAGES, PHB_OUTLINE)
    (books / "House rules.md").write_text("# Potions\n\nDrinking a potion is a bonus action.\n", encoding="utf-8")
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "books.toml").write_text(
        '[titles]\n"_OceanofPDF.com_Players_Handbook_2024_-_Wizards.pdf" = "Player\'s Handbook (2024)"\n', encoding="utf-8")
    archive.rules.books = ["data/Books"]
    archive.rules.titles = "config/books.toml"
    return archive


@pytest.fixture
def engine(rules_archive):
    engine = RagEngine(rules_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


# -- reading rulebooks ----------------------------------------------------------

def test_a_rulebook_is_read_by_its_bookmarks(tmp_path):
    path = tmp_path / "phb.pdf"
    make_pdf(path, PHB_PAGES, PHB_OUTLINE)
    sections = read_book_pdf(path)
    by_heading = {}
    for s in sections:
        by_heading.setdefault(s.heading, []).append(s)
    grappling = by_heading["Chapter 1: Combat > Grappling"]
    # cut where the next bookmark's title is printed, and never across a page
    assert [s.location for s in grappling] == ["p. 1", "p. 2"]
    assert "Unarmed Strike" in grappling[0].text and "Speed is 0" in grappling[1].text
    assert "CONCENTRATION" not in grappling[1].text
    assert by_heading["Chapter 1: Combat > Concentration"][0].text.startswith("CONCENTRATION")
    assert "17" not in "".join(s.text for s in sections).split()          # page numbers dropped


def test_without_bookmarks_capital_lines_are_headings():
    pages = ["CHAPTER 2\nRUNNING THE GAME\nIntro text.\nABILITY CHECKS\nRoll a d20.\nCHAPTER 2 | RUNNING THE GAME 31",
             "Every DM Is UNIQUE\nAll DMs differ.\nCHAPTER 2 | RUNNING THE GAME 32"]
    sections = split_by_headings(drop_running_lines(pages))
    assert [(s.heading, s.text) for s in sections] == [
        ("Chapter 2: Running the Game", "Intro text."),
        ("Chapter 2: Running the Game > Ability Checks", "Roll a d20."),
        ("Chapter 2: Running the Game > Every DM Is Unique", "All DMs differ."),
    ]


def test_titles_and_running_lines():
    assert nice_title("THINGS You NEED") == "Things You Need" and nice_title("DM’S TOOLBOX") == "DM’s Toolbox"
    assert nice_title("Grappling") == "Grappling"
    from pathlib import Path
    assert book_title(Path("_OceanofPDF.com_Monster_Manual_-_Mike_Mearls.pdf"), {}) == "Monster Manual"
    assert book_title(Path("raps.pdf"), {"raps.pdf": "Tal'Dorei Reborn"}) == "Tal'Dorei Reborn"
    names = ["Aboleth", "Bugbear", "Chimera", "Dryad", "Ettin", "Fomorian", "Gnoll", "Harpy", "Imp", "Jackal"]
    pages = [f"HEADER | BOOK {n}\n{name}\nArmor Class 15\nHit Points 7\nLives in {name.lower()} caves\n{n}"
             for n, name in enumerate(names)]
    kept = drop_running_lines(pages)
    assert kept[3] == "Dryad\nArmor Class 15\nHit Points 7\nLives in dryad caves"


# -- two chats over one index ----------------------------------------------------

def test_rulebooks_are_rules_and_the_story_chat_leaves_them_out(engine):
    docs = {d["path"]: d for d in engine.documents()}
    phb = "data/Books/_OceanofPDF.com_Players_Handbook_2024_-_Wizards.pdf"
    assert docs[phb]["collection"] == "rules" and docs[phb]["title"] == "Player's Handbook (2024)"
    assert docs["data/documents/campaign-notes.md"]["collection"] == "story"
    retriever = engine.retriever()
    story = retriever.search("grapple unarmed strike", 6, scope="story")
    assert story and all(h.passage.collection == "story" for h in story)
    rules = retriever.search("grapple unarmed strike", 6, scope="rules")
    assert rules[0].passage.doc_id == phb and "Grappling" in rules[0].passage.heading
    # the rules chat still reads the story, but the story never takes more than its share
    mixed = retriever.search("Arnok religion check altar grappling", 6, scope="rules")
    from_story = [h for h in mixed if h.passage.collection == "story"]
    assert 0 < len(from_story) <= 3 and any("Grappling" in h.passage.heading for h in mixed)


def test_the_rules_chat_can_read_only_some_books(engine):
    house = "data/Books/House rules.md"
    options = {g["group"]: g["items"] for g in engine.focus_options()["rules"]}
    assert [i["title"] for i in options["Rulebooks"]] == ["Player's Handbook (2024)"]
    assert options["Your rules"] == [{"ids": [house], "title": "House rules", "detail": "house rules"}]
    hits = engine.retriever(focus=[house]).search("Arnok religion check altar potion grapple", 6, scope="rules")
    books = [h for h in hits if h.passage.collection == "rules"]
    assert books and all(h.passage.doc_id == house for h in books)
    assert any(h.passage.collection == "story" for h in hits)      # it still reads the story


def test_rules_chat_uses_its_own_prompt(engine):
    llm = engine.llm
    events = list(engine.ask("How does grappling work?", mode="single", scope="rules"))
    assert events[0]["scope"] == "rules" and events[-1]["type"] == "done"
    assert "keep the rules" in llm.prompts[-1][0]
    list(engine.ask("What happened at the altar?", mode="single"))
    assert "keep the rules" not in llm.prompts[-1][0]
    with pytest.raises(ValueError):
        list(engine.ask("x", scope="everything"))


# -- the Rules page --------------------------------------------------------------

def test_rules_page_lists_books_and_reads_a_rule(engine):
    with TestClient(create_app(engine, warm_up=False)) as c:
        overview = c.get("/api/rules").json()
        books = {b["title"]: b for b in overview["books"]}
        phb = books["Player's Handbook (2024)"]
        assert phb["entries"] >= 3 and not phb["house"] and books["House rules"]["house"]
        assert overview["can_edit"] and [s["id"] for s in overview["sessions"]] == ["ABC123"]

        contents = c.get(f"/api/rules/books/{phb['id']}").json()
        grappling = next(e for e in contents["entries"] if e["heading"].endswith("Grappling"))
        assert grappling["location"] == "pp. 1–2"            # one rule, joined across its pages
        rule = c.get(f"/api/rules/books/{phb['id']}/{grappling['n']}").json()
        assert "Unarmed Strike" in rule["text"] and "Speed is 0" in rule["text"] and rule["next"]

        hits = c.get("/api/rules/search", params={"q": "opportunity reach"}).json()["results"]
        assert hits[0]["heading"].endswith("Opportunity Attacks") and hits[0]["book"] == phb["id"]
        only = lambda books: c.get("/api/rules/search", params={"q": "opportunity reach", "books": books}).json()["results"]
        assert only(phb["id"]) == hits and only("house") == [] and only(books["House rules"]["id"]) == []
        assert c.get("/api/rules/books/nope").status_code == 404


def test_adding_a_rule_indexes_it_for_the_rules_chat(engine):
    with TestClient(create_app(engine, warm_up=False)) as c:
        r = c.post("/api/rules", json={"title": "Flanking", "text": "Allies on opposite sides of a foe have Advantage.",
                                       "category": "Combat"})
        assert r.status_code == 200 and r.json()["indexed"]
        rule = r.json()["rule"]
        assert rule["kind"] == "house rule" and rule["page"] == "books"
        hits = engine.retriever().search("flanking opposite sides advantage", 3, scope="rules")
        assert hits[0].passage.kind == "rules" and "Flanking" in hits[0].passage.text

        ruling = c.post("/api/rules", json={"page": "sessions", "kind": "ruling", "text": "Sneak Attack works with thrown daggers.",
                                            "session": "ABC123", "at": "00:06:40"}).json()["rule"]
        assert ruling["clock"] == "00:06:40" and ruling["session_title"].startswith("Session 2026-08-29")
        groups = c.get("/api/rules/sessions").json()["sessions"]
        assert [x["id"] for x in groups[0]["rules"]] == [ruling["id"]]
        moment = c.get("/api/rules/moment", params={"session": "ABC123", "at": 400}).json()
        assert moment["lines"][0]["text"] == "يلا نعمل long rest"

        assert c.put(f"/api/rules/{rule['id']}", json={"text": "Flanking gives +2, not Advantage."}).json()["rule"]["edited"]
        assert c.post("/api/rules", json={"text": "  "}).status_code == 422
        assert c.post("/api/rules", json={"text": "x", "session": "nope", "page": "sessions"}).status_code == 422
        assert c.delete(f"/api/rules/{rule['id']}").status_code == 200
        assert c.delete(f"/api/rules/{rule['id']}").status_code == 404
        assert all("Flanking" not in p.text for p in engine.index.passages)


def test_only_admins_and_dms_change_rules(engine, rules_archive):
    path = rules_archive.root / "config" / "users.toml"
    save_users(path, [User(n, role, hash_password("a-long-password")) for n, role in
                      (("Ahmed", "admin"), ("Hazem", "dm"), ("Seif", "member"))])
    with TestClient(create_app(engine, warm_up=False)) as c:
        for name, allowed in (("Seif", False), ("Hazem", True), ("Ahmed", True)):
            c.post("/login", data={"name": name, "password": "a-long-password"})
            assert c.get("/api/rules").json()["can_edit"] is allowed
            r = c.post("/api/rules", json={"text": f"{name}'s rule"})
            assert r.status_code == (200 if allowed else 403)
            if allowed:
                assert r.json()["rule"]["by"] == name
        c.post("/login", data={"name": "Hazem", "password": "a-long-password"})
        assert c.post("/api/reindex").status_code == 403            # a DM changes rules, not the library


# -- finding rules in the sessions -----------------------------------------------

class RulesLLM(FakeLLM):
    """Finds one rule per batch; can run out of quota after some calls."""

    def __init__(self, fail_after=None):
        super().__init__()
        self.fail_after = fail_after
        self.calls = 0

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if "Find every moment" not in system:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise LLMUnavailable("daily limit reached")
        first = prompt.split("\n")[0]
        return json.dumps({"rules": [{"title": f"Rule {self.calls}", "rule": "Long rests take eight hours.",
                                      "kind": "explanation", "category": "Resting & healing",
                                      "at": first[1:9], "speaker": "Kael", "quote": first[12:60]}]})


def test_finding_rules_in_sessions_resumes_and_keeps_edits(rules_archive):
    rules_archive.rules.session_words = 6          # the test session's lines make three batches
    llm = RulesLLM(fail_after=1)
    engine = RagEngine(rules_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    assert [len(p["batches"]) for p in plan_extraction(engine.rules)] == [3]

    result = extract_sessions(engine)                       # quota runs out after the first call
    assert result["calls_done"] == 1 and "carry on" in result["error"]
    plan = plan_extraction(engine.rules)
    assert plan[0]["start"] == 1                            # next time it starts at batch 2

    llm.fail_after = None
    result = extract_sessions(engine)
    assert result["calls_done"] == 2 and not result["error"] and not plan_extraction(engine.rules)
    found = [r for r in engine.rules.stored() if r.get("source") == "session"]
    assert len(found) == 3 and found[0]["clock"] == "00:00:10" and found[0]["session"] == "ABC123"
    assert found[0]["text"] == "Long rests take eight hours." and found[0]["category"] == "Resting & healing"

    engine.rules.update(found[0]["id"], {"text": "Long rests take eight hours; ours take ten."})
    extract_sessions(engine, redo=True)                     # reading it again keeps the edited one
    texts = [r["text"] for r in engine.rules.stored() if r.get("source") == "session"]
    assert "Long rests take eight hours; ours take ten." in texts and len(texts) == 4

    engine.reindex(progress=lambda _: None)                 # and the rules chat can find them
    assert any(p.kind == "rules" and "ten" in p.text for p in engine.index.passages)


def test_batches_and_clocks():
    segs = [{"start_s": i, "text": "one two three"} for i in range(5)]
    assert [len(b) for b in batches(segs, 6)] == [2, 2, 1]
    assert parse_clock("01:02:03") == 3723 and parse_clock("[00:10]") == 10 and parse_clock("soon") is None
