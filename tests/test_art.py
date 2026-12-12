import json
import os
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.art import Art
from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.voice_clone import ElevenLabs, VoiceCloneError, find_keys

from conftest import FakeEmbedder, FakeLLM, FakeReranker

ROSTER = """
[[character]]
name = "Arnok"
role = "main"

[[character]]
name = "Kael"
role = "main"
"""
# How each kind of file starts: enough for the site to believe it
PNG = b"\x89PNG\r\n\x1a\n" + b"new-arnok"
MP4 = b"\x00\x00\x00\x18ftypisom" + b"moving"
MP3 = b"ID3\x03\x00" + b"hail"
WAV = b"RIFF\x00\x00\x00\x00WAVE" + b"fmt "


class FakeVoices:
    """One ElevenLabs key's account as the tests need it: a voice per clone, what it says, and credits."""

    def __init__(self, label="ELEVEN_API_KEY_arnok", out=False):
        self.label, self.fingerprint, self.out = label, f"fp-{label}", out
        self.made, self.said, self.forgot, self.samples = [], [], [], []

    def clone(self, name, samples, clean=False, notes=None):
        self._credits()
        self.made.append((name, [p.read_bytes() for p in samples], clean))
        return {"voice_id": f"{self.label}-v{len(self.made)}", "requires_verification": False}

    def say(self, voice_id, text, sample=None, moods=None):
        self._credits()
        self.said.append((voice_id, text))
        if moods:       # as this PC does it (per_line): each [mood] from the sample that suits it
            sample = [moods(m) for m in re.findall(r"\[([^\]]+)\]", text)]
        self.samples.append(sample)
        return b"ID3" + text.encode()

    def forget(self, voice_id):
        self.forgot.append(voice_id)

    def _credits(self):
        if self.out:
            raise VoiceCloneError("the key is out of ElevenLabs credits: 3 credits remaining", account=True)


