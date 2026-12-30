import json
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import npcs as npcs_cli
from craig_transcriber.cli import users as users_cli
from craig_transcriber.llm.base import LLMUnavailable
from craig_transcriber.rag import prompts
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import find_npcs, find_places, plan_npc_search, plan_place_search
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, load_users, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker

ROSTER = """
[[character]]
name = "Kael"
role = "main"
aliases = ["كايل"]

[[character]]
name = "Vaelor"
role = "main"
summary = "A paladin from the roster."
"""


@pytest.fixture
def lore_archive(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "party.toml").write_text(ROSTER, encoding="utf-8")
    save_users(archive.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password")) for n, role in
                (("Ahmed", "admin"), ("Rica", "dm"), ("Seif", "member"))])
    return archive


@pytest.fixture
def engine(lore_archive):
    engine = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


def client(engine, name):
    c = TestClient(create_app(engine, warm_up=False))
    c.post("/login", data={"name": name, "password": "a-long-password"})
    return c


def lore_text(engine):
    return "\n".join(p.text for p in engine.index.passages if p.kind == "lore")


def test_players_write_about_their_own_character_and_an_admin_accepts(engine, lore_archive):
    seif, ahmed, rica = client(engine, "Seif"), client(engine, "Ahmed"), client(engine, "Rica")
    backstory = {"kind": "character", "target": "vaelor", "source": "my notes",
                 "fields": {"backstory": "Raised by the monks of Saint Orla in the hill town of Brennoch."}}
    r = seif.post("/api/lore/suggestions", json=backstory)
    assert r.status_code == 403 and "People page" in r.json()["detail"]          # not linked to anyone yet

    assert seif.put("/api/users/Seif/character", json={"character": "vaelor"}).status_code == 403
    assert ahmed.put("/api/users/Seif/character", json={"character": "nobody"}).status_code == 404
    assert ahmed.put("/api/users/Seif/character", json={"character": "vaelor"}).json()["character"] == "vaelor"
    assert load_users(lore_archive.root / "config" / "users.toml")["seif"].character == "vaelor"
    assert seif.get("/api/status").json()["user"]["character"] == "vaelor"

    r = seif.post("/api/lore/suggestions", json=backstory | {"target": "kael"})
    assert r.status_code == 403 and "own character" in r.json()["detail"]
    s = seif.post("/api/lore/suggestions", json=backstory).json()["suggestion"]
    assert s["status"] == "pending" and s["before"] == {"backstory": ""} and s["by"] == "Seif"
    assert "Brennoch" not in lore_text(engine)                                     # not in the archive yet
    page = seif.get("/api/party/vaelor").json()
    assert page["yours"] and page["can_suggest"] and len(page["your_waiting"]) == 1 and not page["written"]["fields"]
    assert seif.get("/api/status").json()["lore"] == {"pending": 1, "mine_pending": 1, "news": 0, "review": False}
    assert ahmed.get("/api/status").json()["lore"]["review"] is True
    assert rica.get("/api/status").json()["lore"]["review"] is True                # the DM reviews too
    assert [x["by"] for x in rica.get("/api/lore/suggestions").json()["suggestions"]] == ["Seif"]
    assert seif.post(f"/api/lore/suggestions/{s['id']}/accept").status_code == 403

    # while it waits, whoever sent it can change it, and the admin sees the new version
    more = {"backstory": "Raised by the monks of Saint Orla in Brennoch.", "goals": "Find who burned the monastery."}
    assert rica.put(f"/api/lore/suggestions/{s['id']}", json={"fields": more}).status_code == 403
    assert seif.put(f"/api/lore/suggestions/{s['id']}", json={"fields": {"backstory": ""}}).status_code == 422
    r = seif.put(f"/api/lore/suggestions/{s['id']}", json={"fields": more, "source": "session 2"}).json()["suggestion"]
    assert r["fields"] == more and r["before"] == {"backstory": "", "goals": ""} and r["source"] == "session 2" and r["revised"]
    queue = ahmed.get("/api/lore/suggestions").json()["suggestions"]
    assert queue[0]["fields"] == more and queue[0]["now"]["summary"] == "A paladin from the roster."
    assert "Saint Orla" not in lore_text(engine)                                   # still waiting

    edited = "Raised by the monks of Saint Orla in Brennoch, until the fire."
    r = ahmed.post(f"/api/lore/suggestions/{s['id']}/accept", json={"fields": {"backstory": edited}, "reply": "Added the fire"})
    assert r.json()["suggestion"]["status"] == "accepted" and r.json()["indexed"]
    assert "until the fire" in lore_text(engine)                                   # the chats can find it now
    page = seif.get("/api/party/vaelor").json()
    assert page["written"]["fields"]["backstory"] == edited and page["written"]["by"]["backstory"] == "Seif"
    assert seif.get("/api/status").json()["lore"]["news"] == 1
    assert seif.post("/api/lore/suggestions/seen").json() == {"seen": 1}
    assert seif.get("/api/status").json()["lore"]["news"] == 0

    summary = {"kind": "character", "target": "vaelor", "fields": {"summary": "A paladin who lost his order."}}
    s2 = seif.post("/api/lore/suggestions", json=summary).json()["suggestion"]
    assert s2["before"] == {"summary": "A paladin from the roster."}
    rica.post(f"/api/lore/suggestions/{s2['id']}/decline", json={"reply": "Not yet: wait for session 20"})
    mine = seif.get("/api/lore/suggestions").json()["suggestions"]
    assert [x["status"] for x in mine] == ["declined", "accepted"] and mine[0]["reply"] == "Not yet: wait for session 20"
    assert mine[0]["decided_by"] == "Rica"

    s3 = seif.post("/api/lore/suggestions", json=summary).json()["suggestion"]
    assert rica.delete(f"/api/lore/suggestions/{s3['id']}").status_code == 403    # only who wrote it
    assert seif.delete(f"/api/lore/suggestions/{s3['id']}").json() == {"withdrawn": s3["id"]}
    assert seif.post("/api/lore/suggestions", json={"kind": "character", "target": "vaelor",
                                                     "fields": {"backstory": edited}}).status_code == 422   # nothing changed

    r = rica.post("/api/lore/suggestions", json={"kind": "character", "target": "kael", "fields": {"goals": "Find his sister."}})
    assert r.json()["suggestion"]["status"] == "accepted"                          # the DM writes about anyone, straight in
    assert len(ahmed.get("/api/lore/suggestions").json()["suggestions"]) == 3      # an admin sees everyone's
    r = ahmed.post("/api/lore/suggestions", json=summary)
    assert r.json()["suggestion"]["status"] == "accepted"                          # an admin's goes straight in
    cards = {c["id"]: c for c in seif.get("/api/party").json()["characters"]}
    assert cards["vaelor"]["summary"] == "A paladin who lost his order."


