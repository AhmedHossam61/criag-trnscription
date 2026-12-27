import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import users as users_cli
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.rules import BrokenFile, _write_json
from craig_transcriber.server import auth
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, check_password, hash_password, load_users, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def make_users(archive, **people):
    path = archive.root / "config" / "users.toml"
    save_users(path, [User(name, role, hash_password(pw)) for name, (role, pw) in people.items()])
    return path


@pytest.fixture
def engine(archive):
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


def sign_in(c, name, password):
    return c.post("/login", data={"name": name, "password": password}, follow_redirects=False)


def test_password_hashes():
    stored = hash_password("celestial shards")
    assert "celestial" not in stored
    assert check_password("celestial shards", stored) and not check_password("celestial", stored)
    assert not check_password("x", "not-a-hash")


def test_open_without_users_but_not_through_a_tunnel(engine):
    with TestClient(create_app(engine, warm_up=False)) as c:
        assert c.get("/").status_code == 200
        assert c.get("/api/status").json()["login"] is False
        assert c.post("/api/reindex").status_code == 200           # no logins: you may do anything locally
        r = c.get("/api/status", headers={"X-Forwarded-For": "203.0.113.9"})
        assert r.status_code == 403 and "scribe users add" in r.json()["detail"]


def test_members_read_and_ask_admins_change_the_library(engine, archive):
    make_users(archive, Ahmed=("admin", "keeper-of-lore"), Seif=("member", "modmen-rules"))
    with TestClient(create_app(engine, warm_up=False)) as c:
        assert c.get("/", follow_redirects=False).headers["location"] == "/login"
        assert c.get("/api/status").status_code == 401
        assert c.get("/static/app.css").status_code == 200          # the login page needs it
        assert "Sign in" in c.get("/login").text

        r = sign_in(c, "seif", "wrong-password")
        assert r.status_code == 401 and "don&#x27;t match" in r.text
        assert sign_in(c, "SEIF", "modmen-rules").headers["location"] == "/"   # names ignore case
        status = c.get("/api/status").json()
        assert status["user"] == {"name": "Seif", "admin": False, "role": "member", "character": None, "email": ""}
        assert c.post("/api/chat", json={"question": "What does Ritual Adept do?"}).status_code == 200
        assert c.post("/api/reindex").status_code == 403
        assert c.delete("/api/documents", params={"path": "data/documents/rules.txt"}).status_code == 403
        assert (archive.root / "data" / "documents" / "rules.txt").exists()

        c.post("/logout")
        assert c.get("/api/status").status_code == 401
        sign_in(c, "Ahmed", "keeper-of-lore")
        assert c.get("/api/status").json()["user"]["admin"] is True
        assert c.post("/api/reindex").status_code == 200


def test_new_password_ends_sessions_and_wrong_guesses_lock(engine, archive, monkeypatch):
    path = make_users(archive, Seif=("member", "modmen-rules"))
    with TestClient(create_app(engine, warm_up=False)) as c:
        sign_in(c, "Seif", "modmen-rules")
        assert c.get("/api/status").status_code == 200
        save_users(path, [User("Seif", "member", hash_password("new-password"))])
        assert c.get("/api/status").status_code == 401

        monkeypatch.setattr(auth, "MAX_FAILURES", 3)
        for _ in range(3):
            assert sign_in(c, "Seif", "guess").status_code == 401
        assert sign_in(c, "Seif", "new-password").status_code == 429    # locked, even with the right one