@pytest.fixture
def engine(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "party.toml").write_text(ROSTER, encoding="utf-8")
    arnok = archive.root / "assets" / "Arnok"
    arnok.mkdir(parents=True)
    for name, data in [("portrait.png", b"face"), ("full.jpeg", b"still"), ("voice.mp3", b"hail")]:
        (arnok / name).write_bytes(data)
    save_users(archive.root / "config" / "users.toml",
               [User("Abdo", "member", hash_password("a-long-password"), "arnok"),
                User("Seif", "member", hash_password("a-long-password"), "kael"),
                User("Rica", "dm", hash_password("a-long-password")),
                User("Ahmed", "admin", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


def client(engine, name, *accounts):
    # Never the real .env's keys: no clone at all, or the fake ones
    c = TestClient(create_app(engine, warm_up=False, voice_maker=lambda names: list(accounts)))
    c.post("/login", data={"name": name, "password": "a-long-password"})
    return c


def arnok(c):
    return next(ch for ch in c.get("/api/party").json()["characters"] if ch["id"] == "arnok")


def test_a_player_changes_their_characters_picture_and_can_go_back(engine):
    abdo, seif, rica = (client(engine, n) for n in ("Abdo", "Seif", "Rica"))
    assert abdo.get("/api/party/arnok").json()["can_change_art"]
    assert not seif.get("/api/party/arnok").json()["can_change_art"]
    assert seif.get("/api/art/arnok").status_code == 403                   # not his character
    page = abdo.get("/api/art/arnok").json()
    assert page["pictures"] == [] and page["picture"] == "" and page["name"] == "Arnok"
    assert abdo.get(page["original"]["picture"]).content == b"still"        # assets/ is left as it is

    page = abdo.post("/api/art/arnok/pictures", files={"file": ("me.png", PNG, "image/png")}).json()
    new = page["pictures"][0]
    assert page["added"] == [new["id"]] == [page["picture"]] and new["by"] == "Abdo" and new["name"] == "me.png"
    assert seif.get(arnok(seif)["picture"]).content == PNG                  # everyone sees it at once
    assert arnok(seif)["picture_still"] is None

    # A renamed file, and one that isn't a picture
    r = abdo.post("/api/art/arnok/pictures", files={"file": ("fake.png", b"<html>", "image/png")})
    assert r.status_code == 422 and "isn't really a PNG file" in r.json()["detail"]
    assert abdo.post("/api/art/arnok/pictures", files={"file": ("notes.txt", b"hi", "text/plain")}).status_code == 422

    # A video moves on the page, with nothing still beside it
    page = abdo.post("/api/art/arnok/pictures", files={"file": ("me.mp4", MP4, "video/mp4")}).json()
    assert arnok(abdo)["picture_video"] and arnok(abdo)["picture_still"] is None
    assert [p["name"] for p in page["pictures"]] == ["me.mp4", "me.png"] and page["pictures"][0]["video"]
    assert abdo.get(page["pictures"][1]["url"]).content == PNG

    # The one in use stays; an earlier one is put aside, and comes back
    assert abdo.delete(f"/api/art/arnok/items/{page['picture']}").status_code == 422
    page = abdo.delete(f"/api/art/arnok/items/{new['id']}").json()
    assert [p["name"] for p in page["pictures"]] == ["me.mp4"] and page["deleted"][0]["deleted_by"] == "Abdo"
    page = abdo.post(f"/api/art/arnok/items/{new['id']}/restore").json()
    assert len(page["pictures"]) == 2 and page["deleted"] == []

    # Back to the original; the DM can change it too, Seif can't
    abdo.put("/api/art/arnok", json={"picture": ""})
    assert abdo.get(arnok(abdo)["picture"]).content == b"still"
    rica.put("/api/art/arnok", json={"picture": new["id"]})
    assert abdo.get(arnok(abdo)["picture"]).content == PNG
    assert seif.put("/api/art/arnok", json={"picture": ""}).status_code == 403
    assert abdo.get("/api/art/arnok/items/a-nothing").status_code == 404
    assert abdo.get("/api/art/arnok/original/voice").content == b"hail"


def test_voice_samples_and_the_greeting(engine):
    abdo = client(engine, "Abdo")
    greeting = lambda: abdo.get(abdo.get("/api/welcome").json()["welcome"]["voice"]).content   # noqa: E731
    assert greeting() == b"hail"                                            # assets/Arnok/voice.mp3

    page = abdo.post("/api/art/arnok/voices", files=[("files", ("one.wav", WAV, "audio/wav")),
                                                     ("files", ("two.mp3", MP3, "audio/mpeg")),
                                                     ("files", ("bad.mp3", b"nope", "audio/mpeg"))]).json()
    assert [s["name"] for s in page["samples"]] == ["two.mp3", "one.wav"] and list(page["rejected"]) == ["bad.mp3"]
    assert page["voice"] == "" and greeting() == b"hail"                    # samples alone don't change the greeting

    page = abdo.post("/api/art/arnok/voices", files=[("files", ("hello.mp3", MP3 + b"!", "audio/mpeg"))],
                     data={"greet": "true"}).json()
    assert [page["voice"]] == page["added"] and greeting() == MP3 + b"!"

    one = page["samples"][-1]
    page = abdo.put(f"/api/art/arnok/items/{one['id']}", json={"text": "  Hail, travellers!  "}).json()
    assert page["samples"][-1]["text"] == "Hail, travellers!"
    picture = abdo.post("/api/art/arnok/pictures", files={"file": ("me.png", PNG, "image/png")}).json()["added"][0]
    assert abdo.put("/api/art/arnok", json={"voice": picture}).status_code == 422          # a picture can't greet
    abdo.put("/api/art/arnok", json={"voice": ""})
    assert greeting() == b"hail"


def test_the_voice_clone_says_what_they_type(engine):
    voices = FakeVoices()
    abdo, without = client(engine, "Abdo", voices), client(engine, "Abdo")
    assert without.get("/api/art/arnok").json()["keys"] == []
    r = without.post("/api/art/arnok/clone")
    assert r.status_code == 422 and "ELEVEN_API_KEY_arnok" in r.json()["detail"]

    page = abdo.get("/api/art/arnok").json()
    assert page["keys"] == ["ELEVEN_API_KEY_arnok"] and page["clone"] is None and page["clone_key"] == "ELEVEN_API_KEY_arnok"
    assert abdo.post("/api/art/arnok/clone").status_code == 422             # no samples yet
    assert abdo.post("/api/art/arnok/say", json={"text": "Hi"}).status_code == 422   # no voice yet

    abdo.post("/api/art/arnok/voices", files=[("files", ("one.wav", WAV, "audio/wav")),
                                              ("files", ("two.mp3", MP3, "audio/mpeg"))])
    page = abdo.post("/api/art/arnok/clone", json={"clean": True}).json()
    assert voices.made == [("The party · Arnok", [WAV, MP3], True)]
    assert page["clone"]["samples"] == 2 and page["clone"]["by"] == "Abdo" and not page["clone"]["stale"]
    assert page["clone"]["key"] == "ELEVEN_API_KEY_arnok" and "voices" not in page["clone"] and page["switched"] == ""

    page = abdo.post("/api/art/arnok/say", json={"text": "  Roll for initiative.  "}).json()
    said = page["phrases"][0]
    assert voices.said == [("ELEVEN_API_KEY_arnok-v1", "Roll for initiative.")] and said["text"] == "Roll for initiative."
    assert said["key"] == "ELEVEN_API_KEY_arnok"
    assert page["said"] == said["id"] and abdo.get(said["url"]).content == b"ID3Roll for initiative."
    abdo.put("/api/art/arnok", json={"voice": said["id"]})                  # it can greet them
    assert abdo.get(abdo.get("/api/welcome").json()["welcome"]["voice"]).content == b"ID3Roll for initiative."
    assert abdo.put(f"/api/art/arnok/items/{said['id']}", json={"text": "other"}).status_code == 422
    assert abdo.post("/api/art/arnok/say", json={"text": "x" * 501}).status_code == 422
    assert abdo.post("/api/art/arnok/say", json={"text": "  "}).status_code == 422

    # A new sample: the voice is behind until it's made again, and the old one is let go
    abdo.post("/api/art/arnok/voices", files=[("files", ("three.mp3", MP3 + b"3", "audio/mpeg"))])
    assert abdo.get("/api/art/arnok").json()["clone"]["stale"]
    page = abdo.post("/api/art/arnok/clone").json()
    assert voices.forgot == ["ELEVEN_API_KEY_arnok-v1"] and page["clone"]["samples"] == 3 and not page["clone"]["stale"]

    # A refusal that isn't about the account (credits, plan, key) stops there: the next key would say the same
    class Refusing(FakeVoices):
        def say(self, voice_id, text, sample=None):
            raise VoiceCloneError("ElevenLabs said no (400): the text is too long")

    spare = FakeVoices("ELEVEN_API_KEY")
    r = client(engine, "Abdo", Refusing(), spare).post("/api/art/arnok/say", json={"text": "Hi"})
    assert r.status_code == 422 and r.json()["detail"] == "ElevenLabs said no (400): the text is too long."
    assert spare.made == spare.said == []


def test_a_key_out_of_credits_hands_over_to_the_next(engine):
    own, shared = FakeVoices("ELEVEN_API_KEY_arnok"), FakeVoices("ELEVEN_API_KEY")
    abdo = client(engine, "Abdo", own, shared)
    abdo.post("/api/art/arnok/voices", files=[("files", ("one.wav", WAV, "audio/wav"))])
    page = abdo.post("/api/art/arnok/clone").json()
    assert page["keys"] == ["ELEVEN_API_KEY_arnok", "ELEVEN_API_KEY"] and page["clone"]["key"] == "ELEVEN_API_KEY_arnok"
    assert shared.made == []                                 # only the account that made it knows the voice, for now

    # Their own key runs out: the next account learns the voice from the same samples, then says it
    own.out = True
    abdo.post("/api/art/arnok/voices", files=[("files", ("two.mp3", MP3, "audio/mpeg"))])   # not in the voice yet
    page = abdo.post("/api/art/arnok/say", json={"text": "Hold the line."}).json()
    assert shared.made == [("The party · Arnok", [WAV], False)]
    assert shared.said == [("ELEVEN_API_KEY-v1", "Hold the line.")] and page["phrases"][0]["key"] == "ELEVEN_API_KEY"
    assert page["switched"] == ("ELEVEN_API_KEY_arnok: the key is out of ElevenLabs credits: 3 credits remaining. "
                                "So ELEVEN_API_KEY did it.")
    abdo.post("/api/art/arnok/say", json={"text": "Again."})
    assert len(shared.made) == 1 and len(shared.said) == 2      # it learned the voice once

    # Made again: the first key with credits makes it, and every account lets the old one go
    page = abdo.post("/api/art/arnok/clone").json()
    assert page["clone"]["key"] == "ELEVEN_API_KEY" and page["clone"]["samples"] == 2 and page["switched"]
    assert own.forgot == ["ELEVEN_API_KEY_arnok-v1"] and shared.forgot == ["ELEVEN_API_KEY-v1"]

    # Every key out: the page says why
    shared.out = True
    r = abdo.post("/api/art/arnok/say", json={"text": "Hi"})
    assert r.status_code == 422
    assert r.json()["detail"].startswith("None of them could do it. ELEVEN_API_KEY_arnok: the key is out of")


def test_a_voice_made_before_keys_took_turns(tmp_path):
    # A clone kept as one voice_id lives in the first key's account; another account learns it when it must
    art = Art(tmp_path)
    sample = art.add("kael", "sample", "one.wav", WAV, "Seif")
    data = json.loads((tmp_path / "kael" / "art.json").read_text(encoding="utf-8"))
    data["clone"] = {"voice_id": "old", "samples": [sample["id"]], "made": "2026-11-01 10:00:00", "by": "Seif", "verify": False}
    (tmp_path / "kael" / "art.json").write_text(json.dumps(data), encoding="utf-8")
    assert art.view("kael")["clone"]["key"] == ""

    own, shared = FakeVoices("ELEVEN_API_KEY_kael"), FakeVoices("ELEVEN_API_KEY")
    art.say("kael", [own, shared], "Still mine.", "Seif", "VAKT · Kael")
    assert own.said == [("old", "Still mine.")] and shared.made == []
    own.out = True
    phrase, skipped = art.say("kael", [own, shared], "Now theirs.", "Seif", "VAKT · Kael")
    assert phrase["key"] == "ELEVEN_API_KEY" and len(skipped) == 1 and shared.made[0][1] == [WAV]
    clone = json.loads((tmp_path / "kael" / "art.json").read_text(encoding="utf-8"))["clone"]
    assert "voice_id" not in clone and clone["voices"] == {"fp-ELEVEN_API_KEY_kael": "old", "fp-ELEVEN_API_KEY": "ELEVEN_API_KEY-v1"}


def test_a_line_is_said_from_the_sample_in_its_mood(tmp_path):
    art = Art(tmp_path)
    usual = art.add("kael", "sample", "usual.wav", WAV, "Seif", text="Hail")
    angry = art.add("kael", "sample", "angry.wav", WAV, "Seif", text="Get out")
    cold = art.add("kael", "sample", "cold.wav", WAV, "Seif", text="[Brief pause] Leave.")
    unsaid = art.add("kael", "sample", "unsaid.wav", WAV, "Seif")
    art.describe("kael", angry["id"], mood="  Angry ")
    art.describe("kael", cold["id"], mood="cold, dry")
    art.describe("kael", unsaid["id"], mood="angry")                       # no words: this PC can't say from it
    assert art.describe("kael", angry["id"], text="Get out now")["mood"] == "Angry"     # one change leaves the other
    assert "mood" not in art.describe("kael", unsaid["id"], mood=" ")
    art.describe("kael", unsaid["id"], mood="angry")
    voices = FakeVoices("ELEVEN_API_KEY_kael")
    art.make_clone("kael", [voices], "VAKT · Kael", "Seif")

    def heard(text, **kwargs):
        art.say("kael", [voices], text, "Seif", "VAKT · Kael", **kwargs)
        return voices.samples[-1] and voices.samples[-1]["name"]

    assert heard("[Quiet anger, restrained frustration, firm voice] Never.") == "angry.wav"
    assert voices.samples[-1] == {"path": str(tmp_path / "kael" / angry["file"]), "text": "Get out now",
                                  "name": "angry.wav", "clean": False}
    assert heard("[Brief pause, colder] Go.") == "cold.wav"
    assert heard("[laughs] Fine.") is None and heard("No mood at all.") is None    # the voice's usual sample
    assert heard("[angry] Sleep.", sample=usual["id"]) == "usual.wav"              # chosen by hand
    picture = art.add("kael", "picture", "me.png", PNG, "Seif")
    with pytest.raises(ValueError, match="isn't a voice sample"):
        art.say("kael", [voices], "Hi", "Seif", "VAKT · Kael", sample=picture["id"])

    # The same word beats a word for the same mood; between equals, the newest
    furious = art.add("kael", "sample", "furious.wav", WAV, "Seif", text="Out!")
    art.describe("kael", furious["id"], mood="furious")
    assert heard("[angry] Out.") == "angry.wav" and heard("[rage] Out.") == "furious.wav"

    # ElevenLabs says it from the voice it learned, so the phrase doesn't claim a mood; this PC's does
    assert "like" not in art.view("kael")["phrases"][0]
    voices.per_line = True
    assert art.say("kael", [voices], "[angry] Out.", "Seif", "VAKT · Kael")[0]["like"] == "Angry"

    # The voice reads the names as they sound; the phrase keeps them as written
    phrase, _ = art.say("kael", [voices], "Valthoraak waits.", "Seif", "VAKT · Kael", spoken="Val thor awk waits.")
    assert voices.said[-1][1] == "Val thor awk waits." and phrase["text"] == "Valthoraak waits."


def test_the_dm_changes_their_own(engine):
    rica, abdo, ahmed = (client(engine, n) for n in ("Rica", "Abdo", "Ahmed"))
    assert abdo.get("/api/art/dm").status_code == 403
    assert ahmed.get("/api/art/dm").status_code == 200
    page = rica.post("/api/art/dm/pictures", files={"file": ("screen.png", PNG, "image/png")}).json()
    assert page["name"] == "Dungeon Master" and page["original"] == {"picture": None, "voice": None}
    assert rica.get(rica.get("/api/status").json()["dm"]["picture_still"]).content == PNG
    rica.post("/api/art/dm/voices", files=[("files", ("table.mp3", MP3, "audio/mpeg"))], data={"greet": "true"})
    welcome = rica.get("/api/welcome").json()["welcome"]
    assert welcome["name"] == "Dungeon Master" and rica.get(welcome["voice"]).content == MP3


def test_which_elevenlabs_keys_and_in_what_order(tmp_path, monkeypatch):
    for var in list(os.environ):
        if var.upper().startswith(("ELEVEN_API_KEY", "ELEVENLABS_API_KEY")):
            monkeypatch.delenv(var)
    env = tmp_path / ".env"
    env.write_text("GEMINI_API=g\nELEVEN_API_KEY_vaelor=v-key\nEleven_API_KEY_kael=k-key\nELEVEN_API_KEY_kael_2=k2-key\n"
                   "ELEVEN_API_KEY_Ronald_Raddish=r-key\nELEVEN_API_KEY_2=shared-2\nELEVEN_API_KEY=shared\n", encoding="utf-8")
    names = lambda *n: [label for label, _ in find_keys(list(n), env)]       # noqa: E731
    # Their own first, then everyone's, then the other characters' own
    assert names("kael", "Kael") == ["Eleven_API_KEY_kael", "ELEVEN_API_KEY_kael_2", "ELEVEN_API_KEY", "ELEVEN_API_KEY_2",
                                     "ELEVEN_API_KEY_Ronald_Raddish", "ELEVEN_API_KEY_vaelor"]
    assert names("ronald-raddish", "Ronald Raddish")[0] == "ELEVEN_API_KEY_Ronald_Raddish"
    assert dict(find_keys(["vaelor"], env))["ELEVEN_API_KEY_vaelor"] == "v-key"
    assert names("dm")[:2] == ["ELEVEN_API_KEY", "ELEVEN_API_KEY_2"]          # no key of their own
    monkeypatch.setenv("ELEVENLABS_API_KEY_dm", "dm-env")
    assert names("dm")[0].upper() == "ELEVENLABS_API_KEY_DM"
    monkeypatch.delenv("ELEVENLABS_API_KEY_dm")
    env.write_text("ELEVEN_API_KEY_kael=same\nELEVEN_API_KEY=same\n", encoding="utf-8")
    assert find_keys(["kael"], env) == [("ELEVEN_API_KEY_kael", "same")]       # the same key is tried once
    env.write_text("GEMINI_API=g\n", encoding="utf-8")
    assert find_keys(["kael"], env) == []


def test_what_is_sent_to_elevenlabs(tmp_path):
    seen = []

    def answer(request):
        seen.append(request)
        if request.url.path == "/v1/voices/add":
            return httpx.Response(200, json={"voice_id": "abc", "requires_verification": False})
        if request.url.path.startswith("/v1/text-to-speech/"):
            return httpx.Response(200, content=b"ID3mp3")
        return httpx.Response(500, json={"detail": {"status": "error", "message": "boom"}})

    sample = tmp_path / "one.wav"
    sample.write_bytes(WAV)
    eleven = ElevenLabs("test-key", "eleven_v3", transport=httpx.MockTransport(answer))
    assert eleven.clone("VAKT · Vaelor", [sample], clean=True) == {"voice_id": "abc", "requires_verification": False}
    add = seen[0]
    body = add.read()
    assert add.method == "POST" and add.headers["xi-api-key"] == "test-key"
    assert b'name="files"; filename="one.wav"' in body and WAV in body and b'name="remove_background_noise"' in body
    assert eleven.say("abc", "مرحبا") == b"ID3mp3"
    assert seen[1].url.path == "/v1/text-to-speech/abc" and seen[1].url.params["output_format"] == "mp3_44100_128"
    assert json.loads(seen[1].read()) == {"text": "مرحبا", "model_id": "eleven_v3"}
    eleven.forget("abc")                                                    # a failure here isn't an error
    assert seen[2].method == "DELETE" and seen[2].url.path == "/v1/voices/abc"

    older = ElevenLabs("test-key", "eleven_multilingual_v2", transport=httpx.MockTransport(answer))
    older.say("abc", "[Calm, amused] You talk too much...\n[pause] for such a creature")
    assert json.loads(seen[-1].read())["text"] == "You talk too much... for such a creature"   # not read out

    refusing = ElevenLabs("bad-key", transport=httpx.MockTransport(lambda r: httpx.Response(
        401, json={"detail": {"status": "invalid_api_key", "message": "Invalid API key"}})))
    with pytest.raises(VoiceCloneError, match="ElevenLabs refused the key: Invalid API key"):
        refusing.say("abc", "hi")

    # Out of credits is about the account (the next key may do it); a text it won't take isn't
    spent = ElevenLabs("spent-key", transport=httpx.MockTransport(lambda r: httpx.Response(
        401, json={"detail": {"status": "quota_exceeded", "message": "This request exceeds your quota of 10000."}})))
    with pytest.raises(VoiceCloneError, match="out of ElevenLabs credits: This request exceeds") as caught:
        spent.say("abc", "hi")
    assert caught.value.account and spent.fingerprint != eleven.fingerprint and "spent-key" not in spent.fingerprint
    wrong = ElevenLabs("test-key", transport=httpx.MockTransport(lambda r: httpx.Response(
        400, json={"detail": {"status": "text_too_long", "message": "Too long"}})))
    with pytest.raises(VoiceCloneError) as caught:
        wrong.say("abc", "hi")
    assert not caught.value.account
    # A free plan can't clone: a 400, but about the account, so the next key may
    free = ElevenLabs("free-key", transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"detail": {
        "status": "can_not_use_instant_voice_cloning",
        "message": "Your subscription does not include instant voice cloning. Please upgrade your plan."}})))
    with pytest.raises(VoiceCloneError, match="plan doesn't include it: Your subscription does not") as caught:
        free.clone("VAKT · Kael", [sample])
    assert caught.value.account


