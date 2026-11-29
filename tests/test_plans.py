import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker


@pytest.fixture
def engine(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml",
               [User(n, role, hash_password("a-long-password")) for n, role in
                (("Ahmed", "admin"), ("Rica", "dm"), ("Seif", "member"), ("Nour", "member"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


def client(engine, name):
    c = TestClient(create_app(engine, warm_up=False))
    c.post("/login", data={"name": name, "password": "a-long-password"})
    return c


def titles(c):
    return [p["title"] for p in c.get("/api/plans").json()["plans"]]


def test_guild_plans_are_the_players_and_never_the_dms(engine):
    ahmed, rica, seif, nour = (client(engine, n) for n in ("Ahmed", "Rica", "Seif", "Nour"))
    plan = seif.post("/api/plans", json={"title": "Raid the temple", "text": "At night, through the crypt.", "guild": True,
                                         "steps": [{"text": "Find the crypt door", "who": "Nour"}, {"text": "  "}]}).json()["plan"]
    assert plan["status"] == "idea" and [s["text"] for s in plan["steps"]] == ["Find the crypt door"]
    assert titles(nour) == titles(ahmed) == ["Raid the temple"]

    # the DM: no plans page, can't post, can't reach it, and the chats never read it
    assert rica.get("/api/plans").json()["plans"] == [] and rica.get("/api/status").json()["plans"]["open"] is False
    assert rica.post("/api/plans", json={"title": "Mine", "guild": True}).status_code == 403
    for call in (rica.put(f"/api/plans/{plan['id']}", json={"title": "x"}), rica.delete(f"/api/plans/{plan['id']}"),
                 rica.post(f"/api/plans/{plan['id']}/comments", json={"text": "hi"}),
                 rica.put(f"/api/plans/{plan['id']}/vote", json={"backing": True})):
        assert call.status_code == 404
    engine.reindex(progress=lambda _: None)
    assert not any("plans" in d for d in engine.index.docs)

    # anyone who sees it ticks, comments, says they're in or against
    step = plan["steps"][0]["id"]
    assert nour.put(f"/api/plans/{plan['id']}/steps/{step}", json={"done": True}).json()["plan"]["steps"][0]["done_by"] == "Nour"
    nour.put(f"/api/plans/{plan['id']}/vote", json={"backing": True})
    ahmed.put(f"/api/plans/{plan['id']}/vote", json={"backing": False})
    c = seif.post(f"/api/plans/{plan['id']}/comments", json={"text": "Bring rope."}).json()["plan"]["comments"][0]
    assert nour.delete(f"/api/plans/{plan['id']}/comments/{c['id']}").status_code == 403
    p = seif.get("/api/plans").json()["plans"][0]
    assert {v["by"]: v["in"] for v in p["votes"].values()} == {"Nour": True, "Ahmed": False} and p["your_vote"] is None

    # a player's change waits for an admin; sending again replaces it; steps ticked meanwhile stay ticked
    r = nour.put(f"/api/plans/{plan['id']}", json={"title": "Raid the temple at dawn", "why": "the guards change"}).json()
    assert "change" in r and titles(seif) == ["Raid the temple"]
    r = nour.put(f"/api/plans/{plan['id']}", json={"title": "Raid the temple at dawn", "status": "underway", "why": "now",
                                                   "steps": [{"id": step, "text": "Find the crypt door", "who": "Nour"},
                                                             {"text": "Buy rope", "who": "Seif"}]}).json()
    waiting = seif.get("/api/plans").json()["plans"][0]["waiting"]
    assert len(waiting) == 1 and waiting[0]["why"] == "now" and set(waiting[0]["fields"]) == {"title", "status", "steps"}
    assert waiting[0]["before"]["title"] == "Raid the temple" and waiting[0]["stale"] == []
    assert nour.put(f"/api/plans/{plan['id']}", json={"title": "Raid the temple at dawn", "status": "underway",
                                                      "steps": waiting[0]["fields"]["steps"]}).json()["change"]["id"] == waiting[0]["id"]
    nour.put(f"/api/plans/{plan['id']}/steps/{step}", json={"done": False})
    assert seif.post(f"/api/plans/changes/{waiting[0]['id']}/accept").status_code == 403
    ahmed.post(f"/api/plans/changes/{waiting[0]['id']}/accept", json={"reply": "Good idea"})
    p = seif.get("/api/plans").json()["plans"][0]
    assert p["title"] == "Raid the temple at dawn" and p["status"] == "underway" and p["edited_by"] == "Nour"
    assert p["accepted_by"] == "Ahmed" and [s["done"] for s in p["steps"]] == [False, False] and p["waiting"] == []
    answered = nour.get("/api/plans").json()["answered"]
    assert answered[0]["status"] == "accepted" and answered[0]["reply"] == "Good idea" and answered[0]["title"] == p["title"]
    assert seif.get("/api/plans").json()["answered"] == []

    # declining, taking one back; an admin changes it directly
    ch = seif.put(f"/api/plans/{plan['id']}", json={"text": "Through the front door."}).json()["change"]
    ahmed.post(f"/api/plans/changes/{ch['id']}/decline")
    assert seif.get("/api/plans").json()["plans"][0]["text"] == "At night, through the crypt."
    ch = seif.put(f"/api/plans/{plan['id']}", json={"text": "Through the roof."}).json()["change"]
    assert nour.delete(f"/api/plans/changes/{ch['id']}").status_code == 404
    seif.delete(f"/api/plans/changes/{ch['id']}")
    assert ahmed.put(f"/api/plans/{plan['id']}", json={"status": "done"}).json()["plan"]["status"] == "done"
    assert seif.put(f"/api/plans/{plan['id']}", json={"status": "done"}).status_code == 422          # nothing changed

    # its author asks to delete it, as a change: it goes once an admin accepts; no one else can ask
    assert nour.delete(f"/api/plans/{plan['id']}").status_code == 403
    ask = seif.request("DELETE", f"/api/plans/{plan['id']}", json={"why": "We did it."}).json()["change"]
    assert ask["remove"] and ask["why"] == "We did it." and titles(nour) == ["Raid the temple at dawn"]
    p = nour.get("/api/plans").json()["plans"][0]
    assert [c["id"] for c in p["waiting"]] == [ask["id"]] and p["can_ask_removal"] is False
    assert ahmed.get("/api/status").json()["plans"]["waiting"] == 1
    ahmed.post(f"/api/plans/changes/{ask['id']}/decline", json={"reply": "Keep it, for the record"})
    assert titles(nour) == ["Raid the temple at dawn"]
    ask = seif.delete(f"/api/plans/{plan['id']}").json()["change"]
    nour.put(f"/api/plans/{plan['id']}", json={"text": "Through the sewers."})
    ahmed.post(f"/api/plans/changes/{ask['id']}/accept")
    assert titles(seif) == titles(ahmed) == [] and ahmed.get("/api/status").json()["plans"]["waiting"] == 0
    assert nour.post(f"/api/plans/{plan['id']}/comments", json={"text": "hi"}).status_code == 404

    # it isn't gone for good: an admin restores it as it was, its comments, votes and the changes waiting on it too
    gone = ahmed.get("/api/plans").json()["deleted"]
    assert [(p["title"], p["deleted_by"], p["deleted_asked_by"]) for p in gone] == [("Raid the temple at dawn", "Ahmed", "Seif")]
    assert seif.get("/api/plans").json()["deleted"] == []
    assert seif.post(f"/api/plans/{plan['id']}/restore").status_code == 403
    ahmed.post(f"/api/plans/{plan['id']}/restore")
    p = nour.get("/api/plans").json()["plans"][0]
    assert p["title"] == "Raid the temple at dawn" and len(p["comments"]) == 1 and len(p["votes"]) == 2
    assert [c["fields"] for c in p["waiting"]] == [{"text": "Through the sewers."}]
    assert ahmed.get("/api/status").json()["plans"]["waiting"] == 1 and ahmed.get("/api/plans").json()["deleted"] == []
    answer = seif.get("/api/plans").json()["answered"][0]
    assert (answer["title"], answer["status"], answer["restored_by"]) == ("Raid the temple at dawn", "accepted", "Ahmed")


def test_private_plans_are_seen_by_whom_their_author_chooses(engine):
    ahmed, rica, seif, nour = (client(engine, n) for n in ("Ahmed", "Rica", "Seif", "Nour"))
    people = seif.get("/api/plans").json()["people"]
    assert {p["name"]: p["dm"] for p in people} == {"Ahmed": False, "Rica": True, "Nour": False}
    assert seif.post("/api/plans", json={"title": "x", "share": ["Gandalf"]}).json()["detail"] == "No one called Gandalf can sign in."

    plan = seif.post("/api/plans", json={"title": "Find my sister", "share": ["rica", "Seif"]}).json()["plan"]
    assert plan["share"] == ["Rica"] and not plan["guild"]
    assert titles(seif) == titles(rica) == ["Find my sister"] and titles(nour) == titles(ahmed) == []   # admins too
    assert rica.get("/api/status").json()["plans"]["open"] is True

    # who it's shared with can tick, comment and back it; only its author changes, shares or deletes it
    assert rica.post(f"/api/plans/{plan['id']}/comments", json={"text": "Noted."}).status_code == 200
    assert rica.put(f"/api/plans/{plan['id']}", json={"title": "x"}).status_code == 403
    assert rica.put(f"/api/plans/{plan['id']}/share", json={"share": ["Nour"]}).status_code == 403
    assert nour.put(f"/api/plans/{plan['id']}", json={"title": "x"}).status_code == 404
    r = seif.put(f"/api/plans/{plan['id']}", json={"text": "She was taken to Varn."}).json()
    assert r["plan"]["text"] == "She was taken to Varn."                                  # no admin needed
    c = rica.get("/api/plans").json()["plans"][0]["comments"][0]
    assert seif.delete(f"/api/plans/{plan['id']}/comments/{c['id']}").status_code == 200   # their own plan

    seif.put(f"/api/plans/{plan['id']}/share", json={"share": ["Nour"]})
    assert titles(nour) == ["Find my sister"] and titles(rica) == []
    seif.put(f"/api/plans/{plan['id']}/share", json={"guild": True})                      # to the guild, for good
    assert titles(ahmed) == ["Find my sister"] and titles(rica) == []
    assert seif.put(f"/api/plans/{plan['id']}/share", json={"share": []}).status_code == 422
    assert "change" in seif.put(f"/api/plans/{plan['id']}", json={"title": "Find Seif's sister"}).json()
    assert ahmed.delete(f"/api/plans/{plan['id']}").json() == {"deleted": plan["id"]} and titles(seif) == []   # an admin, at once

    # a private plan's author restores it; the people it's shared with can't, and admins don't even see it
    secret = seif.post("/api/plans", json={"title": "Find the ring", "share": ["Rica"]}).json()["plan"]
    seif.delete(f"/api/plans/{secret['id']}")
    assert titles(rica) == [] and [p["title"] for p in seif.get("/api/plans").json()["deleted"]] == ["Find the ring"]
    assert [p["title"] for p in ahmed.get("/api/plans").json()["deleted"]] == ["Find my sister"]
    assert rica.post(f"/api/plans/{secret['id']}/restore").status_code == 403
    assert nour.post(f"/api/plans/{secret['id']}/restore").status_code == 404
    seif.post(f"/api/plans/{secret['id']}/restore")
    assert titles(rica) == ["Find the ring"]


def test_whats_new_counts_only_what_others_did(engine):
    ahmed, seif = client(engine, "Ahmed"), client(engine, "Seif")
    plan = seif.post("/api/plans", json={"title": "Raid", "guild": True}).json()["plan"]
    assert seif.get("/api/status").json()["plans"]["news"] == 0
    assert ahmed.get("/api/status").json()["plans"] == {"open": True, "player": True, "news": 1, "waiting": 0}
    assert ahmed.get("/api/plans").json()["plans"][0]["new"] is True
    ahmed.post("/api/plans/seen")
    assert ahmed.get("/api/status").json()["plans"]["news"] == 0
    seif.put(f"/api/plans/{plan['id']}", json={"title": "Raid at dawn"})
    assert ahmed.get("/api/status").json()["plans"]["waiting"] == 1
