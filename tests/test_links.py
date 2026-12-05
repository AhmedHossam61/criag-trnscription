"""The links between the party, the NPCs, the places and the items: found in the sessions, checked,
changed and taken off on the site, followed by the chats; and names taken off or changed stay that way."""

import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.lore import find_links, find_npcs, find_places, plan_link_search
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker

PW = "a-long-password"


class LinkLLM(FakeLLM):
    """The notes: Thorin made the iron key (and a name nobody knows, and Kael linked to himself);
    the transcript: Kael carries it, and Thorin made it again."""

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if "List how two of them are linked" not in system:
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        self.prompts.append((system, prompt))
        if "Mira" in prompt:
            return json.dumps({"links": []})
        if "The players' notes" in prompt:
            return json.dumps({"links": [
                {"from": "Thorin", "to": "The Iron Key", "says": "Made.", "what": "Thorin forges it.", "at": "", "quote": ""},
                {"from": "Nobody Known", "to": "The Iron Key", "says": "has", "what": "", "at": "", "quote": ""},
                {"from": "Kael", "to": "Kael", "says": "is", "what": "", "at": "", "quote": ""}]})
        clock = prompt.split("Transcript:\n")[1][1:9]
        return json.dumps({"links": [
            {"from": "kael", "to": "the iron key", "says": "carries", "what": "Kael takes the key.", "at": clock, "quote": ""},
            {"from": "Thorin", "to": "The Iron Key", "says": "made", "what": "Thorin made it.", "at": clock, "quote": ""},
            {"from": "Thorin", "to": "The Glass Tower", "says": "lives in", "what": "Thorin's forge is there.", "at": clock, "quote": ""}]})


@pytest.fixture
def world(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml",
               [User(n, role, hash_password(PW)) for n, role in (("Ahmed", "admin"), ("Rica", "editor"), ("Seif", "member"))])
    (archive.root / "config" / "party.toml").write_text('[[character]]\nname = "Kael"\nrole = "main"\n', encoding="utf-8")
    sessions = archive.root / "data" / "documents" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "2026-08-29.txt").write_text("Thorin forged the iron key.", encoding="utf-8")
    (sessions / "Session 3.txt").write_text("Mira the ferrywoman took us across.", encoding="utf-8")
    llm = LinkLLM()
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=llm)
    lore = engine.lore
    for kind, fields in (("npc", {"name": "Thorin", "summary": "A dwarf smith."}),
                         ("note", {"title": "The Iron Key", "topic": "Item", "text": "Opens the crypt."}),
                         ("note", {"title": "The Glass Tower", "topic": "Place", "text": "Over the bay."})):
        lore.accept(lore.suggest(kind, "", fields, "Ahmed")["id"], "Ahmed")
    return engine, llm


def client(engine, name):
    c = TestClient(create_app(engine, warm_up=False))
    c.post("/login", data={"name": name, "password": PW})
    return c


