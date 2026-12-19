import json
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag import prompts
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.party import Party
from craig_transcriber.rag.stories import clean_story, read_story, story_parts, story_status
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker

ROSTER = """
[[character]]
name = "Kael"
role = "main"
aliases = ["كايل"]

[[character]]
name = "Vaelor"
role = "main"
"""

SHEET = """\
# Childhood

Kael was born in Elkrana. His father Attrais Veyron, the Huntsmaster, taught him the sword.

# The dragon

A white dragon taught him to shape mana, and died fighting a creature of the deep.
On the road he met Vaelor. Regulus burned his village, and Kael swore to kill him.
"""

ANSWER = {
    "events": [
        {"era": "Childhood", "when": "age 6", "title": "Learns the sword", "text": "His father trains him.",
         "people": ["Attrais", "Nobody"], "place": "Elkrana", "kind": "training", "parts": [1, 7]},
        {"era": "", "when": "", "title": "", "text": "", "people": [], "place": "", "kind": "other", "parts": []},
        {"era": "The road", "when": "", "title": "The village burns", "text": "", "people": ["Regulus"],
         "place": "", "kind": "massacre", "parts": [2]},
    ],
    "people": [
        {"name": "Attrais Veyron", "aliases": ["Attrais", "Attrais Veyron"], "group": "family", "role": "his father",
         "taught": "the sword", "feeling": "respects", "why": "", "status": "alive", "era": "Childhood",
         "summary": "The Huntsmaster, who keeps every promise he makes.", "parts": [1]},
        {"name": "the white dragon", "aliases": [], "group": "mentor", "role": "teacher", "taught": "mana",
         "feeling": "adores", "why": "", "status": "dead", "era": "", "summary": "", "parts": [2, 99]},
        {"name": "Regulus", "aliases": [], "group": "villain", "role": "", "taught": "", "feeling": "hates",
         "why": "He burned the village.", "status": "alive", "era": "", "summary": "", "parts": [2]},
        {"name": "Vaelor", "aliases": [], "group": "friend", "role": "", "taught": "", "feeling": "trusts",
         "why": "", "status": "alive", "era": "", "summary": "", "parts": [2]},
        {"name": "Lord Mortimer", "aliases": [], "group": "enemy", "role": "", "taught": "", "feeling": "hates",
         "why": "", "status": "alive", "era": "", "summary": "", "parts": [1]},
        {"name": "Kael", "aliases": [], "group": "other", "role": "", "taught": "", "feeling": "unknown",
         "why": "", "status": "alive", "era": "", "summary": "", "parts": [1]},
        {"name": "attrais veyron", "aliases": [], "group": "family", "role": "", "taught": "", "feeling": "unknown",
         "why": "", "status": "alive", "era": "", "summary": "", "parts": [1]},
    ],
}


class StoryLLM(FakeLLM):
    """Reads a story into ANSWER; answers anything else as FakeLLM does."""
    last_used = "story-model (1999 calls left today)"

    def __init__(self, answer=ANSWER):
        super().__init__()
        self.answer = answer

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if schema is not prompts.STORY_SCHEMA:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.prompts.append((system, prompt))
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


@pytest.fixture
def story_archive(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "party.toml").write_text(ROSTER, encoding="utf-8")
    sheets = archive.root / "data" / "documents" / "characters"
    sheets.mkdir(parents=True)
    (sheets / "kael.md").write_text(SHEET, encoding="utf-8")
    save_users(archive.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password"), character) for n, role, character in
                (("Ahmed", "admin", ""), ("Rica", "dm", ""), ("Seif", "member", "vaelor"), ("Noor", "member", "kael"))])
    return archive


def client(engine, name):
    c = TestClient(create_app(engine, warm_up=False))
    c.post("/login", data={"name": name, "password": "a-long-password"})
    return c


