"""
Gemini API keys: where they come from, and how many calls each has left today.

The free tier allows a fixed number of calls per key, per model, per day.
Usage is counted in data/.gemini_usage.json under a fingerprint of each key,
so the correction pass and the question answering share one budget and a
spare key takes over when one runs out.

Google also turns a key away for a while when it's asked too often in a minute,
with the same "too many requests" as when its day's calls are gone. Its refusal
names the limit, so a key out for the day rests until the quota day turns, and
one asked too fast rests as long as Google says (a minute when it doesn't).

.env is read again for every call, so a key added or taken out while the site runs counts from the
next one. What Google says of its limits is kept with the counts: that a key is out for the day, so the
next command doesn't take it for a fresh one, and how many calls a day it gives a model, which is what
"calls left" goes by from then on (daily_limit is only a guess, and differs from model to model).
A key Google doesn't accept (mistyped, deleted) is passed over, and named.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ..paths import ENV_FILE, GEMINI_USAGE_FILE


_COUNTING = threading.Lock()   # the server's threads count calls one at a time, so none is lost


def pacific(now: datetime) -> datetime:
    """The time in California at `now` (UTC). America's summer time runs from the second Sunday of March to the
    first Sunday of November, changing at 2 in the morning there: worked out here, as Windows has no time zone files."""
    march, november = datetime(now.year, 3, 8, 10, tzinfo=timezone.utc), datetime(now.year, 11, 1, 9, tzinfo=timezone.utc)
    begins, ends = (d + timedelta(days=(6 - d.weekday()) % 7) for d in (march, november))
    return now.astimezone(timezone(timedelta(hours=-7 if begins <= now < ends else -8)))


def quota_day() -> str:
    """Gemini's free-tier daily limits reset at midnight Pacific time."""
    return pacific(datetime.now(timezone.utc)).strftime("%Y-%m-%d")


REST_S = 60.0          # how long a key turned away for asking too fast rests, when Google doesn't say
_RETRY = re.compile(r"retry[_ ]?delay\W*(\d+(?:\.\d+)?)s", re.IGNORECASE)


def daily_quota(refusal: object) -> int | None:
    """The calls a day Google says it gives, from its refusal for the day; None when it doesn't say."""
    found = re.search(r"quota_?value\W*(\d+)", str(refusal), re.IGNORECASE) or re.search(r"\blimit: (\d+)", str(refusal))
    return int(found.group(1)) if found else None


def counted_model(refusal: object) -> str:
    """The model whose limit a refusal is about, as Google names it ("" when it doesn't say)."""
    found = re.search(r"quota_?dimensions\W[^}]*?\bmodel\W+([\w.\-]+)", str(refusal), re.IGNORECASE)
    return found.group(1) if found else ""


def is_bad_key(exc: object) -> bool:
    """Google doesn't accept the key itself (mistyped, deleted, expired, blocked): another one may do."""
    return getattr(exc, "code", None) in (401, 403) or any(
        s in str(exc) for s in ("API_KEY_INVALID", "API key not valid", "API key expired", "PERMISSION_DENIED", "UNAUTHENTICATED"))


def rest_for(refusal: object) -> float:
    """How long a key Google turned away should rest: until the quota day turns (inf) when its day's
    calls are gone ("...PerDay..." in the refusal) or it isn't accepted, else as long as Google asks, or REST_S."""
    text = str(refusal)
    if is_bad_key(refusal) or re.search(r"per\s*day", text, re.IGNORECASE):
        return math.inf
    asked = _RETRY.search(text)
    return min(max(float(asked.group(1)), 1.0), 15 * 60.0) if asked else REST_S


