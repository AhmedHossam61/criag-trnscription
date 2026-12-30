"""Google Gemini, through the google-genai SDK, with key rotation on quota errors."""

from __future__ import annotations

import math
import re
import time
from typing import Iterator

from .base import Busy, LLMProvider, LLMUnavailable, SearchRefused
from .keys import KeyPool, api_keys, is_bad_key

# What `scribe correct` asks: it hears audio and is on the free tier. A model Google retires goes on answering under its
# old name with another one (gemini-2.5-flash with a Lite one, since 1 December 2026), so the corrections keep the name
# of the model that really answered (answered_by), and say so when it isn't the one asked for.
DEFAULT_MODEL = "gemini-3.8-flash"
# Waits before trying again when Google is overloaded ("503 UNAVAILABLE ... high demand").
RETRY_DELAYS = (2.0, 5.0)
# A call with a picture that hangs gives up after this long, and the next model tries.
PICTURE_TIMEOUT_MS = 75_000
# Text waits this long for Google (while it streams, between two pieces): with none, a call Google
# never answered left the chat or a recap waiting for ever.
TEXT_TIMEOUT_MS = 180_000
CLIENT_TIMEOUT_MS = 300_000     # every call, the correction pass's audio too, when nothing shorter is set
# A whole answer (finding NPCs, writing a recap) waits this long for a key resting from Google's
# per-minute limit; the chat, with someone watching, doesn't wait.
MAX_WAIT_S = 70.0


def make_client(key: str):
    from google import genai
    from google.genai import types
    # The SDK defaults to API v1, which rejects system instructions
    # ("Developer instruction is not enabled for api version v1").
    return genai.Client(api_key=key, http_options=types.HttpOptions(api_version="v1beta", timeout=CLIENT_TIMEOUT_MS))


def answered_by(response) -> str:
    """The model that really gave an answer, as Google names it ("" when it doesn't say)."""
    return str(getattr(response, "model_version", "") or "").removeprefix("models/")


def swapped(asked: str, answered: str) -> bool:
    """Whether another model answered than the one asked for. "gemini-3.8-flash-001" is gemini-3.8-flash; a "-latest"
    name follows Google's newest by design."""
    return bool(answered) and not asked.endswith("-latest") and not re.fullmatch(
        re.escape(asked) + r"(-(\d+|preview|exp|\d{2}-\d{2,4}))*", answered)


def is_quota_error(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(exc)


def is_transient(exc: Exception) -> bool:
    """Google's side is busy or hiccuping; the same call usually works seconds later."""
    return getattr(exc, "code", None) in (500, 502, 503, 504) or         any(s in str(exc) for s in ("UNAVAILABLE", "overloaded", "DEADLINE_EXCEEDED"))


def safety_off():
    """Players swear and fight monsters; the default filters block whole answers over it."""
    from google.genai import types
    return [
        types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.OFF)
        for c in (types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                  types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                  types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                  types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT)
    ]


