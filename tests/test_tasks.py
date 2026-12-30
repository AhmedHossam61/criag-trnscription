"""Tasks the DM gives the players, emailed to the address each player gives."""

import smtplib
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, check_email, hash_password, save_users
from craig_transcriber.server.mailer import MailError, Mailer
from craig_transcriber.server.tasks import Tasks

from conftest import FakeEmbedder, FakeLLM, FakeReranker


class Outbox:
    """Stands in for Gmail: keeps what would have been sent."""

    def __init__(self):
        self.sent = []

    sender = "dm.of.vakt@gmail.com"

    def ready(self):
        return True

    def send(self, to, subject, text, from_name=""):
        if to == "bounce@gmail.com":
            raise MailError("Gmail refused the address bounce@gmail.com")
        self.sent.append((to, subject, text))


def settled(c, task_id, names, result=None, most=5.0):
    """Once each of `names` has been emailed (or not) about it (`result`: with that outcome): the emails
    go in a thread of their own."""
    until = time.time() + most
    while time.time() < until:
        task = next(t for t in c.get("/api/tasks").json()["given"] if t["id"] == task_id)
        if all(n in task["mailed"] and result in (None, task["mailed"][n]) for n in names):
            return task
        time.sleep(0.05)
    raise AssertionError(f"not emailed: {names}")


