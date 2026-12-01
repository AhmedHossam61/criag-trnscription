"""
Voice clones from ElevenLabs (Instant Voice Cloning): the samples put up on a
character's Picture and voice page become a voice that says whatever is typed.

The keys come from .env (or the environment), tried in this order:
    ELEVEN_API_KEY_<character>   their own (ELEVEN_API_KEY_vaelor, ELEVEN_API_KEY_vaelor_2;
                                 ELEVEN_API_KEY_dm for the DM's)
    ELEVEN_API_KEY               everyone's (ELEVEN_API_KEY_2, ..., or ELEVENLABS_API_KEY)
    the other characters' own
When one is out of credits (or refused), the next takes over, as with the
Gemini keys. A voice lives in the account that made it, so the next account
first learns it from the same samples. .env is read on each use, so a new key
needs no restart. Instant cloning needs a paid ElevenLabs plan, and every
phrase costs its length in characters from that account's quota. The voice on
this PC (server/voice_local.py) is free, and joins the list first or last.

A player's own keys alone also read the chat's answers aloud (server/listen.py),
in one of the account's ready-made voices or in their character's clone.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..llm.keys import fingerprint, read_dotenv
from ..paths import ENV_FILE

API = "https://api.elevenlabs.io/v1"
PREFIXES = ("ELEVEN_API_KEY", "ELEVENLABS_API_KEY")
AUDIO_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg",
               ".wav": "audio/wav", ".aac": "audio/aac"}
# Refusals about the account (its credits, plan or key): another key may do
ACCOUNT_CODES = {401, 402, 403, 429}


class VoiceCloneError(RuntimeError):
    """ElevenLabs said no, or couldn't be reached: the message is for the page."""

    def __init__(self, message: str, account: bool = False):
        super().__init__(message)
        self.account = account       # about this key's account: the next key may do it


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def key_owner(var: str) -> str | None:
    """Whose ElevenLabs key a name in .env is ("kael"; "" for everyone's), or None if it isn't one."""
    prefix = next((p for p in PREFIXES if var.upper() == p or var.upper().startswith(p + "_")), None)
    return None if prefix is None else _plain(re.sub(r"_?\d+$", "", var[len(prefix):]))   # ..._kael_2 is Kael's


def owns(var: str, names: list[str]) -> bool:
    """Whether the key is one of theirs: ELEVEN_API_KEY_<one of the names>."""
    return bool(owner := key_owner(var)) and owner in {_plain(n) for n in names}


def find_keys(names: list[str], env_file: Path = ENV_FILE) -> list[tuple[str, str]]:
    """Every ElevenLabs key as (its name in .env, the key): their own first, then everyone's, then the others'."""
    found = read_dotenv(env_file) | dict(os.environ)
    wanted = {_plain(n) for n in names}
    ranked = []
    for var, value in found.items():
        owner = key_owner(var)
        if owner is not None and value:
            ranked.append((0 if owner in wanted else 1 if not owner else 2, var.lower(), var, value))
    keys: list[tuple[str, str]] = []
    for *_, var, value in sorted(ranked):
        if all(value != v for _, v in keys):
            keys.append((var, value))
    return keys


def _refusal(response) -> VoiceCloneError:
    """What ElevenLabs said, in a sentence for the page, and whether it's about the account."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    status = ""
    if isinstance(detail, dict):
        status = str(detail.get("status") or "")
        detail = detail.get("message") or status
    elif isinstance(detail, list):
        detail = "; ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail)
    code = response.status_code
    # A free plan has no cloning: ElevenLabs says so with a 400, "Your subscription does not include ..."
    plan = any(w in f"{status} {detail}".lower() for w in ("subscription", "upgrade", "your plan"))
    what = ("the key is out of ElevenLabs credits" if "quota" in status else
            "the key's ElevenLabs plan doesn't include it" if plan else
            {401: "ElevenLabs refused the key", 402: "the ElevenLabs plan doesn't allow it",
             429: "ElevenLabs is busy, or the quota is used up"}.get(code, f"ElevenLabs said no ({code})"))
    about_account = code in ACCOUNT_CODES or plan or any(w in status for w in ("quota", "limit", "credit"))
    return VoiceCloneError(f"{what}: {detail}" if detail else what, account=about_account)


class ElevenLabs:
    """One key's account."""

    def __init__(self, key: str, model: str = "eleven_multilingual_v2", timeout: float = 120.0,
                 transport=None, label: str = "ElevenLabs"):
        self.key, self.model, self.timeout = key, model, timeout
        self.transport = transport          # tests answer for ElevenLabs
        self.label = label                  # its name in .env, for the page (never the key)
        self.fingerprint = fingerprint(key)  # which account a voice lives in, without keeping the key

    def _call(self, method: str, path: str, **kwargs):
        import httpx
        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
                response = client.request(method, f"{API}{path}", headers={"xi-api-key": self.key}, **kwargs)
        except httpx.HTTPError as exc:
            raise VoiceCloneError(f"couldn't reach ElevenLabs ({type(exc).__name__})") from exc
        if response.status_code >= 400:
            raise _refusal(response)
        return response

    def clone(self, name: str, samples: list[Path], clean: bool = False, notes: list[dict] | None = None) -> dict:
        """
        A new voice from the samples: its voice_id, and whether ElevenLabs wants to
        verify it first. `notes` (each sample's name and words) are for the voice on
        this PC (server/voice_local.py); ElevenLabs learns from the sound alone.
        """
        files = [("files", (p.name, p.read_bytes(), AUDIO_TYPES.get(p.suffix.lower(), "application/octet-stream")))
                 for p in samples]
        body = self._call("POST", "/voices/add", files=files,
                          data={"name": name[:100], "remove_background_noise": "true" if clean else "false"}).json()
        return {"voice_id": body["voice_id"], "requires_verification": bool(body.get("requires_verification"))}

    def say(self, voice_id: str, text: str, sample: dict | None = None) -> bytes:
        """
        The voice says it, as an MP3. Only eleven_v3 follows [tags]; the others would
        read them out. `sample` is for the voice on this PC: ElevenLabs speaks from
        the voice it learned.
        """
        if "v3" not in self.model:
            text = " ".join(re.sub(r"\[[^\[\]\n]{1,80}\]", " ", text).split())
        return self._call("POST", f"/text-to-speech/{voice_id}", params={"output_format": "mp3_44100_128"},
                          json={"text": text, "model_id": self.model}).content

    def voices(self) -> list[dict]:
        """
        The account's ready-made voices (not clones), to read with: id, name, a few
        words about each ("female, american, calm") and a sample to hear first.
        """
        body = self._call("GET", "/voices").json()
        out = []
        for v in body.get("voices", []):
            if v.get("category") == "cloned" or not v.get("voice_id"):
                continue
            labels = v.get("labels") or {}
            about = [str(labels[k]).replace("_", " ") for k in ("gender", "age", "accent", "description", "use_case")
                     if labels.get(k)]
            out.append({"id": v["voice_id"], "name": v.get("name") or v["voice_id"], "about": ", ".join(about),
                        "preview": v.get("preview_url") or None})
        return sorted(out, key=lambda v: v["name"].lower())

    def forget(self, voice_id: str) -> None:
        """Let go of a voice made before, so it doesn't take up a slot. Not worth an error if it fails."""
        try:
            self._call("DELETE", f"/voices/{voice_id}")
        except VoiceCloneError:
            pass
