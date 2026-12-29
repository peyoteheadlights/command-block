"""Notifications: the Discord bot's alerts channel, Discord webhooks, SMTP
email and phone alerts.

Nothing in this module may take the agent down. Every send is wrapped, every
failure is recorded in notifications_log and published as an event, and the
caller never sees an exception.

Alerts are queued and sent from the notifier's own background task, so the
event bus (and the console reader that publishes on it) never waits on a slow
Discord or SMTP server.
"""

from __future__ import annotations

import asyncio
import json
import logging
import smtplib
import time
from collections.abc import Callable, Iterable
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx

from ..events import Event, EventBus
from ..tasks import stop_tasks
from . import apns, fcm

log = logging.getLogger("msc.notify")

# A test alert lands on a lock screen with no context around it, so it says
# it is a test rather than borrowing a real event's title ("Survival is online").
PUSH_TEST_TITLE = "Test alert"
# Its own kind, so no alert list (shared or a device's own) can hold it back.
TEST_EVENT = "test_alert"
# Alerts the Discord bot also sends the owner as a private message.
OWNER_DM = frozenset({"jar_scan_found", "jar_changed"})

# event type -> (settings key, colour, title). "{server}" in a title is
# replaced with the server's name, so an alert reads "Survival crashed".
EVENT_MAP: dict[str, tuple[str, int, str]] = {
    "server_started": ("server_started", 0x3BA55D, "{server} is online"),
    "server_stopped": ("server_stopped", 0x9AA0A6, "{server} stopped"),
    "server_crashed": ("server_crashed", 0xED4245, "{server} crashed"),
    # A rented server on a host's panel (agent/rented.py).
    "rented_started": ("server_started", 0x3BA55D, "{server} is online"),
    "rented_stopped": ("server_stopped", 0x9AA0A6, "{server} stopped"),
    "rented_unreachable": ("server_crashed", 0xED4245, "{server}: the host's panel didn't answer"),
    "start_failed": ("server_crashed", 0xED4245, "{server} didn't start"),
    "server_restarted": ("server_restarted", 0x5865F2, "{server} restarted"),
    "server_recovered": ("server_recovered", 0x3BA55D, "{server} recovered"),
    "crash_loop": ("server_crashed", 0xED4245, "{server}: automatic restart disabled"),
    # Same switch as crashes: a stuck server is as down as a crashed one.
    "server_not_answering": ("server_crashed", 0xED4245, "{server} isn't answering"),
    "server_answering_again": ("server_recovered", 0x3BA55D, "{server} answers again"),
    # Only an alert: the server is never stopped for starting slowly.
    "start_slow": ("server_crashed", 0xFAA61A, "{server} is taking long to start"),
    "server_left_running": ("server_crashed", 0xFAA61A, "{server} runs without its console"),
    "restart_scheduled": (
        "server_restarted",
        0xFAA61A,
        "{server}: automatic restart scheduled",
    ),
    "restart_cancelled": (
        "server_restarted",
        0x9AA0A6,
        "{server}: automatic restart cancelled",
    ),
    "player_joined": ("player_joined", 0x5865F2, "Player joined {server}"),
    "player_left": ("player_left", 0x9AA0A6, "Player left {server}"),
    "high_ram": ("high_ram", 0xFAA61A, "High memory use"),
    "high_cpu": ("high_cpu", 0xFAA61A, "High CPU use"),
    "low_disk": ("low_disk", 0xFAA61A, "Low disk space for {server}"),
    # The same switch as the alert they end.
    "high_ram_ended": ("high_ram", 0x3BA55D, "Memory use is back to normal"),
    "high_cpu_ended": ("high_cpu", 0x3BA55D, "CPU use is back to normal"),
    "low_disk_ended": ("low_disk", 0x3BA55D, "{server}: disk space is back"),
    "low_tps": ("low_tps", 0xFAA61A, "{server}: game running slow"),
    "high_mspt": ("high_mspt", 0xFAA61A, "{server}: game falling behind"),
    "backup_completed": ("backup_completed", 0x3BA55D, "{server}: backup finished"),
    "backup_failed": ("backup_failed", 0xED4245, "{server}: backup failed"),
    # Same switch as a failed backup: both are about the world being safe.
    "change_interrupted": ("backup_failed", 0xED4245, "{server}: a change didn't finish"),
    "saving_off": ("backup_failed", 0xED4245, "{server}: world saving is off"),
    "mod_installed": ("mod_installed", 0x3BA55D, "{server}: mod installed"),
    "mod_removed": ("mod_removed", 0xFAA61A, "{server}: mod removed"),
    "jar_scan_found": ("jar_scan_found", 0xED4245, "{server}: jar check found something"),
    "jar_changed": ("jar_changed", 0xFAA61A, "{server}: a jar changed outside the app"),
    "mod_updated": ("mod_updated", 0x3BA55D, "{server}: mod updated"),
    "mod_rolled_back": ("mod_updated", 0xFAA61A, "{server}: mod rolled back"),
    "mod_dependency_problem": (
        "mod_dependency_problem",
        0xFAA61A,
        "{server}: mod dependency problem",
    ),
    "auth_failure": ("auth_failure", 0xED4245, "Failed sign-in attempt"),
    "maintenance_mode": ("maintenance_mode", 0x5865F2, "Maintenance mode"),
    "certificate_expiring": (
        "certificate_expiring",
        0xFAA61A,
        "Secure connection certificate runs out soon",
    ),
    "certificate_problem": (
        "certificate_expiring",
        0xED4245,
        "Secure connection certificate problem",
    ),
    "update_available": ("app_updates", 0x5865F2, "A new version of the app is out"),
    "update_finished": ("app_updates", 0x3BA55D, "The app was updated"),
    "update_failed": ("app_updates", 0xED4245, "The app's update didn't work"),
    "server_added": ("servers_changed", 0x5865F2, "Server added: {server}"),
    "server_removed": ("servers_changed", 0x9AA0A6, "Server removed: {server}"),
    "server_duplicated": ("servers_changed", 0x5865F2, "Server copied: {server}"),
    "new_season": ("servers_changed", 0x5865F2, "{server}: a new season started"),
    "game_settings_changed": (
        "game_settings_changed",
        0x5865F2,
        "{server}: game settings changed",
    ),
    "player_action": ("player_managed", 0x5865F2, "{server}: player list changed"),
    "modpack_imported": ("modpack_imported", 0x3BA55D, "{server}: modpack imported"),
    "cpu_cores_failed": (
        "cpu_cores_failed",
        0xFAA61A,
        "{server}: CPU core limit not applied",
    ),
    "autosleep_stopped": ("autosleep", 0x9AA0A6, "{server} stopped: nobody was playing"),
    "backup_copy_failed": (
        "backup_copy_failed",
        0xED4245,
        "{server}: backup's second copy failed",
    ),
    "world_imported": ("world_imported", 0x3BA55D, "{server}: world imported"),
    "helper_added": ("helper_added", 0x5865F2, "Moderator added"),
    "helper_removed": ("helper_removed", 0xFAA61A, "Moderator removed"),
    # Told with the same switch as adding one: the invite is the second half.
    "helper_invite_used": ("helper_added", 0x5865F2, "Moderator joined"),
    "phones_can_reach": ("tailscale", 0x3BA55D, "Phones can now reach this PC"),
    "tailscale_stopped": ("tailscale", 0xED4245, "Phones can't reach this PC: Tailscale stopped"),
    "tailscale_key_expiring": ("tailscale", 0xFAA61A, "The Tailscale key runs out soon"),
    "relay_usage": ("tailscale", 0xFAA61A, "80% of today's meeting point limit used"),
    "relay_paused": ("tailscale", 0xED4245, "Today's meeting point limit reached"),
    "meeting_point_down": ("tailscale", 0xED4245, "Can't reach the meeting point"),
    "noip_confirm": ("tailscale", 0xFAA61A, "Confirm your No-IP name this week"),
    "ddns_failed": ("tailscale", 0xED4245, "Your server's name stopped updating"),
    "playit_stopped": ("tailscale", 0xED4245, "Friends can't join through playit.gg"),
    "waterdog_stopped": ("tailscale", 0xED4245, "Bedrock friends can't join through playit.gg"),
    "discord_token_rejected": ("discord_bot", 0xED4245, "Discord refused the bot's token"),
    "discord_link_request": ("discord_bot", 0x5865F2, "{server}: a Discord member asks to link"),
    "start_request": ("start_requests", 0xFAA61A, "{server}: start request"),
    "quest_claim": ("quests", 0x5865F2, "{server}: a quest is waiting for approval"),
    "event_attendance": (
        "quests",
        0x5865F2,
        "{server}: who came to an event? It waits for your OK",
    ),
    "whitelist_form": ("whitelist_requests", 0x5865F2, "{server}: someone asks to join"),
    "new_address": (
        "whitelist_requests",
        0xFAA61A,
        "{server}: a player tried to join from a new address",
    ),
    "player_report": ("reports", 0xED4245, "{server}: a player was reported"),
    "server_software_available": ("server_software", 0x5865F2, "{server}: newer server software"),
    "ops_changed": ("ops_changed", 0xED4245, "{server}: operators changed outside the app"),
    "lists_changed": ("lists_changed", 0xFAA61A, "{server}: player list changed outside the app"),
    "chat_spam": ("chat_spam", 0xED4245, "{server}: chat spam from new names"),
    # The Companion mod: one player failed the modpack check 3 times in a day.
    "companion_checks_failing": (
        "companion_checks",
        0xFAA61A,
        "{server}: a player keeps failing the modpack check",
    ),
    "join_protection_off": ("join_protection", 0xFAA61A, "{server}: Join protection stepped aside"),
    "launch_mode_ended": ("join_protection", 0x5865F2, "{server}: Launch mode ended"),
    # Your PCs (agent/yourpcs.py) and the account records' safety checks.
    "pc_join_request": ("your_pcs", 0xFAA61A, "A PC asks to join your account"),
    "pc_joined": ("your_pcs", 0xFAA61A, "A PC joined your account"),
    "pc_join_ran_out": ("your_pcs", 0x9AA0A6, "Joining your account ran out"),
    "pc_removed": ("your_pcs", 0xFAA61A, "A PC was removed from your account"),
    "owner_password_changed": ("your_pcs", 0xFAA61A, "The owner password was changed"),
    "owner_password_reset": ("your_pcs", 0xFAA61A, "The owner password was reset on a PC"),
    "moderator_renamed": ("your_pcs", 0xFAA61A, "Two moderators had one name"),
    "records_tampered": ("your_pcs", 0xED4245, "An account record failed its safety check"),
    "database_shared": ("your_pcs", 0xED4245, "Other accounts can open the account database"),
}


