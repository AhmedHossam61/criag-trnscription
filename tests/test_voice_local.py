"""The voice on this PC: the worker as the site starts it, with stand-ins for torch and the model (no GPU, no download)."""
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import wave

import pytest

from craig_transcriber.server import voice_worker
from craig_transcriber.server.voice_clone import VoiceCloneError
from craig_transcriber.server.voice_local import LocalVoice, script

from test_art import client, engine  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="the voice on this PC needs ffmpeg")

# Found first on the worker's PYTHONPATH, so the real torch is never loaded
FAKE_TORCH = '''
float16, float32 = "float16", "float32"


class cuda:
    @staticmethod
    def is_available():
        return False
'''
FAKE_VOICETUT = '''
import json, os, time, wave

print("loading the model, chattily")      # on stdout, as libraries do: it mustn't reach the site as an answer


class VoiceTutTTS:
    sampling_rate = 24000

    @classmethod
    def from_pretrained(cls, model, device=None, dtype=None):
        return cls()

    def synthesize(self, text, ref_audio=None, ref_text=None, output=None, num_step=32, language=None):
        with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as calls:
            calls.write(json.dumps({"text": text, "ref_text": ref_text, "ref_audio": ref_audio, "steps": num_step,
                                    "language": language, "model": "VoiceTut"}) + "\\n")
        if text == "boom":
            raise RuntimeError("CUDA out of memory")
        if text == "slow":
            time.sleep(30)
        return [0.1] * 12000            # half a second
'''


def tone(path, seconds):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 8))) for i in range(int(16000 * seconds))))
    return path


def seconds(path):
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, check=True)
    return float(probe.stdout)


FAKE_OMNIVOICE = '''
import json, os


class OmniVoice:
    sampling_rate = 24000

    @classmethod
    def from_pretrained(cls, model, device_map=None, dtype=None):
        return cls()

    def generate(self, text, language=None, ref_audio=None, ref_text=None, num_step=32):
        with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as calls:
            calls.write(json.dumps({"text": text, "language": language, "ref_audio": ref_audio, "model": "OmniVoice"})
                        + "\\n")
        return [[0.1] * 12000]
'''
FAKE_CHATTERBOX = '''
import json, os


class ChatterboxTTS:
    sr = 24000

    @classmethod
    def from_pretrained(cls, device=None):
        return cls()

    def generate(self, text, audio_prompt_path=None):
        with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as calls:
            calls.write(json.dumps({"text": text, "ref_audio": audio_prompt_path, "model": "Chatterbox"}) + "\\n")
        return [[0.1] * 12000]
'''


@pytest.fixture
def fake(tmp_path):
    lib = tmp_path / "fake-lib"
    lib.mkdir()
    (lib / "torch.py").write_text(FAKE_TORCH, encoding="utf-8")
    (lib / "voicetut_tts.py").write_text(FAKE_VOICETUT, encoding="utf-8")
    (lib / "omnivoice.py").write_text(FAKE_OMNIVOICE, encoding="utf-8")
    (lib / "chatterbox").mkdir()
    (lib / "chatterbox" / "__init__.py").write_text("", encoding="utf-8")
    (lib / "chatterbox" / "tts.py").write_text(FAKE_CHATTERBOX, encoding="utf-8")
    calls = tmp_path / "calls.jsonl"
    return {"PYTHONPATH": str(lib), "FAKE_CALLS": str(calls)}, calls


def this_pc(tmp_path, env, **kwargs):
    return LocalVoice(sys.executable, "mohammedaly22/VoiceTut-TTS", tmp_path / "_local", env=env, **kwargs)