def test_a_stranger_guessing_locks_only_themselves_out(engine, archive, monkeypatch):
    make_users(archive, Rica=("dm", "rules-lawyer"))
    monkeypatch.setattr(auth, "MAX_FAILURES", 3)
    monkeypatch.setattr(auth, "MAX_NAME_FAILURES", 7)
    stranger, rica = {"X-Forwarded-For": "203.0.113.9"}, {"X-Forwarded-For": "100.64.0.5"}
    with TestClient(create_app(engine, warm_up=False)) as c:
        def go(password, headers):
            return c.post("/login", data={"name": "Rica", "password": password}, headers=headers,
                          follow_redirects=False).status_code

        assert [go("guess", stranger) for _ in range(4)] == [401, 401, 401, 429]
        assert go("rules-lawyer", rica) == 303                          # the DM, from her own address, gets in
        # a sender's own X-Forwarded-For doesn't count: the proxy's address (the last) does
        assert go("guess", {"X-Forwarded-For": "100.64.0.5, 203.0.113.9"}) == 429
        for n in range(3):                                              # guesses from many addresses: the name locks
            assert go("guess", {"X-Forwarded-For": f"198.51.100.{n}"}) == 401
        assert go("guess", {"X-Forwarded-For": "198.51.100.9"}) == 401  # the 7th wrong one ...
        assert go("rules-lawyer", rica) == 429                          # ... and now everywhere, for a while


def test_admins_remove_people_on_the_site(engine, archive):
    path = make_users(archive, Ahmed=("admin", "keeper-of-lore"), Rica=("dm", "rules-lawyer"),
                      Seif=("member", "modmen-rules"))
    with TestClient(create_app(engine, warm_up=False)) as admin, TestClient(create_app(engine, warm_up=False)) as seif:
        sign_in(seif, "Seif", "modmen-rules")
        assert seif.get("/api/users").status_code == 403
        assert seif.delete("/api/users/Rica").json()["detail"] == "only an admin can remove people"

        sign_in(admin, "Ahmed", "keeper-of-lore")
        listed = admin.get("/api/users").json()["users"]
        assert listed == [{"name": "Ahmed", "role": "admin", "character": None, "email": "", "you": True},
                          {"name": "Rica", "role": "dm", "character": None, "email": "", "you": False},
                          {"name": "Seif", "role": "member", "character": None, "email": "", "you": False}]
        assert "password" not in str(listed)
        assert admin.delete("/api/users/seif").json() == {"removed": "Seif"}       # names ignore case
        assert seif.get("/api/status").status_code == 401                          # signed out at once
        assert set(load_users(path)) == {"ahmed", "rica"}
        assert admin.delete("/api/users/Seif").status_code == 404
        assert admin.delete("/api/users/Ahmed").status_code == 400                 # not yourself


