"""
Logins for the lore site.

With no user in config/users.toml the site is open, as it always was on
127.0.0.1. With one or more, every page and API call needs a login. Each login
has a role (admin, dm, editor or member), and what each role may do is set on
the Privileges page (privileges.py); admins may do everything. Each login may
be linked to the character its player plays, and may have an email address
(for the tasks given to them, tasks.py). `scribe users` manages the file.

Passwords are kept as scrypt hashes, never as text. A login is a signed cookie
that lasts `session_days`; it carries a piece of the password hash, so changing
someone's password signs them out everywhere.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..files import swap_in

ROLES = ("admin", "dm", "editor", "member")
SECRET_ENV = "SCRIBE_SESSION_SECRET"
MIN_PASSWORD, MAX_PASSWORD = 8, 200
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
MAX_FAILURES = 8           # wrong passwords for a name from one address ...
FAILURE_WINDOW_S = 15 * 60  # ... in this long, then that name is locked for that address until the window passes,
MAX_NAME_FAILURES = 60     # and this many for a name from anywhere lock it everywhere (guesses spread over many addresses).
# Locked per address, a stranger guessing a player's password locks only themselves out, not the player.


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    except ValueError:
        return False
    return hmac.compare_digest(got.hex(), digest)


@dataclass
class User:
    name: str
    role: str = "member"
    password: str = ""     # the scrypt hash
    character: str = ""    # the id of the character they play (config/party.toml), if any
    email: str = ""        # where tasks given to them are sent, if they gave one
    sign_outs: int = 0     # each "sign out everywhere" ends every sign-in made before it

    @property
    def admin(self) -> bool:
        return self.role == "admin"


def load_users(path: Path | None) -> dict[str, User]:
    """Users by lower-cased name. Raises ValueError on a mistake in the file."""
    if path is None or not path.exists():
        return {}
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    users: dict[str, User] = {}
    for i, entry in enumerate(data.get("user", []), 1):
        unknown = set(entry) - {"name", "role", "password", "character", "email", "sign_outs"}
        if unknown:
            raise ValueError(f"{path.name}: user {i} has unknown setting(s) {', '.join(sorted(unknown))}")
        name = str(entry.get("name", "")).strip()
        role = entry.get("role", "member")
        if not name:
            raise ValueError(f"{path.name}: user {i} has no name")
        if role not in ROLES:
            raise ValueError(f"{path.name}: {name}'s role must be {', '.join(ROLES[:-1])} or {ROLES[-1]}, not '{role}'")
        if not entry.get("password"):
            raise ValueError(f"{path.name}: {name} has no password (scribe users passwd {name})")
        if name.lower() in users:
            raise ValueError(f"{path.name}: two users are called {name}")
        try:
            sign_outs = int(entry.get("sign_outs", 0))
        except (TypeError, ValueError):
            raise ValueError(f"{path.name}: {name}'s sign_outs must be a number") from None
        users[name.lower()] = User(name, role, entry["password"], str(entry.get("character", "")).strip(),
                                   str(entry.get("email", "")).strip(), sign_outs)
    return users


def save_users(path: Path, users: list[User]) -> None:
    lines = ["# Who can sign in to the lore site. Manage it with `scribe users`;",
             "# passwords are stored as hashes. role: admin (may do everything), dm,",
             "# editor or member; what each of those may do is set on the site's",
             "# Privileges page (privileges.json). character: who they play.", ""]
    for u in users:
        lines += ["[[user]]", f"name = {json.dumps(u.name, ensure_ascii=False)}",
                  f"role = {json.dumps(u.role)}", f"password = {json.dumps(u.password)}"]
        lines += [f"character = {json.dumps(u.character)}"] if u.character else []
        lines += [f"email = {json.dumps(u.email)}"] if u.email else []
        lines += [f"sign_outs = {u.sign_outs}"] if u.sign_outs else []
        lines += [""]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")        # written whole, then swapped in: cut short, nobody could sign in
    tmp.write_text("\n".join(lines), encoding="utf-8")
    swap_in(tmp, path)


_EMAIL = re.compile(r"[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[A-Za-z]{2,}")


def check_email(address: str) -> str:
    """An email address as typed, tidied; "" takes it away. ValueError if it isn't one."""
    address = (address or "").strip()
    if address and (len(address) > 254 or not _EMAIL.fullmatch(address)):
        raise ValueError(f"'{address[:60]}' isn't an email address")
    return address