def test_notes_and_npcs_are_suggested_starred_and_merged(engine):
    seif, ahmed, rica = client(engine, "Seif"), client(engine, "Ahmed"), client(engine, "Rica")
    note = {"kind": "note", "fields": {"title": "The Silver Keep", "topic": "Place",
                                       "text": "Knights who guard the celestial shards from the cult live here."}}
    assert seif.post("/api/lore/suggestions", json={"kind": "note", "fields": {"title": "No text"}}).status_code == 422
    for topic in ({}, {"topic": "Faction"}):        # a note is a place or an item: anything else has no page to be on
        assert seif.post("/api/lore/suggestions", json={"kind": "note", "fields": {"title": "The Order", "text": "Knights."} | topic}).status_code == 422
    s = seif.post("/api/lore/suggestions", json=note).json()["suggestion"]
    ahmed.post(f"/api/lore/suggestions/{s['id']}/accept")
    notes = seif.get("/api/lore").json()["notes"]
    assert [n["title"] for n in notes] == ["The Silver Keep"] and notes[0]["by"] == "Seif"
    assert notes[0]["updated_by"] == "Seif" and notes[0]["updated"].startswith(time.strftime("%Y-%m-%d"))
    assert "Knights who guard" in lore_text(engine)

    s = seif.post("/api/lore/suggestions", json={"kind": "npc", "fields": {
        "name": "Thorin", "aliases": "ثورين, Thorinn", "summary": "A dwarf smith in Brennoch."}}).json()["suggestion"]
    ahmed.post(f"/api/lore/suggestions/{s['id']}/accept")
    r = seif.post("/api/lore/suggestions", json={"kind": "npc", "fields": {"name": "thorin"}})
    assert r.status_code == 422 and "already" in r.json()["detail"]
    s = ahmed.post("/api/lore/suggestions", json={"kind": "npc", "fields": {"name": "Mira", "summary": "A smuggler."}})
    assert s.json()["suggestion"]["status"] == "accepted"

    assert seif.put("/api/npcs/thorin/star", json={"on": True}).json()["starred"]
    assert seif.put("/api/npcs/thorin/important", json={"on": True}).status_code == 403
    assert rica.put("/api/npcs/mira/important", json={"on": True}).status_code == 200
    mine = {n["id"]: n for n in seif.get("/api/npcs").json()["npcs"]}
    theirs = {n["id"]: n for n in rica.get("/api/npcs").json()["npcs"]}
    assert mine["thorin"]["starred"] and not theirs["thorin"]["starred"]           # stars are each person's own
    assert mine["mira"]["important"] and theirs["mira"]["important"]               # important is for everyone
    assert "Important NPCs: Mira (A smuggler.)" in engine._system("")
    assert "ثورين" in engine._expand("Who is Thorin?")                              # searching finds either spelling

    s = seif.post("/api/lore/suggestions", json={"kind": "npc", "target": "thorin",
                                                  "fields": {"name": "Thorin Ironhand"}}).json()["suggestion"]
    ahmed.post(f"/api/lore/suggestions/{s['id']}/accept")
    page = seif.get("/api/npcs/thorin").json()
    assert page["name"] == "Thorin Ironhand" and "Thorin" in page["aliases"]       # the old name still finds him

    assert seif.post("/api/npcs/mira/merge", json={"into": "thorin"}).status_code == 403
    assert not seif.get("/api/npcs").json()["can_edit"] and rica.get("/api/npcs").json()["can_edit"]
    assert rica.post("/api/npcs/mira/merge", json={"into": "thorin"}).json()["into"] == "thorin"   # the DM merges too
    page = seif.get("/api/npcs/thorin").json()
    assert "Mira" in page["aliases"] and page["important"]                         # the mark moved with her
    assert ahmed.delete("/api/npcs/thorin").json()["deleted"] == "thorin"
    assert seif.get("/api/npcs").json()["npcs"] == []
    assert ahmed.delete("/api/lore/notes/the-silver-keep").json()["indexed"]
    assert "Knights who guard" not in lore_text(engine)


def test_answers_know_what_the_players_wrote_and_busy_changes_wait(engine):
    npc = {"n": 1, "title": "NPC: Thorin", "heading": "NPCs > Thorin", "location": "", "text": "Thorin, an NPC.",
           "kind": "lore", "doc_id": "data/lore/npcs/thorin.json"}
    note = npc | {"n": 2, "title": "The Silver Order", "heading": "Faction > The Silver Order",
                  "doc_id": "data/lore/notes/the-silver-order.json"}
    talk = npc | {"n": 3, "title": "Session 3", "heading": "", "kind": "transcript", "doc_id": "data/transcripts/x"}
    text = prompts.format_sources([npc, note, talk])
    assert "[1] NPC: Thorin — NPCs > Thorin (NPC record on the site: the session lines are summaries" in text
    assert "[2] The Silver Order — Faction > The Silver Order (written on the site by the players" in text
    assert "[3] Session 3\n" in text                                                # transcripts as before
    assert '"written on the site"' in prompts.ANSWER_SYSTEM and '"written on the site"' in prompts.RULES_ANSWER_SYSTEM

    # a change saved while someone else's re-index runs goes in when it ends
    ahmed = client(engine, "Ahmed")
    engine.ingesting = True
    r = ahmed.post("/api/lore/suggestions", json={"kind": "note", "fields": {
        "title": "The Ashen Gate", "topic": "Place", "text": "A gate of black stone north of Brennoch."}}).json()
    assert r["suggestion"]["status"] == "accepted" and r["indexed"] is False and "as soon as it ends" in r["note"]
    assert "black stone" not in lore_text(engine)
    engine.ingesting = False
    for _ in range(100):
        if "black stone" in lore_text(engine):
            break
        time.sleep(0.1)
    assert "black stone" in lore_text(engine)