class GeminiProvider(LLMProvider):
    name = "gemini"
    hurry = False
    persist = True
    ask_again = True

    def __init__(self, model: str = DEFAULT_MODEL, daily_limit: int = 20,
                 thinking_budget: int | None = None, hurry: bool = False, persist: bool = True):
        """`hurry`: another Gemini model comes after this one, so in the chat a busy Google is left for
        that one at once instead of asked again after RETRY_DELAYS. `persist` off: a busy Google is never
        asked again here. Each try uses up one of the day's calls, answered or not, and these have few: whoever
        asks waits longer instead (details.patient)."""
        self.model = model
        self.hurry, self.persist = hurry, persist
        self.thinking_budget = thinking_budget
        self.pool = KeyPool(api_keys, daily_limit, model)

    def describe(self) -> str:
        self.pool.refresh()
        if not self.pool.keys:
            return f"{self.model} (no API key)"
        return f"{self.model} ({self.pool.left_today()} calls left today)"

    @property
    def counted_as(self) -> str:
        """The model its calls count for (KeyPool.real)."""
        return self.pool.real()

    def _config(self, system: str, schema: dict | None, temperature: float, timeout_ms: int | None = None):
        from google.genai import types
        extra = {"http_options": types.HttpOptions(api_version="v1beta", timeout=timeout_ms or TEXT_TIMEOUT_MS)}
        if schema is not None:
            extra.update(response_mime_type="application/json", response_schema=schema)
        if self.thinking_budget is not None:
            extra["thinking_config"] = types.ThinkingConfig(thinking_budget=self.thinking_budget)
        return types.GenerateContentConfig(
            system_instruction=system, temperature=temperature,
            safety_settings=safety_off(), **extra,
        )

    def _client(self, wait: bool = False):
        """A key that may be used now. With `wait`, a short rest (every key asked too fast) is waited out."""
        self.pool.refresh()
        if not self.pool.keys:
            raise LLMUnavailable("no Gemini API key (set GEMINI_API in .env)")
        picked = self.pool.current()
        rest = self.pool.wait_s() if picked is None else None
        if picked is None and wait and rest is not None and rest <= MAX_WAIT_S:
            time.sleep(rest + 1)
            picked = self.pool.current()
            rest = self.pool.wait_s() if picked is None else None
        if picked is None:
            if rest is not None:
                raise LLMUnavailable(f"Google's per-minute limit: every Gemini key is resting; try again in {math.ceil(rest)} s")
            raise LLMUnavailable(self.pool.why_none())
        return picked

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 temperature: float = 0.2, images: list[tuple[bytes, str]] | None = None) -> str:
        contents = prompt
        if images:
            from google.genai import types
            contents = [*(types.Part.from_bytes(data=data, mime_type=mime) for data, mime in images), prompt]
        config = self._config(system, schema, temperature, PICTURE_TIMEOUT_MS if images else None)
        return self._whole(contents, config).text

    def quick(self, system: str, prompt: str, *, schema: dict | None = None, temperature: float = 0.2) -> str:
        """A whole answer for the chat: no wait for a resting key, and a busy Google is left for the next model."""
        return self._whole(prompt, self._config(system, schema, temperature), watched=True).text

    def search(self, system: str, prompt: str, *, temperature: float = 0.2) -> tuple[str, list[dict]]:
        """Google Search grounding: the model searches as it needs, then answers from the pages. Google may
        turn the search away on a key (a free plan has little or none of it) while the same key answers
        plainly, so a key turned away here isn't set resting for the chat: each is tried once, and with
        every one turned away, SearchRefused, at once instead of waiting for keys that won't come back."""
        from google.genai import types
        config = self._config(system, None, temperature)
        config.tools = [types.Tool(google_search=types.GoogleSearch())]
        self.pool.refresh()
        if not self.pool.keys:
            raise LLMUnavailable("no Gemini API key (set GEMINI_API in .env)")
        waits, refused = list(RETRY_DELAYS), 0
        for label, client in self.pool.usable():
            while True:
                try:
                    response = client.models.generate_content(model=self.model, contents=prompt, config=config)
                except Exception as exc:  # noqa: BLE001 -- SDK raises many types
                    if is_quota_error(exc):
                        refused += 1
                        break
                    if is_bad_key(exc):
                        self.pool.mark_exhausted(label, exc)
                        break
                    self.pool.count_call(label)
                    if is_transient(exc) and waits:
                        time.sleep(waits.pop(0))
                        continue
                    raise LLMUnavailable(f"{type(exc).__name__}: {str(exc)[:300]}") from exc
                self.pool.count_call(label)
                if not response.text:
                    reason = response.candidates[0].finish_reason if response.candidates else "no candidates"
                    raise LLMUnavailable(f"empty response ({reason})")
                return response.text, self._pages(response)
        if refused:
            raise SearchRefused(f"Google turned web search away on every Gemini key for {self.model} (a free plan "
                                "may have little or none of it)")
        self._client()                     # says why no key may be used: resting, or out for the day
        raise LLMUnavailable("no Gemini key may be used now")

    @staticmethod
    def _pages(response) -> list[dict]:
        """The pages a grounded answer read, each with the stretch of the answer it backs."""
        meta = response.candidates[0].grounding_metadata if response.candidates else None
        chunks = (meta.grounding_chunks or []) if meta else []
        pages = []
        for support in (meta.grounding_supports or []) if meta else []:
            for i in support.grounding_chunk_indices or []:
                web = chunks[i].web if i < len(chunks) else None
                if web and web.uri:
                    pages.append({"title": web.title or "", "url": web.uri,
                                  "start": support.segment.start_index or 0, "end": support.segment.end_index or 0})
        return pages

    def _whole(self, contents, config, watched: bool = False):
        """One answer, all at once, with a key that may be used; a busy Google is asked again. `watched`:
        someone is waiting in the chat, so it never sleeps for a key (`quick`)."""
        waits, turned_away = [] if (watched and self.hurry) or not self.persist else list(RETRY_DELAYS), 0
        while True:
            # the finding and writing runs: worth a minute's wait, twice; keys turned away after that are
            # turned away for longer than anyone should watch
            label, client = self._client(wait=not watched and turned_away <= 2 * len(self.pool.keys))
            self.pool.count_call(label)
            try:
                response = client.models.generate_content(model=self.model, contents=contents, config=config)
            except Exception as exc:  # noqa: BLE001 -- SDK raises many types
                if is_quota_error(exc) or is_bad_key(exc):
                    self.pool.mark_exhausted(label, exc)
                    turned_away += 1
                    continue
                if is_transient(exc) and waits:
                    time.sleep(waits.pop(0))
                    continue
                raise (Busy if is_transient(exc) else LLMUnavailable)(f"{type(exc).__name__}: {str(exc)[:300]}") from exc
            self.pool.known_as(answered_by(response))
            if not response.text:
                reason = response.candidates[0].finish_reason if response.candidates else "no candidates"
                raise LLMUnavailable(f"empty response ({reason})")
            return response

    def stream(self, system: str, prompt: str, *, temperature: float = 0.2) -> Iterator[str]:
        waits = [] if self.hurry else list(RETRY_DELAYS)
        while True:
            label, client = self._client()
            self.pool.count_call(label)
            started = False
            try:
                for chunk in client.models.generate_content_stream(
                    model=self.model, contents=prompt,
                    config=self._config(system, None, temperature),
                ):
                    if chunk.text:
                        started = True
                        yield chunk.text
                return
            except Exception as exc:  # noqa: BLE001
                if (is_quota_error(exc) or is_bad_key(exc)) and not started:
                    self.pool.mark_exhausted(label, exc)
                    continue
                if is_transient(exc) and not started and waits:
                    time.sleep(waits.pop(0))
                    continue
                raise LLMUnavailable(f"{type(exc).__name__}: {str(exc)[:300]}") from exc