def test_admins_set_what_each_role_may_do(engine, archive):
    path = make_users(archive, Ahmed=("admin", "keeper-of-lore"), Gnedy=("dm", "runs-the-world"),
                      Rica=("editor", "rules-lawyer"), Seif=("member", "modmen-rules"))
    saved = path.parent / "privileges.json"
    with TestClient(create_app(engine, warm_up=False)) as admin, TestClient(create_app(engine, warm_up=False)) as seif, \
            TestClient(create_app(engine, warm_up=False)) as rica, TestClient(create_app(engine, warm_up=False)) as dm:
        for c, name, pw in ((admin, "Ahmed", "keeper-of-lore"), (seif, "Seif", "modmen-rules"),
                            (rica, "Rica", "rules-lawyer"), (dm, "Gnedy", "runs-the-world")):
            sign_in(c, name, pw)
        assert seif.get("/api/privileges").status_code == rica.get("/api/privileges").status_code == 403
        view = admin.get("/api/privileges").json()
        roles = {r["key"]: r["can"] for r in view["roles"]}
        assert list(roles) == ["admin", "dm", "editor", "member"] and len(roles["admin"]) == len(view["privileges"])
        assert "rules" in roles["dm"] and "library" not in roles["dm"] and "see_plans" not in roles["dm"] and "suggest_plans" not in roles["dm"] and "categorize_plans" not in roles["dm"]
        assert "glossary" in roles["editor"] and "art" not in roles["editor"] and roles["member"] == ["write_comics", "conversations", "listen", "strong_model", "see_plans", "suggest_plans", "categorize_plans"]
        assert seif.get("/api/status").json()["can"] == ["write_comics", "conversations", "listen", "strong_model", "see_plans", "suggest_plans", "categorize_plans"]
        assert "rules" in rica.get("/api/status").json()["can"]

        # a switch counts from the next click, and is kept beside users.toml
        assert seif.post("/api/rules", json={"title": "Flanking", "text": "Advantage."}).status_code == 403
        turn = {"role": "member", "privilege": "rules", "on": True}
        assert seif.put("/api/privileges", json=turn).status_code == 403
        r = admin.put("/api/privileges", json=turn).json()
        assert next(x for x in r["roles"] if x["key"] == "member") == {
            "key": "member", "about": "A player: reads, asks and suggests.", "can": ["write_comics", "rules", "conversations", "listen", "strong_model", "see_plans", "suggest_plans", "categorize_plans"],
            "changed": True}
        assert seif.get("/api/rules").json()["can_edit"]
        assert json.loads(saved.read_text(encoding="utf-8")) == {"member": {"on": ["rules"]}}   # what differs
        admin.put("/api/privileges", json={"role": "member", "privilege": "see_plans", "on": False})
        assert seif.get("/api/plans").json()["player"] is False                # the guild's plans are hidden now
        admin.put("/api/privileges", json={"role": "dm", "privilege": "see_plans", "on": True})
        assert dm.get("/api/plans").json()["player"] is False                   # never the DM's, even switched on
        assert admin.put("/api/privileges", json=turn | {"role": "admin", "on": False}).status_code == 422
        assert admin.put("/api/privileges", json=turn | {"privilege": "fly"}).status_code == 404
        admin.post("/api/privileges/member/reset")
        assert not seif.get("/api/rules").json()["can_edit"] and "member" not in json.loads(saved.read_text(encoding="utf-8"))

        # roles are given here too, never your own
        assert seif.put("/api/users/Seif/role", json={"role": "admin"}).status_code == 403
        assert admin.put("/api/users/Ahmed/role", json={"role": "member"}).status_code == 400
        assert admin.put("/api/users/Seif/role", json={"role": "wizard"}).status_code == 422
        r = admin.put("/api/users/seif/role", json={"role": "editor"}).json()
        assert {"name": "Seif", "role": "editor", "you": False} in r["users"]
        assert load_users(path)["seif"].role == "editor" and "glossary" in seif.get("/api/status").json()["can"]

        # A file from before kept whole lists: what they leave out of the privileges of then is off,
        # and one added since starts as its defaults say
        saved.write_text(json.dumps({"dm": ["review", "characters", "npcs", "sessions", "rules", "glossary"]}),
                         encoding="utf-8")
        dm_can = dm.get("/api/status").json()["can"]
        assert "art" not in dm_can and "rules" in dm_can and "listen" in dm_can
        admin.put("/api/privileges", json={"role": "dm", "privilege": "listen", "on": False})
        assert json.loads(saved.read_text(encoding="utf-8"))["dm"] == {"off": ["art", "listen"]}

        saved.write_text("{not json", encoding="utf-8")                        # a broken file keeps the site shut
        assert seif.get("/api/status").status_code == 503


def test_broken_users_file_keeps_the_site_shut(engine, archive):
    (archive.root / "config").mkdir()
    (archive.root / "config" / "users.toml").write_text('[[user]]\nname = "X"\nrole = "wizard"\npassword = "x"\n',
                                                        encoding="utf-8")
    with TestClient(create_app(engine, warm_up=False)) as c:
        r = c.get("/api/status")
        assert r.status_code == 503 and "role" in r.json()["detail"]


def test_users_command(archive, tmp_path, monkeypatch, capsys):
    config = tmp_path / "rag.toml"
    config.write_text(f'[server]\nusers = "{(tmp_path / "users.toml").as_posix()}"\n', encoding="utf-8")
    monkeypatch.setattr(users_cli, "ask_password", lambda name: "a-long-password")
    users_cli.main(["--config", str(config), "add", "Ahmed", "--admin"])
    users_cli.main(["--config", str(config), "add", "Seif"])
    with pytest.raises(SystemExit):
        users_cli.main(["--config", str(config), "add", "seif"])
    users_cli.main(["--config", str(config), "remove", "SEIF"])
    users = load_users(tmp_path / "users.toml")
    assert list(users) == ["ahmed"] and users["ahmed"].admin
    assert check_password("a-long-password", users["ahmed"].password)
    users_cli.main(["--config", str(config), "list"])
    assert "Ahmed                admin" in capsys.readouterr().out

    users_cli.main(["--config", str(config), "add", "Hazem", "--dm"])
    users_cli.main(["--config", str(config), "add", "Rica", "--editor"])
    users_cli.main(["--config", str(config), "role", "ahmed", "member"])
    assert "Ahmed is now a member" in capsys.readouterr().out
    users = load_users(tmp_path / "users.toml")
    assert users["hazem"].role == "dm" and not users["hazem"].admin and users["rica"].role == "editor"
    assert users["ahmed"].role == "member" and not users["ahmed"].admin
    with pytest.raises(SystemExit):
        users_cli.main(["--config", str(config), "role", "nobody", "dm"])