class NpcLLM(FakeLLM):
    """Finds Thorin in the first two parts, then Kael (a player character) and an innkeeper."""

    def __init__(self, fail_after=None):
        super().__init__()
        self.fail_after = fail_after
        self.calls = 0

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if "non-player characters" not in system:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.calls += 1
        self.prompts.append((system, prompt))
        if self.fail_after is not None and self.calls > self.fail_after:
            raise LLMUnavailable("daily limit reached")
        clock = prompt.split("Transcript:\n")[1][1:9]
        found = [{"name": "Thorin", "spelled": "ثورين", "who": "A dwarf smith.", "what": "He sells them a map.",
                  "at": clock, "quote": "ثورين"}]
        if "Kael" in prompt.split("Transcript:")[1]:
            found = [{"name": "Kael", "spelled": "كايل", "who": "", "what": "", "at": clock, "quote": ""},
                     {"name": "The one-eyed innkeeper", "spelled": "", "who": "Runs the inn.", "what": "Serves ale.",
                      "at": clock, "quote": ""}]
        return json.dumps({"npcs": found})


def test_finding_npcs_in_sessions_resumes_and_keeps_edits(lore_archive):
    lore_archive.lore.session_words = 6               # the test session's lines make three batches
    llm = NpcLLM(fail_after=1)
    engine = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    assert [len(p["batches"]) for p in plan_npc_search(engine.lore)] == [3]

    result = find_npcs(engine)                                     # quota runs out after the first call
    assert result["calls_done"] == 1 and result["new"] == 1 and "carry on" in result["error"]
    assert plan_npc_search(engine.lore)[0]["start"] == 1

    llm.fail_after = None
    result = find_npcs(engine)
    assert result["calls_done"] == 2 and not result["error"] and not plan_npc_search(engine.lore)
    npcs = {n["id"]: n for n in engine.lore.npcs()}
    assert set(npcs) == {"thorin", "the-one-eyed-innkeeper"}                      # Kael is a player character
    assert npcs["thorin"]["aliases"] == ["ثورين"] and [s["clock"] for s in npcs["thorin"]["seen"]] == ["00:00:10", "00:00:15"]
    assert "known: Thorin (ثورين)" in llm.prompts[-1][1]                            # the next part knew his name

    engine.lore.suggest("npc", "thorin", {"details": "Owes the party a favour."}, "Seif")
    engine.lore.accept(engine.lore.suggestions()[-1]["id"], "Ahmed")
    find_npcs(engine, redo=True)                                  # reading it again keeps what people wrote
    npcs = {n["id"]: n for n in engine.lore.npcs()}
    assert npcs["thorin"]["details"] == "Owes the party a favour." and len(npcs["thorin"]["seen"]) == 2
    engine.reindex(progress=lambda _: None)
    assert any(p.kind == "lore" and "sells them a map" in p.text for p in engine.index.passages)
    assert any(item["title"] == "NPCs" for g in engine.focus_options()["story"] for item in g["items"])

    # the "innkeeper" was Vaelor all along (like "the goliath" for Arnok: a race, so not another name of his)
    seif, ahmed = client(engine, "Seif"), client(engine, "Ahmed")
    listing = seif.get("/api/npcs").json()
    thorin = next(n for n in listing["npcs"] if n["id"] == "thorin")
    assert thorin["session_ids"] == [listing["session_list"][0]["id"]] and thorin["updated_by"] == "Seif"
    assert len(thorin["updated"]) == len("2026-11-30 21:04")                       # the accepted change's minute
    assert seif.post("/api/npcs/the-one-eyed-innkeeper/party", json={"character": "vaelor"}).status_code == 403
    assert ahmed.post("/api/npcs/the-one-eyed-innkeeper/party", json={"character": "nobody"}).status_code == 404
    r = ahmed.post("/api/npcs/the-one-eyed-innkeeper/party", json={"character": "vaelor"}).json()
    assert r["character"] == "vaelor" and r["indexed"]
    assert "The one-eyed innkeeper" not in engine.party.get("vaelor").terms
    assert "a description, not a name (it means them only when the context shows it): " \
           "Vaelor: The one-eyed innkeeper." in engine._system("")                  # a hint for the chats and the search
    assert "Runs the inn" not in "\n".join(p.text for p in engine.index.passages if p.kind == "lore")
    find_npcs(engine, redo=True)
    assert {n["id"] for n in engine.lore.npcs()} == {"thorin"}                     # reading it again doesn't bring it back
    other = {"id": "another-session", "title": "Another session"}
    raw = {"name": "The one-eyed innkeeper", "who": "Runs another inn."}
    assert engine.lore.add_sighting(raw, other, [{"start_s": 3.0}]) is None         # nor does any other session

    # what the players write as a character's one line reaches the roster the LLM reads
    engine.lore.suggest("character", "vaelor", {"title": "Goliath barbarian"}, "Ahmed")
    engine.lore.accept(engine.lore.suggestions()[-1]["id"], "Ahmed")
    assert "Vaelor (Goliath barbarian)" in engine._system("")


class PlaceLLM(FakeLLM):
    """Finds the Silver Inn, Solania and the Old Mill in every part, and Kael (one of the party) too."""

    def __init__(self, fail_after=None):
        super().__init__()
        self.fail_after = fail_after
        self.calls = 0

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if "List the places" not in system:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.calls += 1
        self.prompts.append((system, prompt))
        if self.fail_after is not None and self.calls > self.fail_after:
            raise LLMUnavailable("daily limit reached")
        clock = prompt.split("Transcript:\n")[1][1:9]
        return json.dumps({"places": [
            {"name": "The Silver Inn", "spelled": "سيلفر إن", "kind": "Tavern", "about": "An inn by the river.",
             "what": "The party sleeps there.", "been": "yes", "at": clock, "quote": "سيلفر"},
            {"name": "Solania", "spelled": "", "kind": "city", "about": "A city to the north.",
             "what": "A trader speaks of it.", "been": "no", "at": clock, "quote": ""},
            {"name": "The Old Mill", "spelled": "", "kind": "mill", "about": "", "what": "Kael hides there.",
             "been": "yes", "at": clock, "quote": ""},
            {"name": "Kael", "spelled": "كايل", "kind": "", "about": "", "what": "", "been": "no", "at": clock, "quote": ""}]})