THROTTLED = {
    "high_ram",
    "high_cpu",
    "low_disk",
    "low_tps",
    "high_mspt",
    "auth_failure",
    "certificate_expiring",
}


# The page an alert is about, so tapping it opens that page of that server
# in the desktop app or a phone app. Anything not listed opens the server's
# Overview, or the server list for an app-wide alert.
ALERT_PAGES = {
    "server_crashed": "crashes",
    "crash_loop": "crashes",
    "start_slow": "crashes",
    "backup_completed": "backups",
    "backup_failed": "backups",
    "change_interrupted": "backups",
    "saving_off": "backups",
    "backup_copy_failed": "backups",
    "mod_installed": "mods",
    "mod_removed": "mods",
    "jar_scan_found": "mods",
    "jar_changed": "mods",
    "mod_updated": "mods",
    "mod_dependency_problem": "mods",
    "player_joined": "players",
    "player_left": "players",
    "player_managed": "players",
    "low_tps": "performance",
    "high_mspt": "performance",
    "high_ram": "performance",
    "high_cpu": "performance",
    "low_disk": "performance",
    "high_ram_ended": "performance",
    "high_cpu_ended": "performance",
    "low_disk_ended": "performance",
    "game_settings_changed": "game-settings",
    "world_imported": "world",
    "auth_failure": "security",
    "certificate_expiring": "security",
    "helper_added": "helpers",
    "helper_invite_used": "helpers",
    "update_available": "app-settings",
    "update_finished": "app-settings",
    "update_failed": "app-settings",
    "phones_can_reach": "app-settings",
    "tailscale_stopped": "app-settings",
    "relay_usage": "app-settings",
    "relay_paused": "app-settings",
    "meeting_point_down": "app-settings",
    "tailscale_key_expiring": "helpers",
    "discord_token_rejected": "discord",
    "discord_link_request": "players",
    "quest_claim": "quests",
    "event_attendance": "quests",
    "whitelist_form": "players",
    "new_address": "players",
    "player_report": "players",
    "server_software_available": "overview",
    "ops_changed": "players",
    "lists_changed": "players",
    "chat_spam": "players",
    "companion_checks_failing": "players",
    "pc_join_request": "your-pcs",
    "pc_joined": "your-pcs",
    "pc_removed": "your-pcs",
    "owner_password_reset": "your-pcs",
    "moderator_renamed": "helpers",
    "records_tampered": "security",
    "database_shared": "security",
}
APP_PAGES = {"security", "helpers", "app-settings", "discord", "your-pcs"}