@pytest.fixture
def site(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml",
               [User("Hazem", "dm", hash_password("a-long-password")),
                User("Seif", "member", hash_password("a-long-password"), email="seif@gmail.com"),
                User("Rica", "member", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    outbox = Outbox()

    def client(name):
        c = TestClient(create_app(engine, warm_up=False, mailer=outbox))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c
    return client, outbox


def test_the_dm_gives_a_review_and_the_players_answer(site):
    client, outbox = site
    hazem, seif, rica = client("Hazem"), client("Seif"), client("Rica")
    due = (date.today() + timedelta(days=3)).isoformat()
    task = {"title": "Check the recap", "text": "Is session 12 right?\nSay what's missing.",
            "link": "https://desktop-abc.tail1234.ts.net/#recaps", "due": due, "to": ["seif", "Rica"]}
    assert seif.post("/api/tasks", json=task).status_code == 403            # members don't give tasks
    made = hazem.post("/api/tasks", json=task).json()
    given = settled(hazem, made["task"], ["Seif", "Rica"])
    assert (given["link"], given["to"], given["by"]) == ("recaps", ["Seif", "Rica"], "Hazem")
    assert given["mailed"] == {"Seif": "sent", "Rica": "no email address"}
    [(to, subject, text)] = outbox.sent
    assert to == "seif@gmail.com" and subject == "[The party] A task for you: Check the recap"
    assert "Hazem gave you a task" in text and "Look at: http://testserver/#recaps" in text and "Say what's missing." in text

    # Rica gives her address, and the DM emails those who haven't done it again
    assert rica.put("/api/me/email", json={"email": "not an address"}).status_code == 422
    assert rica.put("/api/me/email", json={"email": " rica@gmail.com "}).json() == {"email": "rica@gmail.com"}
    assert rica.get("/api/status").json()["user"]["email"] == "rica@gmail.com"
    hazem.post(f"/api/tasks/{made['task']}/email")
    settled(hazem, made["task"], ["Rica"], "sent")
    assert {to for to, *_ in outbox.sent} == {"seif@gmail.com", "rica@gmail.com"}

    # Seif reviews it; Rica sees that someone has, not what he said; the DM sees it all
    assert seif.get("/api/status").json()["tasks"] == {"open": 1}
    seif.put(f"/api/tasks/{made['task']}/done", json={"reply": "Right, but it's Valthoraak, not Falorak."})
    assert seif.get("/api/status").json()["tasks"] == {"open": 0}
    [theirs] = rica.get("/api/tasks").json()["mine"]
    assert theirs["done"] == {} and theirs["others_done"] == 1 and "mailed" not in theirs
    assert rica.get("/api/tasks").json()["given"] == []
    given = hazem.get("/api/tasks").json()["given"][0]
    assert given["done"]["Seif"]["reply"] == "Right, but it's Valthoraak, not Falorak."
    seif.put(f"/api/tasks/{made['task']}/done", json={"done": False})                   # not after all
    assert "Seif" not in hazem.get("/api/tasks").json()["given"][0]["done"]

    # a task for Seif alone: Rica can't tick it; the DM adds her, and only she is emailed
    other = hazem.post("/api/tasks", json={"title": "Bring the city map", "to": ["Seif"]}).json()["task"]
    settled(hazem, other, ["Seif"])
    assert rica.put(f"/api/tasks/{other}/done", json={}).status_code == 403
    before = len(outbox.sent)
    hazem.put(f"/api/tasks/{other}", json={"to": ["Seif", "Rica"]})
    settled(hazem, other, ["Rica"])
    assert [to for to, *_ in outbox.sent[before:]] == ["rica@gmail.com"]

    for bad in ({"title": "", "to": ["Seif"]}, {"title": "x", "to": []}, {"title": "x", "to": ["Nobody"]},
                {"title": "x", "to": ["Seif"], "due": "next week"}, {"title": "x", "to": ["Seif"], "link": "<script>"}):
        assert hazem.post("/api/tasks", json=bad).status_code == 422
    assert seif.delete(f"/api/tasks/{other}").status_code == 403
    hazem.delete(f"/api/tasks/{other}")
    assert [t["id"] for t in seif.get("/api/tasks").json()["mine"]] == [made["task"]]


def test_a_test_email_says_at_once_why_it_didnt_go(site):
    client, outbox = site
    hazem, seif = client("Hazem"), client("Seif")
    assert seif.post("/api/tasks/test-email").status_code == 403              # those who give tasks
    assert hazem.post("/api/tasks/test-email").json() == {"sent_to": "dm.of.vakt@gmail.com"}   # no address: the Gmail
    hazem.put("/api/me/email", json={"email": "hazem@gmail.com"})
    assert hazem.post("/api/tasks/test-email").json() == {"sent_to": "hazem@gmail.com"}
    assert [(to, subject) for to, subject, _ in outbox.sent][-1] == ("hazem@gmail.com", "[The party] A test email")
    hazem.put("/api/me/email", json={"email": "bounce@gmail.com"})
    refused = hazem.post("/api/tasks/test-email")
    assert refused.status_code == 422 and "refused the address" in refused.json()["detail"]


def test_a_reminder_the_day_before(tmp_path):
    tasks = Tasks(tmp_path)
    people = {"seif": "Seif", "rica": "Rica"}
    today = date(2026, 12, 4)
    t = tasks.add({"title": "Read the rules", "due": "2026-12-05", "to": ["Seif", "Rica"]}, "Hazem", people)
    tasks.add({"title": "Later", "due": "2026-12-20", "to": ["Seif"]}, "Hazem", people)
    tasks.tick(t["id"], "rica", True)
    assert [(x["id"], n) for x, n in tasks.due_tomorrow(today)] == [(t["id"], "Seif")]
    tasks.mailed(t["id"], "Seif", "sent", reminder="2026-12-04")
    assert tasks.due_tomorrow(today) == []                                   # once


def test_on_hold_it_is_kept_but_asks_nothing(site):
    client, outbox = site
    hazem, seif, rica = client("Hazem"), client("Seif"), client("Rica")
    rica.put("/api/me/email", json={"email": "rica@gmail.com"})
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    task = hazem.post("/api/tasks", json={"title": "Draw the map", "due": tomorrow, "to": ["Seif"]}).json()["task"]
    settled(hazem, task, ["Seif"])
    assert seif.put(f"/api/tasks/{task}/hold", json={}).status_code == 403                # whoever gives tasks
    assert hazem.put("/api/tasks/nope/hold", json={}).status_code == 404

    [given] = hazem.put(f"/api/tasks/{task}/hold", json={"hold": True}).json()["given"]
    assert given["hold"]["by"] == "Hazem"
    assert seif.get("/api/status").json()["tasks"] == {"open": 0}                         # not counted, still listed
    assert [t["id"] for t in seif.get("/api/tasks").json()["mine"]] == [task]
    before = len(outbox.sent)
    hazem.put(f"/api/tasks/{task}", json={"to": ["Seif", "Rica"]})                        # added while it waits
    time.sleep(0.2)
    assert len(outbox.sent) == before

    [given] = hazem.put(f"/api/tasks/{task}/hold", json={"hold": False}).json()["given"]
    assert "hold" not in given and seif.get("/api/status").json()["tasks"] == {"open": 1}
    settled(hazem, task, ["Rica"], "sent")
    assert [to for to, *_ in outbox.sent[before:]] == ["rica@gmail.com"]                  # only who hadn't heard of it


def test_no_reminder_while_on_hold(tmp_path):
    tasks = Tasks(tmp_path)
    t = tasks.add({"title": "Read the rules", "due": "2026-12-05", "to": ["Seif"]}, "Hazem", {"seif": "Seif"})
    tasks.hold(t["id"], True, "Hazem")
    assert tasks.due_tomorrow(date(2026, 12, 4)) == []
    tasks.hold(t["id"], False, "Hazem")
    assert [n for _, n in tasks.due_tomorrow(date(2026, 12, 4))] == ["Seif"]


def test_email_addresses_and_gmail_refusals():
    assert check_email(" seif@gmail.com ") == "seif@gmail.com" and check_email("") == ""
    for bad in ("seif", "seif@gmail", "a b@gmail.com", "x@y.com, z@w.com"):
        with pytest.raises(ValueError):
            check_email(bad)

    class Refusing:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, *a):
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    mailer = Mailer(connect=Refusing)
    mailer._account = lambda: ("dm@gmail.com", "abcdabcdabcdabcd")
    with pytest.raises(MailError, match="App Password"):
        mailer.send("seif@gmail.com", "s", "t")
    mailer._account = lambda: ("dm@gmail.com", "mygmailpass")                # their own password: Gmail would hang up
    with pytest.raises(MailError, match="has 11 letters, and an App Password has 16"):
        mailer.send("seif@gmail.com", "s", "t")
    mailer._account = lambda: ("", "")
    assert not mailer.ready()
    with pytest.raises(MailError, match="GMAIL_ADDRESS"):
        mailer.send("seif@gmail.com", "s", "t")


def test_given_again_it_starts_again_and_a_moved_due_day_reminds_again(tmp_path):
    tasks = Tasks(tmp_path)
    people = {"seif": "Seif", "rica": "Rica"}
    t = tasks.add({"title": "Check the recap", "due": "2026-12-05", "to": ["Seif", "Rica"]}, "Hazem", people)
    tasks.tick(t["id"], "seif", True, "It's Valthoraak")
    tasks.change(t["id"], {"to": ["Rica"]}, "Hazem", people)
    again, new = tasks.change(t["id"], {"to": ["Rica", "Seif"]}, "Hazem", people)
    assert new == ["Seif"] and "Seif" not in again["done"]                  # not done, and no old reply

    tasks.mailed(t["id"], "Seif", "sent", reminder="2026-12-05")
    assert [n for _, n in tasks.due_tomorrow(date(2026, 12, 4))] == ["Rica"]
    tasks.change(t["id"], {"due": "2026-12-12"}, "Hazem", people)          # moved: a reminder for the new day
    assert sorted(n for _, n in tasks.due_tomorrow(date(2026, 12, 11))) == ["Rica", "Seif"]