def test_finding_places_in_sessions(lore_archive):
    lore_archive.lore.session_words = 6               # three parts, as for the NPCs
    llm = PlaceLLM(fail_after=1)
    engine = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    engine.reindex(progress=lambda _: None)
    lore = engine.lore
    # a place written by hand before: it gets the moments, and keeps what was written and who wrote it
    lore.suggest("note", "", {"title": "Solania", "topic": "Place", "text": "Our home city."}, "Seif")
    lore.accept(lore.suggestions()[-1]["id"], "Ahmed")
    assert [len(p["batches"]) for p in plan_place_search(lore)] == [3]
    assert plan_npc_search(lore)                                      # a separate run from the NPCs'

    result = find_places(engine)                                      # quota runs out after the first call
    assert result["calls_done"] == 1 and result["new"] == 2 and "carry on" in result["error"]
    assert plan_place_search(lore)[0]["start"] == 1
    llm.fail_after = None
    result = find_places(engine)
    assert result["calls_done"] == 2 and not result["error"] and not plan_place_search(lore)
    known = llm.prompts[-1][1].split("\n")[0]                          # the next part knew their names
    assert known.startswith("Places already known: ") and "The Silver Inn (سيلفر إن)" in known and "Solania" in known
    places = {n["note"]: n for n in lore.places()}
    assert set(places) == {"solania", "the-silver-inn", "the-old-mill"}               # Kael is one of the party
    inn, solania, mill = places["the-silver-inn"], places["solania"], places["the-old-mill"]
    assert inn["aliases"] == ["سيلفر إن"] and inn["kind"] == "tavern" and inn["text"] == "An inn by the river."
    assert inn["found"] and inn["by"] == "" and len(inn["seen"]) == 3 and all(m["been"] for m in inn["seen"])
    assert solania["text"] == "Our home city." and solania["by"] == "Seif" and not solania.get("found")
    assert len(solania["seen"]) == 3 and not any(m["been"] for m in solania["seen"]) and solania["kind"] == "city"
    assert mill["text"] == "Kael hides there."                                         # no "about": what happened

    # reading again keeps what people changed, and the places written by hand
    lore.suggest("note", "the-silver-inn", {"text": "The innkeeper owes Vaelor a favour."}, "Seif")
    lore.accept(lore.suggestions()[-1]["id"], "Ahmed")
    find_places(engine, redo=True)
    places = {n["note"]: n for n in lore.places()}
    assert places["the-silver-inn"]["text"] == "The innkeeper owes Vaelor a favour."
    assert len(places["the-silver-inn"]["seen"]) == 3 and len(places["solania"]["seen"]) == 3
    engine.reindex(progress=lambda _: None)
    assert "(the party was there): The party sleeps there." in lore_text(engine)        # the chats know when

    seif, rica, ahmed = client(engine, "Seif"), client(engine, "Rica"), client(engine, "Ahmed")
    assert seif.get("/api/lore").json()["places"]["can_find"] is False
    listing = rica.get("/api/lore").json()["places"]
    assert listing["can_find"] and listing["sessions"] == listing["sessions_read"] == 1
    assert seif.post("/api/places/find", json={"dry_run": True}).status_code == 403
    assert rica.post("/api/places/find", json={"dry_run": True}).json() == {"started": False, "sessions": 0, "calls": 0}
    assert rica.post("/api/places/find", json={"dry_run": True, "redo": True}).json()["calls"] == 3

    # the DM takes off a place found by mistake, though not one a player wrote
    assert seif.delete("/api/lore/notes/the-old-mill").status_code == 403
    assert rica.delete("/api/lore/notes/solania").status_code == 403
    assert rica.delete("/api/lore/notes/the-old-mill").status_code == 200
    find_places(engine, redo=True)
    assert lore.find_place("The Old Mill") is None                                    # not brought back
    other = {"id": "another-session", "title": "Another session"}
    assert lore.add_place({"name": "Old Mill", "what": "A real mill."}, other, [{"start_s": 3.0}]) is None   # nor any other session

    # one place found under two names
    assert seif.post("/api/lore/notes/the-silver-inn/merge", json={"into": "solania"}).status_code == 403
    assert rica.post("/api/lore/notes/the-silver-inn/merge", json={"into": "the-silver-inn"}).status_code == 422
    assert rica.post("/api/lore/notes/the-silver-inn/merge", json={"into": "solania"}).json()["indexed"]
    solania = lore.note("solania")
    assert solania["aliases"] == ["The Silver Inn", "سيلفر إن"] and len(solania["seen"]) == 6
    assert solania["text"] == "Our home city.\n\nThe innkeeper owes Vaelor a favour." and solania["by"] == "Seif"
    assert lore.find_place("silver inn") == "solania"
    assert ahmed.get("/api/lore").json()["places"]["can_find"]                         # admins can always


GLOSSARY = """\
## Campaign names
Valthoraak, the BBEG (probably)
Chris, Hareedy's right hand man

## Other spellings
Hareedy / Haridy / هريدي
"""


