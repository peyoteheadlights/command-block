"""Limits on how fast and how often someone can try."""

from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING

from .people import AuthError

if TYPE_CHECKING:
    from .manager import AuthManager

# Wrong invites are kept with the failed sign-ins under this name, which no
# account can have (":" isn't allowed in a user name).
INVITE_ATTEMPT = "invite:"


class RateLimiter:
    """Sliding-window limit: at most ``limit`` accepted requests per caller
    in any ``window`` seconds.

    Rejected requests are not counted, so a client that keeps retrying is
    let back in as soon as its oldest accepted request leaves the window.
    Callers with no recent requests are forgotten.
    """

    # Sweep idle callers out at most this often.
    SWEEP_INTERVAL = 60.0

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = {}
        self._last_sweep = time.time()

    def check(self, key: str) -> None:
        now = time.time()
        self._sweep(now)
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            retry = int(self.window - (now - hits[0])) + 1
            raise AuthError(
                "That is too many tries at once. Wait a moment.", status=429, retry_after=retry
            )
        hits.append(now)

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)

    def _sweep(self, now: float) -> None:
        if now - self._last_sweep < self.SWEEP_INTERVAL:
            return
        self._last_sweep = now
        stale = [k for k, hits in self._hits.items() if not hits or now - hits[-1] >= self.window]
        for key in stale:
            del self._hits[key]


class Lockouts:
    """Counts failed sign-ins per name and per address, and locks out after too many."""

    def __init__(self, auth: AuthManager) -> None:
        self.auth = auth

    def wait(self, user: str, source_ip: str) -> float | None:
        max_failed = self.auth.config.security.max_failed_logins
        window = self.auth.config.security.lockout_minutes * 60
        cutoff = time.time() - window
        rows = self.auth.db.query(
            "SELECT ts FROM login_attempts WHERE success = 0 AND ts > ? AND (user = ? OR source_ip = ?) "
            "ORDER BY ts DESC",
            (cutoff, user, source_ip),
        )
        if len(rows) >= max_failed:
            return rows[0]["ts"] + window - time.time()
        return None

    def invites_wait(self, source_ip: str) -> float | None:
        """Wrong invites lock out the address they came from only: one
        person guessing doesn't stop everyone else's invite."""
        window = self.auth.config.security.lockout_minutes * 60
        rows = self.auth.db.query(
            "SELECT ts FROM login_attempts WHERE success = 0 AND ts > ? AND user = ? "
            "AND source_ip = ? ORDER BY ts DESC",
            (time.time() - window, INVITE_ATTEMPT, source_ip),
        )
        if len(rows) >= self.auth.config.security.max_failed_logins:
            return rows[0]["ts"] + window - time.time()
        return None

    def record(self, user: str, source_ip: str, success: bool) -> None:
        self.auth.db.insert(
            "login_attempts",
            {
                "ts": time.time(),
                "user": user,
                "source_ip": source_ip,
                "success": 1 if success else 0,
            },
        )

    def failed_count(self, hours: float = 24) -> int:
        row = self.auth.db.query_one(
            "SELECT COUNT(*) AS n FROM login_attempts WHERE success = 0 AND ts > ?",
            (time.time() - hours * 3600,),
        )
        return int(row["n"]) if row else 0
