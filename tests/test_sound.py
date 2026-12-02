"""Sound settings, and the chat's answers read aloud with the player's own ElevenLabs key."""

import pytest
from fastapi.testclient import TestClient

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.listen import FIRST_PART, PART, parts, speakable
from craig_transcriber.server.voice_clone import VoiceCloneError, key_owner, owns

from conftest import FakeEmbedder, FakeLLM, FakeReranker

ROSTER = """
[[character]]
name = "Arnok"
role = "main"

[[character]]
name = "Kael"
role = "main"
"""
MP3 = b"ID3\x03\x00" + b"hail"


class FakeAccount:
    """One ElevenLabs key's account: ready-made voices, clones, what it read, and credits."""

    def __init__(self, label, out=False):
        self.label, self.fingerprint, self.out = label, f"fp-{label}", out
        self.said, self.made, self.asked_voices = [], [], 0

    def voices(self):
        self.asked_voices += 1
        return [{"id": "aria01", "name": "Aria", "about": "female, calm", "preview": "https://example.com/aria.mp3"},
                {"id": "brian02", "name": "Brian", "about": "male, deep", "preview": None}]

    def clone(self, name, samples, clean=False, notes=None):
        self._credits()
        self.made.append(name)
        return {"voice_id": f"{self.label}-clone", "requires_verification": False}

    def say(self, voice_id, text, sample=None):
        self._credits()
        self.said.append((voice_id, text))
        return b"ID3" + text.encode()

    def forget(self, voice_id):
        pass

    def _credits(self):
        if self.out:
            raise VoiceCloneError("the key is out of ElevenLabs credits: 3 credits remaining", account=True)