def test_a_reading_keeps_only_what_the_story_backs(story_archive):
    party = Party(story_archive)
    kael = party.get("kael")
    parts = story_parts(party, kael)
    assert [p["n"] for p in parts] == [1, 2] and parts[0]["heading"] == "Childhood"
    assert story_parts(party, party.get("vaelor")) is None

    story = clean_story(ANSWER, parts, kael)
    people = {p["name"]: p for p in story["people"]}
    # not in the story, so left out (and said so); Kael himself and the second Attrais just go
    assert list(people) == ["Attrais Veyron", "the white dragon", "Regulus", "Vaelor"]
    assert story["dropped"] == ["Lord Mortimer"]
    assert people["Attrais Veyron"]["aliases"] == ["Attrais"]
    assert people["the white dragon"]["parts"] == [2] and people["the white dragon"]["feeling"] == "unknown"
    assert people["Regulus"]["group"] == "other" and people["Regulus"]["feeling"] == "hates"
    assert len(story["events"]) == 2                                           # the empty one goes
    first, burns = story["events"]
    assert first["people"] == ["Attrais Veyron"] and first["parts"] == [1]      # an alias names who it was
    assert burns["kind"] == "other" and burns["title"] == "The village burns"

    llm = StoryLLM("not json")
    with pytest.raises(ValueError):
        read_story(llm, party, kael)
    llm.answer = ANSWER
    saved = read_story(llm, party, kael, by="Noor", glossary="Valthoraak, the BBEG")
    assert saved["model"] == "story-model" and saved["by"] == "Noor" and saved["character"] == "kael"
    assert saved["source"] == "data/documents/characters/kael.md" and set(saved["parts"]) == {"1", "2"}
    system, prompt = llm.prompts[-1]
    assert "glossary of campaign names" in system and "Valthoraak" in system
    assert prompt.startswith("The character: Kael") and "His father Attrais Veyron" in prompt
    assert story_status(party, kael, saved) == "read" and story_status(party, kael, None) == "unread"
    assert story_status(party, party.get("vaelor"), None) == "none"


def wait_for_story(c, cid):
    for _ in range(100):
        s = c.get(f"/api/party/{cid}/story").json()
        if not s["running"]:
            return s
        time.sleep(0.05)
    raise AssertionError("the reading never finished")


def test_the_page_reads_a_story_for_the_player_the_dm_or_an_admin(story_archive):
    llm = StoryLLM()
    engine = RagEngine(story_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=llm)
    engine.reindex(progress=lambda _: None)
    engine.lore.suggest("npc", "", {"name": "Regulus", "summary": "A cult priest."}, "Ahmed")
    engine.lore.accept(engine.lore.suggestions()[-1]["id"], "Ahmed")
    seif, noor, rica = client(engine, "Seif"), client(engine, "Noor"), client(engine, "Rica")

    page = seif.get("/api/party/kael").json()["story"]
    assert page["status"] == "unread" and not page["running"] and "story" not in page
    assert not page["can_read"]
    assert seif.post("/api/party/kael/story").status_code == 403                # not his character
    assert seif.get("/api/party/vaelor").json()["story"]["status"] == "none"
    assert seif.post("/api/party/vaelor/story").status_code == 422              # no sheet to read
    assert rica.get("/api/party/kael/story").json()["can_read"]                  # the DM may

    r = noor.post("/api/party/kael/story")                                        # Kael's player
    assert r.status_code == 200
    s = wait_for_story(noor, "kael")
    assert s["status"] == "read" and not s["error"] and s["story"]["by"] == "Noor"
    links = {p["name"]: p["link"] for p in s["story"]["people"]}
    assert links["Vaelor"] == {"kind": "character", "id": "vaelor"}
    assert links["Regulus"] == {"kind": "npc", "id": "regulus"} and links["Attrais Veyron"] is None
    assert (story_archive.root / "data" / "lore" / "stories" / "kael.json").is_file()
    assert seif.get("/api/party/kael").json()["story"]["story"]["events"]       # everyone sees it

    engine.reindex(progress=lambda _: None)                                       # the chats read the sheet, not this
    assert not any("keeps every promise" in p.text for p in engine.index.passages)

    sheet = story_archive.root / "data" / "documents" / "characters" / "kael.md"
    sheet.write_text(SHEET + "\n# Later\n\nHe left to find his sister.\n", encoding="utf-8")
    assert seif.get("/api/party/kael/story").json()["status"] == "changed"

    llm.answer = "not json"
    rica.post("/api/party/kael/story")
    s = wait_for_story(rica, "kael")
    assert "JSON" in s["error"] and s["story"]["by"] == "Noor"                   # the last good reading stays