def test_a_player_puts_up_lines_for_pages_and_hears_only_their_own(engine):
    voice = FakeVoices("this-pc")
    abdo, seif, rica = client(engine, "Abdo", voice), client(engine, "Seif", voice), client(engine, "Rica", voice)
    assert seif.post("/api/art/arnok/lines", data={"page": "npcs"},
                     files=[("files", ("hi.mp3", MP3, "audio/mpeg"))]).status_code == 403   # not Seif's character
    assert abdo.post("/api/art/arnok/lines", data={"page": "the-moon"},
                     files=[("files", ("hi.mp3", MP3, "audio/mpeg"))]).status_code == 422
    page = abdo.post("/api/art/arnok/lines", data={"page": "npcs"},
                     files=[("files", ("one.mp3", MP3 + b"1", "audio/mpeg")), ("files", ("two.mp3", MP3 + b"2", "audio/mpeg"))]).json()
    one, two = page["added"]
    assert [l["page"] for l in page["lines"]] == ["npcs", "npcs"] and page["pages"]["npcs"] == "NPCs"

    # their clone says one, kept as a line rather than a phrase
    abdo.post("/api/art/arnok/voices", files=[("files", ("s.mp3", MP3, "audio/mpeg"))])
    assert abdo.post("/api/art/arnok/clone").status_code == 200
    page = abdo.post("/api/art/arnok/lines", data={"page": "home", "text": "Back again?"}).json()
    assert page["lines"][0]["text"] == "Back again?" and page["phrases"] == []

    seen = {abdo.get("/api/lines/npcs", params={"last": one}).json()["line"]["id"] for _ in range(10)}
    assert seen == {two}                                                    # never the same twice running
    line = abdo.get("/api/lines/npcs").json()["line"]
    assert abdo.get(line["url"]).content.startswith(b"ID3")
    assert seif.get("/api/lines/npcs").json()["line"] is None               # Kael has none; Arnok's aren't Seif's
    assert seif.get(line["url"]).status_code == 404

    abdo.put(f"/api/art/arnok/lines/{two}", json={"on": False})
    assert {abdo.get("/api/lines/npcs").json()["line"]["id"] for _ in range(10)} == {one}
    abdo.delete(f"/api/art/arnok/items/{one}")
    assert abdo.get("/api/lines/npcs").json()["line"] is None                # off and deleted: nothing to say
    assert rica.get("/api/lines/comics").json()["line"] is None


