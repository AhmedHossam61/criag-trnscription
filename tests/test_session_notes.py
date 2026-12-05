"""The players' notes on a session complete its transcript: read for NPCs and places, with how they
look and how fully the DM described them, and searched by the chats beside the transcript."""

import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag import prompts
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import find_items, find_npcs, find_places, lore_sections, note_pieces, plan_npc_search
from craig_transcriber.rag.retriever import weight
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker

DATED = "Thorin forged the iron key.\n\nThe Glass Tower rises over the bay."
ALONE = "Mira the ferrywoman took us across."


class ReadLLM(FakeLLM):
    """The notes give Thorin's looks in full and the tower's; the transcript only names him."""

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        npcs, places = "non-player characters" in system, "List the places" in system
        if not (npcs or places):
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.prompts.append((system, prompt))
        notes = "The players' notes" in prompt
        clock = "" if notes else prompt.split("Transcript:\n")[1][1:9]
        if npcs:
            if "Mira" in prompt:
                found = [{"name": "Mira", "spelled": "", "who": "A ferrywoman.", "what": "Takes them across.",
                          "looks": "", "detail": 1, "at": "", "quote": ""}]
            elif notes:
                found = [{"name": "Thorin", "spelled": "", "who": "A dwarf smith.", "what": "Forged the iron key.",
                          "looks": "Broad and copper-bearded, soot on his leather apron.", "detail": 3, "at": "", "quote": ""}]
            else:
                found = [{"name": "Thorin", "spelled": "ثورين", "who": "A smith.", "what": "Sells them a map.",
                          "looks": "", "detail": "1", "at": clock, "quote": "ثورين"}]
            return json.dumps({"npcs": found})
        found = [{"name": "The Glass Tower", "spelled": "", "kind": "tower", "about": "Over the bay.",
                  "what": "They see it.", "looks": "Green glass that hums in the wind.", "detail": 3,
                  "been": "no", "at": clock, "quote": ""}] if notes and "Glass" in prompt else []
        return json.dumps({"places": found})


@pytest.fixture
def notes_archive(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password")) for n, role in (("Ahmed", "admin"), ("Seif", "member"))])
    sessions = archive.root / "data" / "documents" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "2026-08-29.txt").write_text(DATED, encoding="utf-8")     # the day of the recording ABC123
    (sessions / "Session 3.txt").write_text(ALONE, encoding="utf-8")      # a session with no recording
    return archive