def test_links_are_found_between_things_already_known(world):
    engine, llm = world
    lore = engine.lore
    result = find_links(engine)
    assert not result["error"] and result["new"] == 3
    system, prompt = llm.prompts[0]
    assert "List how two of them are linked" in system
    assert "The party: Kael." in prompt and "NPCs: Thorin." in prompt and "Items: The Iron Key." in prompt
    links = {(k["from"], k["says"], k["to"]): k for k in lore.links.all()}
    assert set(links) == {("npc:thorin", "made", "item:the-iron-key"), ("pc:kael", "carries", "item:the-iron-key"),
                          ("npc:thorin", "lives in", "place:the-glass-tower")}     # nobody known, and Kael to Kael, left out
    made = links[("npc:thorin", "made", "item:the-iron-key")]
    assert [m["notes"] if "notes" in m else m["clock"] for m in made["seen"]][0] == "2026-08-29"
    assert len(made["seen"]) == 2 and made["found"] and not made["kept"]
    assert not plan_link_search(lore)                                     # every session read

    # the chats get what the question's names are linked to, a step or two out
    said = lore.links.describe_for("Who has the iron key?")
    assert "- Kael carries The Iron Key (" in said and "- Thorin made The Iron Key (" in said
    assert "- Thorin lives in The Glass Tower" in said                     # two steps from the key
    assert lore.links.describe_for("What is the weather like?") == ""
    engine.reindex(progress=lambda _: None)
    list(engine.ask("Who has the iron key?", mode="single"))
    assert "Kael carries The Iron Key" in llm.prompts[-1][0]               # in the answer's system prompt

    # reading again: links nobody checked are found again; one taken off, or changed, isn't
    carries = links[("pc:kael", "carries", "item:the-iron-key")]
    lore.links.delete(carries["id"], "Ahmed")
    lore.links.change(links[("npc:thorin", "made", "item:the-iron-key")]["id"], "Ahmed", says="forged")
    find_links(engine, redo=True)
    now = {(k["from"], k["says"], k["to"]): k for k in lore.links.all()}
    assert set(now) == {("npc:thorin", "forged", "item:the-iron-key"), ("npc:thorin", "lives in", "place:the-glass-tower")}
    assert now[("npc:thorin", "forged", "item:the-iron-key")]["kept"] == "Ahmed"
    assert len(now[("npc:thorin", "forged", "item:the-iron-key")]["seen"]) == 2       # its moments found under the old words
    gone = lore.links.removed()
    assert [(x["from_name"], x["says"], x["to_name"]) for x in gone] == [("Kael", "carries", "The Iron Key")]
    lore.links.allow_again(gone[0]["n"], "pc:kael", "item:the-iron-key")
    find_links(engine, redo=True)
    assert any(k["says"] == "carries" for k in lore.links.all())           # let back, and found again


def test_found_links_must_make_sense(world):
    engine, llm = world
    lore = engine.lore
    m = {"session": "ABC123", "session_title": "Session 1", "what": "They talk."}
    assert lore.links.add_found({"from": "Kael", "to": "Thorin", "says": "lives in"}, m) is None        # nobody lives in an NPC
    assert lore.links.add_found({"from": "Kael", "to": "The Glass Tower", "says": "carries"}, m) is None
    assert lore.links.add_found({"from": "Kael", "to": "Thorin", "says": "Is a friend of"}, m) == "new"
    assert lore.links.add_found({"from": "Thorin", "to": "Kael", "says": "is a friend of"}, m) == "seen"  # the other way round: the same
    assert [(k["from"], len(k["seen"])) for k in lore.links.all()] == [("pc:kael", 2)]
    find_links(engine)
    assert "After \"lives in\"" in llm.prompts[0][0] and "give each link" in llm.prompts[0][0]


def test_links_follow_the_things_they_join(world):
    engine, _ = world
    lore = engine.lore
    find_links(engine)
    lore.accept(lore.suggest("npc", "", {"name": "Thorin Smith"}, "Ahmed")["id"], "Ahmed")
    lore.merge_npcs("thorin", "thorin-smith")                              # merged: the links move
    assert {k["from"] for k in lore.links.all() if k["says"] == "made"} == {"npc:thorin-smith"}
    lore.delete_note("the-glass-tower")                                    # deleted: its links go
    assert not [k for k in lore.links.all() if k["to"] == "place:the-glass-tower"]
    assert lore.links.nodes()["pc:kael"]["kind"] == "pc"