def test_npcs_take_the_glossarys_spelling(lore_archive, capsys):
    path = lore_archive.root / "config" / "glossary.txt"
    path.write_text(GLOSSARY, encoding="utf-8")
    lore_archive.party.glossary = "config/glossary.txt"
    engine = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    lore = engine.lore
    earlier = {"id": "earlier", "title": "An earlier session"}
    for name, who in (("Falorak", "A being the cult wants to wake."), ("Haridy", "A trader."),
                      ("Kris", "Hareedy's right-hand man."), ("Chris", "Hareedy's protege."),
                      ("Regulus", "A priest who serves Falorak.")):
        lore.add_sighting({"name": name, "who": who, "quote": f"{name}!"}, earlier, [{"start_s": 10.0, "text": f"{name}!"}])
    changes = {x["name"]: x for x in lore.glossary_names(engine.glossary.current)}
    assert set(changes) == {"Falorak", "Haridy", "Kris"}
    assert changes["Haridy"]["to"] == "Hareedy" and changes["Haridy"]["sure"]           # listed as a spelling
    assert changes["Falorak"]["to"] == "Valthoraak" and not changes["Falorak"]["sure"]  # sounds like it
    assert changes["Kris"]["into"] == "chris"

    config = lore_archive.root / "rag.toml"
    at = lambda x: (lore_archive.root / x).as_posix()                                    # noqa: E731
    config.write_text(f'[party]\nroster = "{at("config/party.toml")}"\nglossary = "{at("config/glossary.txt")}"\n'
                      f'[lore]\nstore = "{at("data/lore")}"\n', encoding="utf-8")
    npcs_cli.main(["--config", str(config), "names"])
    out = capsys.readouterr().out
    assert "Haridy  ->  Hareedy" in out and "Kris  ->  Chris  (merged" in out and "--apply" in out
    assert lore.npc("falorak")["name"] == "Falorak"                                     # only listed
    npcs_cli.main(["--config", str(config), "names", "--apply", "--skip", "haridy"])
    out = capsys.readouterr().out
    assert "renamed Falorak to Valthoraak" in out and "renamed Kris to Chris" in out and "Haridy" not in out

    falorak = lore.npc("falorak")
    assert falorak["name"] == "Valthoraak" and falorak["aliases"] == ["Falorak"]
    assert lore.find_npc("Falorak") == "falorak"                                        # the old name still finds him
    assert falorak["seen"][0]["quote"] == "Falorak!"                                    # what was said stays as said
    regulus = lore.npc("regulus")                                                       # other pages say it right too
    assert regulus["summary"] == regulus["seen"][0]["who"] == "A priest who serves Valthoraak."
    with pytest.raises(KeyError):
        lore.npc("kris")
    chris = lore.npc("chris")
    assert "Kris" in chris["aliases"] and len(chris["seen"]) == 2
    change = lore.history("npc", "falorak")[0]
    assert change["fields"]["name"] == {"before": "Falorak", "after": "Valthoraak"} and "glossary" in change["why"]
    g = engine.glossary.current                                                         # the misheard ones are written down
    assert ["Valthoraak", "Falorak"] in g.spellings and ["Chris", "Kris"] in g.spellings
    assert [x["name"] for x in lore.glossary_names(g)] == ["Haridy"]

    # finding NPCs: a name the glossary lists as another spelling is saved under the one to use
    with path.open("a", encoding="utf-8") as f:
        f.write("Thorgrim / Thorin\n")
    lore_archive.lore.session_words = 6
    llm = NpcLLM()
    finder = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    find_npcs(finder)
    assert lore.find_npc("Thorin") is None and lore.npc("thorgrim")["aliases"] == ["ثورين"]
    assert "spelled as the glossary spells it" in llm.prompts[-1][0] and "Thorgrim / Thorin" in llm.prompts[-1][0]


def test_users_command_links_characters(lore_archive, monkeypatch, capsys):
    config = lore_archive.root / "rag.toml"
    users = (lore_archive.root / "config" / "users.toml").as_posix()
    config.write_text(f'[server]\nusers = "{users}"\n[party]\nroster = "{(lore_archive.root / "config" / "party.toml").as_posix()}"\n',
                      encoding="utf-8")
    users_cli.main(["--config", str(config), "character", "seif", "Vaelor"])
    assert "Seif plays vaelor" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        users_cli.main(["--config", str(config), "character", "seif", "nobody"])
    users_cli.main(["--config", str(config), "list"])
    assert "Seif                 member   vaelor" in capsys.readouterr().out
    users_cli.main(["--config", str(config), "character", "seif", "none"])
    assert load_users(lore_archive.root / "config" / "users.toml")["seif"].character == ""


class MergeLLM(FakeLLM):
    """Merges by keeping both details, and says so."""

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if schema is not prompts.MERGE_SCHEMA:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.prompts.append((system, prompt))
        return json.dumps({"fields": [{"field": "details", "text": "Lives in Varn. Sells bad ale."}],
                           "note": "Kept Seif's town and Nour's ale."})


