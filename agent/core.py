"""AgentCore wires the subsystems together and owns their lifecycle.

Shared by every server: the event bus, the database (and its event writer),
the notifier, sign-in, the job tracker and the port manager.

Per server: a ServerContext holding that server's process supervisor,
player tracker, metrics, TPS monitor, mods, backups, crash reporter and
scheduler. AgentCore keeps them in ``servers``, keyed by server id, in the
order config.yaml lists them. The first one is what the unprefixed API
routes and ``core.server`` refer to.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

from . import (
    __version__,
    colors,
    consolefriends,
    downtime,
    farview,
    linkedpack,
    memory,
    protection,
    roleplay_extras,
    safechange,
    supportask,
    watchers,
)
from .autosleep import AutoSleep
from .backups.manager import BackupManager
from .config import ConfigError
from .database.db import Database, ServerDb
from .database.event_writer import EventWriter
from .discord.links import Links
from .events import AGENT_SCOPE, Event, EventBus, ServerBus
from .game_events import GameEvents
from .jobs import JobConflict, JobHandle, JobTracker
from .joinguard import GuardHub
from .keepawake import KeepAwake
from .minecraft.chat import ChatLog, parse_chat
from .minecraft.crash import CrashReporter
from .minecraft.playeractions import PlayerActions
from .minecraft.process import MinecraftServer, ServerError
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
from .notes import SafetyNotes
from .notifications.dispatcher import Notifier
from .ports import PortManager
from .quests import Quests
from .scheduler.scheduler import Scheduler
from .security import antivirus
from .security.auth import AuthManager
from .softwarecheck import SoftwareCheck
from .startrequests import StartRequests
from .tailscale_watch import TailscaleWatch
from .updates import Updater
from .wake import Wake
from .whitelist import Whitelist, whitelist_addon

log = logging.getLogger("msc.core")


class UnknownServer(LookupError):
    """No server with that id is registered."""


class ServerContext:
    """Everything that belongs to one Minecraft server."""

    def __init__(self, core: AgentCore, server_id: str):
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
        # time), so the same kill never counts twice (agent/roleplay_extras.py).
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

    def _whitelist_addon(self, kind: str):
        addon = whitelist_addon(self)
        return addon.actions.get(kind) if addon else None

    async def _console_signals(self, sig, line) -> None:
        await self.players.handle_signals(sig, line)
        await self.player_actions.handle(sig, line)
        if sig.companion_events:
            self.companion_kills = True
        if sig.named_death:
            roleplay_extras.boss_died(self, sig.named_death)
        if sig.companion_kill:
            roleplay_extras.boss_killed(self, *sig.companion_kill)
        if sig.companion_npc:
            roleplay_extras.npc_talked(self, *sig.companion_npc)
        if sig.companion_structure:
            roleplay_extras.structure_entered(self, *sig.companion_structure)
        if sig.companion_quests:
            self.core.quests.spawn(self.core.quests.asked(self, *sig.companion_quests))
        await self.core.whitelist.heard(self, line)
        await watchers.heard(self, line)
        consolefriends.heard(self, line)
        said = parse_chat(line)
        if said and said[0] == "player" and self.core.links.hear(self, said[1] or "", said[2]):
            return  # a link code: kept out of the chat log, so never bridged to Discord
        if said and said[0] == "player":
            await self.spam.heard(said[1] or "", said[2])
            # Its own job: "!claim" waits for the console's answer to an item count.
            self.core.quests.spawn(self.core.quests.heard(self, said[1] or "", said[2]))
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
        await asyncio.to_thread(self.server.detect_java)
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
        await asyncio.sleep(60)
        while True:
            try:
                await linkedpack.check_quietly(self, relay=False)
                await sides.catch_up(self.mods)
                await self._tell_updates()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.debug("mod update check failed", exc_info=True)
            await asyncio.sleep(hours * 3600)

    async def _tell_updates(self) -> None:
        """Check for updates and tell about the ones out of the update hold."""
        updates = await self.mods.check_updates(background=True)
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
            except asyncio.CancelledError:
                raise
            except Exception:
                log.debug("jar check failed", exc_info=True)
            try:
                await self.deepscan.tick()
            except asyncio.CancelledError:
                raise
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


class AgentCore:
    def __init__(self, config):
        self.config = config
        self.config.ensure_dirs()
        self.started_at = time.time()
        self.bus = EventBus()
        self.db = Database(config.database_path)
        antivirus.remember(self.db)
        self.events = EventWriter(self.db)
        self.auth = AuthManager(config, self.db, self.bus)
        # The owner's other PCs, sharing one account (agent/yourpcs.py).
        from .yourpcs import YourPCs

        self.pcs = YourPCs(self)
        from .discord.botpc import BotPC

        # Which of the PCs runs the Discord bot (agent/discord/botpc.py).
        self.botpc = BotPC(self)
        self.jobs = JobTracker(self.db, self.bus)
        self.jobs.mark_interrupted()
        self.ports = PortManager(self)
        # Downloaded Bedrock server zips are kept here, one per version.
        from .servertypes import bedrock

        bedrock.configure(config.data_dir)
        # The last good answer from each official site (agent/savedlists.py).
        from . import savedlists
        from .servertypes import versions

        savedlists.configure(config.data_dir)
        versions.load_java()
        self.servers: dict[str, ServerContext] = {}
        self.notifier = Notifier(config, self.bus, self.db, servers=self.servers)
        self.notifier.can_see = self.auth.may_see_alert
        self.notifier.pc_label = self.pcs.label
        for server_id in config.server_ids:
            self.servers[server_id] = ServerContext(self, server_id)

        # Asks Windows not to sleep while any server runs.
        self.keepawake = KeepAwake(self)
        # Looks for a newer version of the app (agent/updates.py).
        self.updates = Updater(self)
        # The signed notes file (agent/notes.py) and the daily look for newer
        # server software (agent/softwarecheck.py).
        self.notes = SafetyNotes(self)
        self.software = SoftwareCheck(self)
        # One copy of each mod file: the daily share and tidy (agent/mods/store.py).
        from .mods.store import Upkeep

        self.mod_files = Upkeep(self)
        # Moves the agent onto Tailscale and checks it every minute after.
        self.tailscale = TailscaleWatch(self)
        # DuckDNS and No-IP names for the home address (agent/ddns.py).
        from .ddns import Names

        self.ddns = Names(self)
        # playit.gg's program, its link and its tunnels (agent/playit.py).
        from .playit import Playit

        self.playit = Playit(self)
        # WaterdogPE in front of a plain Bedrock server, for playit (agent/waterdog.py).
        from .waterdog import Waterdog

        self.waterdog = Waterdog(self)
        # Apps reach this PC from anywhere through the meeting point (agent/meetingpoint.py).
        from .meetingpoint import MeetingPoint

        self.meeting_point = MeetingPoint(self)
        self.wake = Wake(self)
        # Join protection and "Start when someone joins" (agent/joinguard.py).
        self.guard = GuardHub(self)
        # The download link for made modpacks and resource packs (agent/downloadlink.py).
        from .downloadlink import LinkServer

        self.download_link = LinkServer(self)
        # Linked accounts work without the bot (the apps list and remove
        # them); the bot itself only exists while a token is set.
        self.links = Links(self.db)
        self.start_requests = StartRequests(self)
        self.quests = Quests(self)
        self.game_events = GameEvents(self)
        self.whitelist = Whitelist(self)
        # Servers on a host's Pterodactyl panel (agent/rented.py).
        from .rented import RentedServers

        self.rented = RentedServers(self)
        # The owner's Microsoft sign-in, for Diagnose server (agent/microsoft.py).
        from .microsoft import Microsoft

        self.microsoft = Microsoft(config.data_dir)
        # Sign in with Modrinth, for putting modpacks on it (agent/modrinthshare.py).
        from .modrinthshare import ModrinthAccount

        self.modrinth = ModrinthAccount(config)
        # HeadlessMC and its own sign-in, for the join with all mods (agent/headlessmc.py).
        from .headlessmc import HeadlessMc

        self.headlessmc = HeadlessMc(config.data_dir)
        self.discord: Any = None
        # The bot posts alerts in its alerts channel (and the webhook steps aside).
        self.notifier.bot = lambda: self.discord

        self.bus.subscribe(self._persist_event)
        self.bus.subscribe(self.notifier.handle)
        self.bus.subscribe(self._dispatch)
        self.bus.subscribe(self.keepawake.handle)
        self.bus.subscribe(supportask.handler(self.db))
        self.bus.subscribe(self.start_requests.handle)
        self._cert_task: asyncio.Task | None = None
        self._cert_alerted: str | None = None
        self._servers_lock = asyncio.Lock()
        self.restart: Callable[[], None] | None = None
        # True while stop() runs: the servers stopping then are not "a stop"
        # to back up after; they start again with the agent.
        self.stopping = False

    def agent_last_alive(self) -> float | None:
        """The newest thing the last run of the agent wrote (a measurement
        or an event, for any server): when it was last known to be running.
        Read once, before this run writes anything."""
        if not hasattr(self, "_last_alive"):
            row = self.db.query_one(
                "SELECT MAX(ts) AS ts FROM (SELECT MAX(ts) AS ts FROM metrics "
                "UNION ALL SELECT MAX(ts) FROM events)"
            )
            self._last_alive = float(row["ts"]) if row and row["ts"] is not None else None
        return self._last_alive

    def request_restart(self) -> None:
        """Stop so the startup task starts the agent again. agent/main.py
        sets ``restart``; run any other way, nothing can restart the agent."""
        if self.restart is None:
            log.warning("A restart was asked for, but nothing can restart the agent here")
        else:
            self.restart()

    # -- lookup -------------------------------------------------------------
    @property
    def default(self) -> ServerContext:
        return self.servers[self.config.default_server_id]

    @property
    def discord_servers(self) -> dict[str, ServerContext]:
        """The servers the Discord bot knows: every one but Test servers."""
        return {sid: ctx for sid, ctx in self.servers.items() if not ctx.config.server.test}

    def server_names(self) -> dict[str, str]:
        """Every server a moderator can be given, id -> name: this PC's and
        the rented ones (agent/rented.py)."""
        return {**{sid: ctx.name for sid, ctx in self.servers.items()}, **self.rented.names()}

    def get_server(self, server_id: str) -> ServerContext:
        ctx = self.servers.get(server_id)
        if ctx is None:
            raise UnknownServer(f"There is no server with the id '{server_id}'")
        return ctx

    # The first server's managers, as they were reached before there were
    # several servers. New code should go through a ServerContext.
    @property
    def server(self) -> MinecraftServer:
        return self.default.server

    @property
    def players(self) -> PlayerTracker:
        return self.default.players

    @property
    def metrics(self) -> MetricsMonitor:
        return self.default.metrics

    @property
    def tps(self) -> TpsMonitor:
        return self.default.tps

    @property
    def mods(self) -> ModManager:
        return self.default.mods

    @property
    def backups(self) -> BackupManager:
        return self.default.backups

    @property
    def crashes(self) -> CrashReporter:
        return self.default.crashes

    @property
    def scheduler(self) -> Scheduler:
        return self.default.scheduler

    # ------------------------------------------------------------------
    async def _persist_event(self, event: Event) -> None:
        if event.type in (
            "console",
            "metrics",
            "job",
            "chat",
            "alert",
            "player_died",
            "player_advancement",
        ):
            return  # far too chatty for the database, or kept elsewhere (alerts)
        self.events.add(
            event.server_id or AGENT_SCOPE,
            event.type,
            event.message,
            level=event.level,
            data=event.data or None,
        )

    async def _dispatch(self, event: Event) -> None:
        ctx = self.servers.get(event.server_id) if event.server_id else None
        if ctx is not None:
            await ctx.handle(event)

    # ------------------------------------------------------------------
    async def start(self) -> None:
        self.agent_last_alive()
        await asyncio.to_thread(antivirus.load)  # loading amsi.dll can take a moment
        for ctx in list(self.servers.values()):
            await ctx.start()
        self.rented.start()
        self._cert_task = asyncio.create_task(self._certificate_watch_loop(), name="cert-watch")
        await self.bus.publish(
            Event(type="agent_started", level="success", message="Server agent started")
        )
        await self.updates.start()
        self.notes.start()
        self.software.start()
        self.mod_files.start()
        self.tailscale.start()
        self.ddns.start()
        self.playit.start()
        self.meeting_point.start()
        self.wake.start()
        self.guard.start()
        try:
            await self.download_link.ensure()
        except Exception:  # the link must never stop the agent starting
            log.exception("the download link didn't start")
        self.pcs.start()
        await self._check_database_access()
        self.game_events.start()
        self.quests.start()
        self.start_discord()
        # After the bot, so a request that ran out while the agent was off
        # still tells its asker.
        self.start_requests.load()
        for ctx in list(self.servers.values()):
            if ctx.server.left_behind is not None and ctx.server.behind_guard:
                await self.guard.take_back(ctx)
        await downtime.start_after_agent(self)

    async def _check_database_access(self, windows: bool = os.name == "nt") -> None:
        """The database holds every password hash: only the agent's Windows
        account (and SYSTEM, Administrators) may open it. The installer sets
        that; this says so when it isn't true any more."""
        from .security.certs import folder_access

        if not windows:
            return  # Windows only, like the installer that sets it
        status, detail = await asyncio.to_thread(folder_access, self.config.database_path)
        if status == "shared":
            await self.bus.publish(
                Event(
                    type="database_shared",
                    level="error",
                    message="Other Windows accounts on this PC can open Command Block's "
                    f"account database. {detail}.",
                    data={"path": str(self.config.database_path)},
                )
            )

    def start_discord(self) -> None:
        """Start the bot when a token is set. Without one the Discord client
        isn't even imported (weak mini PCs come first). With several PCs,
        once this PC has heard which one is the Bot PC."""
        token = self.config.discord_bot_token
        if self.pcs.joined():
            self.botpc.update_soon()
        elif token and self.discord is None:
            from .discord.bot import Bot

            self.discord = Bot(self, token)
            self.discord.start()

    async def save_discord_token(self, token: str) -> None:
        from installer.setup_tool import write_env_value

        from .appinfo import default_env_path

        path = self.config.env_path or default_env_path()
        await asyncio.to_thread(write_env_value, path, "MCSC_DISCORD_BOT_TOKEN", token)
        os.environ["MCSC_DISCORD_BOT_TOKEN"] = token

    async def set_discord_token(self, token: str | None) -> None:
        """Save a new bot token in .env (or remove it), then reconnect. With
        several PCs this PC becomes the Bot PC (or the bot stops on all)."""
        await self.save_discord_token(token or "")
        if self.pcs.joined():
            self.botpc.set_token(token or "")
            await self.botpc.update()
            return
        if self.discord is not None:
            await self.discord.stop()
            self.discord = None
        self.start_discord()

    async def check_certificate(self) -> dict:
        """Read the certificate and alert on approaching expiry.

        Source of truth: the certificate file itself. If it cannot be read the
        result is reported as unknown - never as "valid".
        """
        status = self.metrics.certificate_status()
        if not status.get("enabled"):
            return status
        severity = status.get("expiry_severity")
        days = status.get("days_remaining")
        if severity in ("warn", "critical") and self._cert_alerted != severity:
            self._cert_alerted = severity
            await self.bus.publish(
                Event(
                    type="certificate_expiring",
                    level="error" if severity == "critical" else "warn",
                    message=(
                        f"TLS certificate expires in {days:.0f} days"
                        if days is not None
                        else "TLS certificate expiry could not be read"
                    ),
                    data={
                        "days_remaining": days,
                        "severity": severity,
                        "certificate": status.get("certificate_path"),
                        "renew": "python -m installer.make_certs --renew",
                    },
                )
            )
        elif severity == "ok":
            self._cert_alerted = None
        if not status.get("parsed") and self._cert_alerted != "unreadable":
            self._cert_alerted = "unreadable"
            await self.bus.publish(
                Event(
                    type="certificate_problem",
                    level="error",
                    message="The TLS certificate could not be read, so its expiry is unknown",
                    data={"error": status.get("parse_error")},
                )
            )
        return status

    async def _certificate_watch_loop(self) -> None:
        if not self.config.tls_enabled:
            return
        hours = self.config.tls.check_interval_hours
        await asyncio.sleep(5)
        while True:
            try:
                await self.check_certificate()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("certificate check failed")
            await asyncio.sleep(max(hours, 0.25) * 3600)

    async def stop(self) -> None:
        self.stopping = True
        await self.bus.publish(Event(type="agent_stopping", message="Server agent stopping"))
        # First, while the rest still works: warn players, stop every server
        # together and let each save (agent/downtime.py).
        await downtime.stop_for_agent(self)
        if self._cert_task:
            self._cert_task.cancel()
        await self.updates.stop()
        await self.notes.stop()
        await self.software.stop()
        self.mod_files.stop()
        self.tailscale.stop()
        self.ddns.stop()
        self.playit.stop_watch()
        await self.meeting_point.stop()
        self.wake.stop()
        if self.discord is not None:
            await self.discord.stop()
        self.start_requests.stop()
        self.quests.stop()
        self.whitelist.stop()
        await self.game_events.stop()
        await self.jobs.stop()
        for ctx in list(self.servers.values()):
            await ctx.stop()
        await self.waterdog.shutdown()
        await self.guard.stop()
        await self.download_link.stop()
        await self.rented.stop()
        self.microsoft.cancel()
        self.headlessmc.cancel()
        await self.pcs.stop()
        self.keepawake.stop()
        await self.notifier.stop()
        await self.events.stop()
        self.db.close()

    # -- adding and removing servers ----------------------------------------
    async def add_server(self, entry: dict[str, Any], user: str = "system") -> ServerContext:
        """Register a server folder and start supervising it (Minecraft itself
        is not started). The entry has already been validated by the route."""
        async with self._servers_lock:
            settings = self.config.add_server(entry)
            try:
                self.config.save()
            except OSError as exc:
                self.config.remove_server(settings.id)
                raise ConfigError(f"The server list could not be saved: {exc}") from exc
            ctx = ServerContext(self, settings.id)
            self.servers[settings.id] = ctx
            await ctx.start()
        self.db.audit("server_add", user=user, target=settings.id, server_id=settings.id)
        await ctx.bus.publish(
            Event(
                type="server_added",
                level="success",
                message=f"Added the server {settings.name}",
                data={"server_name": settings.name, "directory": settings.directory},
            )
        )
        return ctx

    async def remove_server(self, server_id: str, user: str = "system") -> dict[str, Any]:
        """Stop supervising a server and take it off the list. Its folder,
        world, backups and history are left exactly where they are."""
        async with self._servers_lock:
            ctx = self.get_server(server_id)
            if ctx.server.running:
                raise ServerError(f"Stop {ctx.name} before removing it from the list")
            doing = ctx.busy()
            if doing:
                raise ServerError(f"Wait for '{doing}' to finish first")
            name, directory = ctx.name, str(ctx.config.server_dir)
            # Stop supervising first: the managers still read this server's
            # settings while they shut down.
            await ctx.stop()
            entry = self.config.remove_server(server_id)
            try:
                self.config.save()
            except OSError as exc:
                self.config.add_server(entry)
                self.servers[server_id] = restored = ServerContext(self, server_id)
                await restored.start()
                raise ConfigError(f"The server list could not be saved: {exc}") from exc
            del self.servers[server_id]
        try:
            await self.download_link.ensure()  # its link may have been the last one on
        except Exception:
            log.exception("could not update the download link")
        self.db.audit("server_remove", user=user, target=server_id, server_id=server_id)
        await self.bus.publish(
            Event(
                type="server_removed",
                level="warn",
                message=f"Removed {name} from the list. Its folder was not touched.",
                data={"server_name": name, "directory": directory},
                server_id=server_id,
            )
        )
        return {"removed": server_id, "name": name, "directory": directory}

    # ------------------------------------------------------------------
    def agent_status(self, ctx: ServerContext | None = None) -> dict[str, Any]:
        maintenance = ctx.server.maintenance if ctx else self.config.maintenance.enabled
        return {
            "started_at": self.started_at,
            "uptime": time.time() - self.started_at,
            "version": __version__,
            "database_version": self.db.version,
            "maintenance": maintenance,
            "maintenance_message": self.config.maintenance.message,
            "data_directory": str(self.config.data_dir),
            "servers": len(self.servers),
        }

    def status(self) -> dict[str, Any]:
        """The first server's status (what /api/status has always returned)."""
        return self.default.status()

    def set_maintenance(self, enabled: bool, user: str = "system") -> dict[str, Any]:
        """The one owner of maintenance mode: the button, a setting and a
        schedule all come here. Saved, so a restart keeps it."""
        previous = self.config.maintenance.enabled
        self.config.set("maintenance.enabled", bool(enabled))
        try:
            self.config.save()
        except OSError:
            self.config.set("maintenance.enabled", previous)
            raise
        for ctx in self.servers.values():
            ctx.server.maintenance = bool(enabled)
        self.db.audit("maintenance_mode", user=user, detail="on" if enabled else "off")
        self.bus.publish_soon(
            Event(
                type="maintenance_mode",
                level="warn" if enabled else "info",
                message=("Maintenance mode is on. " + self.config.maintenance.message)
                if enabled
                else "Maintenance mode is off",
                data={"enabled": bool(enabled)},
            )
        )
        return {"maintenance": bool(enabled)}
