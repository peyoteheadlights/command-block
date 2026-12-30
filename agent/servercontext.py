"""One Minecraft server and everything that looks after it.

The agent holds one ServerContext per server (see AgentCore in core.py).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from . import (
    colors,
    consolefriends,
    downtime,
    farview,
    linkedpack,
    memory,
    protection,
    quests,
    safechange,
    watchers,
)
from .autosleep import AutoSleep
from .backups import BackupManager
from .database.db import ServerDb
from .events import Event, ServerBus
from .jobs import JobConflict, JobHandle
from .minecraft.chat import ChatLog, parse_chat
from .minecraft.console import ConsoleLine, ParsedSignals
from .minecraft.crash import CrashReporter
from .minecraft.playeractions import Action, PlayerActions
from .minecraft.process import MinecraftServer
from .minecraft.state import controls
from .mods import sides
from .mods.deepscan import DeepScanner
from .mods.fit import Later as FitCheck
from .mods.jarscan import JarScanner
from .mods.manager import ModManager
from .monitoring.answering import AnswerWatch
from .monitoring.metrics import MetricsMonitor
from .monitoring.players import PlayerTracker
from .monitoring.tps import TpsMonitor
from .scheduler.scheduler import Scheduler
from .tasks import repeat
from .whitelist import whitelist_addon

if TYPE_CHECKING:
    from .core import AgentCore


log = logging.getLogger("msc.core")


class ServerContext:
    """Everything that belongs to one Minecraft server."""

    def __init__(self, core: AgentCore, server_id: str) -> None:
        self.core = core
        self.server_id = server_id
        self.config = core.config.for_server(server_id)
        self.config.ensure_dirs()
        self.bus = ServerBus(core.bus, server_id)
        self.db = ServerDb(core.db, server_id)
        core.db.register_server(
            server_id,
            self.config.server.name,
            str(self.config.server_dir),
            self.config.server.type,
        )
        if not core.db.server_color(server_id):
            taken = [other.color for other in core.servers.values() if other is not self]
            core.db.set_server_color(server_id, colors.next_unused(taken))

        self.server = MinecraftServer(self.config, self.bus, self.db)
        self.players = PlayerTracker(self.config, self.bus, self.db, server_id)
        self.metrics = MetricsMonitor(self.config, self.bus, self.db, self.server)
        self.tps = TpsMonitor(self.config, self.bus, self.db, self.server)
        self.mods = ModManager(self.config, self.bus, self.db, self.server)
        # The "Still fit?" check, after a mod or version change (agent/mods/fit.py).
        self.fit = FitCheck(self)
        self.jarscan = JarScanner(self)
        self.deepscan = DeepScanner(self)
        self.backups = BackupManager(self.config, self.bus, self.db, self.server, jobs=core.jobs)
        self.crashes = CrashReporter(
            self.config, self.db, self.server, self.metrics, self.players, self.mods
        )
        self.scheduler = Scheduler(
            self.config, self.bus, self.db, self.server, self.backups, core.notifier, self.players
        )

        self.player_actions = PlayerActions(self.server, self.bus)
        self.player_actions.addon = self._whitelist_addon
        # In-game chat as the console printed it, and the watcher that stops
        # a server nobody is playing on (off unless this server turns it on).
        self.chat = ChatLog()
        self.autosleep = AutoSleep(self)
        # Far view's "Load the world ahead": Chunky at night (agent/farview.py).
        self.night_load = farview.NightLoad(self)
        self.spam = watchers.ChatSpam(self)
        # The Companion mod reports kills since this server started, and when
        # a boss's death line counted one ((player id, boss) -> monotonic
        # time), so the same kill never counts twice (agent/quests/roleplay_extras.py).
        self.companion_kills = False
        self.boss_counted: dict[tuple[str, str], float] = {}
        # Online and really answering, or online and stuck.
        self.answering = AnswerWatch(self)
        # Diagnose server's last (or running) result (agent/diagnose.py).
        self.diagnosis: dict[str, Any] | None = None
        # "Restart when nobody's on" watching the player count (agent/downtime.py).
        self._empty_task: asyncio.Task | None = None

        self.server.signal_hook = self._console_signals
        self.server.crash_hook = self.crashes.collect
        self.server.plugin_names = lambda: {
            n for m in self.mods.scan(use_cache=True) for n in (m.mod_id, m.name)
        }
        self.server.maintenance = core.config.maintenance.enabled
        self.scheduler.set_maintenance = core.set_maintenance
        self.server.start_guard = lambda: core.ports.start_conflicts(self)
        self.server.start_warnings = lambda: [
            # The guard holding the port isn't "another program".
            *([] if core.guard.holds(self) else core.ports.start_warnings(self)),
            *memory.start_warnings(self),
        ]
        self.server.before_launch = self._before_launch
        self.server.restart_called_off = self._restart_called_off
        self.server.busy = self.busy
        self._update_task: asyncio.Task | None = None
        self._jar_scan_task: asyncio.Task | None = None
        self._stop_backup: asyncio.Task | None = None

    async def _before_launch(self) -> list[str]:
        """As the server starts: a Test server's builds are copied in (a
        failed copy is said in the console, and the start goes on), then
        the jar check moves any jar it found something in to quarantine
        (a jar it can't move stops the start), then Join protection picks
        the start arguments."""
        from . import testserver

        # Forget kill events until this run's Companion says it sends them.
        self.companion_kills = False
        try:
            copied = await asyncio.to_thread(testserver.copy_builds, self)
            if copied:
                self.server._emit_console(
                    f"[agent] copied from the build folder: {', '.join(copied)}"
                )
        except Exception as exc:
            self.server._emit_console(f"[agent] build folder not copied: {exc}")
            await self.bus.publish(
                Event(
                    type="build_copy_failed",
                    level="warn",
                    message=f"Build folder not copied: {exc}",
                )
            )
        if self.config.server_type.edition == "bedrock":
            from .ports import set_udp_ports

            try:
                said = await asyncio.to_thread(self.core.waterdog.before_launch, self)
            except (OSError, ValueError) as exc:  # never stops a start
                said = f"[agent] allow-list and online-mode not checked: {exc}"
            if said:
                self.server._emit_console(said)

            try:
                udp = await asyncio.to_thread(set_udp_ports, self.config.server_dir)
            except (OSError, ValueError) as exc:  # never stops a start
                self.server._emit_console(f"[agent] server-udp-ports not set: {exc}")
            else:
                if udp:
                    self.server._emit_console(
                        f"[agent] set server-udp-ports={udp} so Bedrock players' game traffic "
                        f"uses one UDP port (the same number as the game port)"
                    )

        try:
            # Far view's "generate unvisited land" in DH's own config files.
            await asyncio.to_thread(farview.before_start, self)
        except OSError as exc:
            self.server._emit_console(f"[agent] far view setting not written: {exc}")
        await self.jarscan.before_start()
        return await self.core.guard.before_launch(self)

    def _whitelist_addon(self, kind: str) -> Action | None:
        addon = whitelist_addon(self)
        return addon.actions.get(kind) if addon else None

    async def _console_signals(self, sig: ParsedSignals, line: ConsoleLine) -> None:
        await self.players.handle_signals(sig, line)
        await self.player_actions.handle(sig, line)
        if sig.companion_events:
            self.companion_kills = True
        if sig.named_death:
            quests.roleplay_extras.boss_died(self, sig.named_death)
        if sig.companion_kill:
            quests.roleplay_extras.boss_killed(self, *sig.companion_kill)
        if sig.companion_npc:
            quests.roleplay_extras.npc_talked(self, *sig.companion_npc)
        if sig.companion_structure:
            quests.roleplay_extras.structure_entered(self, *sig.companion_structure)
        if sig.companion_quests:
            self.core.quests.spawn(self.core.quests.chat.asked(self, *sig.companion_quests))
        await self.core.whitelist.heard(self, line)
        await watchers.heard(self, line)
        consolefriends.heard(self, line)
        said = parse_chat(line)
        if said and said[0] == "player" and self.core.links.hear(self, said[1] or "", said[2]):
            return  # a link code: kept out of the chat log, so never bridged to Discord
        if said and said[0] == "player":
            await self.spam.heard(said[1] or "", said[2])
            # Its own job: "!claim" waits for the console's answer to an item count.
            self.core.quests.spawn(self.core.quests.chat.heard(self, said[1] or "", said[2]))
        message = self.chat.add(line)
        if message is not None:
            # Not stored in the database: chat is as chatty as the console
            # itself, and only the page watching this server receives it.
            await self.bus.publish(Event(type="chat", message=message.text, data=message.to_dict()))

    @property
    def name(self) -> str:
        return self.config.server.name

    @property
    def color(self) -> str | None:
        return self.core.db.server_color(self.server_id)

    def busy(self, job_id: str | None = None) -> str | None:
        """What is changing this server's files right now, by name, or None.
        Start, auto-sleep and Remove all ask this one question. ``job_id`` is
        the asker's own job (a restore starting the server at its end)."""
        if self.server.held_by:
            return self.server.held_by
        job = self.core.jobs.risky_job(self.server_id)
        if job is not None and job.id != job_id:
            return job.title
        if self.backups.running:
            return f"Backing up {self.name}"
        return None

    def require_free(self) -> None:
        """Refuse (409) while another change holds this server."""
        if self.server.held_by:
            raise JobConflict(
                f"Wait for '{self.server.held_by}' to finish first. A server runs one "
                "change like this at a time."
            )

    async def mod_change(
        self,
        title: str,
        change: Callable[[], Awaitable[Any]],
        user: str | None = None,
        how: str | None = None,
        targets: tuple[str, ...] = (),
    ) -> Any:
        """Run a change to this server's mods as a risky job, so it never
        runs during a restore or another change (and they wait for it).
        ``how`` is None (server stopped), "live" (PlugManX, ``targets`` are
        the files it unloads first) or "restart" (agent/mods/live.py)."""
        from .mods import live

        self.require_free()
        if how is not None:
            live.check(self, how, "change it")

        async def run(job: JobHandle) -> Any:
            job.step(title)
            if how == "live":
                return await live.live(self, change, targets)
            if how == "restart":
                return await live.restarting(self, change, user or "system", job.id)
            result = await change()
            downtime.mark(self, "mods")  # Minecraft reads mods only at start
            return result

        _, result = await self.core.jobs.run(
            "mods", f"{title} on {self.name}", run, server_id=self.server_id, risky=True, user=user
        )
        return result

    # ------------------------------------------------------------------
    async def handle(self, event: Event) -> None:
        """This server's own events, passed on by AgentCore."""
        await self.tps.handle(event)
        self.fit.heard(event)
        if event.type in ("server_stopped", "server_crashed"):
            try:
                await self.players.clear_online()
            except Exception:  # pragma: no cover
                log.exception("could not clear the online player list")
        try:
            if event.type == "player_joined":
                self.core.guard.note_peak(self)
            if event.type == "server_started":
                await watchers.compare(self)
                await protection.router_open(self)
                await self.core.waterdog.start(self)
            elif event.type in ("server_stopped", "server_crashed"):
                watchers.remember(self)
                await protection.router_close(self)
                await self.core.waterdog.stop(self)
                if event.type == "server_stopped" and self.backup_on_stop(event):
                    self._stop_backup = asyncio.create_task(self._backup_after_stop())
            elif event.type == "backup_restored":
                watchers.remember(self)
        except Exception:  # pragma: no cover - reported, never stops the server's events
            log.exception("the Protection card's start/stop work failed")
        try:
            await self.scheduler.heard(event)
        except Exception:  # pragma: no cover - reported, never stops the server's events
            log.exception("event schedules failed")

    def backup_on_stop(self, event: Event) -> bool:
        """Back up now? Only when it's on, after a planned stop that isn't
        a restart, a restore or a stop for a backup (the server is held or
        a job runs on it then), and only if someone joined since the last
        backup."""
        if not self.config.backups.on_stop:
            return False
        if event.data.get("reason") not in ("user_stop", "scheduled_stop"):
            return False
        if event.data.get("restart") or self.server.held_by or self.core.stopping:
            return False
        if self.core.jobs.risky_job(self.server_id):
            return False
        last = self.core.db.query_one(
            "SELECT MAX(created_at) AS at FROM backups WHERE server_id = ? AND status = 'ok'",
            (self.server_id,),
        )
        since = (last or {}).get("at") or 0
        return bool(
            self.core.db.query_one(
                "SELECT 1 FROM player_sessions WHERE server_id = ? AND joined_at > ? LIMIT 1",
                (self.server_id, since),
            )
        )

    def _restart_called_off(self) -> None:
        """The stop was part of a restart until now. The jar checks for its
        start are no use, and the backup after a stop is due after all."""
        self.jarscan.skip()
        stopped = Event(type="server_stopped", message="", data={"reason": "user_stop"})
        if self.backup_on_stop(stopped):
            self._stop_backup = asyncio.create_task(self._backup_after_stop())

    async def _backup_after_stop(self) -> None:
        try:
            await self.backups.create(
                name="after-stop", kind="scheduled", note="When the server stopped"
            )
        except Exception as exc:  # the backup's own failure alert has gone out
            log.warning("backup after stop failed: %s", exc)

    async def start(self) -> None:
        # Read before this start writes anything new.
        last_alive = self.core.agent_last_alive()
        # A change cut off by a power cut is put back before anything can
        # start the server on half-moved files.
        self.backups.changes.settle(await safechange.recover(self.server))
        await asyncio.to_thread(self.backups.clear_parts)
        # Establish facts before the apps can ask for them, so the first
        # status it sees is verified rather than assumed.
        self.server.verify_state()
        if self.server.left_behind is not None:
            await self.server.watch_left_behind()
            await self.bus.publish(
                Event(
                    type="server_left_running",
                    level="warn",
                    message=(
                        f"{self.name} was still running when the agent started, so the "
                        "agent can't reach its console: commands, backups and the player "
                        "list wait until it restarts. Type /stop in the game to stop it "
                        "cleanly, then start it from the app."
                    ),
                    data={"pid": self.server.pid},
                )
            )
        # `java -version` can take seconds on a cold disk; don't block the loop.
        await asyncio.to_thread(self.server.launch.detect_java)
        if self.server.state.value == "OFFLINE":
            # Nothing is running, so "nobody is online" is a verified fact.
            # Sessions the last agent left open end when it was last alive,
            # not now: hours the PC was off aren't playtime.
            await self.players.clear_online(at=last_alive)
        elif self.server.left_behind is not None:
            # Still running, but without its console nobody's joins or leaves
            # can be seen: the old sessions end there and the count is unknown.
            await self.players.clear_online(at=last_alive)
            self.players.verified_at = self.players.verified_source = None
        self.metrics.start(
            player_source=lambda: self.players.online() if self.players.verified else None
        )
        self.tps.start()
        self.scheduler.seed_defaults()
        self.scheduler.start()
        self._update_task = asyncio.create_task(
            self._update_check_loop(), name=f"mod-updates-{self.server_id}"
        )
        self._jar_scan_task = asyncio.create_task(
            self._jar_scan_loop(), name=f"jar-scan-{self.server_id}"
        )
        self.autosleep.start()
        self.night_load.start()
        self.answering.start()

    async def _update_check_loop(self) -> None:
        hours = self.config.mods.update_check_hours
        if hours <= 0:
            return

        async def check() -> None:
            await linkedpack.check_quietly(self, relay=False)
            await sides.catch_up(self.mods)
            await self._tell_updates()

        await repeat(check, hours * 3600, "the mod update check", first=60)

    async def _tell_updates(self) -> None:
        """Check for updates and tell about the ones out of the update hold."""
        updates = await self.mods.updates.check_updates(background=True)
        ready = [u for u in updates if not u["held_until"]]
        if ready:
            await self.bus.publish(
                Event(
                    type="mod_updates_available",
                    level="info",
                    message=f"{len(ready)} mod update(s) available",
                    data={"updates": ready[:10]},
                )
            )

    async def _jar_scan_loop(self) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                await self.jarscan.tick()
            except Exception:
                log.debug("jar check failed", exc_info=True)
            try:
                await self.deepscan.tick()
            except Exception:
                log.warning("scheduled deep scan failed", exc_info=True)
            await asyncio.sleep(300)

    async def stop(self) -> None:
        if self._update_task:
            self._update_task.cancel()
        if self._empty_task:
            self._empty_task.cancel()
        self.fit.stop()
        if self._jar_scan_task:
            self._jar_scan_task.cancel()
        await self.autosleep.stop()
        await self.night_load.stop()
        await self.answering.stop()
        await self.metrics.stop()
        await self.tps.stop()
        await self.scheduler.stop()
        await self.mods.close()
        await self.server.shutdown()

    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        status = self.server.status()
        online = self.players.online()
        # None means "not established yet", which the apps render as
        # Unknown. It is not the same as a verified zero.
        status["players_online"] = self.players.online_count()
        status["players_verified"] = self.players.verified
        status["players_source"] = self.players.verified_source
        status["players"] = online
        status["metrics"] = self.metrics.last or self.metrics.snapshot()
        port = self.core.ports.port_of(self)
        status["game_port"] = port.to_dict()
        running = self.core.jobs.risky_job(self.server_id)
        status["job"] = running.to_dict() if running else None
        status["agent"] = self.core.agent_status(self)
        status["sleep"] = self.autosleep.status()
        status["answering"] = self.answering.status()
        status["restart_waiting"] = downtime.waiting(self)
        status.update(self.controls())
        return status

    def controls(self) -> dict[str, Any]:
        """The label and buttons every app shows (minecraft/state.py)."""
        return controls(
            self.server.state,
            self.answering.status(),
            self.busy(),
            self.server.left_behind is not None,
        )

    def summary(self) -> dict[str, Any]:
        """One row of the All servers view: measured facts only."""
        status = self.server.status()
        place = self.core.db.server_row(self.server_id) or {}
        return {
            "id": self.server_id,
            "name": self.name,
            "color": place.get("color"),
            # Where the owner put it on All servers: null is after the placed ones.
            "position": place.get("position"),
            "group": place.get("group_name") or "",
            "state": status["state"],
            "state_verified": status["state_verified"],
            "uptime": status["uptime"],
            "players_online": self.players.online_count(),
            "players_verified": self.players.verified,
            "max_players": self.config.server.max_players,
            "minecraft_version": status["minecraft_version"],
            # What kind of server this is, so the apps can name its
            # add-ons the way this type names them (mods or plugins).
            "type": status["server_type"],
            "type_name": status["server_type_name"],
            # The owner's own jar: never checked or updated by the app.
            "custom_jar": self.config.server.custom_jar,
            # A Test server: the apps show a Test badge, Simple mode hides it.
            "test": self.config.server.test,
            # Who it's for (first run's question): the Store tab is only on
            # "community" servers (agent/store.py).
            "played_by": self.config.server.played_by,
            "content": self.config.server_type.content,
            # Java or Bedrock, and what this type can and can't do, so the
            # pages show "not applicable" instead of a control that does
            # nothing (agent/servertypes).
            "edition": self.config.server_type.edition,
            "capabilities": {
                "memory_limit": self.config.server_type.takes_memory_limit,
                "speed": self.config.server_type.reports_speed,
                "crossplay": self.config.server_type.crossplay,
                "reads_chat": self.config.server_type.reads_chat,
                "bans": self.config.server_type.bans,
                "addons": self.config.server_type.addons,
                "mods": bool(self.config.server_type.content_folder),
                "hangar": bool(self.config.server_type.hangar_platform),
                "curseforge": bool(self.mods.curseforge.loaders),
            },
            "crossplay": bool(self.config.server.crossplay),
            "game_port": self.core.ports.port_of(self).to_dict(),
            # Game speed, null until the server has reported it.
            "tps": status["tps"],
            "directory": status["directory"],
            "default": self.server_id == self.core.config.default_server_id,
            "recent_crashes": status["recent_crashes"],
            "answering": self.answering.status(),
            **self.controls(),
        }
