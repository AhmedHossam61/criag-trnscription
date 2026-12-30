"""The Knowledge page: a session read in full, what it asks, the rounds of answers, and only what's approved going in."""

import json
import re
import threading
import time

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.cli import knowledge as knowledge_cli
from craig_transcriber.llm.base import Busy, LLMUnavailable
from craig_transcriber.rag import details, knowledge as kn, knowledge_prompts as kp
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users

from conftest import FakeEmbedder, FakeLLM, FakeReranker
from test_stories import ROSTER, SHEET


class KnowLLM(FakeLLM):
    """Answers each kind of call with what its function makes of the prompt; every call is kept."""
    last_used = "story-model (99 calls left today)"

    def __init__(self):
        super().__init__()
        self.calls = []
        self.read = lambda prompt, again: []
        self.sort = lambda prompt: {}
        self.plans = lambda prompt: {}

    def complete(self, system, prompt, *, schema=None, temperature=0.2):
        if schema is kp.READ_SCHEMA:
            again = "was read once already" in prompt
            self.calls.append(("again" if again else "read", system, prompt))
            return json.dumps({"findings": self.read(prompt, again)})
        if schema in (kp.SORT_SCHEMA, kp.PLANS_SCHEMA):
            which = "plans" if schema is kp.PLANS_SCHEMA else "sort"
            self.calls.append((which, system, prompt))
            return json.dumps({"questions": [], "proposals": [], "known": [], "later": [], "moot": []} | getattr(self, which)(prompt))
        return super().complete(system, prompt, schema=schema, temperature=temperature)

    def last(self, which):
        return next(p for w, _s, p in reversed(self.calls) if w == which)


def finding(kind, subject, text, line=2, quote="religion check on the altar", **more):
    return {"kind": kind, "subject": subject, "names": [], "text": text, "certainty": "fact", "said_by": "", "known_by": ["party"],
            "unclear": "", "weight": 3, "line": line, "quote": quote} | more


def ref(prompt, words, mark=r"\d+"):
    """The number in front of the line of the prompt holding these words."""
    return re.search(rf"^\[({mark})\][^\n]*{re.escape(words)}", prompt, re.M).group(1)


def question(prompt, words, **more):
    return {"kind": "gap", "ask": "Who sent Regulus?", "why": "It isn't said.", "needed": "A name.", "reading": "The cult sent him.",
            "options": ["The Queen sent him."], "record": "", "weight": 3, "sources": [ref(prompt, words)]} | more


def proposal(prompt, words, **more):
    return {"record": "", "type": "npc", "name": "Mirelle", "changes": [{"field": "details", "text": "Sells maps.", "old": ""}],
            "certainty": "fact", "known_by": [], "why": "New.", "sources": [ref(prompt, words)]} | more


def plan_change(prompt, words, action, **more):
    return {"action": action, "plan": "", "step": "", "title": "", "text": "", "category": "", "status": "", "steps": [], "why": "Said.",
            "sources": [ref(prompt, words)]} | more


@pytest.fixture
def site(archive):
    root = archive.root
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "party.toml").write_text(ROSTER, encoding="utf-8")
    sheets = root / "data" / "documents" / "characters"
    sheets.mkdir(parents=True)
    (sheets / "kael.md").write_text(SHEET, encoding="utf-8")
    save_users(root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"), c) for n, role, c in
               (("Ahmed", "admin", ""), ("Rica", "dm", ""), ("Nour", "editor", ""), ("Seif", "member", "vaelor"))])
    npcs = root / "data" / "lore" / "npcs"
    npcs.mkdir(parents=True)
    (npcs / "regulus.json").write_text(json.dumps({"npc": "regulus", "id": "regulus", "name": "Regulus", "aliases": ["Rigulus"],
                                                   "summary": "A fire mage.", "details": "He serves the Queen.", "seen": []}), encoding="utf-8")
    llm = KnowLLM()
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM(), story_llm=llm)
    app = create_app(engine, warm_up=False)
    users = {}
    for name in ("Ahmed", "Rica", "Nour", "Seif"):
        users[name] = TestClient(app)
        users[name].post("/login", data={"name": name, "password": "a-long-password"})
    return engine, llm, users


def wait(client, key="ABC123"):
    for _ in range(800):
        d = client.get(f"/api/knowledge/{key}").json()
        if not (d["job"] and d["job"]["running"]):
            return d
        time.sleep(0.01)
    raise AssertionError("still at work")