def test_admins_see_how_the_site_is_doing(engine, archive):
    make_users(archive, Ahmed=("admin", "keeper-of-lore"), Seif=("member", "modmen-rules"))
    with TestClient(create_app(engine, warm_up=False)) as admin, TestClient(create_app(engine, warm_up=False)) as seif:
        sign_in(admin, "Ahmed", "keeper-of-lore")
        sign_in(seif, "Seif", "modmen-rules")
        assert seif.get("/api/health").status_code == 403
        h = admin.get("/api/health").json()
        assert h["ai"] == [] and h["llm"] == "fake-llm"                 # the tests' AI has no Gemini keys
        assert h["disk"]["total"] >= h["disk"]["free"] > 0 and h["startup_error"] is None
        assert set(h["backup"]) == {"on", "last", "error", "hour"}
        assert h["broken"] == []

        # a hand edit breaks one NPC's file: the others still show, admins see which, and it isn't saved over
        npcs = archive.root / "data" / "lore" / "npcs"
        npcs.mkdir(parents=True, exist_ok=True)
        (npcs / "good.json").write_text('{"id": "good", "name": "Abo El Wafa"}', encoding="utf-8")
        (npcs / "bad.json").write_text('{"id": "bad", "name": "Valthoraak",}', encoding="utf-8")
        assert [n["id"] for n in engine.lore.npcs()] == ["good"]
        [broken] = admin.get("/api/health").json()["broken"]
        assert broken["file"] == "data/lore/npcs/bad.json" and broken["error"].startswith("line 1")
        with pytest.raises(BrokenFile):
            _write_json(npcs / "bad.json", {"id": "bad"})
        (npcs / "bad.json").write_text('{"id": "bad", "name": "Valthoraak"}', encoding="utf-8")   # fixed by hand
        assert admin.get("/api/health").json()["broken"] == []
        _write_json(npcs / "bad.json", {"id": "bad", "name": "Valthoraak"})


def test_a_lost_phone_is_signed_out_without_a_new_password(engine, archive, tmp_path, capsys):
    path = make_users(archive, Ahmed=("admin", "keeper-of-lore"), Seif=("member", "modmen-rules"))
    clients = [TestClient(create_app(engine, warm_up=False)) for _ in range(4)]
    admin, phone, laptop, desk = clients
    sign_in(admin, "Ahmed", "keeper-of-lore")
    for c in (phone, laptop, desk):
        sign_in(c, "Seif", "modmen-rules")
    before = auth.Auth(path, archive.root / "data" / ".session_secret").token(load_users(path)["seif"])

    # Seif, at his laptop: the others end, this one goes on
    assert laptop.post("/api/me/sign-out-elsewhere").json() == {"signed_out": "Seif"}
    assert laptop.get("/api/status").status_code == 200
    assert phone.get("/api/status").status_code == 401 and desk.get("/api/status").status_code == 401
    assert load_users(path)["seif"].sign_outs == 1

    # an admin ends them all; the password still works
    assert laptop.post("/api/users/Seif/sign-out").status_code == 403
    assert admin.post("/api/users/Seif/sign-out").json() == {"signed_out": "Seif"}
    assert laptop.get("/api/status").status_code == 401
    assert sign_in(phone, "Seif", "modmen-rules").status_code == 303 and phone.get("/api/status").status_code == 200
    assert admin.get("/api/status").status_code == 200                       # nobody else is touched
    assert admin.post("/api/users/Nobody/sign-out").status_code == 404
    assert auth.Auth(path, archive.root / "data" / ".session_secret").user_for(before) is None

    users_cli.main(["--config", str(write_config(tmp_path, path)), "signout", "seif"])
    assert "signed out everywhere" in capsys.readouterr().out and load_users(path)["seif"].sign_outs == 3
    assert phone.get("/api/status").status_code == 401


