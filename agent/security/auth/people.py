"""Who is asking, what they may do, and the errors when they may not."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

# This PC's answer to "Who's this server for?": the default for new servers.
PLAYED_BY_DEFAULT = "played_by_default"


# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Access:
    """What a moderator may do on each server. ``grants`` holds the sets the
    owner saved for named servers (an empty set hides that server). An
    "All servers" moderator also gets ``new_server`` on every other server,
    including ones added later; anyone else sees only the named servers."""

    grants: dict[str, frozenset[str]]
    all_servers: bool
    new_server: frozenset[str]
    # PC-wide permissions, such as "Start the agent" (permissions.PC_PERMISSIONS).
    pc: frozenset[str] = frozenset()

    def on(self, server_id: str) -> frozenset[str]:
        if server_id in self.grants:
            return self.grants[server_id]
        return self.new_server if self.all_servers else frozenset()

    def anywhere(self) -> frozenset[str]:
        held: set[str] = set(self.new_server) if self.all_servers else set()
        for permissions in self.grants.values():
            held |= permissions
        return frozenset(held)


@dataclass
class Principal:
    user: str
    kind: str  # session | api_token | discord (a Discord member using the bot)
    token_hash: str | None = None
    expires_at: float | None = None
    role: str = "owner"  # owner | helper (a moderator, renamed later)
    # A moderator's permissions per server. None: the owner, who may do
    # everything everywhere.
    access: Access | None = None

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    def to_dict(self) -> dict[str, Any]:
        return {
            "user": self.user,
            "kind": self.kind,
            "expires_at": self.expires_at,
            "role": self.role,
        }


class AccountError(ValueError):
    """A helper account can't be made or changed as asked."""


class InviteError(Exception):
    """An invite that can't be used: ``reason`` is unknown, used, cancelled
    or expired, so the app can say which."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401, retry_after: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retry_after = retry_after


TAMPERED = (
    "This PC's account records didn't pass their safety check, so that sign-in is refused. "
    "If you didn't change anything, reset the owner password on the PC "
    "(python -m installer.reset_password)."
)


def has_access(grants: dict[str, Any]) -> bool:
    """Whether one PC's saved permissions for a moderator let them see
    anything there."""
    every = grants.get("servers") is None
    if every and json.loads(grants.get("new_server_grants") or "[]"):
        return True
    if json.loads(grants.get("pc_grants") or "[]"):
        return True
    return any(json.loads(grants.get("grants") or "{}").values())
