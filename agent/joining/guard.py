"""The guard's own thread, its open ports and what the rest of the agent asks it."""

from __future__ import annotations

import asyncio
import logging
import socket
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..tasks import repeat
from .listener import LOG_KEPT, Listener
from .rules import PRESETS, STATE_LOCK, Rules, address_key
from .server import (
    PEAK_DAYS,
    guard_host,
    known_names,
    launch_players,
    limits,
    move_server,
    new_server,
    proxy_addon,
    restore_server,
    set_up,
    size,
    why_not,
)

if TYPE_CHECKING:
    from ..core import AgentCore, ServerContext

log = logging.getLogger("msc.joinguard")
SUPERVISE_SECONDS = 2.0
KNOWN_SECONDS = 30.0
FAIL_ALERT_EVERY = 600.0
# What players see in Minecraft (in-game text is English, like auto-sleep's).
WORDS = {
    "join.too_fast": "You tried to join too quickly. Wait a few seconds and try again.",
    "join.known_only": (
        "Lots of new names are joining right now, so only players this server "
        "knows can join. Try again in a few minutes."
    ),
    "join.in_line": "You're #{place} in line. Join again in about a minute to keep your place.",
    "join.starting": "The server is starting. Try again in about a minute.",
    "join.asleep": "Asleep, join to start it",
}


def _shared(ctx: ServerContext) -> str:
    from ..discord import layout

    return layout.addresses(ctx.core.db).get(ctx.server_id) or ""


