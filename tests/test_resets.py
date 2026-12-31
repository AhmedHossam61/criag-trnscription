"""A forgotten password: a code by email, and a new password with it (server/resets.py)."""
import re
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server import resets
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, load_users, save_users
from craig_transcriber.server.mailer import MailError

from conftest import FakeEmbedder, FakeLLM, FakeReranker


class Outbox:
    sender = "dm.of.vakt@gmail.com"

    def __init__(self):
        self.sent, self.on = [], True

    def ready(self):
        return self.on

    def send(self, to, subject, text, from_name=""):
        if to.startswith("bounce"):
            raise MailError("refused")
        self.sent.append((to, text))

    def code(self, n=1):
        until = time.time() + 5         # the email goes in a thread of its own
        while len(self.sent) < n and time.time() < until:
            time.sleep(0.02)
        return re.search(r"Your code: (\d{8})", self.sent[n - 1][1]).group(1)


@pytest.fixture
def site(archive):
    path = archive.root / "config" / "users.toml"
    save_users(path, [User("Seif", "editor", hash_password("the-old-one"), "vaelor", "seif@gmail.com"),
                      User("Rica", "member", hash_password("rules-lawyer"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    outbox = Outbox()
    app = create_app(engine, warm_up=False, mailer=outbox)
    return lambda: TestClient(app), outbox, path


def ask(c, name, **headers):
    r = c.post("/forgot", data={"name": name}, headers=headers)
    found = re.search(r'name="ticket" value="([^"]+)"', r.text)
    return r, found and found.group(1)


def new(c, ticket, code, password="a-brand-new-one", again=None):
    return c.post("/forgot/new", data={"ticket": ticket, "name": "Seif", "code": code, "password": password,
                                       "again": password if again is None else again})


def sign_in(c, password, name="Seif"):
    return c.post("/login", data={"name": name, "password": password}, follow_redirects=False).status_code


def test_a_code_by_email_sets_a_new_password(site):
    client, outbox, path = site
    phone, c = client(), client()
    assert sign_in(phone, "the-old-one") == 303
    assert "/forgot" in c.get("/login").text and "Email me a code" in c.get("/forgot").text
    r, ticket = ask(c, " seif ")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    code = outbox.code()
    assert outbox.sent[0][0] == "seif@gmail.com" and code not in r.text
    # a password that won't do doesn't use the code up
    assert new(c, ticket, code, "short").status_code == 422
    assert new(c, ticket, code, again="something-else").status_code == 422
    r = new(c, ticket, f"{code[:4]} {code[4:]}")
    assert r.status_code == 200 and "Your new password is set" in r.text
    assert phone.get("/api/status").status_code == 401          # signed out everywhere
    assert sign_in(c, "the-old-one") == 401 and sign_in(c, "a-brand-new-one") == 303
    seif = load_users(path)["seif"]
    assert (seif.role, seif.character, seif.email) == ("editor", "vaelor", "seif@gmail.com")
    assert new(client(), ticket, code, "another-one-again").status_code == 400      # once only


def test_nobody_learns_who_has_a_login(site):
    client, outbox, _ = site
    pages = []
    for name in ("Seif", "Rica", "Nobody"):
        r, ticket = ask(client(), name)
        assert ticket and r.status_code == 200
        pages.append(r.text.replace(ticket, "T").replace(name, "N"))
    assert pages[0] == pages[1] == pages[2]
    outbox.code()
    time.sleep(0.1)
    assert [to for to, _ in outbox.sent] == ["seif@gmail.com"]


def test_a_code_cant_be_guessed_or_used_from_another_page(site):
    client, outbox, _ = site
    c, stranger = client(), client()
    _, ticket = ask(c, "Seif")
    code = outbox.code()
    _, other = ask(stranger, "Seif")
    assert outbox.code(2)
    assert new(stranger, other, code).status_code == 400
    wrong = "0" * 8 if code != "0" * 8 else "1" * 8
    for _ in range(resets.MAX_TRIES):
        assert new(stranger, other, wrong).status_code == 400
    assert new(stranger, other, outbox.code(2)).status_code == 400  # that page's tries are used up
    assert new(c, ticket, code).status_code == 200                  # Seif's own page goes on working


def test_codes_grow_old_and_a_new_password_ends_them(site, monkeypatch):
    client, outbox, path = site
    c = client()
    _, first = ask(c, "Seif")
    _, second = ask(c, "Seif")
    codes = {outbox.code(1), outbox.code(2)}
    assert any(new(c, first, code).status_code == 200 for code in codes)
    assert all(new(c, second, code).status_code == 400 for code in codes)       # asked for with the old password
    _, third = ask(c, "Seif")
    code, now = outbox.code(3), time.time()
    monkeypatch.setattr(resets.time, "time", lambda: now + resets.CODE_MINUTES * 60 + 1)
    assert new(c, third, code).status_code == 400


def test_mailboxes_arent_filled(site):
    client, outbox, _ = site
    c = client()
    for n in range(resets.MAX_PER_NAME + 2):        # from many addresses: the page says the same, the emails stop
        assert ask(c, "Seif", **{"X-Forwarded-For": f"203.0.113.{n}"})[0].status_code == 200
    outbox.code(resets.MAX_PER_NAME)
    time.sleep(0.1)
    assert len(outbox.sent) == resets.MAX_PER_NAME
    stranger = {"X-Forwarded-For": "198.51.100.1"}
    said = [ask(c, f"name{n}", **stranger)[0].status_code for n in range(resets.MAX_PER_ADDRESS + 1)]
    assert said == [200] * resets.MAX_PER_ADDRESS + [429]


def test_it_ends_the_lock_and_says_when_email_is_off(site):
    client, outbox, _ = site
    c = client()
    while sign_in(c, "a-guess") != 429:
        pass
    _, ticket = ask(c, "Seif")
    assert new(c, ticket, outbox.code()).status_code == 200
    assert sign_in(c, "a-brand-new-one") == 303
    outbox.on = False
    assert ask(client(), "Seif")[0].status_code == 503
    assert ask(client(), "<script>")[0].text.count("<script>") == client().get("/forgot").text.count("<script>")