def test_the_connections_page_and_who_may_change_the_links(world):
    engine, _ = world
    lore = engine.lore
    find_links(engine)
    seif, rica = client(engine, "Seif"), client(engine, "Rica")
    page = seif.get("/api/links").json()
    assert page["can_edit"] is False and page["removed"] == 0
    assert {n["ref"] for n in page["nodes"]} >= {"pc:kael", "npc:thorin", "item:the-iron-key", "place:the-glass-tower"}
    first = {s["id"]: i for i, s in enumerate(page["sessions"])}
    made = next(k for k in page["links"] if k["says"] == "made")
    assert made["first"] == first["ABC123"] and made["seen"][0]["session_title"]
    assert next(n for n in page["nodes"] if n["ref"] == "pc:kael")["first"] == -1

    assert seif.post("/api/links", json={"from": "pc:kael", "to": "npc:thorin", "says": "trusts"}).status_code == 403
    assert seif.post("/api/links/find", json={"dry_run": True}).status_code == 403
    assert rica.get("/api/links").json()["can_edit"] is True
    added = rica.post("/api/links", json={"from": "pc:kael", "to": "npc:thorin", "says": "Trusts"}).json()["link"]
    assert added["says"] == "trusts" and added["kept"] == "Rica" and not added["found"]
    assert rica.post("/api/links", json={"from": "pc:kael", "to": "npc:thorin", "says": "trusts"}).status_code == 422
    assert rica.post("/api/links", json={"from": "pc:kael", "to": "npc:nobody", "says": "trusts"}).status_code == 404
    assert rica.put(f"/api/links/{made['id']}", json={"kept": True}).json()["link"]["kept"] == "Rica"
    assert rica.put(f"/api/links/{made['id']}", json={"says": ""}).status_code == 422
    assert rica.delete(f"/api/links/{added['id']}").status_code == 200
    assert seif.get("/api/links/removed").status_code == 403
    removed = rica.get("/api/links/removed").json()["removed"]
    assert removed[0]["says"] == "trusts"
    assert rica.post(f"/api/links/removed/{removed[0]['n']}", json={"from": "pc:kael", "to": "item:nothing"}).status_code == 404
    assert rica.post(f"/api/links/removed/{removed[0]['n']}", json={"from": "pc:kael", "to": "npc:thorin"}).json()["removed"] == []
    assert rica.post("/api/links/find", json={"dry_run": True, "redo": True}).json()["calls"] == 3


class NameLLM(FakeLLM):
    """Each session names Olik (taken off once), Thorin as "Darak" (a spelling taken off him), and the old tower."""

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        npcs, places = "non-player characters" in system, "List the places" in system
        if not (npcs or places):
            return super().complete(system, prompt, schema=schema, temperature=temperature)
        at = "" if "The players' notes" in prompt else prompt.split("Transcript:\n")[1][1:9]
        if npcs:
            return json.dumps({"npcs": [
                {"name": "Olik", "spelled": "", "who": "Not anyone.", "what": "", "looks": "", "detail": 0, "at": at, "quote": ""},
                {"name": "Thorin", "spelled": "Darak", "who": "A smith.", "what": "", "looks": "", "detail": 0, "at": at, "quote": ""}]})
        return json.dumps({"places": [{"name": "The Old Tower", "spelled": "", "kind": "tower", "about": "", "what": "",
                                       "looks": "", "detail": 0, "been": "no", "at": at, "quote": ""}]})


