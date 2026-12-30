"""
The interface every chat model provider implements, and a chain that falls
back to the next provider when one is out of quota or not running.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Iterator


class LLMUnavailable(RuntimeError):
    """The provider can't answer right now (no key, quota used up, server down)."""


class Busy(LLMUnavailable):
    """The provider is overloaded or too slow just now (not out of quota): worth asking again in a while."""


BUSY_EXIT = 75          # a command's exit code when a busy Google stopped it: scribe update leaves the other readings too


def exit_code(exc: Exception) -> int:
    """What a command that couldn't go on exits with."""
    return BUSY_EXIT if isinstance(exc, Busy) else 1


class SearchRefused(LLMUnavailable):
    """Web search was turned away (a free Gemini plan may have little or none of it) though the model
    may still answer plainly, from what it knows."""


class Restart(str):
    """Yielded by ProviderChain.stream when an answer broke off and the next provider starts over."""


RESTART = Restart("")


def soonest(ask: Callable[[], Iterator[str]], patience_s: float) -> Iterator[str]:
    """
    ask()'s pieces. Google now and then takes minutes over a call that takes a second when asked again: with no
    word after `patience_s`, it's asked once more beside the first, and whichever starts first gives the answer.
    Neither one starting in three times that is LLMUnavailable, for the next model.
    """
    said: queue.SimpleQueue = queue.SimpleQueue()      # (which try, its piece; an exception; None at its end)
    winner: int | None = None
    over = False

    def run(n: int) -> None:
        try:
            for piece in ask():
                if over or winner not in (None, n):
                    return
                said.put((n, piece))
            said.put((n, None))
        except Exception as exc:  # noqa: BLE001 -- raised again below, where the answer is read
            said.put((n, exc))

    def start(n: int) -> None:
        threading.Thread(target=run, args=(n,), daemon=True).start()

    began, tries, failed = time.monotonic(), 1, 0
    start(0)
    try:
        while True:
            left = None if winner is not None else began + patience_s * (1 if tries == 1 else 3) - time.monotonic()
            try:
                n, piece = said.get(timeout=None if left is None else max(0.0, left))
            except queue.Empty:
                if tries == 2:
                    raise LLMUnavailable(f"no answer in {patience_s * 3:.0f} s") from None
                tries = 2
                start(1)
                continue
            if winner is None:
                if isinstance(piece, Exception) and failed + 1 < tries:
                    failed += 1                        # the other one may still answer
                    continue
                winner = n
            if n != winner:
                continue
            if piece is None:
                return
            if isinstance(piece, Exception):
                raise piece
            yield piece
    finally:
        over = True


class LLMProvider:
    name = "base"
    ask_again = False       # whether a second call beside a silent one helps (soonest); not for a model on this PC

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

    def __init__(self, providers: list[LLMProvider], patience_s: float | None = None):
        """`patience_s`: how long a streamed answer may take to start before it's asked for again (soonest)."""
        if not providers:
            raise ValueError("no LLM providers configured")
        self.providers = providers
        self.patience_s = patience_s
        self._local = threading.local()     # per thread: requests answered at once don't mix their models

    @property
    def last_used(self) -> str | None:
        return getattr(self._local, "used", None)

    @last_used.setter
    def last_used(self, name: str | None) -> None:
        self._local.used = name

    def describe(self) -> str:
        said, out = set(), []
        for p in self.providers:
            counted = getattr(p, "counted_as", None)
            out.append(f"{p.model} (the same calls)" if counted and counted in said else p.describe())
            said.add(counted)
        return " → ".join(out)

    def complete(self, system: str, prompt: str, *, schema: dict | None = None,
                 temperature: float = 0.2, images: list[tuple[bytes, str]] | None = None) -> str:
        errors, busy, overloaded = [], False, set()
        extra = {"images": images} if images else {}
        for provider in self.providers:
            counted = getattr(provider, "counted_as", None)
            if counted and counted in overloaded:       # the busy one under its other name: a call for nothing
                continue
            try:
                text = provider.complete(system, prompt, schema=schema, temperature=temperature, **extra)
                self.last_used = provider.describe()
                return text
            except LLMUnavailable as exc:
                if isinstance(exc, Busy):
                    busy = True
                    overloaded.add(counted)
                errors.append(f"{getattr(provider, 'model', provider.name)}: {exc}")
        raise (Busy if busy else LLMUnavailable)("; ".join(errors))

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

                def ask(provider=provider) -> Iterator[str]:
                    return provider.stream(system, prompt, temperature=temperature)
                try:
                    for piece in soonest(ask, self.patience_s) if self.patience_s and provider.ask_again else ask():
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
