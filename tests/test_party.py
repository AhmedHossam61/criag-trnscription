import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.rag.party import Party, load_roster
from craig_transcriber.server.app import create_app

from conftest import FakeEmbedder, FakeLLM, FakeReranker

ROSTER = """
[[character]]
name = "Arnok"
role = "main"
player = "abdoo_"
aliases = ["أرنوك"]

[[character]]
name = "Kael"
full_name = "Kael Veyron"
role = "main"
sheet = "data/documents/rules.txt"

[[character]]
name = "Ronaldo Raddis the Third"
role = "companion"
aliases = ["Raddis", "رادش"]
"""


@pytest.fixture
def party(archive):
    (archive.root / "config").mkdir()
    (archive.root / "config" / "party.toml").write_text(ROSTER, encoding="utf-8")
    transcript = archive.root / "data" / "transcripts" / "ABC123" / "transcript.json"
    text = transcript.read_text(encoding="utf-8").replace(
        '"I make a religion check on the altar"', '"I make a religion check, ورادش بيبص"').replace(
        '"يلا نعمل long rest"', '"يلا نعمل long rest يا ارنوك"')
    transcript.write_text(text, encoding="utf-8")
    return archive


def test_roster_ids_and_errors(tmp_path):
    path = tmp_path / "party.toml"
    path.write_text(ROSTER, encoding="utf-8")
    assert [c.id for c in load_roster(path)] == ["arnok", "kael", "ronaldo-raddis-the-third"]
    path.write_text('[[character]]\nname = "X"\nrole = "villain"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="role"):
        load_roster(path)
    path.write_text('[[character]]\nname = "X"\nclass = "wizard"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="class"):
        load_roster(path)


def test_appearances_count_speech_and_mentions(party):
    p = Party(party)
    [arnok] = p.appearances(p.get("arnok"))
    assert arnok["spoken_lines"] == 1                       # his own line, not a mention
    assert [m["speaker"] for m in arnok["mentions"]] == ["Kael"]   # ارنوك matches أرنوك
    [raddis] = p.appearances(p.get("ronaldo-raddis-the-third"))
    assert raddis["spoken_lines"] == 0 and raddis["mentions"][0]["clock"] == "00:00:15"
    assert p.appearances(p.get("kael"))[0]["spoken_lines"] == 1


def test_arabic_nicknames_need_whole_words(tmp_path):
    from craig_transcriber.rag.party import _matcher
    m = _matcher(["نوب", "Noob"])
    for hit in ("يا نوب انت معانا", "انت ونوب", "قلت النوب", "Noob, roll it", "نوب؟"):
        assert m.search(hit), hit
    for miss in ("أول نوبة من المراقبة", "ناحية الجنوب", "ماينوب", "ينوبني", "noobish"):
        assert not m.search(miss), miss


def test_sheet_found_by_name_in_characters_folder(party):
    folder = party.root / "data" / "documents" / "characters"
    folder.mkdir()
    (folder / "Raddis.md").write_text("# Raddis\n\nA radish who dreams of knighthood.", encoding="utf-8")
    p = Party(party)
    sheet = p.sheet(p.get("ronaldo-raddis-the-third"))
    assert sheet["path"] == "data/documents/characters/Raddis.md" and "knighthood" in sheet["sections"][0]["text"]
    assert p.sheet(p.get("arnok")) is None                      # no file named after him
    assert p.sheet(p.get("kael"))["path"] == "data/documents/rules.txt"   # an explicit sheet wins


def test_query_expansion_and_llm_roster(party):
    p = Party(party)
    assert "رادش" in p.expand_query("What does Raddis want?")
    assert p.expand_query("What is a long rest?") == "What is a long rest?"
    roster = p.describe()
    assert "Player characters: Arnok (played by abdoo_; also written أرنوك)" in roster
    assert "Companions: Ronaldo Raddis the Third" in roster


def test_party_endpoints(party):
    (party.root / "assets" / "Arnok").mkdir(parents=True)
    (party.root / "assets" / "Arnok" / "battle.jpg").write_bytes(b"other")
    (party.root / "assets" / "Arnok" / "Portrait.png").write_bytes(b"fake-png")    # "portrait" wins
    (party.root / "assets" / "Raddis").mkdir()                                        # a Latin alias works
    (party.root / "assets" / "Raddis" / "radish.webp").write_bytes(b"radish")
    engine = RagEngine(party, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    with TestClient(create_app(engine, warm_up=False)) as c:
        cards = {ch["id"]: ch for ch in c.get("/api/party").json()["characters"]}
        assert cards["arnok"]["portrait"].startswith("/api/party/arnok/portrait?v=") and cards["kael"]["portrait"] is None
        assert cards["ronaldo-raddis-the-third"]["role"] == "companion"
        assert c.get("/api/party/arnok/portrait").content == b"fake-png"
        assert c.get("/api/party/ronaldo-raddis-the-third/portrait").content == b"radish"

        kael = c.get("/api/party/kael").json()
        assert kael["sheet"]["sections"] and "Ritual Adept" in kael["sheet"]["sections"][0]["text"]
        assert c.get("/api/party/nobody").status_code == 404

        # The roster is re-read when it changes; a broken one is reported, not a crash.
        (party.root / "config" / "party.toml").write_text('[[character]]\nname = "X"\nrole = "villain"\n', encoding="utf-8")
        import os, time
        os.utime(party.root / "config" / "party.toml", (time.time() + 5, time.time() + 5))
        assert c.get("/api/party").status_code == 422


def test_full_pictures_voices_and_the_greeting_at_sign_in(party):
    from craig_transcriber.server.auth import User, hash_password, save_users

    roster = party.root / "config" / "party.toml"
    roster.write_text(ROSTER.replace('aliases = ["أرنوك"]', 'aliases = ["أرنوك"]\nbanner_x = 44\nbanner_y = 40'),
                      encoding="utf-8")
    assets = party.root / "assets"
    (assets / "Arnok").mkdir(parents=True)
    for name, data in [("portrait.png", b"face"), ("full.jpeg", b"still"), ("full.mp4", b"moving"), ("voice.mp3", b"hail")]:
        (assets / "Arnok" / name).write_bytes(data)
    (assets / "Kael").mkdir()
    (assets / "Kael" / "portrait.png").write_bytes(b"face")
    (assets / "Kael" / "Kael in the Celestial Library.png").write_bytes(b"library")   # the one other picture
    (assets / "Raddis").mkdir()
    (assets / "Raddis" / "radish.webp").write_bytes(b"radish")                         # only a portrait
    (assets / "banner.png").write_bytes(b"all-of-us")

    engine = RagEngine(party, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    with TestClient(create_app(engine, warm_up=False)) as c:
        cards = {ch["id"]: ch for ch in c.get("/api/party").json()["characters"]}
        arnok, kael, raddis = cards["arnok"], cards["kael"], cards["ronaldo-raddis-the-third"]
        # A video beside a still: the video moves on the page, the still shows while it loads
        assert arnok["picture_video"] and arnok["banner_at"] == [44, 40]
        r = c.get(arnok["picture"])
        assert r.content == b"moving" and r.headers["content-type"] == "video/mp4"
        assert c.get(arnok["picture_still"]).content == b"still"
        r = c.get(arnok["voice"])
        assert r.content == b"hail" and r.headers["content-type"] == "audio/mpeg"
        assert c.get(kael["picture"]).content == b"library" and kael["picture_still"] is None
        assert kael["voice"] is None and kael["banner_at"] is None
        assert raddis["picture"] is None and c.get("/api/party/ronaldo-raddis-the-third/picture").status_code == 404
        assert c.get("/api/status").json()["banner"].startswith("/banner?v=")

    save_users(party.root / "config" / "users.toml",
               [User("Abdo", "member", hash_password("goliath-axe"), "arnok"),
                User("Seif", "member", hash_password("halo-sword"), "ronaldo-raddis-the-third")])
    with TestClient(create_app(engine, warm_up=False)) as c:
        # The sign-in page shows the party behind it before anyone has signed in
        assert 'data-banner style="--banner: url(&quot;/banner?v=' in c.get("/login").text
        assert c.get("/banner").content == b"all-of-us"
        assert c.get(arnok["picture"]).status_code == 401
        assert "window.greet" in c.get("/static/greeting.js").text      # the sign-in page greets with it

        ask = {"Accept": "application/json"}
        r = c.post("/login", data={"name": "abdo", "password": "wrong"}, headers=ask)
        assert r.status_code == 401 and "don't match" in r.json()["detail"]
        r = c.post("/login", data={"name": "abdo", "password": "goliath-axe"}, headers=ask)
        welcome = r.json()["welcome"]
        assert r.json()["next"] == "/" and welcome["player"] == "Abdo" and welcome["name"] == "Arnok"
        assert welcome["voice"] == arnok["voice"] and welcome["picture_video"]
        assert c.get(welcome["picture"]).content == b"moving"           # signed in by that answer
        assert c.get("/api/welcome").json()["welcome"] == welcome          # Home greets them the same way later

    with TestClient(create_app(engine, warm_up=False)) as c:
        # Their character has no picture or voice: nobody greets them
        r = c.post("/login", data={"name": "seif", "password": "halo-sword"}, headers={"Accept": "application/json"})
        assert r.json() == {"next": "/", "welcome": None, "sound": r.json()["sound"]}
        assert r.json()["sound"]["greeting"] == "voice"                    # how the sign-in page greets them
        assert c.get("/api/welcome").json() == {"welcome": None}
        # Without the page's script (no JSON asked for), the form works as before
        r = c.post("/login", data={"name": "seif", "password": "halo-sword"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"


def test_the_dm_plays_no_one_and_the_world_greets_them(party):
    from craig_transcriber.server.auth import User, hash_password, save_users

    (party.root / "assets").mkdir()
    (party.root / "assets" / "banner.png").write_bytes(b"all-of-us")
    save_users(party.root / "config" / "users.toml",
               [User("Rica", "dm", hash_password("the-world")), User("Seif", "member", hash_password("halo-sword"))])
    engine = RagEngine(party, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    ask = {"Accept": "application/json"}
    with TestClient(create_app(engine, warm_up=False)) as c:
        # No picture of their own yet: the whole party greets them
        welcome = c.post("/login", data={"name": "rica", "password": "the-world"}, headers=ask).json()["welcome"]
        assert welcome["name"] == "Dungeon Master" and welcome["player"] == "Rica"
        assert welcome["wide"] and welcome["picture"].startswith("/banner?v=") and welcome["voice"] is None
        assert c.get("/api/status").json()["dm"] is None

    (party.root / "assets" / "DM").mkdir()
    (party.root / "assets" / "DM" / "screen.png").write_bytes(b"dm-screen")      # the folder's one picture
    (party.root / "assets" / "DM" / "voice.mp3").write_bytes(b"the-table-is-set")
    with TestClient(create_app(engine, warm_up=False)) as c:
        welcome = c.post("/login", data={"name": "rica", "password": "the-world"}, headers=ask).json()["welcome"]
        assert not welcome["wide"] and c.get(welcome["picture"]).content == b"dm-screen"
        assert c.get(welcome["voice"]).content == b"the-table-is-set"
        assert c.get("/api/status").json()["dm"]["picture_still"].startswith("/api/dm/picture?still=1&v=")
        assert c.get("/api/welcome").json()["welcome"]["name"] == "Dungeon Master"
    with TestClient(create_app(engine, warm_up=False)) as c:
        # A player who plays no one yet isn't greeted by the DM's art
        assert c.post("/login", data={"name": "seif", "password": "halo-sword"}, headers=ask).json()["welcome"] is None
        assert c.get("/api/status").json()["dm"] is None