def go(client, what="read", key="ABC123"):
    r = client.post(f"/api/knowledge/{key}/{what}")
    assert r.status_code == 200, r.text
    d = wait(client, key)
    assert not d["job"]["error"], d["job"]["error"]
    return d


def test_the_whole_way_from_the_transcript_to_the_site(site):
    engine, llm, u = site
    ahmed, seif = u["Ahmed"], u["Seif"]
    llm.read = lambda prompt, again: [finding("npc", "Mirelle", "Mirelle sells maps in Varn.")] if again else [
        finding("npc", "Rigulus", "Regulus watched the altar for someone.", unclear="for whom"),
        finding("npc", "Regulus", "Regulus serves the cult now.")]
    llm.sort = lambda prompt: {
        "questions": [question(prompt, "for someone")],
        "proposals": [proposal(prompt, "Mirelle sells"),
                      proposal(prompt, "for someone", record=f"R{ref(prompt, 'npc: Regulus', 'R.').strip('R')}", name="Regulus",
                               changes=[{"field": "details", "text": "He watched the altar.", "old": ""}]),
                      # the site says otherwise: it's asked, whatever the AI chose
                      proposal(prompt, "serves the cult", record="R1", name="Regulus",
                               changes=[{"field": "details", "text": "He serves the cult.", "old": "He serves the Queen."}]),
                      proposal(prompt, "Mirelle sells", name="Zarkon", sources=["77"])]}      # rests on nothing
    assert seif.get("/api/knowledge").status_code == 403
    listed = ahmed.get("/api/knowledge").json()["sessions"][0]
    assert listed["state"] == "new" and not listed["exact"] and listed["calls"] >= 3

    d = go(ahmed)
    assert [c[0] for c in llm.calls][:2] == ["read", "again"]
    # the transcript itself is read, with the lines numbered, not a summary of it
    assert "#2 Arnok: I make a religion check on the altar" in llm.last("read") and "invented" not in llm.last("read")
    assert d["state"] == "ready" and len(d["findings"]) == 3 and d["findings"][0]["quote"] == "religion check on the altar"
    assert "Kael was born" not in llm.last("sort") and "He serves the Queen." in llm.last("sort")
    asks = {q["kind"]: q for q in d["questions"]}
    assert asks["gap"]["evidence"][0]["speaker"] == "Arnok" and asks["gap"]["options"] == ["The cult sent him.", "The Queen sent him."]
    assert asks["conflict"]["options"] == ["He serves the cult.", "He serves the Queen."] and "serves the Queen" in asks["conflict"]["ask"]
    assert {p["name"] for p in d["proposals"]} == {"Mirelle", "Regulus"} and sum(d["dropped"].values()) == 1
    assert engine.lore.npc("regulus")["details"] == "He serves the Queen." and engine.lore.find_npc("Mirelle") is None     # nothing went in

    # what rests on an open question can't be approved before it's dealt with
    regulus = next(p for p in d["proposals"] if p["name"] == "Regulus")
    url = "/api/knowledge/ABC123"
    assert regulus["held"] and ahmed.post(f"{url}/proposals/{regulus['id']}/approve").status_code == 422
    assert ahmed.post(f"{url}/sort").status_code == 422                                     # nothing answered yet
    assert ahmed.post(f"{url}/questions/{asks['gap']['id']}", json={"do": "answer", "text": " "}).status_code == 422
    ahmed.post(f"{url}/questions/{asks['gap']['id']}", json={"do": "answer", "text": "Lord Vane sent him."})
    d = ahmed.post(f"{url}/questions/{asks['conflict']['id']}", json={"do": "confirm", "choice": 0}).json()
    assert d["fresh"] == 2 and d["open"] == 0

    # the next round: the answers go with it, an answer lets the record's words be corrected, and nothing is asked twice
    llm.sort = lambda prompt: {
        "questions": [question(prompt, "for someone"), question(prompt, "for someone", ask="Where does Lord Vane live?", reading="")],
        "proposals": [proposal(prompt, "serves the cult", record="R1", name="Regulus", sources=["A" + ref(prompt, "confirmed", r"A\d+")[1:]],
                               changes=[{"field": "details", "text": "He serves the cult.", "old": "He serves the Queen."},
                                        {"field": "details", "text": "Lord Vane sent him to watch the altar.", "old": ""}]),
                      proposal(prompt, "Mirelle sells")]}
    n = len(llm.calls)
    d = go(ahmed, "sort")
    assert {c[0] for c in llm.calls[n:]} == {"sort"} and "Lord Vane sent him." in llm.last("sort")      # only sorted, not read again
    assert [q["ask"] for q in d["questions"] if q["status"] == "open"] == ["Where does Lord Vane live?"]
    assert len(d["proposals"]) == 2 and len(d["rounds"]) == 2
    regulus, mirelle = (next(p for p in d["proposals"] if p["name"] == n) for n in ("Regulus", "Mirelle"))
    assert regulus["before"]["details"] == "He serves the Queen."
    assert regulus["after"]["details"] == "He serves the cult.\n\nLord Vane sent him to watch the altar."
    left = next(q for q in d["questions"] if q["status"] == "open")
    ahmed.post(f"{url}/questions/{left['id']}", json={"do": "skip"})
    assert [q["ask"] for q in ahmed.get("/api/knowledge").json()["unresolved"]] == ["Where does Lord Vane live?"]      # kept for later

    def search(q):
        return ahmed.get("/api/knowledge/search", params={"q": q}).json()
    hits = search("rigulus")["sessions"][0]["hits"]                      # another spelling of Regulus, from its page
    assert {"finding", "change", "question"} == {h["type"] for h in hits} and "Regulus serves the cult now." in [h["text"] for h in hits]
    answered = search("lord VANE sent him")["sessions"][0]["hits"]
    assert any(h["type"] == "question" and h["status"] == "answered" for h in answered)
    assert search("dragonfly") == {"total": 0, "sessions": []} == search("a")
    assert seif.get("/api/knowledge/search?q=vane").status_code == 403

    # one changed and approved, one rejected; only the approved one goes in, with its history
    ahmed.post(f"{url}/proposals/{mirelle['id']}/reject")
    ahmed.put(f"{url}/proposals/{regulus['id']}", json={"fields": {"details": "He serves the cult, for Lord Vane."}})
    assert ahmed.post(f"{url}/apply").status_code == 422
    ahmed.post(f"{url}/proposals/{regulus['id']}/approve")
    assert engine.lore.npc("regulus")["details"] == "He serves the Queen."
    d = ahmed.post(f"{url}/apply").json()
    assert (d["done"], d["failed"], d["applied"]) == (1, 0, 1)
    assert engine.lore.npc("regulus")["details"] == "He serves the cult, for Lord Vane." and engine.lore.find_npc("Mirelle") is None
    change = engine.lore.history("npc", "regulus")[0]
    assert change["by"] == "Ahmed" and "Knowledge page" in change["why"]
    assert ahmed.post(f"/api/lore/history/{change['id']}/undo").status_code == 200
    assert engine.lore.npc("regulus")["details"] == "He serves the Queen."
    # the chats' index never holds what's only asked or proposed
    assert not any("knowledge" in str(p.get("path", "")) or "Lord Vane live" in p.get("text", "") for p in engine.index.passages if isinstance(p, dict))


