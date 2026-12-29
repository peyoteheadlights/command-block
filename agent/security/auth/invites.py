"""Invites: how a moderator chooses their password."""

from __future__ import annotations

import secrets
import time
from typing import TYPE_CHECKING, Any

from .limits import INVITE_ATTEMPT
from .passwords import TOKEN_BYTES, check_new_password, hash_password, token_hash
from .people import AccountError, AuthError, InviteError

if TYPE_CHECKING:
    from .manager import AuthManager


# An invite lets a new moderator choose their password (or one who forgot
# theirs choose a new one) and sign in. It works once, for INVITE_HOURS;
# only its hash is stored, and a new invite ends the older ones.
INVITE_HOURS = 24


class Invites:
    """Makes, checks and ends invites."""

    def __init__(self, auth: AuthManager) -> None:
        self.auth = auth

    def make(self, username: str, by: str, forget_password: bool = False) -> dict[str, Any]:
        """A new invite for a moderator. ``forget_password`` also clears the
        password they have and signs them out everywhere (the owner's
        "Reset password")."""
        account = self.auth.moderators.get(username)
        if not account:
            raise AccountError(f"There is no moderator called {username}.")
        name = account["username"]
        now = time.time()
        if forget_password:
            self.auth.db.execute(
                "UPDATE accounts SET password_hash = '' WHERE username = ?", (name,)
            )
            self.auth.moderators.record(name)
            self.auth.sessions.end("user = ?", (name,))
            self.auth.db.audit("helper_password_forgotten", user=by, target=name)
        elif account["password_hash"]:
            raise AccountError(f"{name} has a password already. Reset it to send a new invite.")
        self._end(name, now)
        token = secrets.token_urlsafe(TOKEN_BYTES)
        expires = now + INVITE_HOURS * 3600
        self.auth.db.insert(
            "invites",
            {
                "token_hash": token_hash(token),
                "username": name,
                "created_at": now,
                "created_by": by,
                "expires_at": expires,
            },
        )
        self.auth.db.audit("helper_invited", user=by, target=name)
        return {"token": token, "username": name, "expires_at": expires}

    def _end(self, name: str, now: float) -> int:
        cur = self.auth.db.execute(
            "UPDATE invites SET cancelled_at = ? "
            "WHERE username = ? AND used_at IS NULL AND cancelled_at IS NULL",
            (now, name),
        )
        return cur.rowcount

    def cancel(self, username: str, by: str) -> int:
        account = self.auth.moderators.get(username)
        if not account:
            raise AccountError(f"There is no moderator called {username}.")
        ended = self._end(account["username"], time.time())
        self.auth.db.audit("helper_invite_cancelled", user=by, target=account["username"])
        return ended

    def waiting(self, username: str) -> dict[str, Any] | None:
        """The invite a moderator hasn't used yet, if there is one."""
        return self.auth.db.query_one(
            "SELECT created_at, expires_at FROM invites WHERE username = ? AND used_at IS NULL "
            "AND cancelled_at IS NULL AND expires_at > ? ORDER BY created_at DESC LIMIT 1",
            (username, time.time()),
        )

    def _usable(self, token: str, source_ip: str) -> dict[str, Any]:
        """The invite a token belongs to, or why it can't be used. Wrong
        tokens count as failed sign-ins, so guessing is locked out."""
        self.auth.login_rate.check(f"login:{source_ip or 'unknown'}")
        remaining = self.auth.lockouts.invites_wait(source_ip)
        if remaining:
            raise AuthError(
                f"Too many failed attempts. Try again in {int(remaining / 60) + 1} minutes.",
                status=429,
                retry_after=int(remaining),
            )
        row = self.auth.db.query_one(
            "SELECT * FROM invites WHERE token_hash = ?", (token_hash(token or ""),)
        )
        if row is None:
            self.auth.lockouts.record(INVITE_ATTEMPT, source_ip, False)
            raise InviteError("unknown", "That invite isn't right. Ask the owner for a new one.")
        if row["used_at"] is not None:
            raise InviteError(
                "used", "This invite has been used already. Ask the owner for a new one."
            )
        if row["cancelled_at"] is not None:
            raise InviteError(
                "cancelled", "The owner cancelled this invite. Ask them for a new one."
            )
        if row["expires_at"] < time.time():
            raise InviteError("expired", "This invite has run out. Ask the owner for a new one.")
        if not self.auth.moderators.get(row["username"]):
            raise InviteError(
                "cancelled", "The owner cancelled this invite. Ask them for a new one."
            )
        return row

    def check(self, token: str, source_ip: str = "") -> dict[str, Any]:
        row = self._usable(token, source_ip)
        return {"username": row["username"], "expires_at": row["expires_at"]}

    def accept(
        self, token: str, password: str, source_ip: str = "", label: str = ""
    ) -> dict[str, Any]:
        """Set the password an invite is for and sign in, until signed out
        (only the phone app opens invites)."""
        row = self._usable(token, source_ip)
        try:
            encoded = hash_password(check_new_password(password))
        except ValueError as exc:
            raise AccountError(str(exc)) from exc
        now = time.time()
        name = row["username"]
        cur = self.auth.db.execute(
            "UPDATE invites SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
            (now, row["token_hash"]),
        )
        if cur.rowcount != 1:  # used by someone else a moment ago
            raise InviteError(
                "used", "This invite has been used already. Ask the owner for a new one."
            )
        self.auth.db.execute(
            "UPDATE accounts SET password_hash = ?, password_changed_at = ? WHERE username = ?",
            (encoded, now, name),
        )
        self.auth.moderators.record(name)
        self.auth.db.audit("helper_invite_used", user=name, source_ip=source_ip, detail=label[:80])
        self.auth.lockouts.record(name, source_ip, True)
        return self.auth.sessions.start(
            name, "helper", source_ip=source_ip, label=label, remember=True, until_signed_out=True
        )
