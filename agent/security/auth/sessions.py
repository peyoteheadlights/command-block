"""Sign-ins in force: the devices each account is signed in on, shared by the
owner's PCs.
"""

from __future__ import annotations

import re
import secrets
import time
from typing import TYPE_CHECKING, Any

from .passwords import (
    TOKEN_BYTES,
    live_session,
    token_hash,
)
from .people import TAMPERED, AuthError, Principal

if TYPE_CHECKING:
    from .manager import AuthManager


class Sessions:
    """Starts, checks, renews and ends sign-ins."""

    def __init__(self, auth: AuthManager) -> None:
        self.auth = auth

    def start(
        self,
        username: str,
        role: str,
        source_ip: str,
        label: str,
        remember: bool,
        until_signed_out: bool,
    ) -> dict[str, Any]:
        token = secrets.token_urlsafe(TOKEN_BYTES)
        expires = time.time() + self.lifetime(remember)
        row = {
            "token_hash": token_hash(token),
            "user": username,
            "created_at": time.time(),
            "expires_at": expires,
            "last_used": time.time(),
            "source_ip": source_ip,
            "label": label[:80],
            "remember": 1 if remember or until_signed_out else 0,
            "until_signed_out": 1 if until_signed_out else 0,
        }
        self.auth.db.insert("sessions", row)
        self.record(row)
        self.auth.db.audit("login", user=username, source_ip=source_ip)
        self.purge_expired()
        return {
            "token": token,
            "user": username,
            "expires_at": None if until_signed_out else expires,
            "role": role,
            "remember": bool(remember),
        }

    # -- signed-in devices, shared by the owner's PCs ---------------------
    def account_id(self, user: str) -> str | None:
        if self.auth.is_owner_name(user):
            return "owner"
        row = self.auth.db.query_one("SELECT id FROM accounts WHERE username = ?", (user,))
        return row["id"] if row else None

    def record(self, row: dict[str, Any], created: str | None = None) -> None:
        """A sign-in's record: the same token then works on every PC. Only
        what never changes is shared; last use and expiry renew per PC."""
        self.auth.records.put(
            "session",
            row["token_hash"],
            {
                "user": row["user"],
                "account": self.account_id(row["user"]),
                "created": created or self.auth.records.clock.now(),
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "remember": int(row["remember"] or 0),
                "until_signed_out": int(row["until_signed_out"] or 0),
                "label": row.get("label") or "",
                "source_ip": row.get("source_ip") or "",
            },
        )

    def end(self, where: str, params: tuple = ()) -> int:
        """Sign these out on every PC: each gets a "removed" marker."""
        rows = self.auth.db.query(f"SELECT token_hash FROM sessions WHERE {where}", params)
        for row in rows:
            self.auth.records.remove("session", row["token_hash"])
            self.auth.db.execute("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
        return len(rows)

    def forget(self, digest: str) -> None:
        """An expired sign-in, gone here only."""
        self.auth.db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
        self.auth.records.drop("session", digest)

    def apply(self, record: dict[str, Any], old: dict[str, Any] | None) -> None:
        digest, body = record["key"], record["body"]
        if record["removed"]:
            self.auth.db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            return
        if not body.get("until_signed_out") and float(body.get("expires_at") or 0) < time.time():
            return
        user = body.get("user") or ""
        if body.get("account") == "owner":
            user = self.auth.owner_username
        elif body.get("account"):
            found = self.auth.db.query_one(
                "SELECT username FROM accounts WHERE id = ?", (body["account"],)
            )
            if not found:
                return
            user = found["username"]
        self.auth.db.execute(
            "INSERT OR IGNORE INTO sessions (token_hash, user, created_at, expires_at, last_used, "
            "source_ip, label, remember, until_signed_out) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                digest,
                user,
                body.get("created_at") or time.time(),
                body.get("expires_at") or 0,
                body.get("created_at"),
                body.get("source_ip") or "",
                body.get("label") or "",
                int(body.get("remember") or 0),
                int(body.get("until_signed_out") or 0),
            ),
        )

    def lifetime(self, remember: bool) -> float:
        security = self.auth.config.security
        return security.remember_days * 86400 if remember else security.session_hours * 3600

    def principal(self, digest: str) -> Principal:
        row = self.auth.db.query_one("SELECT * FROM sessions WHERE token_hash = ?", (digest,))
        if not row:
            raise AuthError("You've been signed out. Sign in again.")
        kept = bool(row.get("until_signed_out"))
        if not kept and row["expires_at"] < time.time():
            self.forget(digest)
            raise AuthError("Your session has expired. Sign in again.")
        record = self.auth.records.get("session", digest)
        if record is None or record["body"].get("account") != self.account_id(row["user"]):
            if record is None and self.auth.records.raw("session", digest) is None:
                self.auth.record_tampered("session")
            raise AuthError(TAMPERED)
        role, access = self.auth.role_of(row["user"])
        if role is None:
            # The helper account was removed: its sessions end with it.
            self.auth.db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            raise AuthError("You've been signed out. Sign in again.")
        if role == "owner" and record["body"].get("created", "") < self.auth.owner()["changed"]:
            # Made before the owner password last changed: that ends it.
            self.auth.db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            raise AuthError("You've been signed out. Sign in again.")
        now = time.time()
        expires_at = row["expires_at"]
        if row.get("remember") or kept:
            # A kept sign-in lasts remember_days from its last use.
            expires_at = max(expires_at, now + self.lifetime(True))
        self.auth.db.execute(
            "UPDATE sessions SET last_used = ?, expires_at = ? WHERE token_hash = ?",
            (now, expires_at, digest),
        )
        row["expires_at"] = expires_at
        return Principal(
            user=row["user"],
            kind="session",
            token_hash=digest,
            expires_at=None if kept else row["expires_at"],
            role=role,
            access=access,
        )

    def rotate(self, principal: Principal, source_ip: str = "") -> dict[str, Any]:
        """Issue a fresh session token and invalidate the current one."""
        if principal.kind != "session" or not principal.token_hash:
            raise AuthError("Only a signed-in device can be given a new key.", status=400)
        old = (
            self.auth.db.query_one(
                "SELECT label, remember, until_signed_out, alerts, wake_key_hash FROM sessions "
                "WHERE token_hash = ?",
                (principal.token_hash,),
            )
            or {}
        )
        remember = bool(old.get("remember"))
        kept = bool(old.get("until_signed_out"))
        token = secrets.token_urlsafe(TOKEN_BYTES)
        expires = time.time() + self.lifetime(remember)
        made = self.auth.records.get("session", principal.token_hash)
        new_row = {
            "token_hash": token_hash(token),
            "user": principal.user,
            "created_at": time.time(),
            "expires_at": expires,
            "last_used": time.time(),
            "source_ip": source_ip,
            # The same device keeps its name on the Security page.
            "label": old.get("label") or "rotated",
            "remember": 1 if remember else 0,
            "until_signed_out": 1 if kept else 0,
            # The device's own alerts and wake key stay with it.
            "alerts": old.get("alerts"),
            "wake_key_hash": old.get("wake_key_hash"),
        }
        self.auth.db.insert("sessions", new_row)
        # Still from before any later password change, like the old one.
        self.record(new_row, created=made["body"].get("created") if made else None)
        # So does its phone's push address (fcm.phones joins on the session).
        self.auth.db.execute(
            "UPDATE app_phones SET session = ? WHERE session = ?",
            (token_hash(token), principal.token_hash),
        )
        self.end("token_hash = ?", (principal.token_hash,))
        self.auth.db.audit("token_rotate", user=principal.user, source_ip=source_ip)
        return {"token": token, "expires_at": None if kept else expires}

    def logout(self, principal: Principal) -> None:
        if principal.token_hash:
            self.end("token_hash = ?", (principal.token_hash,))
            self.auth.db.audit("logout", user=principal.user)

    def revoke_all(self, user: str | None = None) -> int:
        # "Sign out everywhere": every PC the owner has, too.
        ended = self.end("user = ?", (user,)) if user else self.end("1 = 1")
        self.auth.db.audit("sessions_revoked", user=user or "all")
        return ended

    def purge_expired(self) -> int:
        rows = self.auth.db.query(
            "SELECT token_hash FROM sessions WHERE expires_at < ? AND until_signed_out = 0",
            (time.time(),),
        )
        for row in rows:
            self.forget(row["token_hash"])
        return len(rows)

    # -- signed-in devices ------------------------------------------------
    @staticmethod
    def session_id(digest: str) -> str:
        """A short id for one sign-in: enough to tell them apart, never
        enough to use as a token (it is part of the token's hash)."""
        return digest[:16]

    def devices(self, principal: Principal) -> list[dict[str, Any]]:
        """Signed-in devices: every account's for the owner, a helper's own."""
        rows = self.auth.db.query(
            "SELECT token_hash, user, created_at, expires_at, last_used, source_ip, label, "
            "remember, until_signed_out FROM sessions "
            f"WHERE {live_session()} ORDER BY last_used DESC",
            (time.time(),),
        )
        out = []
        for row in rows:
            if not principal.is_owner and row["user"] != principal.user:
                continue
            digest = row.pop("token_hash")
            if row.pop("until_signed_out"):
                row["expires_at"] = None  # until it is signed out
            out.append(
                {
                    **row,
                    "id": self.session_id(digest),
                    "remember": bool(row["remember"]),
                    "current": digest == principal.token_hash,
                }
            )
        return out

    def sign_out_device(self, principal: Principal, session_id: str) -> dict[str, Any]:
        """End one sign-in. A helper can only end their own."""
        if not re.fullmatch(r"[0-9a-f]{16}", session_id or ""):
            raise AuthError("There's no such sign-in.", status=404)
        rows = self.auth.db.query(
            "SELECT token_hash, user, label FROM sessions WHERE substr(token_hash, 1, 16) = ?",
            (session_id,),
        )
        rows = [r for r in rows if principal.is_owner or r["user"] == principal.user]
        if not rows:
            raise AuthError("There's no such sign-in.", status=404)
        for row in rows:
            self.end("token_hash = ?", (row["token_hash"],))
        return {"ok": True, "user": rows[0]["user"], "label": rows[0]["label"]}

    def active(self) -> list[dict[str, Any]]:
        rows = self.auth.db.query(
            "SELECT user, created_at, expires_at, last_used, source_ip, label FROM sessions "
            f"WHERE {live_session()} ORDER BY last_used DESC",
            (time.time(),),
        )
        return rows
