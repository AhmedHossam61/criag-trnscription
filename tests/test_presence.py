"""Who's on the site now: what each open page says, who may see it, and when the others were last here."""

import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server import presence
from craig_transcriber.server.app import create_app
from craig_transcriber.server.presence import Presence, device_of

from conftest import FakeEmbedder, FakeLLM, FakeReranker
from test_auth import make_users, sign_in

PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Mobile/15E148"


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1_800_000_000.0
    monkeypatch.setattr(presence.time, "time", lambda: Clock.now)
    return Clock


def test_a_page_that_goes_quiet_is_closed(tmp_path, clock):
    p = Presence(tmp_path / "presence.json")
    p.here("Rica", "a", "npcs", False, 0, "computer")
    p.here("Rica", "b", "chat", True, 5, "phone")
    came = clock.now
    assert p.now() == {"Rica": {"page": "npcs", "hidden": False, "idle_s": 0, "using": True,
                                "devices": ["computer", "phone"], "since": came}}
    clock.now += 60
    p.here("Rica", "b", "chat", False, 200, "phone")         # in front, but nobody touched it for a while
    clock.now += 60                                          # the first page hasn't spoken for two minutes
    assert p.now()["Rica"] | {"since": 0} == {"page": "chat", "hidden": False, "idle_s": 260, "using": False,
                                             "devices": ["phone"], "since": 0}
    assert p.now()["Rica"]["since"] == came
    clock.now += 60
    assert p.now() == {} and p.last()["Rica"] == came + 60


def test_closing_a_page_counts_at_once_and_last_here_survives_a_restart(tmp_path, clock):
    file = tmp_path / "data" / "presence.json"
    p = Presence(file)
    p.here("Rica", "a", "", False, 0, "computer")
    p.here("Rica", "b", "", False, 0, "computer")
    clock.now += 10
    p.left("Rica", "a")
    assert "Rica" in p.now()
    p.left("Rica", "b")
    p.left("Rica", "never-said-hello")
    assert p.now() == {} and Presence(file).last() == {"Rica": clock.now}
    p.forget("Rica")
    assert Presence(file).last() == {}
    file.write_text("not json", encoding="utf-8")
    assert Presence(file).last() == {}


def test_many_pages_of_one_person_are_kept_to_a_few(tmp_path, clock):
    p = Presence(tmp_path / "presence.json")
    for n in range(40):
        clock.now += 1
        p.here("Rica", f"t{n}", "", False, 0, "computer")
    assert len(p._tabs["Rica"]) == presence.MAX_TABS


def test_devices():
    assert device_of(PHONE) == "phone" and device_of("Mozilla/5.0 (Windows NT 10.0; Win64; x64)") == "computer"
    assert device_of("Mozilla/5.0 (Linux; Android 16; Pixel 9) Mobile Safari") == "phone"
    assert device_of("Mozilla/5.0 (Linux; Android 16; SM-X910) Safari") == device_of("Mozilla/5.0 (iPad; ...)") == "tablet"


def test_who_may_see_who_is_here(archive):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    make_users(archive, Ahmed=("admin", "keeper-of-lore"), Rica=("dm", "rules-lawyer"), Seif=("member", "modmen-rules"))
    (archive.root / "data" / "visits.json").write_text(json.dumps({"Seif": {"last": 1_700_000_000.0}}), encoding="utf-8")
    app = create_app(engine, warm_up=False)
    with TestClient(app) as admin, TestClient(app) as dm, TestClient(app, headers={"User-Agent": PHONE}) as seif:
        assert seif.post("/api/here", json={"tab": "s"}).status_code == 401
        sign_in(admin, "Ahmed", "keeper-of-lore")
        sign_in(dm, "Rica", "rules-lawyer")
        view = admin.get("/api/here").json()
        assert view["here"] == [] and [p["name"] for p in view["away"]] == ["Seif", "Ahmed", "Rica"]
        assert view["away"][0]["last"] == 1_700_000_000.0 and view["away"][1]["last"] is None     # from their last look at Home

        sign_in(seif, "Seif", "modmen-rules")
        assert seif.post("/api/here", json={"tab": "s", "page": "plans/secret-heist", "idle": 3}).json() == {"ok": True}
        admin.post("/api/here", json={"tab": "a", "page": "people", "hidden": True})
        view = admin.get("/api/here").json()
        assert [(p["name"], p["you"], p["page"], p["using"], p["devices"]) for p in view["here"]] == [
            ("Seif", False, "Plans", True, ["phone"]), ("Ahmed", True, "People", False, ["computer"])]
        assert "heist" not in json.dumps(view)                             # the page, never which one
        assert admin.get("/api/status").json()["here"] == 1                # others than you

        # the DM and the players don't see it until an admin says so ...
        assert dm.get("/api/here").status_code == seif.get("/api/here").status_code == 403
        assert dm.get("/api/status").json()["here"] == 0
        admin.put("/api/privileges", json={"role": "dm", "privilege": "see_online", "on": True})
        # ... and the DM still isn't told that someone is on the guild's plans
        assert [(p["name"], p["page"]) for p in dm.get("/api/here").json()["here"]] == [("Seif", ""), ("Ahmed", "People")]
        seif.post("/api/here", json={"tab": "s", "page": "<b>nowhere</b>"})
        assert admin.get("/api/here").json()["here"][0]["page"] == ""

        assert seif.post("/api/here", json={"tab": "s", "idle": -1}).status_code == 422
        seif.post("/api/here/left", json={"tab": "s"})
        assert [p["name"] for p in admin.get("/api/here").json()["here"]] == ["Ahmed"]
        admin.delete("/api/users/Seif")
        assert "Seif" not in json.dumps(admin.get("/api/here").json())
        assert "Seif" not in (archive.root / "data" / "presence.json").read_text(encoding="utf-8")


def test_without_logins_nobody_is_known(archive):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    with TestClient(create_app(engine, warm_up=False)) as c:
        assert c.post("/api/here", json={"tab": "x"}).json() == {"ok": False}
        assert c.get("/api/here").json() == {"here": [], "away": []} and c.get("/api/status").json()["here"] == 0
