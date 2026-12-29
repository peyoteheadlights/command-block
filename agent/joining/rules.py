"""The limits, blocks, burst rule and Join queue of one server, as plain
logic with its own clock, so the tests drive it without sockets.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass


# The two sizes of starting limits: open connections per
# address, never-seen names a minute that count as a burst, pings a second
# per address, and how many new names a minute Slow mode lets in.
PRESETS: dict[str, dict[str, int]] = {
    "small": {"connections": 3, "new_names": 15, "pings": 10, "slow_rate": 10},
    "big": {"connections": 6, "new_names": 60, "pings": 30, "slow_rate": 60},
}
LIMIT_KEYS = tuple(PRESETS["small"])
LOGIN_EVERY = 4.0
BURST_WINDOW = 60.0
BURST_FOR = 300.0
BREAKS_TO_BLOCK = 5
BREAK_WINDOW = 600.0
FIRST_BLOCK = 3600.0
LONGEST_BLOCK = 86400.0
PLACE_KEPT = 120.0
# This PC itself (the playit agent, the app's own checks). Not limited per
# address, because everyone coming that way shares it; bursts still count.
THIS_PC = frozenset({"127.0.0.1", "::1"})
HOME_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "127.0.0.0/8",
        "100.64.0.0/10",  # Tailscale
        "fd7a:115c:a1e0::/48",  # Tailscale
        "fc00::/7",
        "fe80::/10",
        "::1/128",
    )
)


# ---------------------------------------------------------------- addresses
def plain(host: str) -> str:
    ip = ipaddress.ip_address(host.split("%")[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def address_key(host: str) -> str:
    """What the limits count: the address, or its /64 for IPv6, since one
    home gets a whole /64 and could change address at will."""
    text = host.strip()
    if "/" in text:
        return str(ipaddress.ip_network(text, strict=False))
    ip = ipaddress.ip_address(plain(text))
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def at_home(host: str) -> bool:
    ip = ipaddress.ip_address(plain(host))
    return any(ip in net for net in HOME_NETS if net.version == ip.version)


# The guard's thread and the agent's thread both change the block lists and
# the join log: they take this lock first.
STATE_LOCK = threading.RLock()


# ---------------------------------------------------------------- the rules
class Rules:
    """One server's limits, blocks, burst rule and Join queue."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.limits = dict(PRESETS["small"])
        self.slow = False  # a burst slows new names instead of refusing them
        self.launch = False  # Launch mode: Slow mode the whole time
        self.home_only = False
        self.known: Callable[[str], bool] = lambda name: False
        self.open: dict[str, int] = {}
        self.pings: dict[str, deque[float]] = {}
        self.last_login: dict[str, float] = {}
        self.breaks: dict[str, deque[float]] = {}
        # key -> {"until": float | None, "times": int, "why": str, "by": str}
        self.blocks: dict[str, dict[str, Any]] = {}
        self.new_names: dict[str, float] = {}
        self.burst_until = 0.0
        self.tokens = 0.0
        self.tokens_at = 0.0
        self.queue: list[dict[str, Any]] = []
        self.turned_away: dict[str, int] = {}  # day -> count
        self.on_block: Callable[[str, dict[str, Any] | None], None] = lambda key, block: None

    # -- per address ------------------------------------------------------
    def refused(self, key: str, host: str) -> str | None:
        """Why this address may not connect at all, or None."""
        with STATE_LOCK:
            block = self.blocks.get(key)
            if block and block["until"] is not None and block["until"] <= self.clock():
                block["until"] = 0.0  # ran out; "times" is kept so the next one is longer
            if block and block["until"] != 0.0:
                return "blocked"
        if self.home_only and not at_home(host):
            return "home_only"
        return None

    def connect(self, key: str) -> bool:
        if self.open.get(key, 0) >= self.limits["connections"]:
            return False
        self.open[key] = self.open.get(key, 0) + 1
        return True

    def disconnect(self, key: str) -> None:
        left = self.open.get(key, 0) - 1
        if left > 0:
            self.open[key] = left
        else:
            self.open.pop(key, None)

    def ping(self, key: str) -> bool:
        now = self.clock()
        seen = self.pings.setdefault(key, deque())
        while seen and now - seen[0] >= 1.0:
            seen.popleft()
        if len(seen) >= self.limits["pings"]:
            return False
        seen.append(now)
        return True

    def broke(self, key: str, why: str) -> bool:
        """Count one limit break. True when it blocked the address."""
        with STATE_LOCK:
            now = self.clock()
            self.count_away()
            seen = self.breaks.setdefault(key, deque())
            while seen and now - seen[0] >= BREAK_WINDOW:
                seen.popleft()
            seen.append(now)
            if len(seen) < BREAKS_TO_BLOCK:
                return False
            seen.clear()
            times = (self.blocks.get(key) or {}).get("times", 0) + 1
            length = min(FIRST_BLOCK * 2 ** (times - 1), LONGEST_BLOCK)
            self.block(key, now + length, why, "guard", times)
            return True

    def block(
        self, key: str, until: float | None, why: str, by: str, times: int | None = None
    ) -> None:
        with STATE_LOCK:
            old = self.blocks.get(key) or {}
            self.blocks[key] = {
                "until": until,
                "times": times if times is not None else old.get("times", 0),
                "why": why,
                "by": by,
                "since": self.clock(),
            }
            self.on_block(key, self.blocks[key])

    def unblock(self, key: str) -> bool:
        with STATE_LOCK:
            if self.blocks.pop(key, None) is None:
                return False
            self.on_block(key, None)
            return True

    def block_list(self) -> list[dict[str, Any]]:
        now = self.clock()
        with STATE_LOCK:
            return [
                {"address": key, **block}
                for key, block in sorted(self.blocks.items())
                if block["until"] is None or block["until"] > now
            ]

    def count_away(self) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        if day not in self.turned_away:
            self.turned_away = {day: 0}
        self.turned_away[day] += 1

    def away_today(self) -> int:
        return self.turned_away.get(time.strftime("%Y-%m-%d", time.localtime(self.clock())), 0)

    # -- logins -----------------------------------------------------------
    @property
    def burst(self) -> bool:
        return self.clock() < self.burst_until

    def login(self, name: str, key: str, this_pc: bool) -> tuple[str, str | None]:
        """("in", None), ("wait", None) or ("refuse", words key)."""
        now = self.clock()
        if not this_pc:
            last = self.last_login.get(key)
            self.last_login[key] = now
            if last is not None and now - last < LOGIN_EVERY:
                self.broke(key, "logins")
                return "refuse", "join.too_fast"
        if self.known(name):
            return "in", None
        lowered = name.lower()
        self.new_names = {n: t for n, t in self.new_names.items() if now - t < BURST_WINDOW}
        self.new_names.setdefault(lowered, now)
        if len(self.new_names) >= self.limits["new_names"]:
            self.burst_until = now + BURST_FOR  # starts the 5 minutes again while it lasts
        if self.launch or (self.burst and self.slow):
            return ("in", None) if self.turn(name, key) else ("wait", None)
        if self.burst:
            self.count_away()
            return "refuse", "join.known_only"
        return "in", None

    # -- the Join queue -----------------------------------------------------
    def _refill(self, now: float) -> None:
        rate = self.limits["slow_rate"] / 60.0
        most = max(1.0, self.limits["slow_rate"] / 6.0)
        if not self.tokens_at:
            self.tokens, self.tokens_at = most, now
        self.tokens = min(most, self.tokens + (now - self.tokens_at) * rate)
        self.tokens_at = now

    def _entry(self, name: str, key: str) -> dict[str, Any] | None:
        lowered = name.lower()
        return next((e for e in self.queue if e["name"] == lowered and e["key"] == key), None)

    def turn(self, name: str, key: str) -> bool:
        """Whether this waiting player may go in now. Their place is kept by
        name and address; places of players who left run out after 2 minutes."""
        now = self.clock()
        self.queue = [e for e in self.queue if e["waiting"] or now - e["seen"] < PLACE_KEPT]
        entry = self._entry(name, key)
        if entry is None:
            entry = {"name": name.lower(), "key": key, "since": now, "seen": now, "waiting": True}
            self.queue.append(entry)
        entry["waiting"], entry["seen"] = True, now
        self._refill(now)
        first = next(e for e in self.queue if e["waiting"])
        if first is not entry or self.tokens < 1.0:
            return False
        self.tokens -= 1.0
        self.queue.remove(entry)
        return True

    def leave(self, name: str, key: str) -> None:
        entry = self._entry(name, key)
        if entry is not None:
            entry["waiting"], entry["seen"] = False, self.clock()

    def place(self, name: str, key: str) -> int:
        entry = self._entry(name, key)
        return self.queue.index(entry) + 1 if entry else len(self.queue) + 1