class GuardHub:
    """The guard's own thread and event loop, shared by every server, and
    what the rest of the agent asks it."""

    def __init__(self, core: AgentCore):
        self.core = core
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self.agent_loop: asyncio.AbstractEventLoop | None = None
        self.listeners: dict[str, Listener] = {}
        self.direct_next: set[str] = set()
        self.waking: dict[str, float] = {}
        # Servers whose port the guard opened while their process is still
        # being launched (before_launch runs before the process exists).
        self.launching: dict[str, float] = {}
        self.failed_at: dict[str, float] = {}
        self._known_at: dict[str, float] = {}
        self._kept: dict[str, Rules] = {}  # a closed port's rules
        self._task: asyncio.Task | None = None

    # -- the thread ------------------------------------------------------------
    def _alive(self) -> bool:
        return bool(
            self.thread is not None
            and self.thread.is_alive()
            and self.loop is not None
            and self.loop.is_running()
        )

    def _ensure_thread(self) -> None:
        if self._alive():
            return
        loop = asyncio.new_event_loop()
        running = threading.Event()
        loop.call_soon(running.set)
        thread = threading.Thread(target=loop.run_forever, name="join-guard", daemon=True)
        thread.start()
        running.wait(2)
        self.loop, self.thread = loop, thread

    async def _in_guard(self, coro: Any) -> Any:
        self._ensure_thread()
        assert self.loop is not None
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), 5)
        except TimeoutError:
            # The guard's loop stopped under us: the next check starts a new one.
            self.thread = None
            raise OSError("the guard didn't answer") from None

    def start(self) -> None:
        self.agent_loop = asyncio.get_running_loop()
        for server_id, ctx in self.core.servers.items():
            for key, block in (ctx.db.get_setting("join_blocks") or {}).items():
                self._rules(server_id).blocks[key] = block
        self._task = asyncio.create_task(
            repeat(self.check, SUPERVISE_SECONDS, "Join protection's check"),
            name="join-guard-watch",
        )

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        for server_id in list(self.listeners):
            await self.close(server_id)
        self._save_log()
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread = None

    # -- rules kept even while the port is closed --------------------------------
    def _rules(self, server_id: str) -> Rules:
        listener = self.listeners.get(server_id)
        if listener is not None:
            return listener.rules
        if server_id not in self._kept:
            self._kept[server_id] = Rules()
            ctx = self.core.servers.get(server_id)
            if ctx is not None:
                self._kept[server_id].on_block = self._saver(ctx)
        return self._kept[server_id]

    def _saver(self, ctx: ServerContext) -> Callable[[str, dict[str, Any] | None], None]:
        def save(key: str, block: dict[str, Any] | None) -> None:
            saved = ctx.db.get_setting("join_blocks") or {}
            if block is None:
                saved.pop(key, None)
            else:
                saved[key] = block
            ctx.db.set_setting("join_blocks", saved)

        return save

    # -- the port --------------------------------------------------------------
    async def _open(self, ctx: ServerContext, port: int, host: str) -> Listener:
        listener = self.listeners.get(ctx.server_id)
        if listener is not None and (listener.port, listener.host) == (port, host):
            return listener
        if listener is not None:
            await self.close(ctx.server_id)
        listener = Listener(self, ctx.server_id, port, host)
        listener.rules = self._rules(ctx.server_id)
        listener.bind()
        await self._in_guard(listener.serve())
        self.listeners[ctx.server_id] = listener
        self._refresh(ctx, listener)
        return listener

    async def close(self, server_id: str) -> None:
        listener = self.listeners.pop(server_id, None)
        if listener is None:
            return
        self._kept[server_id] = listener.rules
        if self._alive() and self.loop is not None:
            self.loop.call_soon_threadsafe(listener.close)
            await asyncio.sleep(0)
        else:
            listener.close()

    def holds(self, ctx: ServerContext) -> bool:
        return ctx.server_id in self.listeners

    async def before_launch(self, ctx: ServerContext) -> list[str]:
        """Called as the server starts: behind the guard (start arguments
        ["--port", private]) or direct ([])."""
        server_id = ctx.server_id
        ctx.server.behind_guard = None
        direct = server_id in self.direct_next
        self.direct_next.discard(server_id)
        if not ctx.config.server.join_protection or why_not(ctx) or direct:
            await self.close(server_id)
            await asyncio.to_thread(restore_server, ctx)
            return []
        public = ctx.core.ports.port_of(ctx).port
        addon = await asyncio.to_thread(proxy_addon, ctx)
        try:
            host = await asyncio.to_thread(move_server, ctx, addon is None)
            listener = await self._open(ctx, public, host)
        except OSError as exc:
            await self.close(server_id)
            await asyncio.to_thread(restore_server, ctx)
            await self.alert(ctx, "port", str(exc))
            return []
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            private = probe.getsockname()[1]
        listener.private, listener.header, listener.mode = private, addon is not None, "proxy"
        listener.status_cache = None
        ctx.server.behind_guard = public
        self.launching[server_id] = time.time()
        ctx.db.set_setting("join_addon", addon or "")
        return ["--port", str(private)]

    async def take_back(self, ctx: ServerContext) -> None:
        """A server an agent that died left running behind the guard: open
        its public port again, to the private port it was started on."""
        args = ctx.server.launch_args
        try:
            private = int(args[args.index("--port") + 1])
        except (ValueError, IndexError):
            return
        addon = ctx.db.get_setting("join_addon") or None
        public = ctx.server.behind_guard or ctx.core.ports.port_of(ctx).port
        try:
            listener = await self._open(ctx, public, guard_host(ctx))
        except OSError as exc:
            await self.alert(ctx, "port", str(exc))
            return
        listener.private, listener.header, listener.mode = private, addon is not None, "proxy"
        listener.status_cache = None

    # -- the supervisor ----------------------------------------------------------
    async def check(self) -> None:
        """One pass: restart a stopped guard, open or close each port for
        what its server is doing, end Launch mode, and keep the rules' facts
        fresh."""
        if self.listeners and not self._alive():
            await self._restart()
        for server_id, ctx in list(self.core.servers.items()):
            s = ctx.config.server
            if s.launch_until and s.launch_until <= time.time():
                await self.end_launch(ctx, by_itself=True)
            running = ctx.server.running
            listener = self.listeners.get(server_id)
            asleep = (
                not running
                and s.start_on_join
                and ctx.server.stopped_for_sleep
                and why_not(ctx) in (None, "start_command")
                and server_id not in self.waking
            )
            if running or time.time() - self.launching.get(server_id, 0) > 30:
                self.launching.pop(server_id, None)
            if (
                listener is not None
                and not running
                and server_id not in self.waking
                and server_id not in self.launching
            ):
                if asleep:
                    listener.mode = "asleep"
                else:
                    await self.close(server_id)
                    listener = None
            elif listener is None and asleep:
                try:
                    listener = await self._open(ctx, ctx.core.ports.port_of(ctx).port, "")
                    listener.mode = "asleep"
                except OSError:
                    log.info("the port of %s couldn't be opened for a slept server", ctx.name)
            if server_id in self.waking and (running or time.time() - self.waking[server_id] > 120):
                self.waking.pop(server_id, None)
            if listener is not None:
                self._refresh(ctx, listener)
        self._save_log()

    def _refresh(self, ctx: ServerContext, listener: Listener) -> None:
        rules = listener.rules
        rules.on_block = self._saver(ctx)
        rules.limits = limits(ctx)
        rules.launch = bool(launch_players(ctx))
        rules.slow = rules.launch or new_server(ctx)
        rules.home_only = bool(ctx.config.server.join_home_only)
        listener.version = ctx.server.mc_version or ""
        listener.max_players = ctx.config.server.max_players
        listener.asleep_words = self.words("join.asleep")
        if time.time() - self._known_at.get(ctx.server_id, 0) > KNOWN_SECONDS:
            self._known_at[ctx.server_id] = time.time()
            names = known_names(ctx)
            rules.known = lambda name: name.lower() in names

    async def _restart(self) -> None:
        """The guard's thread stopped: open every port again in a new one."""
        old = dict(self.listeners)
        self.thread = None
        for listener in old.values():
            listener.close()
        self.listeners.clear()
        for server_id, listener in old.items():
            ctx = self.core.servers.get(server_id)
            if ctx is None:
                continue
            try:
                fresh = await self._open(ctx, listener.port, listener.host)
            except OSError as exc:
                self.direct_next.add(server_id)
                await self.alert(ctx, "port", str(exc))
                continue
            fresh.mode, fresh.private, fresh.header = (
                listener.mode,
                listener.private,
                listener.header,
            )
            await self.alert(ctx, "restarted")

    # -- what the guard asks the agent ------------------------------------------
    def wake(self, server_id: str) -> None:
        """A player tried to join a slept server: start it once."""
        if server_id in self.waking or self.agent_loop is None:
            return
        self.waking[server_id] = time.time()
        ctx = self.core.servers.get(server_id)
        if ctx is None:
            return

        async def start() -> None:
            from ..minecraft.process import ServerError

            if ctx.server.running or not ctx.server.stopped_for_sleep:
                return
            try:  # the port stays answered until the start takes it (before_launch)
                await ctx.server.start(actor="someone joining")
            except Exception as exc:
                if not isinstance(exc, ServerError):
                    log.exception("start on join failed")
                why = str(exc) or type(exc).__name__
                ctx.db.audit(
                    "start_on_join",
                    user="someone joining",
                    target=ctx.name,
                    result="failed",
                    detail=why,
                )
                await ctx.bus.publish(
                    Event(
                        type="start_failed",
                        level="error",
                        message=f"Someone tried to join, but the server didn't start: {why}",
                    )
                )
                return
            ctx.db.audit("start_on_join", user="someone joining", target=ctx.name)

        asyncio.run_coroutine_threadsafe(start(), self.agent_loop)

    def words(self, key: str, **values: Any) -> str:
        return WORDS[key].format(**values)

    def failed_open(self, server_id: str, why: str) -> None:
        """A check threw: the player was let through. One alert per 10 minutes."""
        now = time.time()
        if now - self.failed_at.get(server_id, 0) < FAIL_ALERT_EVERY or self.agent_loop is None:
            return
        self.failed_at[server_id] = now
        ctx = self.core.servers.get(server_id)
        if ctx is not None:
            asyncio.run_coroutine_threadsafe(self.alert(ctx, why), self.agent_loop)

    async def alert(self, ctx: ServerContext, why: str, detail: str = "") -> None:
        messages = {
            "port": "Join protection couldn't take the port, so the server starts without it",
            "restarted": "Join protection stopped and was started again",
            "check": "A Join protection check failed, so players were let straight in",
        }
        await ctx.bus.publish(
            Event(
                type="join_protection_off",
                level="warn",
                message=f"{messages[why]} on {ctx.name}.",
                data={"server_name": ctx.name, "why": why, "detail": detail},
            )
        )

    # -- Launch mode ------------------------------------------------------------
    async def start_launch(self, ctx: ServerContext, hours: float, players: int) -> None:
        ctx.config.set("server.launch_until", time.time() + hours * 3600)
        ctx.config.set("server.launch_players", int(players))
        ctx.config.save()

    async def end_launch(self, ctx: ServerContext, by_itself: bool = False) -> None:
        ctx.config.set("server.launch_until", 0)
        ctx.config.set("server.launch_players", 0)
        ctx.config.save()
        if by_itself:
            await ctx.bus.publish(
                Event(
                    type="launch_mode_ended",
                    level="info",
                    message=f"Launch mode ended on {ctx.name}. Join protection is back to normal.",
                    data={"server_name": ctx.name},
                )
            )

    # -- the log -------------------------------------------------------------
    def _save_log(self) -> None:
        """Names and addresses go to the database masked (1.2.x.x), like the
        whitelist's new-address alerts. The real address stays in memory
        only, for "ban-ip <name>" on this run."""
        from ..whitelist import mask

        for server_id, listener in self.listeners.items():
            with STATE_LOCK:
                rows, listener.unsaved = listener.unsaved, []
            if not rows:
                continue
            db = self.core.db
            with db._lock:
                db._conn.executemany(
                    "INSERT INTO join_log (server_id, name, address, result, ts) "
                    "VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            server_id,
                            r["name"],
                            mask(r["address"].split("/")[0]),
                            r["result"],
                            r["ts"],
                        )
                        for r in rows
                    ],
                )
                db._conn.execute(
                    "DELETE FROM join_log WHERE server_id = ? AND id NOT IN (SELECT id FROM "
                    "join_log WHERE server_id = ? ORDER BY id DESC LIMIT ?)",
                    (server_id, server_id, LOG_KEPT),
                )
                db._conn.commit()

    def name_log(self, ctx: ServerContext) -> list[dict[str, Any]]:
        self._save_log()
        return ctx.db.query(
            "SELECT name, address, result, ts FROM join_log WHERE server_id = ? "
            "ORDER BY id DESC LIMIT 100",
            (ctx.server_id,),
        )

    def address_of(self, ctx: ServerContext, name: str) -> str | None:
        """The address a name last joined from on this run, or None."""
        listener = self.listeners.get(ctx.server_id)
        with STATE_LOCK:
            rows = list(listener.log) if listener else []
        for row in reversed(rows):
            if row["name"].lower() == name.lower():
                return str(row["address"])
        return None

    # -- what the apps show ------------------------------------------------------
    def fallback(self, ctx: ServerContext) -> bool:
        """Behind the guard without PROXY headers: the server sees 127.0.0.1."""
        listener = self.listeners.get(ctx.server_id)
        return bool(listener and listener.mode == "proxy" and not listener.header)

    def status(self, ctx: ServerContext) -> dict[str, Any]:
        s = ctx.config.server
        listener = self.listeners.get(ctx.server_id)
        rules = self._rules(ctx.server_id)
        guarding = bool(listener and listener.mode == "proxy")
        return {
            "on": bool(s.join_protection),
            "running": guarding,
            "restart_needed": bool(s.join_protection) != guarding and ctx.server.running,
            "why_not": why_not(ctx),
            "blocked_today": rules.away_today(),
            "size": size(ctx),
            "size_picked": s.join_size,
            "limits": limits(ctx),
            "presets": PRESETS,
            "home_only": bool(s.join_home_only),
            "burst": rules.burst,
            "slow": bool(launch_players(ctx)) or new_server(ctx),
            "launch_until": s.launch_until if s.launch_until > time.time() else None,
            "launch_players": s.launch_players if s.launch_until > time.time() else None,
            "can_launch": set_up(ctx),
            "addon": (ctx.db.get_setting("join_addon") or None) if guarding else None,
            "real_addresses": bool(listener and listener.header) if guarding else None,
            "playit_seen": bool(listener and time.time() - listener.playit_seen < 7 * 86400),
            "start_on_join": bool(s.start_on_join),
            "shared_address": _shared(ctx),
            "asleep": bool(listener and listener.mode == "asleep"),
        }

    def technical(self, ctx: ServerContext) -> dict[str, Any]:
        return {
            "blocks": self._rules(ctx.server_id).block_list(),
            "log": self.name_log(ctx),
        }

    def block(self, ctx: ServerContext, address: str, user: str) -> str:
        key = address_key(address)
        self._rules(ctx.server_id).block(key, None, "owner", user)
        ctx.db.audit("join_block", user=user, target=key)
        return key

    def unblock(self, ctx: ServerContext, address: str, user: str) -> bool:
        key = address_key(address)
        done = self._rules(ctx.server_id).unblock(key)
        if done:
            ctx.db.audit("join_unblock", user=user, target=key)
        return done

    def note_peak(self, ctx: ServerContext) -> None:
        """Keep the most players measured online at once in 30 days."""
        count = ctx.players.online_count()
        if count is None:
            return
        peak = ctx.db.get_setting("join_peak") or {}
        old = time.time() - peak.get("at", 0) >= PEAK_DAYS * 86400
        if old or count > peak.get("count", 0):
            ctx.db.set_setting("join_peak", {"count": count, "at": time.time()})