def fingerprint(key: str) -> str:
    """Usage is tracked per key without writing the key itself to disk."""
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def read_dotenv(path: Path) -> dict[str, str]:
    """Minimal .env reader: NAME=value lines, optional quotes, '#' comments."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip().removeprefix("export ").strip()] = value.strip().strip("'\"")
    return values


def _in_order(name: str) -> list:
    """GEMINI_API_10 after GEMINI_API_9."""
    return [(1, int(t), "") if t.isdigit() else (0, 0, t) for t in re.split(r"(\d+)", name.upper()) if t]


def key_name(key: str) -> str:
    """What .env calls a key, to say which one is wrong without showing it."""
    return next((n for n, v in read_dotenv(ENV_FILE).items() if v == key), "a key not from .env")


def api_keys(cli_key: str | None = None) -> list[str]:
    """
    Every Gemini key available, in the order to use them: --api-key, then
    $GEMINI_API_KEY / $GOOGLE_API_KEY, then .env entries whose name starts
    with GEMINI_API (GEMINI_API, GEMINI_API_2, ...). When one runs out of
    quota the next takes over.
    """
    found = [cli_key, os.environ.get("GEMINI_API_KEY"), os.environ.get("GOOGLE_API_KEY")]
    dotenv = read_dotenv(ENV_FILE)
    found += [dotenv[name] for name in sorted(dotenv, key=_in_order) if name.upper().startswith("GEMINI_API")]
    keys: list[str] = []
    for key in found:
        if key and key not in keys:
            keys.append(key)
    return keys


def require_keys(cli_key: str | None = None) -> list[str]:
    keys = api_keys(cli_key)
    if not keys:
        sys.exit("error: no API key. Create one at https://aistudio.google.com/apikey and put it\n"
                 f"  in {ENV_FILE} as GEMINI_API=... (add GEMINI_API_2=... for a second key),\n"
                 "  or set $env:GEMINI_API_KEY, or pass --api-key.")
    return keys


class KeyPool:
    """Hands out the next key that still has calls left today for one model. `keys`: a list, or a function
    giving the keys as they are now (api_keys), asked before each call."""

    def __init__(self, keys: list[str] | Callable[[], list[str]], daily_limit: int, model: str,
                 make_client: Callable[[str], object] | None = None,
                 usage_file: Path = GEMINI_USAGE_FILE):
        self._source = keys if callable(keys) else None
        self._reading = threading.Lock()
        self.keys: list[str] = [] if self._source else keys    # only ever added to: "key 3" stays the third
        self.gone: set[str] = set()                            # taken out of .env since
        self.refused: set[str] = set()                         # Google doesn't accept them
        self.daily_limit = daily_limit
        self.model = model
        self.usage_file = usage_file
        self.resting: dict[str, tuple[str, float]] = {}   # key -> (the quota day, until when): turned away by Google
        self.clients: dict[str, object] = {}
        if make_client is None:
            from .gemini import make_client
        self.make_client = make_client
        self.refresh()

    def refresh(self) -> None:
        """The keys as .env has them now. Unreadable or without any (being saved this moment), it's left as it was."""
        if self._source is None:
            return
        with self._reading:
            try:
                now = self._source()
            except (OSError, UnicodeDecodeError):
                return
            if now:
                self.keys += [k for k in now if k not in self.keys]
                self.gone = set(self.keys) - set(now)

    def live(self) -> list[tuple[int, str]]:
        """(its number, the key) for each key in use now."""
        self.refresh()
        return [(i, k) for i, k in enumerate(self.keys, 1) if k not in self.gone]

    def why_none(self) -> str:
        """For when no key may be used today."""
        if all(k in self.refused and self._rest(k) for _, k in self.live()):
            return "Google doesn't accept any of the Gemini keys in .env"
        said = self.google_limit()
        return "daily call limit reached on every Gemini key" + (
            f" (Google gives this model {said} a day, for all the keys of one Google project together)" if said is not None else "")

    def real(self) -> str:
        """The model this one's calls count for: "gemini-flash-latest" is another name for one that may be
        asked by its own name too, and Google gives the two one limit. Known once Google said (known_as)."""
        names = self._file().get("names")
        return names.get(self.model, self.model) if isinstance(names, dict) else self.model

    def known_as(self, name: str) -> None:
        """Google said which model a "-latest" name is: from here on they share one count, with what today's calls came to."""
        name = re.sub(r"-\d{3}$", "", name)
        if not name or not self.model.endswith("-latest") or name == self.real():
            return

        def move(usage, _limits):
            for slot in [s for s in usage if s.endswith(f"/{self.model}")]:
                there = slot.removesuffix(self.model) + name
                n = usage.pop(slot)
                usage[there] = 1 if slot.startswith("out/") else usage.get(there, 0) + n
        self._keep(move, {self.model: name})

    def _slot(self, key: str) -> str:
        return f"{fingerprint(key)}/{self.real()}"

    def _file(self) -> dict:
        try:
            data = json.loads(self.usage_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            data = {}
        return data if isinstance(data, dict) else {}

    def _usage(self) -> dict[str, int]:
        day = self._file().get(quota_day(), {})
        return day if isinstance(day, dict) else {}  # older format counted all keys together

    def google_limit(self) -> int | None:
        """The calls a day Google last said it gives this model, or None: it never turned a key away for the day."""
        limits = self._file().get("limits")
        return limits.get(self.real(), limits.get(self.model)) if isinstance(limits, dict) else None

    def _rest(self, key: str) -> float:
        """Seconds until Google takes this key again: 0 when it may be tried now, inf when out for the day."""
        if self._usage().get(f"out/{self._slot(key)}"):
            return math.inf
        day, until = self.resting.get(key, ("", 0.0))
        return max(0.0, until - time.time()) if day == quota_day() else 0.0

    def left_today(self) -> int:
        usage, said = self._usage(), self.google_limit()
        limit = self.daily_limit if said is None else min(said, self.daily_limit)
        return sum(max(0, limit - usage.get(self._slot(k), 0))
                   for _, k in self.live() if self._rest(k) != math.inf)

    def wait_s(self) -> float | None:
        """When no key may be tried now: seconds until one may, or None when they're all out for the day."""
        usage = self._usage()
        waits = [self._rest(k) for _, k in self.live() if usage.get(self._slot(k), 0) < self.daily_limit]
        soonest = min(waits, default=math.inf)
        return None if soonest == math.inf else soonest

    def report(self) -> list[dict]:
        """For the health panel: each key's calls today, and whether Google is turning it away
        (resting_s: seconds to go, None out for the day; refused: the name in .env of one it doesn't accept)."""
        usage, said = self._usage(), self.google_limit()
        limit = self.daily_limit if said is None else min(said, self.daily_limit)
        out = []
        for i, key in self.live():
            rest = self._rest(key)
            out.append({"key": f"key {i}", "used": usage.get(self._slot(key), 0), "limit": limit,
                        "resting_s": None if rest == math.inf else math.ceil(rest)}
                       | ({"refused": key_name(key)} if rest and key in self.refused else {}))
        return out

    def current(self) -> tuple[str, object] | None:
        usage = self._usage()
        for i, key in self.live():
            if self._rest(key) or usage.get(self._slot(key), 0) >= self.daily_limit:
                continue
            if key not in self.clients:
                self.clients[key] = self.make_client(key)
            return f"key {i}", self.clients[key]
        return None

    def usable(self) -> list[tuple[str, object]]:
        """Every key that may be tried now, in order, each with its client."""
        usage = self._usage()
        out = []
        for i, key in self.live():
            if self._rest(key) or usage.get(self._slot(key), 0) >= self.daily_limit:
                continue
            if key not in self.clients:
                self.clients[key] = self.make_client(key)
            out.append((f"key {i}", self.clients[key]))
        return out

    def count_call(self, label: str) -> None:
        slot = self._slot(self.keys[int(label.split()[1]) - 1])
        self._keep(lambda usage, limits: usage.update({slot: usage.get(slot, 0) + 1}))

    def _keep(self, change: Callable[[dict, dict], None], named: dict[str, str] | None = None) -> None:
        """Change today's counts and Google's limits in the file every program shares. `named`: what a "-latest" name is now."""
        with _COUNTING:
            usage, limits, names = self._usage(), self._file().get("limits"), self._file().get("names")
            limits = limits if isinstance(limits, dict) else {}
            names = (names if isinstance(names, dict) else {}) | (named or {})
            change(usage, limits)
            self.usage_file.parent.mkdir(parents=True, exist_ok=True)
            # Older days are dropped on every write. Written whole, then swapped in: read halfway, the count was 0.
            tmp = self.usage_file.with_name(f"{self.usage_file.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({quota_day(): usage} | ({"limits": limits} if limits else {})
                                      | ({"names": names} if names else {})), encoding="utf-8")
            for attempt in range(5):
                try:
                    tmp.replace(self.usage_file)
                    break
                except PermissionError:          # Windows: the other program is reading it this moment
                    time.sleep(0.05 * (attempt + 1))
            else:
                tmp.unlink(missing_ok=True)

    def mark_exhausted(self, label: str, refusal: object = "") -> None:
        """Google turned this key away (`refusal`: its error): it rests for the day, or for a while (rest_for)."""
        key = self.keys[int(label.split()[1]) - 1]
        self.resting[key] = (quota_day(), time.time() + rest_for(refusal))
        if is_bad_key(refusal):
            self.refused.add(key)
            print(f"Google doesn't accept the Gemini key {key_name(key)}: using the others. Check it in .env.", file=sys.stderr)
            return
        self.refused.discard(key)
        self.known_as(counted_model(refusal))
        if rest_for(refusal) == math.inf:
            said, slot = daily_quota(refusal), self._slot(key)

            def out(usage, limits):
                usage[f"out/{slot}"] = 1
                if said is not None:
                    limits[self.real()] = said
            self._keep(out)

    def works(self, label: str) -> None:
        """Google took this key after all (scribe keys): whatever was held against it goes."""
        key = self.keys[int(label.split()[1]) - 1]
        self.resting.pop(key, None)
        self.refused.discard(key)
        self._keep(lambda usage, limits: usage.pop(f"out/{self._slot(key)}", None))
