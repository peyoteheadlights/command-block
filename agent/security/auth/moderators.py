"""The moderators' accounts, shared by the owner's PCs."""

from __future__ import annotations

import json
import re
import secrets
import time
from typing import TYPE_CHECKING, Any

from .passwords import check_new_password, hash_password, live_session, verify_password
from .people import Access, AccountError, AuthError, Principal, has_access

if TYPE_CHECKING:
    from .manager import AuthManager


# A helper's sign-in name: short, and safe to show anywhere.
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,31}$")
MAX_HELPERS = 20

# One "account" record (name, password hash), shared and newest-wins, and
# one "grants" record per PC: what they may do on that PC's servers,
# written only by that PC.
ACCOUNT_FIELDS = (
    "username",
    "password_hash",
    "role",
    "created_at",
    "created_by",
    "password_changed_at",
)
GRANT_FIELDS = ("servers", "grants", "new_server_grants", "pc_grants")


class Moderators:
    """Adds, changes and removes moderators, and keeps their signed records."""

    def __init__(self, auth: AuthManager) -> None:
        self.auth = auth

    @staticmethod
    def _row(row: dict[str, Any]) -> dict[str, Any]:
        # Helpers from before per-server permissions were given theirs by
        # database migration 14.
        servers = json.loads(row["servers"]) if row.get("servers") else None
        new_server = frozenset(json.loads(row.get("new_server_grants") or "[]"))
        grants = {sid: frozenset(p) for sid, p in json.loads(row.get("grants") or "{}").items()}
        pc = frozenset(json.loads(row.get("pc_grants") or "[]"))
        access = Access(grants=grants, all_servers=servers is None, new_server=new_server, pc=pc)
        return {
            **row,
            "servers": frozenset(servers) if servers is not None else None,
            "access": access,
        }

    def _save_access(self, name: str, access: Access) -> None:
        self.auth.db.execute(
            "UPDATE accounts SET servers = ?, grants = ?, new_server_grants = ?, pc_grants = ? "
            "WHERE username = ?",
            (
                None if access.all_servers else json.dumps(sorted(access.grants)),
                json.dumps({sid: sorted(p) for sid, p in sorted(access.grants.items())}),
                json.dumps(sorted(access.new_server)),
                json.dumps(sorted(access.pc)),
                name,
            ),
        )
        self.record(name)

    def record(self, row_or_name: dict[str, Any] | str, made: str | None = None) -> None:
        row = (
            row_or_name
            if isinstance(row_or_name, dict)
            else self.auth.db.query_one("SELECT * FROM accounts WHERE username = ?", (row_or_name,))
        )
        if not row:
            return
        old = self.auth.records.get("account", row["id"])
        body = {k: row.get(k) for k in ACCOUNT_FIELDS}
        body["made"] = (
            made or (old["body"].get("made") if old else None) or self.auth.records.clock.now()
        )
        if not old or {k: old["body"].get(k) for k in body} != body:
            self.auth.records.put("account", row["id"], body)
        self._record_grants(row)

    def _record_grants(self, row: dict[str, Any]) -> None:
        key = f"{self.auth.records.pc}:{row['id']}"
        body = {k: row.get(k) for k in GRANT_FIELDS}
        old = self.auth.records.get("grants", key)
        if not old or old["body"] != body:
            self.auth.records.put("grants", key, body)

    def _signed(self, row: dict[str, Any]) -> bool:
        """The row matches its signed records (a row changed straight in the
        database file doesn't)."""
        record = self.auth.records.get("account", row.get("id") or "")
        grants = self.auth.records.get("grants", f"{self.auth.records.pc}:{row.get('id')}")
        ok = (
            record is not None
            and grants is not None
            and all(record["body"].get(k) == row.get(k) for k in ("username", "password_hash"))
            and grants["body"] == {k: row.get(k) for k in GRANT_FIELDS}
        )
        if not ok:
            self.auth.records._tell("account", row.get("id") or "")
        return ok

    def apply(self, record: dict[str, Any], old: dict[str, Any] | None) -> None:
        """A moderator added, changed or removed on another PC."""
        rid, body = record["key"], record["body"]
        here = self.auth.db.query_one("SELECT * FROM accounts WHERE id = ?", (rid,))
        if record["removed"]:
            if here:
                self._drop(here["username"])
            return
        name = str(body.get("username") or "")
        clash = self.auth.db.query_one(
            "SELECT * FROM accounts WHERE username = ? AND id != ?", (name, rid)
        )
        if clash is not None:
            name = self._settle_clash(clash, rid, body)
        fields = {k: body.get(k) for k in ACCOUNT_FIELDS}
        fields["username"] = name
        if here is None:
            self.auth.db.insert(
                "accounts",
                {
                    **fields,
                    "id": rid,
                    "servers": "[]",
                    "grants": "{}",
                    "new_server_grants": "[]",
                    "pc_grants": "[]",
                },
            )
        else:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.auth.db.execute(
                f"UPDATE accounts SET {sets} WHERE id = ?", (*fields.values(), rid)
            )
            if here["username"] != name:
                self._renamed(rid, here["username"], name)
        if name != body.get("username"):
            self.record(name, made=body.get("made"))
        else:
            row = self.auth.db.query_one("SELECT * FROM accounts WHERE id = ?", (rid,))
            assert row is not None  # written just above
            self._record_grants(row)

    def _settle_clash(self, clash: dict[str, Any], rid: str, body: dict[str, Any]) -> str:
        """Two moderators with one name, made on two PCs apart: the older
        keeps it, the newer becomes "Sam 2", and the owner is told. Every PC
        decides the same way."""
        theirs = (str(body.get("made") or ""), rid)
        mine_record = self.auth.records.get("account", clash["id"])
        mine = (str((mine_record or {"body": {}})["body"].get("made") or ""), clash["id"])
        name = str(body.get("username"))
        number = 2
        # A sign-in name has no spaces, so "Sam" becomes "Sam2".
        while self.auth.db.query_one(
            "SELECT 1 FROM accounts WHERE username = ?", (f"{name}{number}",)
        ):
            number += 1
        new_name = f"{name[: 32 - len(str(number))]}{number}"
        self.auth.publish(
            "moderator_renamed",
            f"Two moderators were both called {name}. The newer one is now {new_name}.",
            username=name,
            renamed=new_name,
        )
        if theirs > mine:
            return new_name
        self.auth.db.execute(
            "UPDATE accounts SET username = ? WHERE id = ?", (new_name, clash["id"])
        )
        self._renamed(clash["id"], name, new_name)
        self.record(new_name)
        return name

    def _renamed(self, rid: str, old: str, new: str) -> None:
        keys = self.auth.db.query(
            "SELECT key FROM sync_records WHERE kind = 'session' "
            "AND json_extract(body, '$.account') = ?",
            (rid,),
        )
        for row in keys:
            self.auth.db.execute(
                "UPDATE sessions SET user = ? WHERE token_hash = ?", (new, row["key"])
            )
        self.auth.db.execute("UPDATE invites SET username = ? WHERE username = ?", (new, old))

    def get(self, username: str) -> dict[str, Any] | None:
        row = self.auth.db.query_one(
            "SELECT * FROM accounts WHERE username = ?", ((username or "")[:64],)
        )
        return self._row(row) if row and self._signed(row) else None

    def all(self) -> list[dict[str, Any]]:
        """Every helper, without the password hashes."""
        rows = self.auth.db.query("SELECT * FROM accounts ORDER BY username COLLATE NOCASE")
        out = []
        for row in rows:
            if not self._signed(row):
                continue
            account = self._row(row)
            sessions = self.auth.db.query_one(
                "SELECT COUNT(*) AS n, MAX(last_used) AS last FROM sessions "
                f"WHERE user = ? AND {live_session()}",
                (account["username"], time.time()),
            ) or {"n": 0, "last": None}
            last_login = self.auth.db.query_one(
                "SELECT MAX(ts) AS ts FROM login_attempts WHERE user = ? AND success = 1",
                (account["username"],),
            )
            out.append(
                {
                    "username": account["username"],
                    "role": account["role"],
                    "servers": sorted(account["servers"])
                    if account["servers"] is not None
                    else None,
                    "access": account["access"],
                    # No password yet: they haven't used their invite.
                    "invite_waiting": not account["password_hash"],
                    "invite": self.auth.invites.waiting(account["username"]),
                    "created_at": account["created_at"],
                    "created_by": account["created_by"],
                    "password_changed_at": account["password_changed_at"],
                    "active_sessions": int(sessions["n"] or 0),
                    "last_used": sessions["last"],
                    "last_sign_in": last_login["ts"] if last_login else None,
                }
            )
        return out

    def create(
        self,
        username: str,
        password: str | None,
        servers: list[str] | None,
        by: str,
        permissions: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """A new moderator with ``permissions`` (default: "Look after it") on
        each of ``servers``, or on every server now and later when None."""
        from ..permissions import LOOK_AFTER_IT

        username = (username or "").strip()
        if not USERNAME_RE.match(username):
            raise AccountError(
                "A username is 2 to 32 letters, numbers, dots, dashes or underscores, "
                "starting with a letter or number."
            )
        if self.auth.is_owner_name(username) or username.lower() == "api-token":
            raise AccountError("That name is already taken.")
        if self.get(username):
            raise AccountError(f"There is already a moderator called {username}.")
        count = self.auth.db.query_one("SELECT COUNT(*) AS n FROM accounts") or {"n": 0}
        if int(count["n"]) >= MAX_HELPERS:
            raise AccountError(f"There can be at most {MAX_HELPERS} moderators.")
        # No password: the moderator chooses one with an invite.
        encoded = hash_password(check_new_password(password)) if password is not None else ""
        now = time.time()
        given = LOOK_AFTER_IT if permissions is None else permissions
        self.auth.db.insert(
            "accounts",
            {
                "username": username,
                "password_hash": encoded,
                "role": "helper",
                "servers": json.dumps(sorted(servers)) if servers is not None else None,
                "grants": json.dumps({sid: sorted(given) for sid in sorted(servers or ())}),
                "new_server_grants": json.dumps(sorted(given)),
                "created_at": now,
                "created_by": by,
                "password_changed_at": now,
                "id": secrets.token_hex(8),
            },
        )
        self.record(username)
        self.auth.db.audit("helper_added", user=by, target=username)
        return self.get(username) or {}

    def update(
        self,
        username: str,
        by: str,
        servers: list[str] | None | bool = False,
        password: str | None = None,
        grants: dict[str, frozenset[str]] | None = None,
        all_servers: bool | None = None,
        new_server: frozenset[str] | None = None,
        pc: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Change a moderator's servers or permissions, or set a new password,
        which signs them out everywhere.

        ``grants`` sets the permissions on the servers it names and leaves
        the others as they are (an empty set hides that server).
        ``all_servers`` and ``new_server`` decide what the servers it doesn't
        name get. ``servers`` is the older form (False: leave as is): a list
        limits the moderator to those servers, keeping what they had on each
        ("Look after it" where they had nothing); None is every server."""
        from ..permissions import LOOK_AFTER_IT

        account = self.get(username)
        if not account:
            raise AccountError(f"There is no moderator called {username}.")
        name = account["username"]
        access: Access = account["access"]
        before = access
        if servers is not False:
            if isinstance(servers, list):
                access = Access(
                    grants={sid: access.on(sid) or LOOK_AFTER_IT for sid in servers},
                    all_servers=False,
                    new_server=access.new_server,
                    pc=access.pc,
                )
            else:
                access = Access(
                    grants=access.grants,
                    all_servers=True,
                    new_server=access.new_server,
                    pc=access.pc,
                )
        if (
            grants is not None
            or all_servers is not None
            or new_server is not None
            or pc is not None
        ):
            access = Access(
                grants={**access.grants, **(grants or {})},
                all_servers=access.all_servers if all_servers is None else all_servers,
                new_server=access.new_server if new_server is None else new_server,
                pc=access.pc if pc is None else pc,
            )
        if access != before:
            self._save_access(name, access)
            self.auth.db.audit(
                "helper_permissions",
                user=by,
                target=name,
                detail=json.dumps(
                    {
                        "servers": sorted(access.grants) if not access.all_servers else "all",
                        "changed": sorted((grants or {}).keys()),
                        "pc": sorted(access.pc),
                    }
                ),
            )
        if password is not None:
            encoded = hash_password(check_new_password(password))
            self.auth.db.execute(
                "UPDATE accounts SET password_hash = ?, password_changed_at = ? WHERE username = ?",
                (encoded, time.time(), name),
            )
            self.record(name)
            self.auth.sessions.end("user = ?", (name,))
            self.auth.db.audit("helper_password_set", user=by, target=name)
        if self.auth.joined() and not self.can_see_anything(name):
            # Taken off their last server on any PC: gone everywhere.
            self.delete(name, by)
            return {"username": name, "removed": True}
        return self.get(name) or {}

    def can_see_anything(self, name: str) -> bool:
        """Whether a moderator has any server or PC permission on any PC."""
        row = self.auth.db.query_one("SELECT * FROM accounts WHERE username = ?", (name,))
        return row is not None and (has_access(row) or self.can_see_anything_elsewhere(name))

    def can_see_anything_elsewhere(self, name: str) -> bool:
        row = self.auth.db.query_one("SELECT id FROM accounts WHERE username = ?", (name,))
        return row is not None and any(
            has_access(r["body"])
            for r in self.auth.records.all("grants")
            if r["key"].endswith(f":{row['id']}") and not r["key"].startswith(self.auth.records.pc)
        )

    def delete(self, username: str, by: str) -> str:
        account = self.get(username)
        if not account:
            raise AccountError(f"There is no moderator called {username}.")
        name = account["username"]
        self.auth.sessions.end("user = ?", (name,))
        row = self.auth.db.query_one("SELECT id FROM accounts WHERE username = ?", (name,))
        if row:
            self.auth.records.remove("account", row["id"])
            self.auth.records.remove("grants", f"{self.auth.records.pc}:{row['id']}")
        self._drop(name)
        self.auth.db.audit("helper_removed", user=by, target=name)
        return name

    def _drop(self, name: str) -> None:
        self.auth.db.execute("DELETE FROM accounts WHERE username = ?", (name,))
        self.auth.db.execute("DELETE FROM sessions WHERE user = ?", (name,))
        self.auth.db.execute("DELETE FROM invites WHERE username = ?", (name,))

    def change_own_password(self, principal: Principal, current: str, new: str) -> None:
        """A helper changing their own password. Their other sessions end;
        this one stays signed in."""
        if principal.is_owner:
            raise AccountError(
                "The owner password is changed on the server PC: run "
                "python -m installer.reset_password there."
            )
        account = self.get(principal.user)
        if not account or not verify_password(current or "", account["password_hash"]):
            raise AuthError("Your current password isn't right.", status=400)
        encoded = hash_password(check_new_password(new))
        self.auth.db.execute(
            "UPDATE accounts SET password_hash = ?, password_changed_at = ? WHERE username = ?",
            (encoded, time.time(), account["username"]),
        )
        self.record(account["username"])
        self.auth.sessions.end(
            "user = ? AND token_hash != ?", (account["username"], principal.token_hash or "")
        )
        self.auth.db.audit("password_changed", user=account["username"])