class TooManyAttempts(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Auth:
    def __init__(self, users_path: Path | None, secret_file: Path, session_days: int = 30):
        self.users_path = users_path
        self.secret_file = secret_file
        self.session_s = session_days * 86400
        self._users: tuple[float, dict[str, User]] | None = None
        self._secret: bytes | None = None
        self._failures: dict[tuple[str, str], list[float]] = {}     # (name, address) -> when they were wrong
        self._lock = threading.Lock()

    @property
    def users(self) -> dict[str, User]:
        """Re-read when the file changes, so `scribe users add` needs no restart."""
        path = self.users_path
        mtime = path.stat().st_mtime if path is not None and path.exists() else 0.0
        if self._users is None or self._users[0] != mtime:
            self._users = (mtime, load_users(path))
        return self._users[1]

    def save(self, users: list[User]) -> None:
        """Write the users file and use it at once (a removed login stops working now)."""
        save_users(self.users_path, users)
        self._users = None

    @property
    def enabled(self) -> bool:
        return bool(self.users)

    @property
    def secret(self) -> bytes:
        if self._secret is None:
            if os.environ.get(SECRET_ENV):
                self._secret = os.environ[SECRET_ENV].encode()
            else:
                if not self.secret_file.exists():
                    self.secret_file.parent.mkdir(parents=True, exist_ok=True)
                    self.secret_file.write_text(secrets.token_hex(32), encoding="utf-8")
                self._secret = self.secret_file.read_text(encoding="utf-8").strip().encode()
        return self._secret

    def login(self, name: str, password: str, address: str = "") -> User | None:
        """The user, if the password is theirs. `address`: where the sign-in comes from."""
        key = name.strip().lower()
        now = time.time()
        with self._lock:
            # old entries go, so names made up by a stranger don't pile up
            self._failures = {k: kept for k, ts in self._failures.items()
                              if (kept := [t for t in ts if now - t < FAILURE_WINDOW_S])}
            here = len(self._failures.get((key, address), []))
            anywhere = sum(len(ts) for (k, _), ts in self._failures.items() if k == key)
            if here >= MAX_FAILURES or anywhere >= MAX_NAME_FAILURES:
                raise TooManyAttempts(f"too many wrong passwords for {name}; try again in 15 minutes")
        user = self.users.get(key)
        # Hash something either way, so a wrong name takes as long as a wrong password.
        ok = check_password(password, user.password if user else hash_password(""))
        if user and ok:
            with self._lock:
                self._failures.pop((key, address), None)
            return user
        with self._lock:
            self._failures.setdefault((key, address), []).append(now)
        return None

    def _sign(self, payload: str) -> str:
        return _b64(hmac.new(self.secret, payload.encode(), hashlib.sha256).digest())

    @staticmethod
    def _key(user: User) -> str:
        """What a sign-in is signed with besides the secret: a new password, or Sign out everywhere,
        changes it, and every sign-in made before stops working. (With no sign-out yet it's as it
        always was, so nobody was signed out when sign_outs came.)"""
        return user.password[-16:] + (f"|{user.sign_outs}" if user.sign_outs else "")

    def token(self, user: User) -> str:
        payload = f"{user.name.lower()}|{int(time.time()) + self.session_s}"
        return f"{_b64(payload.encode())}.{self._sign(payload + '|' + self._key(user))}"

    def sign_out_everywhere(self, name: str) -> User:
        """End every sign-in of this login (a lost phone) without changing the password."""
        users = dict(self.users)
        user = users.get(name.strip().lower())
        if user is None:
            raise KeyError(name)
        user.sign_outs += 1
        self.save(list(users.values()))
        return user

    def set_password(self, name: str, password: str) -> User:
        """A new password: every sign-in made with the old one ends, and wrong guesses are forgotten."""
        users = dict(self.users)
        key = name.strip().lower()
        user = users.get(key)
        if user is None:
            raise KeyError(name)
        user.password = hash_password(password)
        self.save(list(users.values()))
        with self._lock:
            self._failures = {k: ts for k, ts in self._failures.items() if k[0] != key}
        return user

    def user_for(self, token: str | None) -> User | None:
        if not token or "." not in token:
            return None
        body, signature = token.rsplit(".", 1)
        try:
            name, expires = _unb64(body).decode().rsplit("|", 1)
            if int(expires) < time.time():
                return None
        except (ValueError, UnicodeDecodeError):
            return None
        user = self.users.get(name)
        if user is None:
            return None
        expected = self._sign(f"{name}|{expires}|{self._key(user)}")
        return user if hmac.compare_digest(signature, expected) else None
