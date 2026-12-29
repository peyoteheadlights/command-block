"""Starting a server again after a crash."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from ..events import Event
from .state import ServerError, ServerState

if TYPE_CHECKING:
    from .process import MinecraftServer

log = logging.getLogger("msc.process")


class CrashRestarts:
    """Counts crashes, waits out the countdown and starts the server again,
    or stops doing so when it keeps crashing."""

    def __init__(self, server: MinecraftServer) -> None:
        self.server = server
        self.config = server.config
        self.task: asyncio.Task | None = None
        self._recovery_task: asyncio.Task | None = None

        self.crash_times: deque[float] = deque(maxlen=50)
        self.sleeping = False  # True only while the countdown is waiting

    def record_crash(self) -> None:
        self.crash_times.append(time.time())
        self.server.remember()

    def recent_crash_count(self) -> int:
        window = self.config.monitor.crash_window_minutes * 60
        cutoff = time.time() - window
        return len([t for t in self.crash_times if t >= cutoff])

    def may_restart_by_itself(self) -> str | None:
        """Why the agent must not restart this server by itself (crash
        restart and the not-answering watchdog), or None when it may."""
        if not self.config.monitor.auto_restart:
            return "Automatic restart is off. Press Restart to fix it."
        if self.server.auto_restart_blocked:
            return (
                f"Automatic restart is stopped after {self.server.auto_restart_block_reason}. "
                "Press Restart after looking at the reason."
            )
        if self.server.maintenance and self.config.maintenance.block_auto_restart:
            return "Maintenance mode is on, so it wasn't restarted by itself. Press Restart."
        return None

    async def after_crash(self) -> None:
        if not self.config.monitor.auto_restart or self.server.auto_restart_blocked:
            return
        if self.may_restart_by_itself():
            await self.server.bus.publish(
                Event(
                    type="auto_restart_skipped",
                    message="Automatic restart skipped: maintenance mode is on",
                    level="warn",
                )
            )
            return
        max_crashes = self.config.monitor.max_crashes
        window_min = self.config.monitor.crash_window_minutes
        recent = self.recent_crash_count()
        if recent >= max_crashes:
            self.server.auto_restart_blocked = True
            self.server.auto_restart_block_reason = (
                f"{recent} crashes within {window_min:.0f} minutes"
            )
            self.server.remember()
            await self.server.bus.publish(
                Event(
                    type="crash_loop",
                    message=f"Automatic restart disabled: {self.server.auto_restart_block_reason}",
                    level="error",
                    data={
                        "crashes": recent,
                        "window_minutes": window_min,
                        "max_crashes": max_crashes,
                    },
                )
            )
            return
        delay = self.config.monitor.restart_delay
        async with self.server.lock:
            # A Start pressed since the crash has already won.
            if self.server.state is not ServerState.CRASHED:
                return
            self.server.restart_delay = delay
            self.server.restart_at = time.time() + delay
            await self.server.set_state(
                ServerState.RESTART_PENDING,
                f"Restarting automatically in {delay:.0f}s",
                level="warn",
                restart_at=self.server.restart_at,
                delay=delay,
            )
        log.info("restart_scheduled delay=%.0fs crash=%d/%d", delay, recent, max_crashes)
        await self.server.bus.publish(
            Event(
                type="restart_scheduled",
                message=f"Restarting automatically in {delay:.0f}s (crash {recent} of {max_crashes})",
                level="warn",
                data={"delay": delay, "restart_at": self.server.restart_at, "crash_count": recent},
            )
        )
        self.sleeping = True
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return  # cancelled, or "restart now" took over
        finally:
            self.sleeping = False
        try:
            await self._run_pending_restart("auto-restart")
        except ServerError:
            pass  # already published as auto_restart_failed

    async def _run_pending_restart(self, actor: str, forced: bool = False) -> dict[str, Any]:
        """Leave RESTART_PENDING by starting the server. Only this method may
        start from that state, and the lock in start() makes it single-shot."""
        try:
            result = await self.server.start(actor=actor, _from_pending=True)
        except ServerError as exc:
            self.server.restart_at = None
            await self.server.bus.publish(
                Event(
                    type="auto_restart_failed",
                    level="error",
                    message=f"The automatic restart could not start the server: {exc}",
                )
            )
            if self.server.state == ServerState.RESTART_PENDING:
                await self.server.set_state(
                    ServerState.CRASHED, "Automatic restart failed", level="error"
                )
            raise
        log.info("restart_started actor=%s forced=%s", actor, forced)
        await self.server.bus.publish(
            Event(
                type="restart_started",
                level="info",
                message="Starting the server after the crash",
                data={"actor": actor, "forced": forced},
            )
        )
        self._recovery_task = asyncio.create_task(self._announce_recovery(), name="mc-recovery")
        return result

    async def _announce_recovery(self) -> None:
        # "Recovered" only once startup has actually completed.
        if await self.server.wait_online():
            await self.server.bus.publish(
                Event(
                    type="server_recovered",
                    message="Server recovered after a crash",
                    level="success",
                    data={"startup_seconds": self.server.startup_seconds},
                )
            )

    def _pending_or_raise(self) -> None:
        if self.server.state != ServerState.RESTART_PENDING:
            raise ServerError(
                f"No automatic restart is pending (the server is {self.server.state.value.lower()})."
            )
        task = self.task
        if task and not task.done() and not self.sleeping:
            # The countdown already reached zero and the start is under way.
            # Interrupting it now could leave a half-launched process.
            raise ServerError("The automatic restart is already starting the server.")

    async def restart_now(self, actor: str = "system") -> dict[str, Any]:
        """Skip the rest of the countdown and start immediately."""
        self._pending_or_raise()
        task = self.task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
        log.info("restart_forced actor=%s", actor)
        await self.server.bus.publish(
            Event(type="restart_forced", level="info", message=f"Restart now requested by {actor}")
        )
        return await self._run_pending_restart(actor, forced=True)

    async def cancel_pending_restart(self, actor: str = "system") -> dict[str, Any]:
        """Stop the countdown. The server stays stopped."""
        self._pending_or_raise()
        task = self.task
        if task and not task.done():
            task.cancel()
        self.server.restart_at = None
        self.server.restart_delay = None
        self.server.auto_restart_cancelled = True
        await self.server.set_state(ServerState.CRASHED, f"Automatic restart cancelled by {actor}")
        log.info("restart_cancelled actor=%s", actor)
        await self.server.bus.publish(
            Event(
                type="restart_cancelled",
                level="info",
                message="Automatic restart cancelled. The server will stay stopped.",
            )
        )
        return {"cancelled": True}

    def clear_crash_block(self) -> None:
        self.crash_times.clear()
        self.server.auto_restart_blocked = False
        self.server.auto_restart_block_reason = None
        self.server.remember()