def test_reviewers_see_what_a_change_affects_and_merge_clashing_ones(engine, lore_archive):
    save_users(lore_archive.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password")) for n, role in
                (("Ahmed", "admin"), ("Rica", "dm"), ("Seif", "member"), ("Nour", "member"))])
    seif, nour, ahmed, rica = (client(engine, n) for n in ("Seif", "Nour", "Ahmed", "Rica"))
    ahmed.post("/api/lore/suggestions", json={"kind": "npc", "fields": {"name": "Olik", "aliases": "Oleek",
                                                                         "details": "Lives in Brenn."}})
    seif.put("/api/npcs/olik/star", json={"on": True})
    a = seif.post("/api/lore/suggestions", json={"kind": "npc", "target": "olik", "fields": {
        "details": "Lives in Varn.", "aliases": "اوليك"}}).json()["suggestion"]
    b = nour.post("/api/lore/suggestions", json={"kind": "npc", "target": "olik", "fields": {
        "details": "Lives in Brenn. Sells bad ale.", "name": "Olik the Brewer"}}).json()["suggestion"]

    queue = {s["id"]: s for s in ahmed.get("/api/lore/suggestions").json()["suggestions"]}
    said = {e["text"]: e["warn"] for e in queue[a["id"]]["effects"]}
    assert "Olik's page (starred by 1 person)" in said
    assert said["The chats and the search also find them as “اوليك”"] is False
    assert said["They stop finding them as “Oleek”, and reading the sessions again won't link those spellings "
                "to this page"] is True
    assert any(t.startswith("Nour also suggests a change to “What we know”") and w for t, w in said.items())
    assert [(c["id"], c["fields"]) for c in queue[a["id"]]["clashes"]] == [(b["id"], ["details"])]
    assert any(e["text"].startswith("Renames Olik to Olik the Brewer") for e in queue[b["id"]]["effects"])
    mine = seif.get("/api/lore/suggestions").json()["suggestions"][0]
    assert "clashes" not in mine and not any("Nour" in e["text"] for e in mine["effects"])   # others' stay private

    # the language model drafts one text from both; nothing is saved until a reviewer accepts it
    assert seif.post(f"/api/lore/suggestions/{a['id']}/merge", json={"other": b["id"]}).status_code == 403
    engine.llm = FakeLLM(fail=True)
    r = rica.post(f"/api/lore/suggestions/{a['id']}/merge", json={"other": b["id"]})
    assert r.status_code == 503 and "by hand" in r.json()["detail"]
    engine.llm = MergeLLM()
    draft = rica.post(f"/api/lore/suggestions/{a['id']}/merge", json={"other": b["id"]}).json()
    assert draft["fields"] == {"name": "Olik the Brewer", "aliases": "اوليك", "details": "Lives in Varn. Sells bad ale."}
    assert draft["note"] == "Kept Seif's town and Nour's ale." and draft["model"] == "fake-llm"
    prompt = engine.llm.prompts[-1][1]
    assert prompt.index("Version 1, by Seif") < prompt.index("Version 2, by Nour") and "Lives in Brenn." in prompt
    assert 'Field "name"' not in prompt and 'Field "aliases"' not in prompt     # only what both changed goes to it
    assert rica.post(f"/api/lore/suggestions/{a['id']}/merge", json={"other": "s-nothing"}).status_code == 422
    assert {s["status"] for s in ahmed.get("/api/lore/suggestions").json()["suggestions"]} == {"pending", "accepted"}

    r = rica.post(f"/api/lore/suggestions/{a['id']}/accept", json={"fields": draft["fields"], "merge": b["id"]})
    assert r.json()["suggestion"]["merged_with"] == {"id": b["id"], "by": "Nour"}
    npc = seif.get("/api/npcs/olik").json()
    assert npc["name"] == "Olik the Brewer" and npc["details"] == "Lives in Varn. Sells bad ale."
    assert set(npc["aliases"]) == {"اوليك", "Olik"} and npc["edited_by"] == "Seif and Nour"
    theirs = nour.get("/api/lore/suggestions").json()["suggestions"][0]
    assert theirs["status"] == "accepted" and theirs["merged_with"]["by"] == "Seif"
    assert theirs["before"]["details"] == "Lives in Brenn." and nour.get("/api/status").json()["lore"]["news"] == 1

    # changed on the site after it was sent: "Before" is what is there now, and it can be merged with that
    c = seif.post("/api/lore/suggestions", json={"kind": "npc", "target": "olik", "fields": {
        "details": "Lives in Varn. Sells bad ale. Owes Kael money."}}).json()["suggestion"]
    assert rica.post(f"/api/lore/suggestions/{c['id']}/merge", json={}).status_code == 422   # nothing to merge yet
    ahmed.post("/api/lore/suggestions", json={"kind": "npc", "target": "olik", "fields": {
        "details": "Lives in Varn. Sells good ale."}})
    waiting = next(s for s in ahmed.get("/api/lore/suggestions").json()["suggestions"] if s["id"] == c["id"])
    assert waiting["stale"] == ["details"] and waiting["now"]["details"] == "Lives in Varn. Sells good ale."
    assert any("changed after this was sent" in e["text"] and e["warn"] for e in waiting["effects"])
    assert rica.post(f"/api/lore/suggestions/{c['id']}/merge", json={}).status_code == 200
    assert "started from:\nLives in Varn. Sells bad ale." in engine.llm.prompts[-1][1]
    seif.delete(f"/api/lore/suggestions/{c['id']}")

    # only some parts: the rest stays as it is
    d = seif.post("/api/lore/suggestions", json={"kind": "npc", "target": "olik", "fields": {
        "summary": "A brewer.", "details": "Gone."}}).json()["suggestion"]
    assert ahmed.post(f"/api/lore/suggestions/{d['id']}/accept", json={"fields": {}}).status_code == 422
    r = ahmed.post(f"/api/lore/suggestions/{d['id']}/accept", json={"fields": {"summary": "A brewer."}}).json()
    assert r["suggestion"]["accepted_fields"] == {"summary": "A brewer."} and r["suggestion"]["before"] == {"summary": ""}
    npc = seif.get("/api/npcs/olik").json()
    assert npc["summary"] == "A brewer." and npc["details"] == "Lives in Varn. Sells good ale."


class CheckLLM(FakeLLM):
    """Finds the altar in passage 1, and answers one claim badly."""

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if schema is not prompts.CHECK_SCHEMA:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.prompts.append((system, prompt))
        return json.dumps({"summary": "The altar comes up in the session.", "claims": [
            {"claim": "Thorin found the altar", "verdict": "Supported", "source": "1", "why": "“altar قدامك”"},
            {"claim": "Thorin is a dwarf", "verdict": "maybe", "source": "none", "why": ""}]})