def test_notes_are_read_with_their_session_for_npcs_and_places(notes_archive):
    llm = ReadLLM()
    engine = RagEngine(notes_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    lore = engine.lore

    read = {s["id"]: s for s in lore.reading_sessions()}
    assert set(read) == {"ABC123", "notes-3"}
    assert [n["title"] for n in read["ABC123"]["notes"]] == ["2026-08-29"] and read["notes-3"]["title"] == "Session 3"
    plan = {p["session"]["id"]: p for p in plan_npc_search(lore)}
    assert isinstance(plan["ABC123"]["batches"][0], dict)                  # the notes first, then the lines
    assert plan["notes-3"]["batches"] == [{"note": "Session 3", "text": ALONE}]

    result = find_npcs(engine)
    assert not result["error"]
    assert "The players' notes (2026-08-29):\nThorin forged" in llm.prompts[0][1]
    assert "spell the names right" in llm.prompts[0][0]
    thorin = lore.npc(lore.find_npc("Thorin"))
    first, then = thorin["seen"]                                           # the notes have no time: they come first
    assert first["notes"] == "2026-08-29" and first["at"] is None and first["clock"] == ""
    assert first["looks"].startswith("Broad and copper-bearded") and first["detail"] == 3
    assert then["clock"] and then["detail"] == 1 and thorin["summary"] == "A dwarf smith."
    assert lore.find_npc("Mira") and lore.npc(lore.find_npc("Mira"))["seen"][0]["session"] == "notes-3"
    assert not plan_npc_search(lore)

    text = lore_sections(thorin)[0][1]
    assert "How they look, as described:\n- Session 2026-08-29, the notes: Broad and copper-bearded" in text
    assert "The DM has described them in detail." in text
    assert "Important NPCs: Thorin" in lore.describe()                     # the DM took time over him

    find_places(engine)
    tower = lore.note(lore.find_place("The Glass Tower"))
    assert tower["seen"][0]["looks"] == "Green glass that hums in the wind."
    assert "How it looks, as described:" in lore_sections(tower)[0][1]

    # notes changed: the session is read again
    (notes_archive.root / "data" / "documents" / "sessions" / "2026-08-29.txt").write_text(DATED + "\n\nMore.", encoding="utf-8")
    assert [p["session"]["id"] for p in plan_npc_search(lore)] == ["ABC123"]

    c = TestClient(create_app(engine, warm_up=False))
    c.post("/login", data={"name": "Seif", "password": "a-long-password"})
    listing = c.get("/api/npcs").json()
    card = next(n for n in listing["npcs"] if n["name"] == "Thorin")
    assert card["detail"] == 3 and card["described"] == 4
    assert {"id": "notes-3", "title": "Session 3"} in [{k: s[k] for k in ("id", "title")} for s in listing["session_list"]]
    place = next(n for n in c.get("/api/lore").json()["notes"] if n["title"] == "The Glass Tower")
    assert place["detail"] == 3


def test_the_chats_take_the_notes_with_their_session(notes_archive):
    engine = RagEngine(notes_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    notes = [p for p in engine.index.passages if "/sessions/" in p.doc_id]
    assert notes and all(weight(p) > 1 for p in notes)
    assert all(weight(p) == 1 for p in engine.index.passages if p.kind == "transcript")
    source = {"kind": notes[0].kind, "doc_id": notes[0].doc_id, "collection": notes[0].collection}
    assert prompts.source_origin(source) == "the players' notes on a session, written by hand after it"
    assert "complete its transcript" in prompts.ANSWER_SYSTEM

    sessions = next(g for g in engine.focus_options()["story"] if g["group"] == "Sessions")["items"]
    recorded = next(i for i in sessions if i["ids"][0].endswith("ABC123/transcript.json"))
    assert recorded["ids"][1].endswith("sessions/2026-08-29.txt")          # picking the session brings its notes
    assert {"title": "Session 3", "detail": "its notes"}.items() <= next(i for i in sessions if i["title"] == "Session 3").items()


class ItemLLM(FakeLLM):
    """The notes: the iron key, described at length, that Kael keeps; the transcript: a potion, and the key again."""

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if "List the items" not in system:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.prompts.append((system, prompt))
        if "The players' notes" in prompt:
            return json.dumps({"items": [] if "Mira" in prompt else [
                {"name": "The Iron Key", "spelled": "", "kind": "Key", "about": "Opens the crypt under the bay.",
                 "what": "Thorin forges it.", "looks": "Black iron, cold to the touch, a raven on its bow.", "detail": 3,
                 "holder": "Thorin", "got": "", "at": "", "quote": ""}]})
        clock = prompt.split("Transcript:\n")[1][1:9]
        return json.dumps({"items": [
            {"name": "the iron key", "spelled": "", "kind": "", "about": "", "what": "Thorin hands it over.",
             "looks": "", "detail": 1, "holder": "Kael", "got": "Found", "at": clock, "quote": ""},
            {"name": "A healing potion", "spelled": "", "kind": "potion", "about": "Heals wounds.",
             "what": "They buy one.", "looks": "", "detail": 0, "holder": "the party", "got": "bought", "at": clock, "quote": ""},
            {"name": "Kael", "spelled": "", "kind": "", "about": "", "what": "", "looks": "", "detail": 0,
             "holder": "", "at": clock, "quote": ""},
            {"name": "Stone shelves", "spelled": "", "kind": "wondrous item", "about": "Shelves around the room.",
             "what": "They search them.", "looks": "", "detail": 1, "holder": "in the room", "portable": False,
             "got": "", "at": clock, "quote": ""}]})


def test_items_are_found_with_who_has_them(notes_archive):
    from craig_transcriber.rag.lore import holder
    (notes_archive.root / "config" / "party.toml").write_text('[[character]]\nname = "Kael"\nrole = "main"\n', encoding="utf-8")
    llm = ItemLLM()
    engine = RagEngine(notes_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    lore = engine.lore

    result = find_items(engine)
    assert not result["error"] and result["new"] == 2
    assert "List the items" in llm.prompts[0][0] and "Items already known: The Iron Key" in llm.prompts[1][1]
    items = {n["note"]: n for n in lore.items()}
    assert set(items) == {"the-iron-key", "a-healing-potion"}       # Kael is one of the party; shelves aren't carried
    assert "NOT items" in llm.prompts[0][0] and "creatures of any kind" in llm.prompts[0][0]
    key = items["the-iron-key"]
    assert key["topic"] == "Item" and key["kind"] == "key" and key["text"] == "Opens the crypt under the bay."
    assert [m["holder"] for m in key["seen"]] == ["Thorin", "Kael"] and holder(key["seen"])["who"] == "Kael"
    text = lore_sections(key)[0][1]
    assert "What kind: key." in text and "Who has it: Kael" in text and "Black iron, cold to the touch" in text
    assert not lore.places()                                                     # a run of its own
    assert (key["got"], items["a-healing-potion"]["got"]) == ("found", "bought")  # the first time it's said
    assert "The party found it." in text

    seif, ahmed = TestClient(create_app(engine, warm_up=False)), TestClient(create_app(engine, warm_up=False))
    seif.post("/login", data={"name": "Seif", "password": "a-long-password"})
    ahmed.post("/login", data={"name": "Ahmed", "password": "a-long-password"})
    listing = seif.get("/api/lore").json()
    assert listing["items"]["can_find"] is False and listing["items"]["sessions"] == listing["items"]["sessions_read"] == 2
    card = next(n for n in listing["notes"] if n["note"] == "the-iron-key")
    assert card["holder"] == {"who": "Kael", "session_title": card["seen"][-1]["session_title"]} and card["detail"] == 3
    assert seif.post("/api/items/find", json={"dry_run": True}).status_code == 403
    assert ahmed.post("/api/items/find", json={"dry_run": True, "redo": True}).json()["calls"] == 3
    assert seif.get("/api/search?q=iron key").json()["groups"][0]["items"][0]["href"] == "#items"

    # bought or found, set right by those who find the items
    assert seif.put("/api/lore/notes/the-iron-key/got", json={"got": "bought"}).status_code == 403
    assert ahmed.put("/api/lore/notes/the-iron-key/got", json={"got": "stolen"}).status_code == 422
    assert ahmed.put("/api/lore/notes/the-iron-key/got", json={"got": "bought"}).json()["got"] == "bought"
    assert lore.note("the-iron-key")["got_by"] == "Ahmed"
    find_items(engine, redo=True)
    assert lore.note("the-iron-key")["got"] == "bought"                          # reading again keeps a person's word

    # one item under two names, and one that wasn't an item
    assert seif.post("/api/lore/notes/a-healing-potion/merge", json={"into": "the-iron-key"}).status_code == 403
    assert ahmed.post("/api/lore/notes/a-healing-potion/merge", json={"into": "solania"}).status_code == 404
    assert ahmed.delete("/api/lore/notes/a-healing-potion").status_code == 200
    find_items(engine, redo=True)
    assert {n["note"] for n in lore.items()} == {"the-iron-key"}                # not brought back
    assert lore.not_items()[0]["name"] == "A healing potion" and not lore.not_places()


def test_long_notes_are_read_in_parts():
    note = {"title": "Session 9", "text": "one two three\n\nfour five\n\n" + " ".join(["word"] * 7)}
    pieces = note_pieces([note], 5)
    assert [p["text"] for p in pieces] == ["one two three\n\nfour five", "word word word word word", "word word"]
    assert {p["note"] for p in pieces} == {"Session 9"}


def test_an_npc_is_marked_a_boss_or_a_mini_boss(notes_archive):
    engine = RagEngine(notes_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    lore = engine.lore
    s = lore.suggest("npc", "", {"name": "Stone Armor", "summary": "A statue that woke and fought the party."}, "Ahmed")
    npc_id = lore.accept(s["id"], "Ahmed")["target"]
    seif, ahmed = TestClient(create_app(engine, warm_up=False)), TestClient(create_app(engine, warm_up=False))
    seif.post("/login", data={"name": "Seif", "password": "a-long-password"})
    ahmed.post("/login", data={"name": "Ahmed", "password": "a-long-password"})

    assert seif.get("/api/npcs").json()["can_rank"] is False and ahmed.get(f"/api/npcs/{npc_id}").json()["can_rank"] is True
    assert seif.put(f"/api/npcs/{npc_id}/rank", json={"rank": "boss"}).status_code == 403
    assert ahmed.put(f"/api/npcs/{npc_id}/rank", json={"rank": "dragon"}).status_code == 422
    assert ahmed.put(f"/api/npcs/{npc_id}/rank", json={"rank": "Mini-Boss"}).json()["rank"] == "mini boss"
    card = next(n for n in seif.get("/api/npcs").json()["npcs"] if n["id"] == npc_id)
    assert card["rank"] == "mini boss" and lore.npc(npc_id)["rank_by"] == "Ahmed"
    assert "Stone Armor, a mini boss the party faced." in lore_sections(lore.npc(npc_id))[0][1]
    assert ahmed.put(f"/api/npcs/{npc_id}/rank", json={"rank": ""}).json()["rank"] == ""
    assert "rank" not in lore.npc(npc_id) and ", an NPC." in lore_sections(lore.npc(npc_id))[0][1]