def test_this_pc_learns_from_one_sample_and_says_it(tmp_path, fake):
    env, calls = fake
    short, long_, unsaid = tone(tmp_path / "short.wav", 5), tone(tmp_path / "long.wav", 30), tone(tmp_path / "unsaid.wav", 4)
    pc = this_pc(tmp_path, env)
    try:
        with pytest.raises(VoiceCloneError, match="type in what one of them says") as caught:
            pc.clone("VAKT · Kael", [short], notes=[{"name": "short.wav", "text": " "}])
        assert caught.value.account                          # the next key may learn from the sound alone
        with pytest.raises(VoiceCloneError, match="type in what one of them says"):
            pc.clone("VAKT · Kael", [short], notes=[{"name": "short.wav", "text": "[Quiet anger, firm voice]"}])
        with pytest.raises(VoiceCloneError, match="long.wav is 30 s"):
            pc.clone("VAKT · Kael", [long_], notes=[{"name": "long.wav", "text": "a long one"}])

        # The newest with its words and the right length: not the long one, nor the one without words
        made = pc.clone("VAKT · Kael", [short, long_, unsaid], notes=[
            {"name": "short.wav", "text": "ده الصوت بتاعي"}, {"name": "long.wav", "text": "a long one"},
            {"name": "unsaid.wav", "text": ""}])
        assert made["note"] == "learned from short.wav (5 s)" and made["voice_id"].startswith("local-")
        assert pc._proc is None                              # nothing runs until something is said

        assert pc.say(made["voice_id"], "Hold the line")[:3] == b"ID3"
        call = json.loads(calls.read_text(encoding="utf-8").splitlines()[-1])
        assert call == {"text": "Hold the line", "ref_text": "ده الصوت بتاعي", "steps": 32, "language": "en", "model": "VoiceTut",
                        "ref_audio": str(tmp_path / "_local" / f"{made['voice_id']}.wav")}     # not read as Egyptian Arabic
        pc.say(made["voice_id"], "يلا يا Kael")
        assert json.loads(calls.read_text(encoding="utf-8").splitlines()[-1])["language"] == "arz"

        # Directions in a sample's words: only what's said is the model's to match
        tagged = pc.clone("VAKT · Kael", [short], notes=[{"name": "short.wav", "text": "[Quiet anger, firm voice]\nYou may threaten me."}])
        pc.say(tagged["voice_id"], "Hold")
        assert json.loads(calls.read_text(encoding="utf-8").splitlines()[-1])["ref_text"] == "You may threaten me."
        pc.forget(tagged["voice_id"])

        # Directions as ElevenLabs takes them: the mood isn't read out, and the pause is a silence
        mp3 = pc.say(made["voice_id"], "[Calm, slightly amused]\nYou talk too much...\n[Brief pause, dry]\nfor such a creature")
        said = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()[-2:]]
        assert [(c["text"], c["language"]) for c in said] == [("You talk too much...", "en"), ("for such a creature", "en")]
        (tmp_path / "said.mp3").write_bytes(mp3)
        assert 1.3 < seconds(tmp_path / "said.mp3") < 1.6                 # half a second each, 0.4 between
        with pytest.raises(VoiceCloneError, match="nothing to say"):
            pc.say(made["voice_id"], "[Calm, composed]")

        # A failure is the page's to tell, and the worker stays, with the model loaded
        worker = pc._proc
        with pytest.raises(VoiceCloneError, match="CUDA out of memory") as caught:
            pc.say(made["voice_id"], "boom")
        assert caught.value.account
        assert pc.say(made["voice_id"], "Again")[:3] == b"ID3" and pc._proc is worker
        assert sorted(p.suffix for p in (tmp_path / "_local").iterdir()) == [".json", ".log", ".wav"]

        pc.forget(made["voice_id"])
        with pytest.raises(VoiceCloneError, match="make it again"):
            pc.say(made["voice_id"], "Hi")
    finally:
        pc.stop()
    assert "loading the model, chattily" in (tmp_path / "_local" / "worker.log").read_text(encoding="utf-8")


def test_the_worker_lets_go_of_the_gpu_and_comes_back(tmp_path, fake):
    env, _ = fake
    pc = this_pc(tmp_path, env, idle=0.5)
    try:
        made = pc.clone("VAKT · Kael", [tone(tmp_path / "s.wav", 3)], notes=[{"name": "s.wav", "text": "words"}])
        pc.say(made["voice_id"], "one")
        worker = pc._proc
        deadline = time.time() + 15
        while worker.poll() is None and time.time() < deadline:
            time.sleep(0.1)
        assert worker.poll() == 0                            # it left by itself
        assert pc.say(made["voice_id"], "two")[:3] == b"ID3" and pc._proc is not worker
    finally:
        pc.stop()


def test_a_stuck_worker_is_stopped(tmp_path, fake):
    env, _ = fake
    pc = this_pc(tmp_path, env, timeout=2)
    made = pc.clone("VAKT · Kael", [tone(tmp_path / "s.wav", 3)], notes=[{"name": "s.wav", "text": "words"}])
    with pytest.raises(VoiceCloneError, match="took more than 2 seconds"):
        pc.say(made["voice_id"], "slow")
    assert pc._proc is None
    assert "most recent call first" in (tmp_path / "_local" / "worker.log").read_text(encoding="utf-8")   # where it was


