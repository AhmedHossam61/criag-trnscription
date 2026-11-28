import json
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import users as users_cli
from craig_transcriber.llm.base import LLMUnavailable
from craig_transcriber.rag import prompts
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import find_npcs, plan_npc_search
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
    note = {"kind": "note", "fields": {"title": "The Silver Order", "topic": "Faction",
                                       "text": "Knights who guard the celestial shards from the cult."}}
    assert seif.post("/api/lore/suggestions", json={"kind": "note", "fields": {"title": "No text"}}).status_code == 422
    s = seif.post("/api/lore/suggestions", json=note).json()["suggestion"]
    ahmed.post(f"/api/lore/suggestions/{s['id']}/accept")
    notes = seif.get("/api/lore").json()["notes"]
    assert [n["title"] for n in notes] == ["The Silver Order"] and notes[0]["by"] == "Seif"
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
    assert rica.post("/api/npcs/mira/merge", json={"into": "thorin"}).status_code == 403   # merging stays with admins
    assert not rica.get("/api/npcs").json()["can_edit"] and ahmed.get("/api/npcs").json()["can_edit"]
    assert ahmed.post("/api/npcs/mira/merge", json={"into": "thorin"}).json()["into"] == "thorin"
    page = seif.get("/api/npcs/thorin").json()
    assert "Mira" in page["aliases"] and page["important"]                         # the mark moved with her
    assert ahmed.delete("/api/npcs/thorin").json()["deleted"] == "thorin"
    assert seif.get("/api/npcs").json()["npcs"] == []
    assert ahmed.delete("/api/lore/notes/the-silver-order").json()["indexed"]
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
        "title": "The Ashen Gate", "text": "A gate of black stone north of Brennoch."}}).json()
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
    assert engine.lore.add_sighting(raw, other, [{"start_s": 3.0}]) == "new"        # elsewhere it can be an NPC

    # what the players write as a character's one line reaches the roster the LLM reads
    engine.lore.suggest("character", "vaelor", {"title": "Goliath barbarian"}, "Ahmed")
    engine.lore.accept(engine.lore.suggestions()[-1]["id"], "Ahmed")
    assert "Vaelor (Goliath barbarian)" in engine._system("")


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