def test_the_plans_part_is_the_players_and_a_step_isnt_done_by_talking_about_it(site):
    engine, llm, u = site
    ahmed, rica = u["Ahmed"], u["Rica"]
    plan = ahmed.post("/api/plans", json={"title": "GUILD-SECRET hall", "status": "underway", "guild": True, "steps": [
        {"text": "Buy the land"}, {"text": "Hire a mason"}]}).json()["plan"]
    ahmed.post("/api/plans", json={"title": "MY-OWN scheme", "guild": False})
    llm.read = lambda prompt, again: [] if again else [
        finding("progress", "the hall", "The party paid for the land."),
        finding("plan", "the hall", "They talked about hiring a mason."),
        finding("plan", "a ship", "Kael wants a ship of their own.")]
    llm.plans = lambda prompt: {
        "questions": [question(prompt, "wants a ship", ask="Who pays for the ship?", reading="", options=[])],
        "proposals": [plan_change(prompt, "paid for the land", "done", plan="P1", step="P1.1"),
                      plan_change(prompt, "hiring a mason", "done", plan="P1", step="P1.2"),
                      plan_change(prompt, "hiring a mason", "status", plan="P1", status="dropped"),
                      plan_change(prompt, "paid for the land", "steps", plan="P1", steps=[{"text": "Draw the hall", "who": "Kael"}, {"text": "Hire a mason", "who": ""}]),
                      plan_change(prompt, "hiring a mason", "new", title="GUILD-SECRET hall", text="Needs a mason."),
                      plan_change(prompt, "hiring a mason", "new", title="A ship", text="Kael wants one.", category="personal", status="done",
                                  steps=[{"text": "Find a shipwright", "who": "Kael"}])]}
    d = go(rica)                                                          # the DM starts it
    assert "GUILD-SECRET" in llm.last("plans") and "MY-OWN" not in llm.last("plans")      # nobody's own plans are read
    assert not any("GUILD-SECRET" in p for w, _s, p in llm.calls if w != "plans")
    seen = json.dumps(d) + json.dumps(rica.get("/api/knowledge").json())
    assert not re.search(r"GUILD-SECRET|ship|mason|the land", seen) and d["proposals"] == d["questions"] == d["findings"] == []
    assert not re.search(r"plan", json.dumps(d["dropped"]))

    d = ahmed.get("/api/knowledge/ABC123").json()
    got = {p["action"]: p for p in d["proposals"]}
    assert len(d["proposals"]) == 4 and got["done"]["step"]["text"] == "Buy the land"        # not the mason, only talked about
    assert [s["text"] for s in got["steps"]["fields"]["steps"]] == ["Draw the hall"]         # the other is there already
    assert got["note"]["name"] == "GUILD-SECRET hall"                                        # no second plan of the same name
    assert got["new"]["fields"]["status"] == "idea" and got["new"]["section"] == "personal" and not got["new"]["guild"]
    find = lambda who, q: [(h["type"], h["title"]) for s in who.get("/api/knowledge/search", params={"q": q}).json()["sessions"] for h in s["hits"]]   # noqa: E731
    assert {t for t, _ in find(ahmed, "ship")} == {"finding", "question", "change"} and find(rica, "ship") == find(rica, "mason") == []
    url = "/api/knowledge/ABC123"
    assert rica.post(f"{url}/proposals/{got['done']['id']}/approve").status_code == 404
    assert rica.post(f"{url}/questions/{d['questions'][0]['id']}", json={"do": "skip"}).status_code == 404
    for p in got.values():
        assert ahmed.post(f"{url}/proposals/{p['id']}/approve").status_code == 200
    r = rica.post(f"{url}/apply")
    assert r.status_code == 422 and "approved yet" in r.json()["detail"]
    d = ahmed.post(f"{url}/apply").json()
    assert d["done"] == 4 and not d["failed"], [p.get("error") for p in d["proposals"]]
    mine = {p["title"]: p for p in ahmed.get("/api/plans").json()["plans"]}
    hall = mine["GUILD-SECRET hall"]
    assert [(s["text"], s["done"]) for s in hall["steps"]] == [("Buy the land", True), ("Hire a mason", False), ("Draw the hall", False)]
    assert "Needs a mason." in hall["comments"][0]["text"] and hall["id"] == plan["id"]
    assert not mine["A ship"]["guild"] and mine["A ship"]["steps"][0]["who"] == "Kael"
    assert engine.lore.suggestions() == [] and rica.get("/api/plans").json()["plans"] == []