def test_history_undo_reactions_checks_and_a_players_lot(engine, lore_archive):
    save_users(lore_archive.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password")) for n, role in
                (("Ahmed", "admin"), ("Rica", "dm"), ("Seif", "member"), ("Nour", "member"))])
    seif, nour, ahmed, rica = (client(engine, n) for n in ("Seif", "Nour", "Ahmed", "Rica"))
    ahmed.post("/api/lore/suggestions", json={"kind": "npc", "fields": {"name": "Thorin", "details": "Sells maps."}})
    s = seif.post("/api/lore/suggestions", json={"kind": "npc", "target": "thorin", "fields": {
        "details": "Sells maps. Found the altar."}}).json()["suggestion"]

    # the others say whether they remember it the same way; the sender can't
    assert seif.put(f"/api/lore/suggestions/{s['id']}/react", json={"agree": True}).status_code == 403
    nour.put(f"/api/lore/suggestions/{s['id']}/react", json={"agree": False, "note": "It was  Mira who found it"})
    seen = {x["id"]: x for x in nour.get("/api/lore/suggestions").json()["suggestions"]}
    assert not seen[s["id"]]["mine"] and seen[s["id"]]["reactions"]["nour"]["note"] == "It was Mira who found it"
    assert seen[s["id"]]["your_reaction"]["agree"] is False
    queue = {x["id"]: x for x in ahmed.get("/api/lore/suggestions").json()["suggestions"]}
    assert queue[s["id"]]["look"] == "someone remembers it differently"
    assert nour.put(f"/api/lore/suggestions/{s['id']}/react", json={"agree": None}).json() == {"reactions": {}}

    # what the sessions say, kept on the suggestion
    engine.llm = CheckLLM()
    assert seif.post(f"/api/lore/suggestions/{s['id']}/check").status_code == 403
    r = rica.post(f"/api/lore/suggestions/{s['id']}/check").json()
    assert [c["verdict"] for c in r["claims"]] == ["supported", "not found"] and r["model"] == "fake-llm"
    assert r["claims"][0]["moment"]["session"] == "ABC123" and r["claims"][1]["moment"] is None
    assert "Found the altar." in engine.llm.prompts[-1][1] and "\n[1] " in engine.llm.prompts[-1][1]
    queue = {x["id"]: x for x in ahmed.get("/api/lore/suggestions").json()["suggestions"]}
    assert queue[s["id"]]["check"]["summary"] == "The altar comes up in the session."

    # a player's lot at once: what needs a look stays
    t = seif.post("/api/lore/suggestions", json={"kind": "note", "fields": {
        "title": "The Altar", "topic": "Place", "text": "A stone altar in the crypt."}}).json()["suggestion"]
    u = nour.post("/api/lore/suggestions", json={"kind": "npc", "target": "thorin", "fields": {
        "details": "Sells maps and rope."}}).json()["suggestion"]
    assert seif.post("/api/lore/suggestions/accept-all", json={"by": "Seif"}).status_code == 403
    r = ahmed.post("/api/lore/suggestions/accept-all", json={"by": "Seif", "reply": "Thanks"}).json()
    assert r["accepted"] == [t["id"]] and r["skipped"] == [s["id"]] and r["indexed"]
    assert [n["title"] for n in seif.get("/api/lore").json()["notes"]] == ["The Altar"]

    # every accepted change is kept with what it replaced, and can be undone
    ahmed.post(f"/api/lore/suggestions/{u['id']}/decline")
    rica.post(f"/api/lore/suggestions/{s['id']}/accept")
    changes = seif.get("/api/lore/history", params={"kind": "npc", "target": "thorin"}).json()["changes"]
    assert changes[0]["fields"] == {"details": {"before": "Sells maps.", "after": "Sells maps. Found the altar."}}
    assert changes[0]["by"] == "Seif" and changes[0]["accepted_by"] == "Rica" and changes[-1]["new"]
    assert seif.post(f"/api/lore/history/{changes[0]['id']}/undo").status_code == 403
    r = ahmed.post(f"/api/lore/history/{changes[0]['id']}/undo").json()
    assert r["suggestion"]["undo_of"] == changes[0]["id"] and r["indexed"]
    assert seif.get("/api/npcs/thorin").json()["details"] == "Sells maps."
    again = ahmed.post(f"/api/lore/history/{changes[0]['id']}/undo")
    assert again.status_code == 422 and again.json()["detail"] == "Already undone by Ahmed."
    mine = {x["id"]: x for x in seif.get("/api/lore/suggestions").json()["suggestions"]}
    assert mine[s["id"]]["undone"]["by"] == "Ahmed"
    assert ahmed.post(f"/api/lore/history/{changes[-1]['id']}/undo").json()["detail"].startswith("It was new")

    ahmed.post("/api/lore/suggestions", json={"kind": "npc", "target": "thorin", "fields": {"details": "Sells maps and ale."}})
    ahmed.post("/api/lore/suggestions", json={"kind": "npc", "target": "thorin", "fields": {"details": "Sells rope."}})
    older = seif.get("/api/lore/history", params={"kind": "npc", "target": "thorin"}).json()["changes"][1]
    r = ahmed.post(f"/api/lore/history/{older['id']}/undo")
    assert r.status_code == 422 and "“What we know” changed after this" in r.json()["detail"]


def test_the_dm_reads_and_adds_to_the_glossary_on_the_site(lore_archive):
    path = lore_archive.root / "config" / "glossary.txt"
    path.write_bytes(("# notes for whoever edits it\n" + GLOSSARY).replace("\n", "\r\n").encode("utf-8"))
    lore_archive.party.glossary = "config/glossary.txt"
    engine = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    seif, rica, ahmed = client(engine, "Seif"), client(engine, "Rica"), client(engine, "Ahmed")
    assert seif.get("/api/status").json()["glossary"] == rica.get("/api/status").json()["glossary"] == 3
    read = seif.get("/api/glossary").json()                             # every player reads it, Valthoraak, Chris, Hareedy
    assert not read["can_edit"] and read["renames"] == read["missing"] == [] and read["sections"]
    g = rica.get("/api/glossary").json()
    assert g["can_edit"]
    assert [s["title"] for s in g["sections"]] == ["Campaign names", "Other spellings"]
    assert g["sections"][0]["lines"][0] == {"text": "Valthoraak, the BBEG (probably)", "head": "Valthoraak"}
    assert "notes for whoever" in g["text"] and g["file"] == "config/glossary.txt" and not g["changed"]

    assert seif.post("/api/glossary/lines", json={"section": "Campaign names", "line": "Sera"}).status_code == 403
    g = rica.post("/api/glossary/lines", json={"section": "Campaign names", "line": "Sera  Anton -- Kael's sister"}).json()
    assert g["sections"][0]["lines"][-1]["text"] == "Sera Anton -- Kael's sister" and g["changed"]["by"] == "Rica"
    assert g["can_edit"]                                                # the page keeps its tools after a change
    assert "Chris, Hareedy's right hand man\r\nSera Anton -- Kael's sister\r\n\r\n## Other spellings" \
           in path.read_bytes().decode("utf-8")
    assert "Sera Anton" in engine._system("")                                           # the next answer knows her
    rica.post("/api/glossary/lines", json={"section": "Places", "line": "Elkrana, Kael's kingdom"})
    assert path.read_bytes().decode("utf-8").endswith("\r\n\r\n## Places\r\nElkrana, Kael's kingdom\r\n")
    assert rica.post("/api/glossary/lines", json={"section": "Places", "line": "# a note"}).status_code == 422

    old = g["version"]
    g = rica.get("/api/glossary").json()
    assert rica.put("/api/glossary", json={"text": "x", "version": old}).status_code == 409   # changed since
    g = ahmed.put("/api/glossary", json={"text": g["text"].replace("(probably)", "(for sure)"),
                                         "version": g["version"]}).json()
    saved = path.read_bytes().decode("utf-8")
    assert "(for sure)" in saved and "\n" not in saved.replace("\r\n", "") and g["changed"]["by"] == "Ahmed"
    assert list((lore_archive.root / "data" / "lore" / "glossary-versions").glob("*.txt"))   # what it replaced

    lore = engine.lore
    earlier = {"id": "earlier", "title": "An earlier session"}
    for name in ("Falorak", "Kris", "Chris"):
        lore.add_sighting({"name": name, "who": f"{name} is here."}, earlier, [{"start_s": 1.0}])
    g = rica.get("/api/glossary").json()
    assert {(x["name"], x["to"]) for x in g["renames"]} == {("Falorak", "Valthoraak"), ("Kris", "Chris")}
    assert seif.post("/api/glossary/renames", json={"npc": "falorak", "to": "Valthoraak"}).status_code == 403
    r = rica.post("/api/glossary/renames", json={"npc": "falorak", "to": "Valthoraak"}).json()
    assert r["indexed"] and lore.npc("falorak")["name"] == "Valthoraak" and [x["name"] for x in r["renames"]] == ["Kris"]
    assert "Hareedy / Haridy / هريدي\r\nValthoraak / Falorak\r\n" in path.read_bytes().decode("utf-8")
    assert rica.post("/api/glossary/renames", json={"npc": "falorak", "to": "Valthoraak"}).status_code == 404
    r = rica.post("/api/glossary/renames", json={"npc": "kris", "to": "Chris"}).json()   # the DM merges them too
    assert r["renamed"]["into"] == "chris" and "Kris" in lore.npc("chris")["aliases"] and not r["renames"]
    lore.add_sighting({"name": "Khris", "who": "Khris is here."}, earlier, [{"start_s": 1.0}])
    g = rica.post("/api/glossary/renames", json={"npc": "khris", "to": "Chris", "skip": True}).json()
    assert not g["renames"] and lore.npc("khris")["name"] == "Khris"                    # not the same, they said