@pytest.fixture
def engine(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    (archive.root / "config" / "party.toml").write_text(ROSTER, encoding="utf-8")
    save_users(archive.root / "config" / "users.toml",
               [User("Abdo", "member", hash_password("a-long-password"), "arnok"),
                User("Seif", "member", hash_password("a-long-password"), "kael"),
                User("Ahmed", "admin", hash_password("a-long-password"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    engine.reindex(progress=lambda _: None)
    return engine


def client(engine, name, *accounts):
    c = TestClient(create_app(engine, warm_up=False, voice_maker=lambda names: list(accounts)))
    c.post("/login", data={"name": name, "password": "a-long-password"})
    return c


def test_an_answer_as_it_is_read():
    answer = ("## What happened\n\n**Kael** went *north* [1, 2] and met [Big Jimmy](https://example.com/jimmy).\n"
              "He stayed the night [3]\n\n- Found the altar\n2. Rested\n> A quote\n\n```\ncode()\n```\nSee https://x.y")
    assert speakable(answer) == ("What happened.\nKael went north and met Big Jimmy. He stayed the night.\n"
                                 "Found the altar.\nRested.\nA quote.\nSee.")
    assert speakable("[1]\n\n**  **") == ""

    long = " ".join(f"Sentence number {i} is here." for i in range(300))
    cut = parts(long)
    assert len(cut[0]) <= FIRST_PART and all(len(p) <= PART for p in cut) and len(cut) > 3
    assert " ".join(cut) == long                                  # cut between sentences, nothing lost
    assert parts("word " * 1000)[0] and all(len(p) <= PART for p in parts("word" * 3000))


def test_whose_key_it_is():
    assert key_owner("ELEVEN_API_KEY") == "" and key_owner("Eleven_API_KEY_kael_2") == "kael"
    assert key_owner("GEMINI_API") is None and owns("ELEVEN_API_KEY_vaelor", ["Seif", "vaelor"])
    assert not owns("ELEVEN_API_KEY", ["Seif"]) and not owns("ELEVEN_API_KEY_kael", ["arnok"])


def test_sound_settings_are_kept_for_each_player(engine):
    with client(engine, "Seif") as seif, client(engine, "Abdo") as abdo:
        assert seif.get("/api/status").json()["sound"] == {"volume": 100, "mute": False, "greeting": "voice",
                                                         "answers": True, "recaps": True, "lines": True, "voice": "", "voice_name": ""}
        r = seif.put("/api/sound", json={"volume": 40, "greeting": "full"}).json()
        assert r["settings"]["volume"] == 40 and r["settings"]["greeting"] == "full" and r["settings"]["answers"]
        assert abdo.get("/api/sound").json()["settings"]["volume"] == 100          # each their own
        assert seif.put("/api/sound", json={"greeting": "loud"}).status_code == 422
        assert seif.put("/api/sound", json={"volume": 300}).status_code == 422
        assert seif.get("/api/sound").json()["settings"]["greeting"] == "full"     # nothing changed by those
        # signing in brings them, so the sign-in page greets them as they chose
        r = TestClient(create_app(engine, warm_up=False)).post(
            "/login", data={"name": "seif", "password": "a-long-password"}, headers={"Accept": "application/json"})
        assert r.json()["sound"]["greeting"] == "full"
        # back to the defaults: nothing kept for them
        seif.put("/api/sound", json={"volume": 100, "greeting": "voice"})
        assert "seif" not in (engine.config.root / "data" / "sound.json").read_text(encoding="utf-8")


def test_answers_are_read_with_their_own_key_alone(engine):
    kael, everyone = FakeAccount("ELEVEN_API_KEY_kael"), FakeAccount("ELEVEN_API_KEY")
    answer = "**Kael** went north [1].\n\n- He found the altar."
    with client(engine, "Seif", kael, everyone) as seif, client(engine, "Abdo", kael, everyone) as abdo:
        # Abdo plays Arnok, who has no key: the shared one never reads for him
        assert abdo.get("/api/status").json()["listen"] is False
        r = abdo.post("/api/listen", json={"text": answer})
        assert r.status_code == 422 and "ELEVEN_API_KEY_arnok" in r.json()["detail"]

        assert seif.get("/api/status").json()["listen"] is True
        info = seif.get("/api/sound").json()["listen"]
        assert info["can"] and info["keys"] == ["ELEVEN_API_KEY_kael"]
        assert info["own"]["name"] == "Kael" and not info["own"]["made"] and info["own"]["art"] == "#art/kael"
        assert [v["name"] for v in seif.get("/api/sound/voices").json()["voices"]] == ["Aria", "Brian"]

        # nothing chosen: the account's first ready-made voice; the first part is read when asked for
        job = seif.post("/api/listen", json={"text": answer}).json()
        assert job["parts"] == 1 and job["voice"] == "Aria" and job["characters"] > 0
        audio = seif.get(f"/api/listen/{job['id']}/0")
        assert audio.headers["content-type"] == "audio/mpeg"
        assert kael.said == [("aria01", "Kael went north. He found the altar.")] and everyone.said == []
        assert audio.content == b"ID3Kael went north. He found the altar."
        # heard again: nothing more read, nothing more spent
        again = seif.post("/api/listen", json={"text": answer}).json()
        assert again["characters"] == 0 and seif.get(f"/api/listen/{again['id']}/0").content == audio.content
        assert len(kael.said) == 1
        # only theirs to hear; and no such part
        assert abdo.get(f"/api/listen/{job['id']}/0").status_code == 404
        assert seif.get(f"/api/listen/{job['id']}/5").status_code == 404

        # a ready-made voice of their choosing
        seif.put("/api/sound", json={"voice": "brian02", "voice_name": "Brian"})
        job = seif.post("/api/listen", json={"text": answer}).json()
        assert job["voice"] == "Brian"
        seif.get(f"/api/listen/{job['id']}/0")
        assert kael.said[-1][0] == "brian02"

        # their own voice: only once Kael's clone is made, which their own account then learns
        seif.put("/api/sound", json={"voice": "own"})
        r = seif.post("/api/listen", json={"text": answer})
        assert r.status_code == 422 and "isn't made yet" in r.json()["detail"]
        seif.post("/api/art/kael/voices", files=[("files", ("hi.mp3", MP3, "audio/mpeg"))])
        assert seif.post("/api/art/kael/clone").status_code == 200
        job = seif.post("/api/listen", json={"text": answer}).json()
        assert job["voice"] == "Kael"
        seif.get(f"/api/listen/{job['id']}/0")
        assert kael.said[-1] == ("ELEVEN_API_KEY_kael-clone", "Kael went north. He found the altar.")

        # muted: nothing is read
        seif.put("/api/sound", json={"mute": True})
        assert seif.post("/api/listen", json={"text": answer}).status_code == 409


def test_out_of_credits_and_switched_off(engine):
    tired = FakeAccount("ELEVEN_API_KEY_kael", out=True)
    with client(engine, "Seif", tired) as seif, client(engine, "Ahmed", tired) as admin:
        seif.put("/api/sound", json={"voice": "aria01", "voice_name": "Aria"})
        job = seif.post("/api/listen", json={"text": "Hello there."}).json()
        r = seif.get(f"/api/listen/{job['id']}/0")
        assert r.status_code == 422 and "out of ElevenLabs credits" in r.json()["detail"]
        # an admin can switch it off for a role
        admin.put("/api/privileges", json={"role": "member", "privilege": "listen", "on": False})
        assert seif.get("/api/status").json()["listen"] is False
        assert seif.post("/api/listen", json={"text": "Hello there."}).status_code == 403
