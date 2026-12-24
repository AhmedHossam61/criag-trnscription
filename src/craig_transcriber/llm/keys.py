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


def rest_for(refusal: object) -> float:
    """How long a key Google turned away should rest: until the quota day turns (inf) when its day's
    calls are gone ("...PerDay..." in the refusal), else as long as Google asks, or REST_S."""
    text = str(refusal)
    if re.search(r"per\s*day", text, re.IGNORECASE):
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


def api_keys(cli_key: str | None = None) -> list[str]:
    """
    Every Gemini key available, in the order to use them: --api-key, then
    $GEMINI_API_KEY / $GOOGLE_API_KEY, then .env entries whose name starts
    with GEMINI_API (GEMINI_API, GEMINI_API_2, ...). When one runs out of
    quota the next takes over.
    """
    found = [cli_key, os.environ.get("GEMINI_API_KEY"), os.environ.get("GOOGLE_API_KEY")]
    dotenv = read_dotenv(ENV_FILE)
    found += [dotenv[name] for name in sorted(dotenv) if name.upper().startswith("GEMINI_API")]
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
    """Hands out the next key that still has calls left today for one model."""

    def __init__(self, keys: list[str], daily_limit: int, model: str,
                 make_client: Callable[[str], object] | None = None,
                 usage_file: Path = GEMINI_USAGE_FILE):
        self.keys = keys
        self.daily_limit = daily_limit
        self.model = model
        self.usage_file = usage_file
        self.resting: dict[str, tuple[str, float]] = {}   # key -> (the quota day, until when): turned away by Google
        self.clients: dict[str, object] = {}
        if make_client is None:
            from .gemini import make_client
        self.make_client = make_client

    def _slot(self, key: str) -> str:
        return f"{fingerprint(key)}/{self.model}"

    def _usage(self) -> dict[str, int]:
        try:
            usage = json.loads(self.usage_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            usage = {}
        day = usage.get(quota_day(), {})
        return day if isinstance(day, dict) else {}  # older format counted all keys together

    def _rest(self, key: str) -> float:
        """Seconds until Google takes this key again: 0 when it may be tried now, inf when out for the day."""
        day, until = self.resting.get(key, ("", 0.0))
        return max(0.0, until - time.time()) if day == quota_day() else 0.0

    def left_today(self) -> int:
        usage = self._usage()
        return sum(max(0, self.daily_limit - usage.get(self._slot(k), 0))
                   for k in self.keys if self._rest(k) != math.inf)

    def wait_s(self) -> float | None:
        """When no key may be tried now: seconds until one may, or None when they're all out for the day."""
        usage = self._usage()
        waits = [self._rest(k) for k in self.keys if usage.get(self._slot(k), 0) < self.daily_limit]
        soonest = min(waits, default=math.inf)
        return None if soonest == math.inf else soonest

    def report(self) -> list[dict]:
        """For the health panel: each key's calls today, and whether Google is turning it away
        (resting_s: seconds to go, None out for the day)."""
        usage = self._usage()
        out = []
        for i, key in enumerate(self.keys):
            rest = self._rest(key)
            out.append({"key": f"key {i + 1}", "used": usage.get(self._slot(key), 0), "limit": self.daily_limit,
                        "resting_s": None if rest == math.inf else math.ceil(rest)})
        return out

    def current(self) -> tuple[str, object] | None:
        usage = self._usage()
        for i, key in enumerate(self.keys):
            if self._rest(key) or usage.get(self._slot(key), 0) >= self.daily_limit:
                continue
            if key not in self.clients:
                self.clients[key] = self.make_client(key)
            return f"key {i + 1}", self.clients[key]
        return None

    def usable(self) -> list[tuple[str, object]]:
        """Every key that may be tried now, in order, each with its client."""
        usage = self._usage()
        out = []
        for i, key in enumerate(self.keys):
            if self._rest(key) or usage.get(self._slot(key), 0) >= self.daily_limit:
                continue
            if key not in self.clients:
                self.clients[key] = self.make_client(key)
            out.append((f"key {i + 1}", self.clients[key]))
        return out

    def count_call(self, label: str) -> None:
        slot = self._slot(self.keys[int(label.split()[1]) - 1])
        with _COUNTING:
            usage = self._usage()
            usage[slot] = usage.get(slot, 0) + 1
            self.usage_file.parent.mkdir(parents=True, exist_ok=True)
            # Older days are dropped on every write. Written whole, then swapped in: read halfway, the count was 0.
            tmp = self.usage_file.with_name(f"{self.usage_file.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({quota_day(): usage}), encoding="utf-8")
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
        self.resting[self.keys[int(label.split()[1]) - 1]] = (quota_day(), time.time() + rest_for(refusal))