def test_on_another_characters_page_they_speak_and_that_character_answers(engine):
    abdo, seif, rica = client(engine, "Abdo"), client(engine, "Seif"), client(engine, "Rica")
    add = lambda c, who, page, data: c.post(f"/api/art/{who}/lines", data={"page": page},  # noqa: E731
                                            files=[("files", ("l.mp3", MP3 + data, "audio/mpeg"))]).json()

    pages = abdo.get("/api/art/arnok").json()["pages"]
    assert pages["connections"] == "Connections" and pages["mine"] == "Their own page"       # every page of the site
    assert pages["to:kael"] == "Opening Kael's page" and "to:arnok" not in pages
    assert pages["from:kael"] == "Answering Kael" and pages["from:dm"] == "Answering the DM" and "from:anyone" in pages
    dm_pages = rica.get("/api/art/dm").json()["pages"]
    assert "to:arnok" in dm_pages and not any(k.startswith("from:") for k in dm_pages) and "mine" not in dm_pages
    assert abdo.post("/api/art/arnok/lines", data={"page": "to:arnok"},
                     files=[("files", ("l.mp3", MP3, "audio/mpeg"))]).status_code == 422       # not to themselves

    hey = add(abdo, "arnok", "to:kael", b"hey")["added"][0]
    assert abdo.get("/api/lines/to:kael").json()["answer"] is None                           # Kael has nothing to say back yet
    assert seif.get("/api/art/kael").json()["talk"] == {"to_me": ["arnok"], "answer_me": []}  # Arnok waits for an answer
    assert abdo.get("/api/art/arnok").json()["talk"] == {"to_me": [], "answer_me": []}
    back = add(seif, "kael", "from:arnok", b"back")["added"][0]
    assert abdo.get("/api/art/arnok").json()["talk"]["answer_me"] == ["kael"]
    anyone = add(seif, "kael", "from:anyone", b"anyone")["added"][0]

    said = abdo.get("/api/lines/to:kael").json()
    assert said["line"]["id"] == hey and said["answer"]["id"] == back and said["answer"]["by"] == "kael"
    assert abdo.get(said["answer"]["url"]).content == MP3 + b"back"                         # Arnok's player hears Kael answer
    assert seif.get(said["answer"]["url"]).status_code == 404                                # it's for whoever came
    assert rica.get(said["answer"]["url"]).status_code == 404                                # the DM gets "anyone"'s
    assert abdo.get(f"/api/lines/answer/kael/{hey}").status_code == 404                      # nothing else of Kael's... or Arnok's
    seif.put(f"/api/art/kael/lines/{back}", json={"on": False})
    assert abdo.get("/api/lines/to:kael").json()["answer"]["id"] == anyone                   # then the answer for anyone

    add(rica, "dm", "to:kael", b"dm")
    said = rica.get("/api/lines/to:kael").json()
    assert said["answer"]["id"] == anyone and rica.get(said["answer"]["url"]).content == MP3 + b"anyone"
    assert seif.get("/api/lines/to:kael").json()["line"] is None                             # his own page is "mine"
    add(seif, "kael", "mine", b"mine")
    assert seif.get("/api/lines/mine").json()["line"] and seif.get("/api/lines/mine").json()["answer"] is None

    # The Voices page's conversations: everyone reads and hears every square ("Hear every conversation")
    square = lambda c, by, on: next((x for x in c.get("/api/conversations").json()["cells"]   # noqa: E731
                                     if (x["by"], x["on"]) == (by, on)), None)
    every = {("arnok", "kael"), ("kael", "arnok"), ("dm", "arnok"), ("dm", "kael")}
    assert {(c["by"], c["on"]) for c in seif.get("/api/conversations").json()["cells"]} == every
    theirs = square(seif, "arnok", "kael")       # Arnok's line on Kael's page, heard by Kael's player too
    assert theirs["says"][0]["url"].startswith("/api/conversations/arnok/") and seif.get(theirs["says"][0]["url"]).content == MP3 + b"hey"
    dm_line = square(abdo, "dm", "kael")["says"][0]   # neither side Abdo's: heard all the same
    assert abdo.get(dm_line["url"]).content == MP3 + b"dm"
    assert abdo.get(f"/api/conversations/kael/{back}").status_code == 404     # switched off: not in the conversations
    hello = add(abdo, "arnok", "home", b"home")["added"][0]                  # said as he opens Home
    assert seif.get(f"/api/conversations/arnok/{hello}").status_code == 404   # nor anything that isn't
    assert seif.get("/api/conversations/nobody/x").status_code == 404

    # with it off, a player only their own character's
    ahmed = client(engine, "Ahmed")
    assert ahmed.put("/api/privileges", json={"role": "member", "privilege": "conversations", "on": False}).status_code == 200
    abdo, seif = client(engine, "Abdo"), client(engine, "Seif")
    assert seif.get(theirs["says"][0]["url"]).status_code == 403
    grid = rica.get("/api/conversations").json()
    assert {(c["by"], c["on"]) for c in grid["cells"]} == {("arnok", "kael"), ("kael", "arnok"), ("dm", "arnok"), ("dm", "kael")}
    assert grid["people"][-1] == {"id": "dm", "name": "the DM"} and set(grid["may"]) == {"arnok", "kael", "dm"}
    assert {(c["by"], c["on"]) for c in abdo.get("/api/conversations").json()["cells"]} == {
        ("arnok", "kael"), ("kael", "arnok"), ("dm", "arnok")}
    mine = square(abdo, "arnok", "kael")         # what Arnok says on Kael's page, and Kael's answer for anyone
    assert [x["id"] for x in mine["says"]] == [hey] and mine["anyone"]
    assert abdo.get(mine["says"][0]["url"]).content == MP3 + b"hey"
    assert [x["id"] for x in mine["answers"]] == [anyone] and abdo.get(mine["answers"][0]["url"]).content == MP3 + b"anyone"
    theirs = square(seif, "arnok", "kael")       # Kael's player: that Arnok says something there, not what
    assert theirs["says"] == [{"id": hey}] and theirs["answers"][0]["url"].startswith("/api/art/kael/items/")
    assert square(seif, "dm", "kael")["says"][0].keys() == {"id"} and square(seif, "dm", "arnok") is None
    assert square(abdo, "kael", "arnok") == {"by": "kael", "on": "arnok", "anyone": False, "says": [], "answers": []}
    seif.put(f"/api/art/kael/lines/{back}", json={"on": True})
    assert [x["id"] for x in square(abdo, "arnok", "kael")["answers"]] == [back] and not square(abdo, "arnok", "kael")["anyone"]