def test_the_glossary_and_the_npc_pages_stay_in_step(lore_archive):
    path = lore_archive.root / "config" / "glossary.txt"
    path.write_text(GLOSSARY + "Dharak / Dahrak\n", encoding="utf-8")
    lore_archive.party.glossary = "config/glossary.txt"
    engine = RagEngine(lore_archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    seif, rica = client(engine, "Seif"), client(engine, "Rica")
    lore, earlier = engine.lore, {"id": "earlier", "title": "An earlier session"}
    for name in ("Valthoraak", "Chris", "Hareedy", "Dahrak", "Ilsa"):
        lore.add_sighting({"name": name, "who": f"{name} is here. More about them."}, earlier, [{"start_s": 1.0}])
    text = lambda: path.read_text(encoding="utf-8")                                     # noqa: E731

    # a name changed on an NPC's page: the glossary follows, and keeps the old one as another spelling
    rica.post("/api/lore/suggestions", json={"kind": "npc", "target": "valthoraak", "fields": {"name": "Valthoraak the Undying"}})
    assert "Valthoraak the Undying, the BBEG (probably)" in text() and "Valthoraak the Undying / Valthoraak\n" in text()
    assert rica.get("/api/glossary").json()["changed"]["by"] == "Rica"
    s = seif.post("/api/lore/suggestions", json={"kind": "npc", "target": "chris", "fields": {"name": "Chris Hale"}}).json()
    effects = next(x for x in rica.get("/api/lore/suggestions").json()["suggestions"] if x["id"] == s["suggestion"]["id"])["effects"]
    assert any(e["text"].startswith("The glossary calls them Chris: it will call them Chris Hale") for e in effects)
    rica.post(f"/api/lore/suggestions/{s['suggestion']['id']}/accept")
    assert "Chris Hale, Hareedy's right hand man" in text() and "Chris Hale / Chris\n" in text()
    rica.post(f"/api/lore/history/{lore.history('npc', 'chris')[0]['id']}/undo")          # undoing it puts it back
    assert "\nChris, Hareedy's right hand man" in text() and "Chris / Chris Hale\n" in text()

    # renamed before the glossary followed: the page is newer. Found under a misheard name: the glossary is right
    follows, lore.on_rename = lore.on_rename, None
    lore.accept(lore.suggest("npc", "hareedy", {"name": "Hareedy the Trader"}, "Seif")["id"], "Rica")
    lore.on_rename = follows
    g = rica.get("/api/glossary").json()
    advice = {x["name"]: (x["to"], x["advice"]) for x in g["renames"]}
    assert advice == {"Hareedy the Trader": ("Hareedy", "page"), "Dahrak": ("Dharak", "glossary")}
    assert next(x for x in g["renames"] if x["advice"] == "page")["named_by"] == "Seif"
    assert [x["name"] for x in g["missing"]] == ["Ilsa"] and "Campaign names" in g["name_sections"]

    assert seif.post("/api/glossary/sync").status_code == 403
    r = rica.post("/api/glossary/sync").json()
    assert r["synced"] == {"glossary": ["Hareedy the Trader"], "pages": ["Dharak"]} and not r["renames"]
    assert "Hareedy the Trader / Hareedy / Haridy / هريدي" in text() and lore.npc("dahrak")["name"] == "Dharak"

    # both sides were written by people: Sync leaves it, and someone picks
    follows, lore.on_rename = lore.on_rename, None
    lore.accept(lore.suggest("npc", "dahrak", {"name": "Dahrak"}, "Seif")["id"], "Rica")
    lore.on_rename = follows
    g = rica.post("/api/glossary/sync").json()
    assert [(x["name"], x["advice"]) for x in g["renames"]] == [("Dahrak", "conflict")] and g["synced"] == {"glossary": [], "pages": []}
    g = rica.post("/api/glossary/renames", json={"npc": "dahrak", "to": "Dharak", "keep": "page"}).json()
    assert "Dahrak / Dharak" in text() and not g["renames"]

    # NPCs the glossary doesn't have yet: a line each, and their other spellings
    lore.accept(lore.suggest("npc", "ilsa", {"aliases": "إلسا"}, "Rica")["id"], "Rica")
    assert rica.post("/api/glossary/npcs", json={"npcs": ["ilsa"], "section": "Other spellings"}).status_code == 422
    g = rica.post("/api/glossary/npcs", json={"npcs": ["ilsa"], "section": "Campaign names"}).json()
    assert g["added"] == ["Ilsa"] and not g["missing"] and g["can_edit"]
    assert "\nIlsa, Ilsa is here\n" in text() and "Ilsa / إلسا" in text()