def test_directions_become_what_the_model_can_do():
    assert script("[Calm, composed, slightly amused]\nYou talk too much...\n[Brief pause, dry and condescending]\n"
                  "for such a creature in my Fireball range.") == [
        ["You talk too much...", 0.4], ["for such a creature in my Fireball range.", 0.0]]
    assert script("Ha [laughs] fine [SIGHS]. [long pause] [pause] Go. [question-en]") == [
        ["Ha [laughter] fine [sigh].", 1.9], ["Go. [question-en]", 0.0]]   # its own sounds; pauses add up
    assert script("[pause] يلا بينا [beat] [whispering]") == [["يلا بينا", 0.0]]
    assert script("[Calm]") == [] and script("No tags at all") == [["No tags at all", 0.0]]

    # Each part with the mood it's in: a new mood ends a part, and lasts until the next
    line = "[Dry, condescending] Well, well... Thalion. [Brief pause, slightly amused] I trust you slept. [long pause] Good."
    assert script(line, moods=True) == [["Well, well... Thalion.", 0.4, "dry, condescending"],
                                        ["I trust you slept.", 1.2, "brief pause, slightly amused"],
                                        ["Good.", 0.0, "brief pause, slightly amused"]]
    assert script("[angry] Out! [whispering] Now. [laughs]", moods=True) == [
        ["Out!", 0.0, "angry"], ["Now. [laughter]", 0.0, "whispering"]]
    assert script("[angry] Out! [whispering] Now.") == [["Out! Now.", 0.0]]          # without, one part as before


def test_this_pc_is_listed_once_setup_finished(tmp_path):
    venv = tmp_path / ".venv-voice"
    pc = LocalVoice(venv / "Scripts" / "python.exe", "k2-fsa/OmniVoice", tmp_path / "_local",
                    arabic_model="mohammedaly22/VoiceTut-TTS")
    assert not pc.ready()
    (venv / "Scripts").mkdir(parents=True)
    (venv / "Scripts" / "python.exe").write_bytes(b"")
    assert not pc.ready()                                # the venv, but setup stopped before the models
    (venv / "voice-ready.txt").write_text("someone/Else\r\n", encoding="utf-8")
    assert not pc.ready()                                # another model
    with open(venv / "voice-ready.txt", "a", encoding="utf-8") as ready:
        ready.write("mohammedaly22/VoiceTut-TTS\r\n")
    assert pc.ready() and pc.models() == ("mohammedaly22/VoiceTut-TTS",) * 2     # the one there says both
    with open(venv / "voice-ready.txt", "a", encoding="utf-8") as ready:
        ready.write("k2-fsa/OmniVoice\r\n")
    assert pc.models() == ("k2-fsa/OmniVoice", "mohammedaly22/VoiceTut-TTS")