def test_rumors_stay_rumors_and_whoever_cant_review_only_suggests(site):
    engine, llm, u = site
    ahmed, nour = u["Ahmed"], u["Nour"]
    llm.read = lambda prompt, again: [] if again else [
        finding("discovery", "Varn", "The king of Varn is dead.", certainty="rumor", said_by="a sailor", known_by=["Kael"]),
        finding("event", "The altar", "The party camped at the altar."),
        finding("discovery", "The Grey Hand", "The Grey Hand steals maps.", certainty="rumor", said_by="a sailor"),
        finding("item", "Ghost blade", "A blade nobody saw.", line=99, quote="nothing like it was said")]
    llm.sort = lambda prompt: {"proposals": [
        proposal(prompt, "king of Varn", type="place", name="Varn", certainty="fact", known_by=["Kael"], changes=[{"field": "text", "text": "Its king is dead.", "old": ""}]),
        proposal(prompt, "camped at", type="event", name="The camp", changes=[{"field": "text", "text": "The party camped at the altar.", "old": ""}]),
        proposal(prompt, "steals maps", type="lore", name="The Grey Hand", changes=[{"field": "text", "text": "They steal maps.", "old": ""}]),
        proposal(prompt, "nobody saw", type="item", name="Ghost blade")]}
    d = go(ahmed)
    got = {p["name"]: p for p in d["proposals"]}
    assert set(got) == {"Varn", "The camp", "The Grey Hand"}                       # the transcript has no such blade
    assert got["Varn"]["certainty"] == "rumor" and got["Varn"]["after"]["text"] == "Rumor (from a sailor): Its king is dead. (Known only to Kael.)"
    assert got["Varn"]["after"]["topic"] == "Place" and got["The camp"]["kind"] == "fact"
    assert got["The Grey Hand"]["kind"] == "fact"                 # a faction has no page: it's kept with the session, as the rumor it is
    assert ahmed.put("/api/privileges", json={"role": "editor", "privilege": "review", "on": False}).status_code == 200
    for p in got.values():
        nour.post(f"/api/knowledge/ABC123/proposals/{p['id']}/approve")
    d = nour.post("/api/knowledge/ABC123/apply").json()
    assert d["done"] == 3 and engine.lore.notes() == []
    assert [(s["status"], s["by"], s["target_name"]) for s in engine.lore.suggestions()] == [("pending", "Nour", "Varn")]
    facts = ahmed.get("/api/settled").json()["sessions"][0]["facts"]
    assert [f["text"] for f in facts] == ["The party camped at the altar.", "Rumor (from a sailor): They steal maps."]
    assert ahmed.delete(f"/api/settled/ABC123/facts/{facts[0]['id']}").status_code == 200     # and it can be taken back


