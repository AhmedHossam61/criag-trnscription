"""
The interface every chat model provider implements, and a chain that falls
back to the next provider when one is out of quota or not running.
"""

from __future__ import annotations

import threading
from typing import Iterator


class LLMUnavailable(RuntimeError):
    """The provider can't answer right now (no key, quota used up, server down)."""


class SearchRefused(LLMUnavailable):
    """Web search was turned away (a free Gemini plan may have little or none of it) though the model
    may still answer plainly, from what it knows."""


class Restart(str):
    """Yielded by ProviderChain.stream when an answer broke off and the next provider starts over."""


RESTART = Restart("")


class LLMProvider:
    name = "base"

    def describe(self) -> str:
        """Short label for the UI, e.g. 'gemini-2.5-flash (37 calls left today)'."""
        return self.name

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 temperature: float = 0.2, images: list[tuple[bytes, str]] | None = None) -> str:
        """Whole answer at once. With `schema`, the answer is JSON matching it. `images`:
        pictures to look at with the prompt, each (bytes, MIME type), for a model that sees."""
        raise NotImplementedError

    def quick(self, system: str, prompt: str, *, schema: dict | None = None, temperature: float = 0.2) -> str:
        """`complete` with someone watching (the chat planning its searches): it doesn't wait for a resting key."""
        return self.complete(system, prompt, schema=schema, temperature=temperature)

    def stream(self, system: str, prompt: str, *, temperature: float = 0.2) -> Iterator[str]:
        """The answer as it is generated, piece by piece."""
        raise NotImplementedError

    def search(self, system: str, prompt: str, *, temperature: float = 0.2) -> tuple[str, list[dict]]:
        """A whole answer from a model that searches the web first, and the pages it read:
        each {"title", "url", "start", "end"}, where start/end are the answer's UTF-8 bytes it backs."""
        raise LLMUnavailable(f"{self.name} can't search the web")


class Stream:
    """An answer as ProviderChain streams it; `used` names the model that is giving it, once one starts.
    Each answer has its own, so two players asking at once each see theirs."""

    def __init__(self, pieces):
        self.used: str | None = None
        self._pieces = pieces(self)

    def __iter__(self):
        return self

    def __next__(self) -> str:
        return next(self._pieces)


class ProviderChain(LLMProvider):
    """
    Try each provider in order. A provider that fails with LLMUnavailable
    hands over to the next one. A stream's `used` names the one that answered
    it; `last_used`, the one that answered this thread's last call. If it
    fails partway through an answer, the stream yields RESTART first, so the
    caller drops the half answer before the next provider starts over.
    """
    name = "chain"

    def __init__(self, providers: list[LLMProvider]):
        if not providers:
            raise ValueError("no LLM providers configured")
        self.providers = providers
        self._local = threading.local()     # per thread: requests answered at once don't mix their models

    @property
    def last_used(self) -> str | None:
        return getattr(self._local, "used", None)

    @last_used.setter
    def last_used(self, name: str | None) -> None:
        self._local.used = name

    def describe(self) -> str:
        return " → ".join(p.describe() for p in self.providers)

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 temperature: float = 0.2, images: list[tuple[bytes, str]] | None = None) -> str:
        errors = []
        extra = {"images": images} if images else {}
        for provider in self.providers:
            try:
                text = provider.complete(system, prompt, schema=schema, temperature=temperature, **extra)
                self.last_used = provider.describe()
                return text
            except LLMUnavailable as exc:
                errors.append(f"{getattr(provider, 'model', provider.name)}: {exc}")
        raise LLMUnavailable("; ".join(errors))

    def quick(self, system: str, prompt: str, *, schema: dict | None = None, temperature: float = 0.2) -> str:
        errors = []
        for provider in self.providers:
            try:
                text = provider.quick(system, prompt, schema=schema, temperature=temperature)
                self.last_used = provider.describe()
                return text
            except LLMUnavailable as exc:
                errors.append(f"{getattr(provider, 'model', provider.name)}: {exc}")
        raise LLMUnavailable("; ".join(errors))

    def search(self, system: str, prompt: str, *, temperature: float = 0.2) -> tuple[str, list[dict]]:
        errors, refused = [], False
        for provider in self.providers:
            try:
                found = provider.search(system, prompt, temperature=temperature)
                self.last_used = provider.describe()
                return found
            except LLMUnavailable as exc:
                refused = refused or isinstance(exc, SearchRefused)
                errors.append(f"{getattr(provider, 'model', provider.name)}: {exc}")
        raise (SearchRefused if refused else LLMUnavailable)("; ".join(errors))

    def stream(self, system: str, prompt: str, *, temperature: float = 0.2) -> Stream:
        def pieces(stream: Stream) -> Iterator[str]:
            errors = []
            for provider in self.providers:
                started = False
                try:
                    for piece in provider.stream(system, prompt, temperature=temperature):
                        if not started:
                            stream.used = self.last_used = provider.describe()
                            started = True
                        yield piece
                    return
                except LLMUnavailable as exc:
                    errors.append(f"{getattr(provider, 'model', provider.name)}: {exc}")
                    if started and provider is not self.providers[-1]:
                        yield RESTART
            raise LLMUnavailable("; ".join(errors))
        return Stream(pieces)
