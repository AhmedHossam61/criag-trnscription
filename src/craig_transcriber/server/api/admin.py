"""
For admins: the health panel, backups, logins and privileges.
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ...rag.rules import BROKEN, _read_json
from ..auth import ROLES
from ..privileges import PRIVILEGES, ROLE_ABOUT
from ..restore import Restore
from ..shared import BringBack, LOW_DISK, LinkRequest, PrivilegeRequest, RoleRequest, STORES, ShareRequest, sentence
from . import Site


def install(app: FastAPI, site: Site) -> None:
    _character, auth, backups, config, engine = site._character, site.auth, site.backups, site.config, site.engine
    lore, privileges, require_admin, signed_in = site.lore, site.privileges, site.require_admin, site.signed_in
    state, usage, who = site.state, site.usage, site.who

    # -- backups (backup.py): admins see them, make one now, and download one -------------

    def backups_view() -> dict:
        if backups is None:
            return {"on": False, "backups": []}
        return {"on": True, "backups": backups.list(), "hour": config.server.backup_hour,
                "kept": config.server.backups_kept, "folder": config.server.backups, "error": backups.error}

    @app.get("/api/health")
    def health(request: Request):
        """For admins, on People: what's wrong or running out, in one place instead of the console."""
        require_admin(request, "see how the site is doing")
        ai = [{"model": p.model, "keys": p.pool.report()}
              for p in getattr(engine.llm, "providers", [engine.llm]) if getattr(p, "pool", None) is not None]
        made = backups.list() if backups else []
        disk = shutil.disk_usage(config.root)
        status = engine.status()
        return {"ai": ai, "llm": status["llm"],
                "backup": {"on": backups is not None, "last": made[0] if made else None,
                           "error": backups.error if backups else "", "hour": config.server.backup_hour},
                "disk": {"free": disk.free, "total": disk.total, "low": disk.free < LOW_DISK},
                "startup_error": state["warmup_error"], "index_stale": status["index_stale"],
                "models_loaded": status["models_loaded"], "broken": broken_files(), "usage": usage.today()}

    @app.put("/api/usage/share")
    def usage_share(request: Request, req: ShareRequest):
        """How many questions a day each player may ask (0: no limit); admins."""
        require_admin(request, "set each player's share of the AI calls")
        try:
            usage.set_share(req.share)
        except ValueError as exc:
            raise HTTPException(422, sentence(str(exc))) from exc
        return usage.today()

    def broken_files() -> list[dict]:
        """The site's files that can't be read, each left out of its page until fixed by hand (rules.BROKEN)."""
        for part in STORES:
            top = config.root / part
            for path in top.rglob("*.json") if top.is_dir() else ():
                if ".deleted" not in path.parts:
                    _read_json(path)
        root = config.root.resolve()
        out = []
        for name, why in sorted(BROKEN.items()):
            path = Path(name)
            if not path.exists():
                continue
            shown = path.resolve().relative_to(root).as_posix() if path.resolve().is_relative_to(root) else name
            out.append({"file": shown, "error": why})
        return out

    @app.get("/api/backups")
    def backups_list(request: Request):
        require_admin(request, "see the backups")
        return backups_view()

    @app.post("/api/backups")
    def backups_make(request: Request):
        require_admin(request, "back up the site")
        if backups is None:
            raise HTTPException(400, "Backups are off: set `backups` under [server] in config/rag.toml.")
        try:
            made = backups.make(who(request))
        except OSError as exc:
            raise HTTPException(500, f"The backup didn't work: {exc}") from exc
        return backups_view() | {"made": made}

    restore = Restore(config.root, backups, lore) if backups else None

    def restore_call(fn):
        if restore is None:
            raise HTTPException(400, "Backups are off: set `backups` under [server] in config/rag.toml.")
        try:
            return fn()
        except KeyError as exc:
            raise HTTPException(404, "no such backup, or nothing like that in it") from exc
        except zipfile.BadZipFile as exc:
            raise HTTPException(409, "That backup can't be opened: the zip is damaged.") from exc

    @app.get("/api/backups/{name}/things")
    def backup_things(request: Request, name: str):
        """What one backup holds that today's site doesn't, or holds otherwise (E7)."""
        require_admin(request, "bring things back from a backup")
        return {"things": restore_call(lambda: restore.things(name))}

    @app.post("/api/backups/{name}/things")
    def backup_bring_back(request: Request, name: str, req: BringBack):
        """One thing from a backup, as it was then; today's copy kept beside the backups."""
        require_admin(request, "bring things back from a backup")
        out = restore_call(lambda: restore.bring_back(name, req.thing))
        try:                                # the chats search what's back, not the text it replaced
            engine.reindex(progress=lambda _msg: None)
        except RuntimeError:                # someone else's re-index: go in after it
            site._reindex_soon()
        return out

    @app.get("/api/backups/{name}", include_in_schema=False)
    def backup_file(request: Request, name: str):
        require_admin(request, "download a backup")
        try:
            path = backups.path(name) if backups else None
        except KeyError:
            path = None
        if path is None or not path.is_file():
            raise HTTPException(404, "no such backup")
        return FileResponse(path, media_type="application/zip", filename=name)

    @app.get("/api/users")
    def list_users(request: Request):
        """Who can sign in, for the admins' People page. Passwords never leave the server."""
        require_admin(request, "see who can sign in")
        me = request.state.user
        return {"users": [{"name": u.name, "role": u.role, "character": u.character or None, "email": u.email,
                           "you": bool(me) and u.name == me.name} for u in auth.users.values()]}

    @app.delete("/api/users/{name}")
    def remove_user(request: Request, name: str):
        """An admin takes someone's login away; they are signed out at once. Admins can't remove
        themselves, so there is always one left."""
        require_admin(request, "remove people")
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        me = request.state.user
        if me and key == me.name.lower():
            raise HTTPException(400, "you can't remove yourself here; another admin can")
        gone = users.pop(key)
        auth.save(list(users.values()))
        if getattr(site, "ideas", None):             # their AI plan ideas aren't the next same-named login's
            site.ideas.forget(gone.name)
        site.presence.forget(gone.name)
        return {"removed": gone.name}

    @app.post("/api/users/{name}/sign-out")
    def sign_out_user(request: Request, name: str):
        """An admin ends every sign-in of someone's (a lost phone), their password kept."""
        require_admin(request, "sign people out")
        me = request.state.user
        try:
            user = auth.sign_out_everywhere(name)
        except KeyError:
            raise HTTPException(404, f"no login called {name}") from None
        response = JSONResponse({"signed_out": user.name})
        return signed_in(request, response, user) if me and me.name.lower() == user.name.lower() else response

    @app.put("/api/users/{name}/character")
    def link_character(request: Request, name: str, req: LinkRequest):
        """An admin says who someone plays: their Home and that character's page become theirs."""
        require_admin(request, "link logins to characters")
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        character = _character(req.character).id if req.character else ""
        users[key].character = character
        auth.save(list(users.values()))
        return {"name": users[key].name, "character": character or None}

    # -- privileges: what each role may do, and who has which role (admins) ------

    def privileges_view(request: Request) -> dict:
        grid, me = privileges.grid(), request.state.user
        return {"privileges": [{"key": k, "group": p.group, "label": p.label, "about": p.about}
                               for k, p in PRIVILEGES.items()],
                "roles": [{"key": r, "about": ROLE_ABOUT[r], "can": grid[r],
                           "changed": r != "admin" and privileges.changed(r)} for r in ROLES],
                "users": [{"name": u.name, "role": u.role, "you": bool(me) and u.name == me.name}
                          for u in auth.users.values()]}

    @app.get("/api/privileges")
    def privileges_get(request: Request):
        require_admin(request, "see the privileges")
        return privileges_view(request)

    @app.put("/api/privileges")
    def privileges_turn(request: Request, req: PrivilegeRequest):
        """One switch: the role may do it from their next click on."""
        require_admin(request, "change the privileges")
        try:
            privileges.turn(req.role, req.privilege, req.on)
        except KeyError as exc:
            raise HTTPException(404, f"no role or privilege called {exc.args[0]}") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return privileges_view(request)

    @app.post("/api/privileges/{role}/reset")
    def privileges_reset(request: Request, role: str):
        require_admin(request, "change the privileges")
        try:
            privileges.reset(role)
        except KeyError as exc:
            raise HTTPException(404, f"no role called {role} to reset") from exc
        return privileges_view(request)

    @app.put("/api/users/{name}/role")
    def change_role(request: Request, name: str, req: RoleRequest):
        """An admin gives someone a role. Not their own, so there is always an admin left."""
        require_admin(request, "give roles")
        if req.role not in ROLES:
            raise HTTPException(422, f"a role is {', '.join(ROLES[:-1])} or {ROLES[-1]}")
        users = dict(auth.users)
        key = name.strip().lower()
        if key not in users:
            raise HTTPException(404, f"no login called {name}")
        me = request.state.user
        if me and key == me.name.lower():
            raise HTTPException(400, "you can't change your own role; another admin can")
        users[key].role = req.role
        auth.save(list(users.values()))
        return privileges_view(request)