def test_a_player_uploads_a_new_copy_of_their_sheet(story_archive):
    llm = StoryLLM()
    engine = RagEngine(story_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=llm)
    engine.reindex(progress=lambda _: None)
    seif, noor, rica = client(engine, "Seif"), client(engine, "Noor"), client(engine, "Rica")
    sheets = story_archive.root / "data" / "documents" / "characters"
    send = lambda c, cid, name, text: c.post(f"/api/party/{cid}/sheet", files={"file": (name, text, "text/plain")})  # noqa: E731

    noor.post("/api/party/kael/story")
    assert wait_for_story(noor, "kael")["status"] == "read"
    assert noor.get("/api/party/kael").json()["can_replace_sheet"]
    assert not seif.get("/api/party/kael").json()["can_replace_sheet"]
    assert send(seif, "kael", "kael.md", b"# Mine now").status_code == 403         # not his character
    assert send(noor, "kael", "kael.exe", b"MZ").status_code == 422               # not a document
    assert send(noor, "kael", "kael.md", b"").status_code == 422

    new = SHEET + "\n# Later\n\nHe left to find his sister.\n"
    r = send(noor, "kael", "Kael story v2.md", new.encode())                      # any name: it takes the sheet's place
    assert r.status_code == 200 and r.json()["saved"] == "kael.md" and r.json()["replaced"] == "kael.md"
    assert (sheets / "kael.md").read_text(encoding="utf-8") == new
    assert (story_archive.root / "data" / "documents" / ".deleted" / "characters" / "kael.md").read_text(encoding="utf-8") == SHEET
    page = seif.get("/api/party/kael").json()
    assert "find his sister" in page["sheet"]["sections"][-1]["text"] and page["story"]["status"] == "changed"
    assert any("find his sister" in p.text for p in engine.index.passages)        # the chats read the new one
    assert send(noor, "kael", "kael.md", new.encode()).json() == {"saved": None, "same": True}

    assert send(seif, "vaelor", "my backstory.md", b"# Vaelor\n\nBorn under a red moon.").json()["saved"] == "Vaelor.md"
    assert seif.get("/api/party/vaelor").json()["story"]["status"] == "unread"    # a first sheet, ready to read
    assert send(rica, "kael", "kael.md", b"# The DM's copy").status_code == 200   # the DM may replace anyone's

    roster = story_archive.root / "config" / "party.toml"                       # a sheet named in party.toml keeps its type
    roster.write_text(ROSTER.replace('name = "Vaelor"\nrole = "main"',
                                     'name = "Vaelor"\nrole = "main"\nsheet = "data/documents/characters/Vaelor.md"'), encoding="utf-8")
    r = send(seif, "vaelor", "vaelor.pdf", b"%PDF-1.4")
    assert r.status_code == 422 and "upload a .md file" in r.json()["detail"]


def test_the_library_keeps_the_sheet_rules(story_archive):
    # Manage the Library is about files; whose sheet a file is still follows the character page's rules
    engine = RagEngine(story_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    ahmed, seif, noor = client(engine, "Ahmed"), client(engine, "Seif"), client(engine, "Noor")
    ahmed.put("/api/privileges", json={"role": "member", "privilege": "library", "on": True})
    sheets = story_archive.root / "data" / "documents" / "characters"
    upload = lambda c, cid, name: c.post("/api/documents", data={"kind": "character", "character": cid, "same_name": "replace"},  # noqa: E731
                                         files={"files": (name, b"# Mine now", "text/plain")})

    assert upload(seif, "kael", "kael.md").status_code == 403                    # not his character
    assert (sheets / "kael.md").read_text(encoding="utf-8") == SHEET
    assert seif.post("/api/documents/kind", json={"path": "data/documents/characters/kael.md", "kind": "lore"}).status_code == 403
    assert seif.delete("/api/documents", params={"path": "data/documents/characters/kael.md"}).status_code == 403
    assert (sheets / "kael.md").is_file()
    (story_archive.root / "data" / "documents" / "notes.md").write_text("# A note", encoding="utf-8")
    r = seif.post("/api/documents/kind", json={"path": "data/documents/notes.md", "kind": "character", "character": "kael"})
    assert r.status_code == 403                                                  # nor made his sheet another way
    assert upload(noor, "kael", "kael.md").json()["saved"] == ["kael.md"]        # his own player may

    roster = story_archive.root / "config" / "party.toml"                       # a sheet named in party.toml keeps its place
    roster.write_text(ROSTER.replace('name = "Vaelor"\nrole = "main"',
                                     'name = "Vaelor"\nrole = "main"\nsheet = "data/documents/characters/Vaelor.md"'), encoding="utf-8")
    r = upload(seif, "vaelor", "Vaelor.txt")
    assert "config/party.toml" in r.json()["rejected"]["Vaelor.txt"] and not (sheets / "Vaelor.txt").exists()
