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
from craig_transcriber.server.voice_local import LocalVoice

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
    @classmethod
    def from_pretrained(cls, model, device=None, dtype=None):
        return cls()

    def synthesize(self, text, ref_audio=None, ref_text=None, output=None, num_step=32):
        with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as calls:
            calls.write(json.dumps({"text": text, "ref_text": ref_text, "ref_audio": ref_audio, "steps": num_step}) + "\\n")
        if text == "boom":
            raise RuntimeError("CUDA out of memory")
        if text == "slow":
            time.sleep(30)
        with wave.open(output, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\\x00\\x10" * 12000)
'''


def tone(path, seconds):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 8))) for i in range(int(16000 * seconds))))
    return path


@pytest.fixture
def fake(tmp_path):
    lib = tmp_path / "fake-lib"
    lib.mkdir()
    (lib / "torch.py").write_text(FAKE_TORCH, encoding="utf-8")
    (lib / "voicetut_tts.py").write_text(FAKE_VOICETUT, encoding="utf-8")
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
        assert call == {"text": "Hold the line", "ref_text": "ده الصوت بتاعي", "steps": 32,
                        "ref_audio": str(tmp_path / "_local" / f"{made['voice_id']}.wav")}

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


def test_this_pc_is_listed_once_setup_finished(tmp_path):
    venv = tmp_path / ".venv-voice"
    pc = LocalVoice(venv / "Scripts" / "python.exe", "mohammedaly22/VoiceTut-TTS", tmp_path / "_local")
    assert not pc.ready()
    (venv / "Scripts").mkdir(parents=True)
    (venv / "Scripts" / "python.exe").write_bytes(b"")
    assert not pc.ready()                                # the venv, but setup stopped before the model
    (venv / "voice-ready.txt").write_text("k2-fsa/OmniVoice \r\n", encoding="utf-8")
    assert not pc.ready()                                # another model
    with open(venv / "voice-ready.txt", "a", encoding="utf-8") as ready:
        ready.write("mohammedaly22/VoiceTut-TTS \r\n")      # as cmd's echo writes it
    assert pc.ready()


def test_the_setup_check(tmp_path, fake):
    env, calls = fake
    out = tmp_path / "check.wav"
    done = subprocess.run([sys.executable, voice_worker.__file__, "--check", "--out", str(out)],
                          env=os.environ | env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert out.is_file() and "Said a line" in done.stdout and "No GPU" in done.stdout
    assert json.loads(calls.read_text(encoding="utf-8"))["ref_audio"] is None     # no sample: its own voice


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
