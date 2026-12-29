"""Authentication and rate limiting.

Design:

  * The operator signs in with a username and password. The password is never
    stored - only a scrypt hash with its own salt (older PBKDF2 hashes still
    work and are re-made). It lives in the owner's signed record in the
    database (agent/security/records.py), moved in from .env at the first
    start; the owner's other PCs share it (agent/yourpcs.py).
  * A successful sign-in returns a random 256-bit session token. Only the
    SHA-256 of that token is stored, so a stolen database yields no usable
    tokens.
  * A long-lived API token (MCSC_API_TOKEN) is supported for scripts. It is
    compared in constant time.
  * Failed attempts are counted per username and per source address, and a
    lockout applies after a configurable number.
  * Helper accounts (friends with limited access) are rows in the accounts
    table, hashed exactly like the owner's password, signed in and locked
    out the same way. Their role and servers decide what they may do
    (agent/security/permissions.py).
  * The owner's password can be reset only on the PC itself
    (python -m installer.reset_password), which rewrites .env and signs
    every session on that PC out. A running agent notices the new .env and
    uses it; on a PC that shares its accounts it waits for a confirm from
    another PC first.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
from typing import TYPE_CHECKING, Any

from ...files import read_json
from .invites import Invites
from .limits import Lockouts, RateLimiter
from .moderators import Moderators
from .passwords import (
    ONE_TIME_FILE,
    ONE_TIME_GONE,
    direct_proof,
    dummy_hash,
    hash_password,
    is_password_hash,
    live_session,
    needs_rehash,
    token_hash,
    verify_password,
)
from .people import TAMPERED, Access, AccountError, AuthError, Principal
from .preferences import Preferences
from .sessions import Sessions

if TYPE_CHECKING:
    from ...config import Config
    from ...database.db import Database
    from ...events import EventBus

log = logging.getLogger("msc.auth")


_NEVER = object()


class AuthManager:
    def __init__(self, config: Config, db: Database, bus: EventBus | None = None) -> None:
        from ..records import Records

        self.config = config
        self.db = db
        self.bus = bus
        self.api_rate = RateLimiter(
            config.security.rate_limit_requests,
            config.security.rate_limit_window,
        )
        self.login_rate = RateLimiter(10, 300.0)
        self.sessions = Sessions(self)
        self.invites = Invites(self)
        self.moderators = Moderators(self)
        self.lockouts = Lockouts(self)
        self.preferences = Preferences(self)
        self.records = Records(db, config.data_dir)
        self.records.tampered = self.record_tampered
        self.records.applied.update(
            account=self.moderators.apply,
            session=self.sessions.apply,
            owner=self._apply_owner,
            owner_reset=self._apply_owner_reset,
        )
        self.loop: asyncio.AbstractEventLoop | None = None  # the agent's, once it runs
        self._env_seen: object = _NEVER
        self._adopt()

    # ------------------------------------------------------------------
    @property
    def configured(self) -> bool:
        return bool(self.records.raw("owner", "owner") or self.config.api_token)

    def joined(self) -> bool:
        """Whether this PC shares its accounts with others (agent/yourpcs.py)."""
        return any(r["key"] != self.records.pc for r in self.records.all("pc"))

    def publish(self, type_: str, message: str, level: str = "warn", **data: Any) -> None:
        if not self.bus:
            return
        from ...events import Event

        event = Event(type=type_, level=level, message=message, data=data)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # Called from a worker thread: hand it to the agent's own loop.
            if self.loop is not None and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self.bus.publish_soon, event)
            return
        self.bus.publish_soon(event)

    def record_tampered(self, kind: str) -> None:
        self.db.audit("records_tampered", result="refused", detail=kind)
        self.publish(
            "records_tampered",
            "An account record on this PC failed its safety check and wasn't used",
            level="error",
            kind=kind,
        )

    def _adopt(self) -> None:
        """Sign what was here before shared accounts, once: the owner from
        .env, every moderator and every sign-in still in force. After that a
        row without a good record is never used."""
        self._refresh_owner()
        if self.db.get_setting("records_adopted"):
            return
        # Brought in by "Import from another PC": a new id each.
        self.db.execute("UPDATE accounts SET id = lower(hex(randomblob(8))) WHERE id IS NULL")
        for row in self.db.query("SELECT * FROM accounts"):
            self.moderators.record(row)
        rows = self.db.query(f"SELECT * FROM sessions WHERE {live_session()}", (time.time(),))
        for row in rows:
            self.sessions.record(row)
        self.db.set_setting("records_adopted", time.time())

    # -- the owner -----------------------------------------------------------
    # The owner's name and password hash live in the signed "owner" record,
    # shared by the owner's PCs. .env keeps the first-run value only: when it
    # changes (python -m installer.reset_password, or the installer run again
    # with a new password) that counts as a reset on this PC.
    def _env_stamp(self) -> int | None:
        path = getattr(self.config, "env_path", None)
        try:
            return path.stat().st_mtime_ns if path else None
        except OSError:
            return None

    def _refresh_owner(self) -> None:
        stamp = self._env_stamp()
        if stamp == self._env_seen:
            return
        first = self._env_seen is _NEVER
        self._env_seen = stamp
        path = self.config.env_path
        if stamp is not None and path and not first:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                return
            for raw in text.splitlines():
                key, _, value = raw.strip().partition("=")
                if key.strip() in ("MCSC_ADMIN_PASSWORD_HASH", "MCSC_ADMIN_USERNAME") and value:
                    os.environ[key.strip()] = value.strip().strip('"').strip("'")
        name, hashed = self.config.admin_username, self.config.admin_password_hash
        if not is_password_hash(hashed):
            return
        seen = f"{name}\n{hashed}"
        if self.db.get_setting("owner_env_seen") == seen:
            return
        self.db.set_setting("owner_env_seen", seen)
        if self.records.raw("owner", "owner") is None:
            self.records.put(
                "owner", "owner", {"username": name, "password_hash": hashed, "changed": ""}
            )
            return
        log.info("the owner's sign-in details in .env changed; using the new ones")
        self.reset_owner(name, hashed)

    def reset_owner(self, username: str, hashed: str) -> None:
        """A new owner password set on this PC itself. On its own it is the
        owner's password at once. On a PC that shares its accounts it works
        here only, until an owner device signed in to another PC confirms it
        (Your PCs), so one PC can't take over the others."""
        body = {"username": username, "password_hash": hashed, "changed": self.records.clock.now()}
        if self.joined():
            self.records.put("owner_reset", self.records.pc, body)
            self.publish(
                "owner_password_reset",
                "The owner password was reset on this PC. It works on the other PCs "
                "once you confirm it from one of them.",
                pc=self.records.pc,
            )
        else:
            self.records.put("owner", "owner", body)
            self.publish("owner_password_changed", "The owner password was changed")
        self.db.audit("owner_password_changed", user=username)
        log.info("the owner's password changed; the owner's sign-ins have ended")

    def owner(self) -> dict[str, Any]:
        """The owner on this PC: username, password_hash and changed (when the
        password last changed). A reset made here and not confirmed yet wins
        here only."""
        self._refresh_owner()
        shared = self.records.get("owner", "owner")
        reset = self.records.get("owner_reset", self.records.pc)
        if reset and (shared is None or reset["hlc"] > shared["hlc"]):
            return reset["body"]
        if shared is None:
            if self.records.raw("owner", "owner") is not None:
                raise AuthError(TAMPERED, status=503)
            raise AuthError(
                "No password is configured. Set MCSC_ADMIN_PASSWORD_HASH in the agent's .env file "
                "(use: python -m installer.make_secrets).",
                status=503,
            )
        return shared["body"]

    def _save_owner(self, **changes: Any) -> None:
        """Change the owner record in force here (the reset, while it waits)."""
        reset = self.records.get("owner_reset", self.records.pc)
        shared = self.records.get("owner", "owner")
        if reset and (shared is None or reset["hlc"] > shared["hlc"]):
            self.records.put("owner_reset", self.records.pc, {**reset["body"], **changes})
        elif shared:
            self.records.put("owner", "owner", {**shared["body"], **changes})

    @property
    def owner_username(self) -> str:
        try:
            return str(self.owner()["username"])
        except AuthError:
            return self.config.admin_username

    def is_owner_name(self, username: str) -> bool:
        return hmac.compare_digest(username.lower(), self.owner_username.lower())

    def _apply_owner(self, record: dict[str, Any], old: dict[str, Any] | None) -> None:
        if old and old["body"].get("password_hash") != record["body"].get("password_hash"):
            if old["body"].get("changed") != record["body"].get("changed"):
                self.publish("owner_password_changed", "The owner password was changed")

    def _apply_owner_reset(self, record: dict[str, Any], old: dict[str, Any] | None) -> None:
        if record["key"] != self.records.pc and not record["removed"]:
            self.publish(
                "owner_password_reset",
                "The owner password was reset on another PC. Open Your PCs to confirm it.",
                pc=record["key"],
            )

    def pending_resets(self) -> list[dict[str, Any]]:
        """Resets made on other PCs that wait for this PC's owner to confirm."""
        shared = self.records.get("owner", "owner")
        return [
            {"pc": r["key"], "at": r["body"]["changed"]}
            for r in self.records.all("owner_reset")
            if r["key"] != self.records.pc and (shared is None or r["hlc"] > shared["hlc"])
        ]

    def confirm_reset(self, principal: Principal, pc: str) -> None:
        """An owner device signed in to this PC, before the reset was made,
        confirms a reset made on another PC: it becomes everyone's."""
        reset = next((r for r in self.pending_resets() if r["pc"] == pc), None)
        made = self.records.get("session", principal.token_hash or "")
        if reset is None:
            raise AccountError("There's no password reset waiting from that PC.")
        if pc == self.records.pc or not made or made["body"].get("created", "") >= reset["at"]:
            raise AuthError(
                "Confirm it from a device that was signed in to another PC before the reset.",
                status=403,
            )
        body = self.records.get("owner_reset", pc)
        assert body is not None
        self.records.put("owner", "owner", body["body"])
        self.db.audit("owner_reset_confirmed", user=principal.user, target=pc)

    # ------------------------------------------------------------------
    def login(
        self,
        username: str,
        password: str,
        source_ip: str = "",
        label: str = "",
        remember: bool = False,
        until_signed_out: bool = False,
    ) -> dict[str, Any]:
        """Sign in. `until_signed_out` (the phone app's sign-in) never ends by
        time: only signing out, the account going or its password changing
        ends it."""
        username = (username or "").strip()[:64]
        self.login_rate.check(f"login:{source_ip or 'unknown'}")
        owner = self.owner()
        account = None
        if not hmac.compare_digest(username, owner["username"]):
            account = self.moderators.get(username)
            if account:
                username = account["username"]  # helpers' names ignore capitals
        remaining = self.lockouts.wait(username, source_ip)
        if remaining and remaining > 0:
            raise AuthError(
                f"Too many failed attempts. Try again in {int(remaining / 60) + 1} minutes.",
                status=429,
                retry_after=int(remaining),
            )
        if account is not None:
            password_ok = verify_password(password or "", account["password_hash"])
        elif hmac.compare_digest(username, owner["username"]):
            password_ok = verify_password(password or "", owner["password_hash"])
        else:
            verify_password(password or "", dummy_hash())
            password_ok = False
        if not password_ok:
            self.lockouts.record(username, source_ip, False)
            self.db.audit("login_failed", user=username, source_ip=source_ip, result="denied")
            if self.bus:
                from ...events import Event

                # Counted from the same rows the lockout reads, so the alert
                # says how many tries there really were (house rule 1).
                minutes = int(self.config.security.lockout_minutes)
                tries = len(
                    self.db.query(
                        "SELECT ts FROM login_attempts WHERE success = 0 AND ts > ? "
                        "AND (user = ? OR source_ip = ?)",
                        (time.time() - minutes * 60, username, source_ip),
                    )
                )
                where = source_ip or "unknown address"
                message = f"Failed sign-in for '{username}' from {where}"
                if tries > 1:
                    message = (
                        f"{tries} failed sign-ins in {minutes} minutes for '{username}' "
                        f"or from {where}"
                    )
                self.bus.publish_soon(
                    Event(
                        type="auth_failure",
                        level="warn",
                        message=message,
                        data={"username": username, "source_ip": source_ip, "tries": tries},
                    )
                )
            raise AuthError("That username or password isn't right.")

        self.lockouts.record(username, source_ip, True)
        self._upgrade_hash(username, password, account)
        return self.sessions.start(
            username,
            account["role"] if account else "owner",
            source_ip=source_ip,
            label=label,
            remember=remember,
            until_signed_out=until_signed_out,
        )

    def sign_in_once(self, code: str, source_ip: str, label: str = "") -> dict[str, Any]:
        """The installer's one-time code (write_one_time_sign_in). The route
        checks the request came from this PC."""
        self.login_rate.check(f"login:{source_ip or 'unknown'}")
        path = self.config.data_dir / ONE_TIME_FILE
        saved = read_json(path) or {}
        given = token_hash(code or "")
        if not hmac.compare_digest(str(saved.get("hash") or ""), given):
            self.db.audit("login_failed", user="one-time code", source_ip=source_ip)
            raise AuthError(ONE_TIME_GONE)
        # Works once, used or run out. Remembered in the database too, in
        # case the installer's file can't be deleted by the agent's account.
        used = self.db.get_setting("one_time_used") == given
        self.db.set_setting("one_time_used", given)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("The one-time sign-in file couldn't be deleted: %s", path)
        if used or time.time() > float(saved.get("expires_at") or 0):
            raise AuthError(ONE_TIME_GONE)
        return self.sessions.start(
            self.owner()["username"],
            "owner",
            source_ip=source_ip,
            label=label,
            remember=True,
            until_signed_out=True,
        )

    def _upgrade_hash(self, username: str, password: str, account: dict[str, Any] | None) -> None:
        """Re-hash a password stored the older way (PBKDF2, or scrypt with
        less work), now that the right password is in hand. It is the same
        password, so nobody is signed out. A failure only logs: the old hash
        keeps working."""
        stored = account["password_hash"] if account else self.owner()["password_hash"]
        if not needs_rehash(stored):
            return
        try:
            new_hash = hash_password(password)
        except ValueError:  # a password from before the length rule
            return
        if account is not None:
            self.db.execute(
                "UPDATE accounts SET password_hash = ? WHERE username = ?",
                (new_hash, account["username"]),
            )
            self.moderators.record(account["username"])
        else:
            self._save_owner(password_hash=new_hash)
        log.info("re-hashed %s's password with scrypt", username)

    def authenticate(self, token: str | None, source_ip: str = "") -> Principal:
        if not token:
            raise AuthError("You have to be signed in to do that.")
        api_token = self.config.api_token
        if api_token and hmac.compare_digest(token, api_token):
            return Principal(user="api-token", kind="api_token")
        return self.sessions.principal(token_hash(token))

    def meeting_digests(self) -> list[str]:
        """The digest of every sign-in in force and every invite still
        usable: the apps this PC lets in through the meeting point."""
        now = time.time()
        sessions = self.db.query(f"SELECT token_hash FROM sessions WHERE {live_session()}", (now,))
        invites = self.db.query(
            "SELECT token_hash FROM invites WHERE used_at IS NULL AND cancelled_at IS NULL "
            "AND expires_at > ?",
            (now,),
        )
        return [row["token_hash"] for row in (*sessions, *invites)]

    def direct_role(self, offer: str, proof: Any) -> str | None:
        """The role of the signed-in app that made this WebRTC offer, "pc"
        for another of the owner's PCs, or None.
        The app proves its sign-in without sending it: an HMAC keyed with its
        session's token hash over the offer (see direct_proof)."""
        if not isinstance(proof, str) or len(proof) != 64:
            return None
        rows = self.db.query(
            f"SELECT token_hash FROM sessions WHERE {live_session()}", (time.time(),)
        )
        for row in rows:
            if hmac.compare_digest(direct_proof(row["token_hash"], offer), proof):
                try:
                    return self.sessions.principal(row["token_hash"]).role
                except AuthError:
                    return None
        # Another of the owner's PCs proves itself with its sync key's hash.
        for pc in self.records.all("pc"):
            key = str(pc["body"].get("sync_key_hash") or "")
            if pc["key"] != self.records.pc and len(key) == 64:
                if hmac.compare_digest(direct_proof(key, offer), proof):
                    return "pc"
        return None

    def role_of(self, user: str) -> tuple[str | None, Access | None]:
        """The role and per-server permissions of a signed-in name, or
        (None, None) when no such account exists any more."""
        if self.is_owner_name(user):
            return "owner", None
        account = self.moderators.get(user)
        if not account:
            return None, None
        return account["role"], account["access"]

    def may_see_alert(self, user: str, server_id: str | None, event_type: str = "") -> bool:
        """Whether this account's phones are told about an alert: a moderator
        only about the servers they can see now (and some alerts only with a
        permission, see permissions.ALERT_NEEDS), and alerts about the PC
        itself (failed sign-ins, the certificate) only go to the owner."""
        from ..permissions import ALERT_NEEDS

        role, access = self.role_of(user)
        if role is None:
            return False
        if server_id is None:
            return role == "owner"
        if access is None:
            return True
        held = access.on(server_id)
        need = ALERT_NEEDS.get(event_type)
        return bool(held) and (need is None or need in held)
