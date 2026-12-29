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
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from . import __version__, downtime, supportask
from .backups.manager import BackupManager
from .config import Config, ConfigError
from .database.db import Database
from .database.event_writer import EventWriter
from .discord.links import Links
from .events import AGENT_SCOPE, Event, EventBus
from .game_events import GameEvents
from .jobs import JobTracker
from .joinguard import GuardHub
from .keepawake import KeepAwake
from .minecraft.crash import CrashReporter
from .minecraft.process import MinecraftServer, ServerError
from .mods.manager import ModManager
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
from .servercontext import ServerContext
from .softwarecheck import SoftwareCheck
from .startrequests import StartRequests
from .tailscale_watch import TailscaleWatch
from .tasks import repeat
from .updates import Updater
from .wake import Wake
from .whitelist import Whitelist

if TYPE_CHECKING:
    from .discord.bot import Bot

log = logging.getLogger("msc.core")


class UnknownServer(LookupError):
    """No server with that id is registered."""


class AgentCore:
    def __init__(self, config: Config) -> None:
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
        self.discord: Bot | None = None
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

    def get_server(self, server_id: str | None) -> ServerContext:
        ctx = self.servers.get(server_id or "")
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
        await repeat(
            self.check_certificate, max(hours, 0.25) * 3600, "the certificate check", first=5
        )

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