def write_config(tmp_path, users):
    config = tmp_path / "rag.toml"
    config.write_text(f'[server]\nusers = "{users.as_posix()}"\n', encoding="utf-8")
    return config


def test_the_site_can_go_on_a_phones_home_screen(engine, archive):
    """E13: the manifest and icons load before anyone signs in (the sign-in page is what gets installed)."""
    make_users(archive, Ahmed=("admin", "keeper-of-lore"))
    with TestClient(create_app(engine, warm_up=False)) as c:
        m = c.get("/manifest.webmanifest")
        assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
        m = m.json()
        assert (m["display"], m["start_url"]) == ("standalone", "/")
        assert {i["sizes"] for i in m["icons"]} == {"192x192", "512x512"}
        icon = c.get(m["icons"][1]["src"])
        assert icon.status_code == 200 and icon.content[:8] == b"\x89PNG\r\n\x1a\n"
        from PIL import Image
        import io
        assert Image.open(io.BytesIO(icon.content)).size == (512, 512)
        assert c.get("/app-icon?size=77").status_code == 404
        page = c.get("/login").text
        assert 'rel="manifest"' in page and 'rel="apple-touch-icon"' in page


def test_each_player_has_a_share_of_the_days_questions(engine, archive):
    """E5: one long chat can't use up the party's day; the DM (Ask beyond the daily share) and admins can go on."""
    make_users(archive, Ahmed=("admin", "keeper-of-lore"), Seif=("member", "modmen-rules"), Hazem=("dm", "runs-the-world"))
    app = create_app(engine, warm_up=False)
    with TestClient(app) as admin, TestClient(app) as seif, TestClient(app) as hazem:
        sign_in(admin, "Ahmed", "keeper-of-lore"), sign_in(seif, "Seif", "modmen-rules"), sign_in(hazem, "Hazem", "runs-the-world")
        assert seif.put("/api/usage/share", json={"share": 2}).status_code == 403
        assert admin.put("/api/usage/share", json={"share": 2}).json()["share"] == 2
        assert admin.put("/api/usage/share", json={"share": -1}).status_code == 422
        ask = {"question": "Who is Valthoraak?", "history": [], "mode": "single", "scope": "story"}
        for _ in range(2):
            assert seif.post("/api/chat", json=ask).status_code == 200
        assert seif.get("/api/status").json()["questions"] == {"asked": 2, "share": 2, "left": 0}
        refused = seif.post("/api/chat", json=ask)
        assert refused.status_code == 429 and "your 2 questions" in refused.json()["detail"]
        for _ in range(3):
            assert hazem.post("/api/chat", json=ask).status_code == 200         # the DM asks on
        assert hazem.get("/api/status").json()["questions"]["left"] is None
        assert admin.get("/api/health").json()["usage"]["asked"] == {"Hazem": 3, "Seif": 2}
        admin.put("/api/usage/share", json={"share": 0})                           # no limit
        assert seif.post("/api/chat", json=ask).status_code == 200


def test_the_page_says_who_is_signed_in_so_each_keeps_their_own_chats(archive):
    save_users(archive.root / "config" / "users.toml",
               [User("Seif", "member", hash_password("a-long-password")), User("Noor", "member", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    app = create_app(engine, warm_up=False)
    with TestClient(app) as seif, TestClient(app) as noor:
        seif.post("/login", data={"name": "Seif", "password": "a-long-password"})
        noor.post("/login", data={"name": "Noor", "password": "a-long-password"})
        assert '<meta name="signed-in" content="Seif">' in seif.get("/").text
        assert '<meta name="signed-in" content="Noor">' in noor.get("/").text
