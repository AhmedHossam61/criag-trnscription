"""
`scribe users` -- who can sign in to the lore site.

Usage:
    scribe users add Ahmed --admin     # asks for a password; admins may do everything
    scribe users add Hazem --dm        # the DM: runs the world
    scribe users add Rica --editor     # an editor: helps keep the lore in order
    scribe users add Seif              # a member: reads, asks and suggests changes
    scribe users role Hazem dm         # change someone's role: admin, dm, editor or member

What the DM, editors and members may do is set on the site's Privileges page.
    scribe users character Seif vaelor # who Seif plays: their Home and Vaelor's page are theirs
    scribe users email Seif seif@gmail.com   # where tasks given to Seif are sent (none takes it away)
    scribe users passwd Seif           # a new password (signs Seif out everywhere)
    scribe users signout Seif          # sign Seif out everywhere, the password kept (a lost phone)
    scribe users remove Seif
    scribe users list

With nobody in config/users.toml the site is open on this computer and refuses
everything that comes through a tunnel. A running `scribe serve` picks up
changes at once.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from ..rag.config import DEFAULT_CONFIG, load_config
from ..server.auth import ROLES, User, check_email, hash_password, load_users, save_users

MIN_PASSWORD = 8
ROLE_A = {"admin": "an admin", "dm": "a DM", "editor": "an editor", "member": "a member"}


def ask_password(name: str) -> str:
    while True:
        first = getpass.getpass(f"Password for {name}: ")
        if len(first) < MIN_PASSWORD:
            print(f"  at least {MIN_PASSWORD} characters, please")
            continue
        if getpass.getpass("Again: ") == first:
            return first
        print("  those didn't match, try again")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe users", description="Manage logins for the lore site.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add", help="add someone (asks for their password)")
    add.add_argument("name")
    kind = add.add_mutually_exclusive_group()
    kind.add_argument("--admin", action="store_true", help="may do everything, and set what the others may")
    kind.add_argument("--dm", action="store_true", help="the DM, who runs the world")
    kind.add_argument("--editor", action="store_true", help="helps keep the lore in order")
    role = sub.add_parser("role", help="make someone an admin, the DM, an editor or a member")
    role.add_argument("name")
    role.add_argument("role", choices=ROLES)
    plays = sub.add_parser("character", help="link someone to the character they play (none unlinks)")
    plays.add_argument("name")
    plays.add_argument("character", help="the character's name or page address, e.g. kael; none unlinks")
    mail = sub.add_parser("email", help="where the tasks given to someone are sent (none takes it away)")
    mail.add_argument("name")
    mail.add_argument("address", help="their email address, e.g. seif@gmail.com; none takes it away")
    sub.add_parser("passwd", help="set a new password").add_argument("name")
    sub.add_parser("signout", help="sign someone out everywhere, keeping their password (a lost phone)").add_argument("name")
    sub.add_parser("remove", help="take someone's login away").add_argument("name")
    sub.add_parser("list", help="who can sign in")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    path = config.path(config.server.users)
    if path is None:
        sys.exit("error: [server] users is empty in rag.toml; set it to config/users.toml")
    try:
        users = load_users(path)
    except ValueError as exc:
        sys.exit(f"error: {exc}")

    if args.action == "list":
        if not users:
            print(f"No logins in {path}: the site is open on this computer only.")
        for u in users.values():
            print(f"{u.name:<20} {u.role:<8} {u.character:<12} {u.email}".rstrip())
        return

    name = args.name.strip()
    key = name.lower()
    if args.action == "add":
        if key in users:
            sys.exit(f"error: {users[key].name} already has a login (scribe users passwd {name})")
        users[key] = User(name, "admin" if args.admin else "dm" if args.dm else "editor" if args.editor else "member",
                          hash_password(ask_password(name)))
        if not any(u.admin for u in users.values()):
            print("Note: nobody is an admin yet, so nobody can change the library from the site.\n"
                  "      Add yourself with --admin.")
        done = f"Added {name} ({users[key].role})."
    elif key not in users:
        sys.exit(f"error: no login called {name} (scribe users list)")
    elif args.action == "role":
        users[key].role = args.role
        done = f"{users[key].name} is now {ROLE_A[args.role]}."
        if not any(u.admin for u in users.values()):
            print("Note: nobody is an admin now, so nobody can change the library from the site.")
    elif args.action == "character":
        from ..rag.party import load_roster, slug
        wanted = "" if args.character.strip().lower() in ("", "none", "-") else slug(args.character)
        ids = [c.id for c in load_roster(config.path(config.party.roster))]
        if wanted and wanted not in ids:
            sys.exit(f"error: no character '{args.character}' in config/party.toml ({', '.join(ids)})")
        users[key].character = wanted
        done = f"{users[key].name} plays {wanted}." if wanted else f"{users[key].name} plays no character now."
    elif args.action == "email":
        try:
            users[key].email = check_email("" if args.address.strip().lower() in ("none", "-") else args.address)
        except ValueError as exc:
            sys.exit(f"error: {exc}")
        done = (f"Tasks for {users[key].name} are sent to {users[key].email}." if users[key].email
                else f"{users[key].name} has no email address now.")
    elif args.action == "passwd":
        users[key].password = hash_password(ask_password(users[key].name))
        done = f"New password set for {users[key].name}; their other sign-ins are ended."
    elif args.action == "signout":
        users[key].sign_outs += 1
        done = f"{users[key].name} is signed out everywhere; their password is the same."
    else:
        done = f"Removed {users.pop(key).name}."
        if not users:
            done += " Nobody is left, so the site is open on this computer only again."
    save_users(path, list(users.values()))
    print(done)