def test_names_taken_off_or_changed_stay_that_way(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml", [User("Ahmed", "admin", hash_password(PW)), User("Seif", "member", hash_password(PW))])
    sessions = archive.root / "data" / "documents" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "Session 3.txt").write_text("Olik and Thorin, by the old tower.", encoding="utf-8")
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=NameLLM())
    lore = engine.lore
    find_npcs(engine, ["notes-3"])
    find_places(engine, ["notes-3"])
    assert lore.find_npc("Olik") and lore.find_npc("Darak") == "thorin" and lore.find_place("The Old Tower")

    # taken off in one session: no other session brings it back
    lore.delete_npc(lore.find_npc("Olik"))
    find_npcs(engine)                                                      # ABC123, never read before
    assert lore.find_npc("Olik") is None

    # a spelling taken off: it isn't Thorin, so it isn't added back, and a moment only under it isn't his
    lore.accept(lore.suggest("npc", "thorin", {"aliases": ""}, "Ahmed")["id"], "Ahmed")
    thorin = lore.npc("thorin")
    assert thorin["aliases"] == [] and thorin["not_spelled"] == ["Darak"] and "former" not in thorin
    find_npcs(engine, redo=True)                                           # named Thorin, spelled Darak: his moment
    assert lore.npc("thorin")["aliases"] == [] and lore.find_npc("Darak") is None
    assert "Darak" not in lore.expand_query("Thorin")
    moment = {"id": "ABC123", "title": "Session 1"}
    assert lore.add_sighting({"name": "Darak", "who": "Another dwarf."}, moment, [{"start_s": 3.0}]) == "new"
    assert lore.find_npc("Darak") == "darak" and len(lore.npc("thorin")["seen"]) == 2
    lore.accept(lore.suggest("npc", "thorin", {"aliases": "Darak"}, "Ahmed")["id"], "Ahmed")
    assert "not_spelled" not in lore.npc("thorin")                         # given back: his again
    assert lore.find_npc("Darak") == "darak"                               # though the NPC called that comes first
    lore.delete_npc("darak")
    assert lore.find_npc("Darak") == "thorin"
    seen = len(lore.npc("thorin")["seen"])
    assert lore.add_sighting({"name": "Darak", "who": "The smith."}, moment, [{"start_s": 4.0}]) == "seen"
    assert len(lore.npc("thorin")["seen"]) == seen + 1                     # his spelling, though Darak the NPC went

    # a place renamed: the old name doesn't come back as a place of its own, and isn't shown
    tower = lore.find_place("The Old Tower")
    lore.accept(lore.suggest("note", tower, {"title": "The Glass Tower"}, "Ahmed")["id"], "Ahmed")
    find_places(engine, redo=True)
    assert [p["title"] for p in lore.places()] == ["The Glass Tower"]
    assert lore.note(tower)["former"] == ["The Old Tower"] and "The Old Tower" not in lore.note(tower).get("aliases", [])
    assert len(lore.note(tower)["seen"]) == 2                              # found under its old name, on its card

    # a new place given the old name: the old name finds the new one, not the renamed one
    lore.accept(lore.suggest("note", "", {"title": "The Old Tower", "topic": "Place", "text": "Another."}, "Ahmed")["id"], "Ahmed")
    assert lore.find_place("The Old Tower") != tower and lore.find_place("The Glass Tower") == tower
    lore.delete_note(lore.find_place("The Old Tower"))
    lore.allow_again("places", 0, "The Old Tower")

    # renamed back: no longer a former name
    lore.accept(lore.suggest("note", tower, {"title": "The Old Tower"}, "Ahmed")["id"], "Ahmed")
    assert lore.note(tower)["former"] == ["The Glass Tower"]

    # the list of names taken off, and letting one back
    seif, ahmed = client(engine, "Seif"), client(engine, "Ahmed")
    assert seif.get("/api/lore/removed/npcs").status_code == 403
    removed = ahmed.get("/api/lore/removed/npcs").json()["removed"]
    assert [x["name"] for x in removed] == ["Darak", "Olik"]
    olik = removed[1]["n"]
    assert ahmed.post(f"/api/lore/removed/npcs/{olik}", json={"name": "Someone"}).status_code == 404
    assert [x["name"] for x in ahmed.post(f"/api/lore/removed/npcs/{olik}", json={"name": "Olik"}).json()["removed"]] == ["Darak"]
    find_npcs(engine, redo=True)
    assert lore.find_npc("Olik")                                           # let back, and found again


def test_the_party_travels_together(world):
    engine, _ = world
    lore = engine.lore
    (engine.config.root / "config" / "party.toml").write_text(
        "".join(f'[[character]]\nname = "{n}"\nrole = "{r}"\n' for n, r in
                (("Kael", "main"), ("Vaelor", "main"), ("Arnok", "main"), ("Hasaneen", "companion"))), encoding="utf-8")
    lore.links.add("pc:kael", "pc:vaelor", "is a friend of", "Ahmed")
    links = {(k["from"], k["says"], k["to"]): k for k in lore.links.all()}
    assert set(links) == {("pc:kael", "is a friend of", "pc:vaelor"), ("pc:kael", "travels with", "pc:arnok"),
                          ("pc:vaelor", "travels with", "pc:arnok")}       # not the companion; Kael and Vaelor linked already
    assert links[("pc:kael", "travels with", "pc:arnok")]["party"]
    assert "- Kael travels with Arnok (the party)" in lore.links.describe_for("Where is Arnok?")
    page = client(engine, "Rica").get("/api/links").json()
    party = [k for k in page["links"] if k["party"]]
    assert len(party) == 2 and all(k["first"] == -1 for k in party)    # there in every session
    assert client(engine, "Rica").delete(f"/api/links/{party[0]['id']}").status_code == 404
