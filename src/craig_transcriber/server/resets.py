"""
A forgotten password: a code goes to the email address of the login, and whoever types it in sets a new one.

A code and not a link, because a link needs the site's own address, and the one a request names can be
faked to send players somewhere else. The code belongs to the page that asked for it (its ticket), so a
stranger asking for codes for a player can't use up that player's. Whether a login exists, or has an email
address, is never said. Codes are kept in memory only: a restart ends them.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass

CODE_DIGITS = 8
CODE_MINUTES = 15
MAX_TRIES = 5              # wrong codes on one page, then a new one is needed
WINDOW_S = 3600
MAX_PER_ADDRESS = 10       # codes asked for from one address in that long
MAX_PER_NAME = 5           # emails to one login in that long: nobody can fill a player's mailbox


class TooManyCodes(Exception):
    pass


@dataclass
class _Ticket:
    name: str
    code: bytes            # its hash; one nobody was sent, for a login that can't get any
    key: str               # the password hash and email it was asked for: a change of either ends it
    expires: float
    tries: int = 0


def _key(user) -> str:
    return f"{user.password}|{user.email}"


def _hash(ticket: str, code: str) -> bytes:
    return hashlib.sha256(f"{ticket}|{code}".encode()).digest()


class Resets:
    def __init__(self, auth):
        self.auth = auth
        self._tickets: dict[str, _Ticket] = {}
        self._asked: dict[tuple[str, str], list[float]] = {}     # ("name" | "address", which) -> when
        self._lock = threading.Lock()

    def _count(self, kind: str, which: str) -> int:
        return len(self._asked.get((kind, which), []))

    def ask(self, name: str, address: str) -> tuple[str, str, str]:
        """(ticket, email, code) for the page and the email to send; no email when there's nobody to send to."""
        key, now = name.strip().lower(), time.time()
        user = self.auth.users.get(key)
        ticket, code = secrets.token_urlsafe(24), f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
        with self._lock:
            self._tickets = {k: t for k, t in self._tickets.items() if t.expires > now}
            self._asked = {k: kept for k, ts in self._asked.items() if (kept := [t for t in ts if now - t < WINDOW_S])}
            if self._count("address", address) >= MAX_PER_ADDRESS:
                raise TooManyCodes("too many codes asked for; try again in an hour")
            self._asked.setdefault(("address", address), []).append(now)
            send = bool(user and user.email) and self._count("name", key) < MAX_PER_NAME
            if send:
                self._asked.setdefault(("name", key), []).append(now)
            self._tickets[ticket] = _Ticket(key, _hash(ticket, code if send else secrets.token_hex(16)),
                                            _key(user) if user else "", now + CODE_MINUTES * 60)
        return ticket, user.email if send else "", code

    def use(self, ticket: str, code: str, password: str) -> str | None:
        """Set the new password if the code is right, once. The login's name, or None."""
        code = "".join(c for c in code if c.isdigit())
        with self._lock:
            t = self._tickets.get(ticket)
            if t is None or t.expires < time.time():
                return None
            user = self.auth.users.get(t.name)
            if not hmac.compare_digest(_hash(ticket, code), t.code) or user is None or _key(user) != t.key:
                t.tries += 1
                if t.tries >= MAX_TRIES:
                    del self._tickets[ticket]
                return None
            del self._tickets[ticket]
            return self.auth.set_password(t.name, password).name