# How many alerts the agent keeps for the phone app to read.
APP_ALERTS_KEPT = 200


def alert_page(event: Event) -> str:
    page = ALERT_PAGES.get(event.type)
    if page in APP_PAGES:
        return page
    if event.server_id:
        return page or "overview"
    return page or "servers"


def alert_link(event: Event) -> str:
    """The page link for an alert, like /#survival/crashes, which the apps open."""
    from urllib.parse import quote

    page = alert_page(event)
    if event.server_id and page not in APP_PAGES and page != "servers":
        return f"/#{quote(event.server_id, safe='')}/{page}"
    return f"/#{page}"


class Notifier:
    # Alerts waiting to be sent. If the network is down for long enough to
    # fill this, the oldest waiting alert is dropped (and logged).
    QUEUE_SIZE = 100

    def __init__(self, config, bus: EventBus, db, server=None, metrics=None, servers=None):
        self.config = config
        self.bus = bus
        self.db = db
        # One server's supervisor and metrics, when the notifier is built for
        # a single server (as the tests do). With several, ``servers`` maps
        # each server id to its ServerContext and is consulted per event.
        self.server = server
        self.metrics = metrics
        self.servers = servers
        # (server id, event type) -> when that alert was last sent, so the
        # cooldown applies to each server separately.
        self._last_sent: dict[tuple[str | None, str], float] = {}
        self._queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self.QUEUE_SIZE)
        self._worker: asyncio.Task | None = None
        self.fcm = fcm.Sender(config)
        self.apns = apns.Sender(config)
        # Whether an account may see a server's alerts (user, server id);
        # set by AgentCore from the accounts. None: everyone sees everything.
        self.can_see: Callable[[str, str | None, str], bool] | None = None
        # This PC's name once it shares its accounts (agent/yourpcs.py).
        self.pc_label: Callable[[], str | None] = lambda: None
        # The Discord bot, when there is one (set by AgentCore).
        self.bot: Callable[[], Any] | None = None

    # ------------------------------------------------------------------
    def enabled_for(self, event_type: str) -> bool:
        """Whether the shared alert list (PC settings) has this event."""
        mapping = EVENT_MAP.get(event_type)
        if not mapping:
            return False
        key = mapping[0]
        return self.config.notifications.event_enabled(key)

    # Each sign-in can choose its own alerts for its device (sessions.alerts,
    # a JSON list of the shared list's keys); NULL follows the shared list.
    # Discord and email always follow the shared list.
    def device_list(self, session: str | None) -> frozenset[str] | None:
        if not session:
            return None
        row = self.db.query_one("SELECT alerts FROM sessions WHERE token_hash = ?", (session,))
        if not row or row["alerts"] is None:
            return None
        return frozenset(json.loads(row["alerts"]))

    def set_device_list(self, session: str, events: Iterable[str] | None) -> None:
        """Remember this sign-in's own alerts, or None to follow the shared list."""
        chosen = None if events is None else json.dumps(sorted(set(events)))
        self.db.execute("UPDATE sessions SET alerts = ? WHERE token_hash = ?", (chosen, session))

    def device_wants(self, session: str | None, event_type: str) -> bool:
        """Whether this sign-in's device is told about this kind of alert."""
        if event_type == TEST_EVENT:
            return True
        chosen = self.device_list(session)
        if chosen is None:
            return self.enabled_for(event_type)
        mapping = EVENT_MAP.get(event_type)
        return mapping is not None and mapping[0] in chosen

    def anyone_wants(self, event_type: str) -> bool:
        if self.enabled_for(event_type):
            return True
        mapping = EVENT_MAP.get(event_type)
        if mapping is None:
            return False
        rows = self.db.query("SELECT alerts FROM sessions WHERE alerts IS NOT NULL")
        return any(mapping[0] in json.loads(r["alerts"]) for r in rows)

    def _log(self, channel: str, event: str, status: str, detail: str = "") -> None:
        try:
            self.db.insert(
                "notifications_log",
                {
                    "ts": time.time(),
                    "channel": channel,
                    "event": event,
                    "status": status,
                    "detail": detail[:500],
                },
            )
        except Exception:  # pragma: no cover
            log.exception("could not record notification result")

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.db.query("SELECT * FROM notifications_log ORDER BY ts DESC LIMIT ?", (limit,))

    # ------------------------------------------------------------------
    def _context(self, event: Event):
        if self.servers is not None and event.server_id is not None:
            return self.servers.get(event.server_id)
        return None

    def server_name(self, event: Event) -> str:
        ctx = self._context(event)
        if ctx is not None:
            return ctx.name
        if event.server_id is not None and self.servers is not None:
            return event.data.get("server_name") or event.server_id
        return self.config.server.name

    def _metrics_for(self, event: Event):
        ctx = self._context(event)
        return ctx.metrics if ctx is not None else self.metrics

    def _auto_restart_for(self, event: Event) -> bool:
        ctx = self._context(event)
        return (ctx.config if ctx is not None else self.config).monitor.auto_restart

    def title(self, event: Event) -> tuple[int, str]:
        """(colour, title) with the server named."""
        colour, title = EVENT_MAP.get(event.type, (event.type, 0x5865F2, event.type))[1:]
        if event.type == "server_crashed" and (event.data or {}).get("reason") == "startup_failure":
            title = "{server} failed to start"
        title = title.replace("{server}", self.server_name(event))
        pc = self.pc_label()
        # With several PCs, every alert says which one it came from.
        return colour, f"{pc}: {title}" if pc else title

    # ------------------------------------------------------------------
    def _fields(self, event: Event) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        data = event.data or {}
        if event.type == "server_started" and data.get("startup_seconds"):
            fields.append(
                {
                    "name": "Startup time",
                    "value": f"{data['startup_seconds']:.1f} s",
                    "inline": True,
                }
            )
        if event.type == "server_crashed":
            analysis = data.get("analysis") or {}
            fields.append(
                {"name": "Exit code", "value": str(data.get("exit_code")), "inline": True}
            )
            if analysis.get("category"):
                fields.append(
                    {
                        "name": f"{str(analysis.get('confidence', 'possible')).title()} cause",
                        "value": f"{analysis['category']}\n{analysis.get('summary', '')}"[:1000],
                        "inline": False,
                    }
                )
            if analysis.get("evidence"):
                evidence = "\n".join(analysis["evidence"][-3:])[:900]
                fields.append({"name": "Evidence", "value": f"```{evidence}```", "inline": False})
            if data.get("players_online"):
                fields.append(
                    {
                        "name": "Players online at the time",
                        "value": ", ".join(data["players_online"])[:200],
                        "inline": False,
                    }
                )
            auto = self._auto_restart_for(event)
            fields.append(
                {
                    "name": "Automatic restart",
                    # A server that failed to start is never restarted for you.
                    "value": "Not after a failed start"
                    if data.get("reason") == "startup_failure"
                    else "Enabled"
                    if auto
                    else "Disabled",
                    "inline": True,
                }
            )
        metrics = self._metrics_for(event)
        if metrics and event.type in ("server_crashed", "high_ram", "high_cpu", "low_disk"):
            snap = metrics.last or {}
            if snap:
                disk_free = snap.get("disk_free_gb")
                disk = f"{disk_free:.1f} GB free" if disk_free is not None else "unknown"
                fields.append(
                    {
                        "name": "Machine",
                        "value": (
                            f"RAM {snap.get('ram_used_mb', 0) / 1024:.1f} / "
                            f"{snap.get('ram_total_mb', 0) / 1024:.1f} GB\n"
                            f"CPU {snap.get('cpu_percent', 0):.0f}%\n"
                            f"Disk {disk}"
                        ),
                        "inline": True,
                    }
                )
        for key in ("username", "value", "threshold", "name", "size_bytes"):
            if key in data and not any(f["name"].lower() == key for f in fields):
                value = data[key]
                if key == "size_bytes":
                    value = f"{float(value) / 1024**3:.2f} GB"
                fields.append(
                    {
                        "name": key.replace("_", " ").title(),
                        "value": str(value)[:200],
                        "inline": True,
                    }
                )
        return fields[:8]

    # ------------------------------------------------------------------
    def embed(self, event: Event) -> dict[str, Any]:
        """The alert as a Discord embed, for the webhook and the bot."""
        colour, title = self.title(event)
        footer = (
            self.server_name(event)
            if event.server_id is not None or self.servers is None
            else "Command Block"
        )
        return {
            "title": title,
            "description": event.message[:2000] or title,
            "color": colour,
            "fields": self._fields(event),
            "footer": {"text": f"{footer} · {time.strftime('%d %b %H:%M')}"},
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(event.ts)),
        }

    async def send_discord(self, event: Event) -> bool:
        webhook = self.config.discord_webhook
        if not webhook:
            self._log("discord", event.type, "skipped", "No webhook URL is configured")
            return False
        payload = {"username": "Command Block", "embeds": [self.embed(event)]}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(webhook, json=payload)
            if response.status_code >= 400:
                self._log("discord", event.type, "failed", f"HTTP {response.status_code}")
                await self._report_failure("Discord", f"HTTP {response.status_code}")
                return False
            self._log("discord", event.type, "sent")
            return True
        except (httpx.HTTPError, OSError) as exc:
            self._log("discord", event.type, "failed", str(exc))
            await self._report_failure("Discord", str(exc))
            return False

    async def dm_owner(self, bot: Any, event: Event) -> bool:
        """A private Discord message to the owner, for the alerts in OWNER_DM."""
        title = self.title(event)[1]
        try:
            sent = await bot.tell_owner(f"**{title}**\n{event.message}")
        except Exception as exc:
            sent = False
            log.info("owner DM failed: %s", exc)
        self._log("discord_dm", event.type, "sent" if sent else "failed")
        return sent

    async def send_bot(self, bot: Any, event: Event) -> bool:
        try:
            sent = await bot.post_alert(event, self.embed(event))
        except Exception as exc:
            self._log("discord_bot", event.type, "failed", str(exc))
            await self._report_failure("Discord bot", str(exc))
            return False
        self._log("discord_bot", event.type, "sent", f"{sent} channel(s)")
        return True

    # ------------------------------------------------------------------
    def _build_email(self, event: Event) -> EmailMessage:
        cfg = self.config.notifications.email
        _, title = self.title(event)
        message = EmailMessage()
        message["Subject"] = title
        message["From"] = cfg.from_address or self.config.smtp_username
        message["To"] = ", ".join(cfg.to_addresses)
        lines = [title, "", event.message, ""]
        data = event.data or {}
        analysis = data.get("analysis") or {}
        if analysis:
            lines += [
                f"{str(analysis.get('confidence', 'possible')).title()} cause: {analysis.get('category')}",
                analysis.get("summary", ""),
                "",
                "Evidence:",
                *analysis.get("evidence", [])[-6:],
                "",
            ]
        for key, value in data.items():
            if key in ("analysis", "console_tail", "metrics", "error_lines", "warn_lines"):
                continue
            lines.append(f"{key}: {value}")
        lines += ["", f"Sent by Command Block at {time.strftime('%Y-%m-%d %H:%M:%S')}"]
        message.set_content("\n".join(str(line) for line in lines))

        if cfg.attach_crash_report and data.get("crash_report"):
            self._attach(message, Path(data["crash_report"]))
        if cfg.attach_log_tail and data.get("console_file"):
            self._attach(message, Path(data["console_file"]))
        return message

    @staticmethod
    def _attach(message: EmailMessage, path: Path, max_bytes: int = 2 * 1024 * 1024) -> None:
        try:
            if not path.is_file():
                return
            data = path.read_bytes()[:max_bytes]
            message.add_attachment(data, maintype="text", subtype="plain", filename=path.name)
        except OSError:  # pragma: no cover
            log.warning("could not attach %s", path, exc_info=True)

    def _send_email_sync(self, message: EmailMessage) -> None:
        cfg = self.config.notifications.email
        host = cfg.host
        port = cfg.port
        timeout = 25
        server: smtplib.SMTP
        if cfg.use_ssl:
            server = smtplib.SMTP_SSL(host, port, timeout=timeout)
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
        try:
            server.ehlo()
            if cfg.use_tls and not cfg.use_ssl:
                server.starttls()
                server.ehlo()
            if self.config.smtp_username:
                server.login(self.config.smtp_username, self.config.smtp_password)
            server.send_message(message)
        finally:
            try:
                server.quit()
            except Exception:  # pragma: no cover
                log.debug("The mail server closed early", exc_info=True)

    async def send_email(self, event: Event) -> bool:
        cfg = self.config.notifications.email
        if not cfg.host or not cfg.to_addresses:
            self._log("email", event.type, "skipped", "SMTP host or recipient is not configured")
            return False
        try:
            message = self._build_email(event)
            await asyncio.to_thread(self._send_email_sync, message)
            self._log("email", event.type, "sent")
            return True
        except Exception as exc:
            self._log("email", event.type, "failed", str(exc))
            await self._report_failure("Email", str(exc))
            return False

    # ------------------------------------------------------------------
    def phone_message(self, event: Event, title: str | None = None) -> dict[str, Any]:
        """What an alert says in the desktop app and the phone apps."""
        _, event_title = self.title(event)
        return {
            "title": title or event_title,
            "pc": self.pc_label(),  # which of the owner's PCs, once there are several
            "body": (event.message or event_title)[:300],
            "event": event.type,
            "level": event.level,
            "server_id": event.server_id,
            "ts": event.ts,
            # Tapping the alert opens this page of this server.
            "page": alert_page(event),
            "url": alert_link(event),
        }

    def record_app_alert(self, event: Event, title: str | None = None) -> int:
        """Keep the alert for the phone app's Notifications tab (/api/alerts).

        The app has no Google or Apple push, so it reads alerts from the
        agent instead. Only the newest APP_ALERTS_KEPT are kept."""
        message = self.phone_message(event, title)
        try:
            alert_id = self.db.insert(
                "app_alerts",
                {
                    "ts": time.time(),
                    "server_id": event.server_id,
                    "event": event.type,
                    "level": event.level,
                    "title": message["title"],
                    "body": message["body"],
                    "page": message["page"],
                    "url": message["url"],
                },
            )
            self.db.execute(
                "DELETE FROM app_alerts WHERE id <= (SELECT MAX(id) FROM app_alerts) - ?",
                (APP_ALERTS_KEPT,),
            )
            return alert_id
        except Exception:  # pragma: no cover
            log.exception("could not keep the alert for the phone app")
            return 0

    def newest_alert(self) -> int:
        """The newest kept alert's id, 0 when there is none."""
        row = self.db.query_one("SELECT MAX(id) AS id FROM app_alerts")
        return int(row["id"] or 0) if row else 0

    def alerts_after(self, after: int, limit: int) -> list[dict[str, Any]]:
        return self.db.query(
            "SELECT * FROM app_alerts WHERE id > ? ORDER BY id LIMIT ?", (after, limit)
        )

    async def wake_phones(self, event: Event, alert_id: int) -> bool | None:
        """Wake the phone apps that may see this alert: Android phones
        through Google's push service, iPhones through Apple's. The message
        has no words in it (see fcm.py and apns.py). None when there was no
        phone to wake."""
        targets: dict[str, list[str]] = {"android": [], "ios": []}
        for phone in fcm.phones(self.db):
            if (
                self.can_see is None or self.can_see(phone["user"], event.server_id, event.type)
            ) and self.device_wants(phone["session"], event.type):
                targets[phone["platform"]].append(phone["token"])
        results: dict[str, fcm.SendResult] = {}
        senders = (
            ("android", fcm.configured, self.fcm.wake),
            ("ios", apns.configured, self.apns.wake),
        )
        for platform, configured, wake in senders:
            if targets[platform] and configured(self.config):
                results.update(await wake(targets[platform], alert_id))
        sent = 0
        for token, result in results.items():
            if result.gone:
                fcm.forget(self.db, token)
                self._log("app", event.type, "dropped", result.detail)
                continue
            fcm.record_result(self.db, token, result)
            if result.ok:
                sent += 1
            else:
                self._log("app", event.type, "failed", result.detail)
        if sent:
            self._log("app", event.type, "sent", f"{sent} phone(s)")
        return sent > 0 if results else None

    async def _report_failure(self, channel: str, detail: str) -> None:
        try:
            await self.bus.publish(
                Event(
                    type="notification_failed",
                    level="warn",
                    message=f"{channel} notification could not be sent: {detail}"[:300],
                    data={"channel": channel},
                )
            )
        except Exception:  # pragma: no cover
            log.exception("could not publish notification failure")

    # ------------------------------------------------------------------
    async def handle(self, event: Event) -> None:
        """Event bus subscriber. Queues the alert and returns at once; never raises."""
        try:
            if event.type not in EVENT_MAP or not self.anyone_wants(event.type):
                return
            if event.data.get("quiet"):  # in the app's feed only
                return
            min_interval = self.config.notifications.min_interval_seconds
            key = (event.server_id, event.type)
            if event.type in THROTTLED:
                if time.time() - self._last_sent.get(key, 0) < min_interval:
                    return
            self._last_sent[key] = time.time()
            if self._queue.full():
                dropped = self._queue.get_nowait()
                self._queue.task_done()
                log.warning("notification queue full; dropped %s alert", dropped.type)
            self._queue.put_nowait(event)
            self._ensure_worker()
        except Exception:
            log.exception("notification dispatch failed for %s", event.type)

    def _ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._run(), name="notifier")

    async def _run(self) -> None:
        while True:
            event = await self._queue.get()
            try:
                await self.deliver(event)
            finally:
                self._queue.task_done()

    async def deliver(self, event: Event) -> None:
        """Send one alert to every enabled channel. Never raises."""
        try:
            # The app's Notifications tab lists every alert, whether or not
            # any other channel is turned on, and its phones are woken.
            alert_id = self.record_app_alert(event)
            tasks = []
            if alert_id:
                tasks.append(self.wake_phones(event, alert_id))
                # The desktop app shows it from the live feed, with its id so
                # it can tell an alert it already has from a new one.
                await self.bus.publish(
                    Event(
                        type="alert",
                        message=event.message,
                        data={"id": alert_id, **self.phone_message(event)},
                        server_id=event.server_id,
                    )
                )
            # Queued for a device's own list alone: no shared channel gets it.
            shared = self.enabled_for(event.type)
            bot = self.bot() if self.bot else None
            by_bot = shared and bot is not None and bot.posts_alert(event)
            if by_bot:
                tasks.append(self.send_bot(bot, event))
            # The bot's alerts channel takes over from the webhook, unless the
            # owner wants both. Alerts the bot doesn't post still use it.
            notes = self.config.notifications
            if shared and notes.discord_enabled and (not by_bot or notes.webhook_with_bot):
                tasks.append(self.send_discord(event))
            if shared and self.config.notifications.email_enabled:
                tasks.append(self.send_email(event))
            if shared and bot is not None and event.type in OWNER_DM:
                tasks.append(self.dm_owner(bot, event))
            if tasks:
                results = await asyncio.gather(*tasks, return_exceptions=True)
                tried = [result for result in results if result is not None]
                if tried and True not in tried:
                    # Nobody got it, so the next one of its kind doesn't wait.
                    self._last_sent.pop((event.server_id, event.type), None)
        except Exception:
            log.exception("notification dispatch failed for %s", event.type)

    async def drain(self) -> None:
        """Wait until every queued alert has been attempted."""
        await self._queue.join()

    async def stop(self, drain_timeout: float = 10.0) -> None:
        """Give queued alerts a short chance to go out, then stop the sender."""
        if self._worker and not self._worker.done() and drain_timeout > 0:
            try:
                await asyncio.wait_for(self.drain(), drain_timeout)
            except TimeoutError:
                log.warning("stopping with %d alert(s) unsent", self._queue.qsize())
        await stop_tasks(self._worker)
        self._worker = None

    async def test(self, channel: str) -> dict[str, Any]:
        event = Event(
            type="server_started",
            level="success",
            message="Test notification from Command Block",
            data={"startup_seconds": 0.0},
        )
        if channel == "discord":
            ok = await self.send_discord(event)
        elif channel == "email":
            ok = await self.send_email(event)
        elif channel == "push":
            # Listed in every app; phones with lock-screen alerts on are woken.
            event = Event(type=TEST_EVENT, level="success", message=event.message)
            alert_id = self.record_app_alert(event, title=PUSH_TEST_TITLE)
            ok = bool(alert_id and await self.wake_phones(event, alert_id))
        else:
            raise ValueError("Pick Discord, email or phone alerts.")
        return {"channel": channel, "sent": ok}
