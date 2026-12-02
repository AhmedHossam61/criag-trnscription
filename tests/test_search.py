"""The one search box: every page, glossary line, session line and rule with the words typed, with no LLM."""

from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.search import other_spellings, search

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def test_every_word_must_be_there_and_a_name_counts_most():
    npcs = [{"id": "clark", "name": "Clark", "summary": "The mayor of Klifra."},
            {"id": "geeady", "name": "Ge'eady", "aliases": ["جعيدي"], "summary": "Owns the tavern in Klifra."}]
    notes = [{"note": "klifra", "topic": "Place", "title": "Klifra", "text": "The first village."},
             {"note": "old-war", "topic": "History", "title": "The old war", "text": "Klifra burned."}]
    found = search("klifra", npcs=npcs, notes=notes, glossary="# names\nKlifra / كليفرا\nClark, the mayor of Klifra")
    groups = {g["kind"]: g for g in found["groups"]}
    assert [i["title"] for i in groups["place"]["items"]] == ["Klifra"]
    assert groups["place"]["items"][0]["href"] == "#places" and groups["note"]["items"][0]["href"] == "#lore"
    assert {i["href"] for i in groups["npc"]["items"]} == {"#npcs/clark", "#npcs/geeady"}
    assert [i["title"] for i in groups["glossary"]["items"]][0] == "Klifra / كليفرا"     # the name first, not the line naming it
    assert search("klifra mayor", npcs=npcs)["groups"][0]["items"][0]["title"] == "Clark"
    assert search("جعيدي", npcs=npcs)["groups"][0]["items"][0]["title"] == "Ge'eady"
    assert search("x", npcs=npcs)["groups"] == []                       # one letter is no search


def test_a_name_typed_in_latin_letters_finds_the_lines_in_arabic_ones():
    spellings = [["Klifra", "كليفرا", "كليفره"]]
    assert other_spellings(["klif"], spellings)[0] == {"klif", "klifra", "كليفرا", "كليفره"}
    assert other_spellings(["kl"], spellings)[0] == {"kl"}               # too short to guess a name from
    session = {"id": "s1", "title": "Session 1", "segments": [{"start_s": 61, "speaker": "DM", "text": "رحتوا كليفرا"},
                                                              {"start_s": 90, "speaker": "DM", "text": "nothing"}],
               "norm": ["رحتوا كليفرا", "nothing"]}
    [group] = search("Klifra", sessions=[session], spellings=spellings)["groups"]
    assert group["kind"] == "session" and group["items"][0]["lines"] == [
        {"at": 61.0, "clock": "00:01:01", "speaker": "DM", "text": "رحتوا كليفرا"}]


def test_the_search_shows_each_role_only_what_it_may_see(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                        for n, role in (("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())

    def client(name):
        c = TestClient(create_app(engine, warm_up=False))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    assert client("Seif").post("/api/plans", json={"title": "Rob the Klifra bank", "guild": True}).status_code == 200
    kinds = lambda c: {g["kind"] for g in c.get("/api/search", params={"q": "klifra bank"}).json()["groups"]}  # noqa: E731
    assert "plan" in kinds(client("Seif"))                     # the players' plans are theirs
    assert "plan" not in kinds(client("Rica"))                  # the DM doesn't see them
    assert client("Seif").get("/api/search", params={"q": "k"}).json()["groups"] == []
