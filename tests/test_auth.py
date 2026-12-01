import json

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import users as users_cli
from craig_transcriber.rag.engine import RagEngine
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
        assert status["user"] == {"name": "Seif", "admin": False, "role": "member", "character": None}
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


def test_admins_remove_people_on_the_site(engine, archive):
    path = make_users(archive, Ahmed=("admin", "keeper-of-lore"), Rica=("dm", "rules-lawyer"),
                      Seif=("member", "modmen-rules"))
    with TestClient(create_app(engine, warm_up=False)) as admin, TestClient(create_app(engine, warm_up=False)) as seif:
        sign_in(seif, "Seif", "modmen-rules")
        assert seif.get("/api/users").status_code == 403
        assert seif.delete("/api/users/Rica").json()["detail"] == "only an admin can remove people"

        sign_in(admin, "Ahmed", "keeper-of-lore")
        listed = admin.get("/api/users").json()["users"]
        assert listed == [{"name": "Ahmed", "role": "admin", "character": None, "you": True},
                          {"name": "Rica", "role": "dm", "character": None, "you": False},
                          {"name": "Seif", "role": "member", "character": None, "you": False}]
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
        assert "rules" in roles["dm"] and "library" not in roles["dm"] and "see_plans" not in roles["dm"]
        assert "glossary" in roles["editor"] and "art" not in roles["editor"] and roles["member"] == ["listen", "see_plans"]
        assert seif.get("/api/status").json()["can"] == ["listen", "see_plans"]
        assert "rules" in rica.get("/api/status").json()["can"]

        # a switch counts from the next click, and is kept beside users.toml
        assert seif.post("/api/rules", json={"title": "Flanking", "text": "Advantage."}).status_code == 403
        turn = {"role": "member", "privilege": "rules", "on": True}
        assert seif.put("/api/privileges", json=turn).status_code == 403
        r = admin.put("/api/privileges", json=turn).json()
        assert next(x for x in r["roles"] if x["key"] == "member") == {
            "key": "member", "about": "A player: reads, asks and suggests.", "can": ["rules", "listen", "see_plans"],
            "changed": True}
        assert seif.get("/api/rules").json()["can_edit"]
        assert json.loads(saved.read_text(encoding="utf-8")) == {"member": {"on": ["rules"]}}   # what differs
        admin.put("/api/privileges", json={"role": "member", "privilege": "see_plans", "on": False})
        assert seif.get("/api/plans").json()["player"] is False                # the guild's plans are hidden now
        admin.put("/api/privileges", json={"role": "dm", "privilege": "see_plans", "on": True})
        assert dm.get("/api/plans").json()["player"] is True                    # and the DM may see them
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