def second_session(root):
    folder = root / "data" / "transcripts" / "DEF456"
    folder.mkdir()
    (folder / "recording.json").write_text(json.dumps({"Recording": "DEF456", "Start time": "2026-09-05T20:00:00Z"}), encoding="utf-8")
    (folder / "transcript.json").write_text(json.dumps({"segments": [
        {"speaker": "Dungeon Master", "start_s": 5.0, "end_s": 9.0, "text": "Lord Vane admits he sent Regulus"}]}), encoding="utf-8")


def test_an_open_question_goes_on_to_the_next_session_and_a_rejected_reading_stays_rejected(site):
    engine, llm, u = site
    ahmed = u["Ahmed"]
    llm.read = lambda prompt, again: [] if again else [finding("npc", "Regulus", "Regulus watched the altar for someone.")]
    llm.sort = lambda prompt: {"questions": [question(prompt, "for someone"), question(prompt, "for someone", ask="What is Regulus afraid of?", reading="The sea.")]}
    d = go(ahmed)
    sent, afraid = (next(q for q in d["questions"] if w in q["ask"]) for w in ("sent", "afraid"))
    url = "/api/knowledge/ABC123/questions/"
    ahmed.post(url + sent["id"], json={"do": "skip"})
    ahmed.post(url + afraid["id"], json={"do": "reject"})
    second_session(engine.config.root)
    llm.read = lambda prompt, again: [] if again else [finding("npc", "Regulus", "Lord Vane sent Regulus.", line=1, quote="he sent Regulus")]
    llm.sort = lambda prompt: {"later": [{"question": "Q1", "answer": "Lord Vane sent him.", "sources": [ref(prompt, "Lord Vane sent")]}],
                               "questions": [question(prompt, "Lord Vane sent", ask="What is Regulus afraid of?")],
                               "proposals": [proposal(prompt, "Lord Vane sent", record="R1", sources=["A1"])]}     # only "that's wrong": no source
    d = go(ahmed, key="DEF456")
    asked = llm.last("sort")
    assert "[Q1]" in asked and "WRONG: “The sea.”" in asked
    assert [q["options"] for q in d["questions"]] == [["Lord Vane sent him."]] and d["proposals"] == []
    assert [q["ask"] for q in d["earlier"]] == ["Who sent Regulus?"]
    qid = d["questions"][0]["id"]
    d = ahmed.post(f"/api/knowledge/DEF456/questions/{qid}", json={"do": "confirm", "choice": 0}).json()
    assert d["earlier"] == []
    old = next(q for q in ahmed.get("/api/knowledge/ABC123").json()["questions"] if q["id"] == sent["id"])
    assert old["status"] == "answered" and old["answer"]["text"].startswith("Lord Vane sent him. (Session 2026-09-05")
    ahmed.post(f"/api/knowledge/DEF456/questions/{qid}", json={"do": "reopen"})
    assert ahmed.get("/api/knowledge").json()["unresolved"][0]["id"] == sent["id"]