def test_english_and_arabic_take_turns_on_the_gpu(tmp_path, fake):
    env, calls = fake
    out = tmp_path / "said.wav"
    asked = "".join(json.dumps({"parts": [[words, 0.0]], "ref_audio": None, "ref_text": None, "out": str(out)}) + "\n"
                    for words in ("Hold the line", "Again", "يلا يا Kael", "Back to English"))
    done = subprocess.run([sys.executable, voice_worker.__file__, "--model", "k2-fsa/OmniVoice",
                           "--arabic-model", "mohammedaly22/VoiceTut-TTS"], input=asked, env=os.environ | env,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert [json.loads(line).get("ok") for line in done.stdout.splitlines()] == [True] * 4, done.stderr
    said = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    assert [(c["model"], c["language"]) for c in said] == [("OmniVoice", "en"), ("OmniVoice", "en"),
                                                            ("VoiceTut", "arz"), ("OmniVoice", "en")]
    assert done.stderr.count("makes way for") == 2 and out.is_file()   # only when the language changes


def test_the_setup_check(tmp_path, fake):
    env, calls = fake
    out = tmp_path / "check.wav"
    for model in ("k2-fsa/OmniVoice", "mohammedaly22/VoiceTut-TTS", "ResembleAI/chatterbox"):
        out.unlink(missing_ok=True)
        done = subprocess.run([sys.executable, voice_worker.__file__, "--check", "--model", model, "--out", str(out)],
                              env=os.environ | env, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        assert out.is_file() and "Said a line" in done.stdout and "No GPU" in done.stdout
    said = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    assert [(c["model"], c.get("language"), c["ref_audio"]) for c in said] == [
        ("OmniVoice", "en", None), ("VoiceTut", "arz", None), ("Chatterbox", None, None)]   # no sample: its own voice


def test_this_pc_on_the_site(engine, tmp_path, fake):  # noqa: F811
    env, _ = fake
    pc = this_pc(tmp_path, env)
    abdo = client(engine, "Abdo", pc)
    try:
        assert abdo.get("/api/art/arnok").json()["keys"] == ["this PC"]
        page = abdo.post("/api/art/arnok/voices", files=[("files", ("hail.wav", tone(tmp_path / "hail.wav", 4).read_bytes(),
                                                                     "audio/wav"))]).json()
        r = abdo.post("/api/art/arnok/clone")
        assert r.status_code == 422 and r.json()["detail"].startswith("This PC: it learns from one sample")
        abdo.put(f"/api/art/arnok/items/{page['samples'][0]['id']}", json={"text": "Hail, friends"})
        page = abdo.post("/api/art/arnok/clone").json()
        assert page["clone"]["key"] == "this PC" and page["clone"]["note"] == "learned from hail.wav (4 s)"
        said = abdo.post("/api/art/arnok/say", json={"text": "Roll for initiative"}).json()["phrases"][0]
        assert said["key"] == "this PC" and abdo.get(said["url"]).content[:3] == b"ID3"
    finally:
        pc.stop()
    r = client(engine, "Abdo").post("/api/art/arnok/clone")
    assert r.status_code == 422 and "setup_voice.cmd" in r.json()["detail"]


def test_a_line_in_a_mood_is_said_from_its_sample(engine, tmp_path, fake):  # noqa: F811
    env, calls = fake
    pc = this_pc(tmp_path, env)
    abdo = client(engine, "Abdo", pc)
    last = lambda: json.loads(calls.read_text(encoding="utf-8").splitlines()[-1])     # noqa: E731
    say = lambda body: abdo.post("/api/art/arnok/say", json=body)                      # noqa: E731
    engine.glossary.path.write_text('## Campaign names\nValthoraak, the BBEG -- sounds like "Val thor awk"\n',
                                    encoding="utf-8")
    try:
        for name, length in (("usual.wav", 4), ("angry.wav", 3), ("soft.wav", 5), ("long.wav", 25)):
            abdo.post("/api/art/arnok/voices", files=[("files", (name, tone(tmp_path / name, length).read_bytes(),
                                                                 "audio/wav"))])
        ids = {s["name"]: s["id"] for s in abdo.get("/api/art/arnok").json()["samples"]}
        for name, words, mood in (("usual.wav", "Hail, friends", None), ("angry.wav", "Get out", "angry"),
                                  ("soft.wav", "Rest now", "gentle"), ("long.wav", "On and on", "sad")):
            abdo.put(f"/api/art/arnok/items/{ids[name]}", json={"text": words} | ({"mood": mood} if mood else {}))
        page = abdo.get("/api/art/arnok").json()
        assert {s["name"]: s.get("mood") for s in page["samples"]} == {
            "usual.wav": None, "angry.wav": "angry", "soft.wav": "gentle", "long.wav": "sad"}

        # Its usual sample has no mood, though the others are newer
        assert abdo.post("/api/art/arnok/clone").json()["clone"]["note"] == "learned from usual.wav (4 s)"

        said = say({"text": "[Quiet anger, restrained frustration, firm voice] You will never touch them."}).json()
        assert last()["ref_text"] == "Get out" and last()["text"] == "You will never touch them."
        assert last()["ref_audio"] == str(tmp_path / "_local" / f"ref-arnok-{ids['angry.wav']}.wav")
        assert said["phrases"][0]["like"] == "angry" and said["phrases"][0]["text"].startswith("[Quiet anger")
        said = say({"text": "Valthoraak waits."}).json()["phrases"][0]
        assert last()["ref_text"] == "Hail, friends" and "like" not in said
        assert last()["text"] == "Val thor awk waits." and said["text"] == "Valthoraak waits."      # as the glossary says
        say({"text": "[angry] Sleep.", "sample": ids["soft.wav"]})
        assert last()["ref_text"] == "Rest now"                                     # chosen by hand
        say({"text": "[whispering] Hush."})
        assert last()["ref_text"] == "Hail, friends"                                # no sample in that mood

        # A mood that changes halfway: each part from its own sample, joined; the same one on is one part
        before = len(calls.read_text(encoding="utf-8").splitlines())
        said = say({"text": "[angry] Get away. [furious] Now! [Brief pause, gentle] Rest, friend. [whispering] Hush."}).json()
        parts = [json.loads(c) for c in calls.read_text(encoding="utf-8").splitlines()[before:]]
        assert [(p["text"], p["ref_text"]) for p in parts] == [
            ("Get away. Now!", "Get out"), ("Rest, friend.", "Rest now"), ("Hush.", "Hail, friends")]
        assert said["phrases"][0]["like"] == "angry then gentle"
        say({"text": "[angry] Go. [gentle] Rest.", "sample": ids["usual.wav"]})        # one chosen by hand: all of it
        assert last()["ref_text"] == "Hail, friends" and last()["text"] == "Go. Rest."

        r = say({"text": "[sadly] Gone."})
        assert r.status_code == 422 and "long.wav is 25 s" in r.json()["detail"]
    finally:
        pc.stop()


def chatterbox(tmp_path, env, shares):
    return LocalVoice(sys.executable, "ResembleAI/chatterbox", tmp_path / "_local", env=env, label="this PC · Chatterbox",
                      choice="chatterbox", english_only=True, shares=shares)


def test_chatterbox_takes_turns_with_the_first_model_on_the_gpu(tmp_path, fake):
    env, calls = fake
    pc = this_pc(tmp_path, env)
    cb = chatterbox(tmp_path, env, pc)
    try:
        made = pc.clone("VAKT · Kael", [tone(tmp_path / "s.wav", 3)], notes=[{"name": "s.wav", "text": "words"}])
        pc.say(made["voice_id"], "one")
        first = pc._proc
        # the same voice, from the same sample; the first model's worker goes before Chatterbox's starts
        assert cb.say(made["voice_id"], "Ha [laughs] two [pause] three")[:3] == b"ID3"
        assert first.poll() is not None and pc._proc is None and cb._proc is not None
        said = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()[-2:]]
        assert [(c["model"], c["text"]) for c in said] == [("Chatterbox", "Ha two"), ("Chatterbox", "three")]
        assert said[0]["ref_audio"] == str(tmp_path / "_local" / f"{made['voice_id']}.wav")
        pc.say(made["voice_id"], "four")
        assert cb._proc is None and pc._proc is not None
        assert pc._lock is cb._lock                       # one phrase at a time between them
    finally:
        pc.stop()
        cb.stop()


def test_chatterbox_is_said_with_only_when_chosen(engine, tmp_path, fake):  # noqa: F811
    env, calls = fake
    pc = this_pc(tmp_path, env)
    cb = chatterbox(tmp_path, env, pc)
    abdo = client(engine, "Abdo", pc, cb)
    try:
        page = abdo.get("/api/art/arnok").json()
        assert page["keys"] == ["this PC"]                 # never tried in turn
        assert page["choices"] == [{"id": "chatterbox", "label": "this PC · Chatterbox", "english_only": True}]
        page = abdo.post("/api/art/arnok/voices", files=[("files", ("hail.wav", tone(tmp_path / "hail.wav", 4).read_bytes(),
                                                                     "audio/wav"))]).json()
        abdo.put(f"/api/art/arnok/items/{page['samples'][0]['id']}", json={"text": "Hail, friends"})
        assert abdo.post("/api/art/arnok/clone").json()["clone"]["key"] == "this PC"
        said = abdo.post("/api/art/arnok/say", json={"text": "Roll for initiative"}).json()["phrases"][0]
        assert said["key"] == "this PC"
        said = abdo.post("/api/art/arnok/say", json={"text": "Roll for initiative", "model": "chatterbox"}).json()
        assert said["phrases"][0]["key"] == "this PC · Chatterbox" and not said.get("switched")
        assert json.loads(calls.read_text(encoding="utf-8").splitlines()[-1])["model"] == "Chatterbox"
        r = abdo.post("/api/art/arnok/say", json={"text": "يلا يا Kael", "model": "chatterbox"})
        assert r.status_code == 422 and "English only" in r.json()["detail"]
    finally:
        pc.stop()
        cb.stop()
    r = client(engine, "Abdo", pc).post("/api/art/arnok/say", json={"text": "Hi", "model": "chatterbox"})
    assert r.status_code == 422 and "setup_chatterbox.cmd" in r.json()["detail"]