def test_it_carries_on_where_it_stopped_and_a_corrected_session_is_read_again(site, monkeypatch):
    engine, llm, u = site
    ahmed = u["Ahmed"]
    monkeypatch.setattr(details, "WAITS", ())
    monkeypatch.setattr(kn, "PIECE", 60)                            # a piece a line
    llm.sort = lambda prompt: {"questions": [question(prompt, "Something")]}
    tries = []

    def read(prompt, again):
        tries.append(again)
        if len(tries) == 3:
            raise LLMUnavailable("the quota is used up")
        return [] if again else [finding("event", "The altar", f"Something {len(tries)} happened.", line=1, quote="")]
    llm.read = read
    ahmed.post("/api/knowledge/ABC123/read")
    d = wait(ahmed)
    assert d["state"] == "reading" and "quota is used up" in d["job"]["error"] and len(d["findings"]) == 1
    assert ahmed.post("/api/knowledge/ABC123/sort").status_code == 409
    d = go(ahmed)
    assert len(tries) == 1 + 2 * 3 and len(d["findings"]) == 3 and d["state"] == "ready"      # the piece cut short, and the last
    qid = d["questions"][0]["id"]
    ahmed.post(f"/api/knowledge/ABC123/questions/{qid}", json={"do": "unknown"})
    path = engine.config.root / "data" / "transcripts" / "ABC123" / "transcript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["segments"][1]["text"] = "I make a history check"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert ahmed.get("/api/knowledge/ABC123").json()["state"] == "changed"
    d = go(ahmed)
    assert [(q["id"], q["status"]) for q in d["questions"]] == [(qid, "unknown")]              # kept, and not asked again
    assert "unknown on purpose" in llm.last("sort")

    def busy(prompt, again):
        raise Busy("503")
    llm.read = busy
    ahmed.post("/api/knowledge/ABC123/read?again=true")
    assert "Go on" in wait(ahmed)["job"]["error"]


def test_a_job_that_ends_while_the_page_is_made_isnt_shown_as_over_with_old_state(site, monkeypatch):
    engine, llm, u = site
    reading, get = [], kn.Knowledge.get
    gate = threading.Event()
    llm.read = lambda prompt, again: gate.wait(5) and []
    u["Ahmed"].post("/api/knowledge/ABC123/read")

    def slow(self, key):                    # the job ends right after the page read the file
        d = get(self, key)
        if not reading and not gate.is_set():
            reading.append(1)
            gate.set()
            time.sleep(0.5)
        return d
    monkeypatch.setattr(kn.Knowledge, "get", slow)
    d = u["Ahmed"].get("/api/knowledge/ABC123").json()
    assert d["job"]["running"] or d["state"] == "ready"
    assert wait(u["Ahmed"])["state"] == "ready"


def test_only_the_newest_session_is_read_unasked(site, archive, monkeypatch, capsys):
    engine, llm, _u = site
    second_session(archive.root)
    store = kn.Knowledge(archive.root / "data" / "knowledge")
    keys = lambda: [s["key"] for s in kn.next_sessions(store, kn.sessions_to_read(engine.lore))]      # noqa: E731
    assert keys() == ["DEF456"]
    first = kn.sessions_to_read(engine.lore)[0]
    store.begin(first)
    assert keys() == ["ABC123", "DEF456"]                          # left unfinished, and the one after it
    monkeypatch.setattr("craig_transcriber.cli.recaps.load_config", lambda _p: archive)
    monkeypatch.setattr("craig_transcriber.rag.engine.build_story_llm", lambda _c: llm)
    knowledge_cli.main(["read", "--dry-run", "--hold", "ABC123"])
    out = capsys.readouterr().out
    assert "1 session, about" in out and "2026-09-05" in out and not llm.calls
    knowledge_cli.main(["read", "--all"])
    assert "0 findings" in capsys.readouterr().out and keys() == []
    knowledge_cli.main(["list"])
    assert "Session 2026-08-29: read" in capsys.readouterr().out
