"""Every setting in config.yaml, with its type and default.

Each field's default here is the only default anywhere: code reads
``config.monitor.restart_delay``, never
``config.get("monitor.restart_delay", 10)``. There is one ServerSettings per
managed server; each server may also override parts of the monitor, backups
and mods sections. config.py reads and saves the file.
"""

from __future__ import annotations

import copy
import dataclasses
import types
import typing
from dataclasses import dataclass, field
from typing import Any


class ConfigError(RuntimeError):
    pass


class SaveError(ConfigError):
    """config.yaml couldn't be written, so the change was taken back."""


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def meeting_point_url(value: str) -> str:
    """The meeting point's WebSocket address from network.meeting_point, or
    "" when it is off. Only https/wss, so the PC secret is never sent in
    the clear; http/ws only to this PC itself (wrangler dev, tests)."""
    from urllib.parse import urlsplit

    value = value.strip()
    if not value:
        return ""
    problem = "network.meeting_point has to look like https://name.workers.dev"
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        raise ConfigError(f"{problem}. It says {value!r}.") from None
    secure = {"https": "wss", "wss": "wss"}.get(parts.scheme)
    plain = {"http": "ws", "ws": "ws"}.get(parts.scheme) if host in _LOCAL_HOSTS else None
    scheme = secure or plain
    if (
        not scheme
        or not host
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username is not None
    ):
        raise ConfigError(f"{problem}. It says {value!r}.")
    return f"{scheme}://{parts.netloc}"


_BOOL_WORDS = {
    "1": True,
    "true": True,
    "yes": True,
    "on": True,
    "0": False,
    "false": False,
    "no": False,
    "off": False,
    "": False,
}


_EMPTY: dict[Any, Any] = {str: str, list: list, dict: dict, bool: bool}


def _coerce(name: str, hint: Any, value: Any) -> Any:
    """Turn a YAML value into the field's declared type, or raise ConfigError."""
    if value is None:
        return None
    if isinstance(hint, type) and issubclass(hint, Section):
        if not isinstance(value, dict):
            raise ConfigError(f"{name} should be a group of settings, not a single value.")
        return hint.from_dict(value, prefix=name)
    if hint is bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in _BOOL_WORDS:
            return _BOOL_WORDS[value.strip().lower()]
        # Anything else would be a guess at what was meant.
        raise ConfigError(f"{name} has to be true or false. It says {value!r}.")
    if hint in (int, float):
        if isinstance(value, bool):
            raise ConfigError(f"{name} has to be a number. It says {value!r}.")
        try:
            return hint(value)
        except (TypeError, ValueError):
            raise ConfigError(f"{name} has to be a number. It says {value!r}.") from None
    if hint is str:
        return str(value)
    return copy.deepcopy(value)


class Section:
    """Base for one config section: built from a dict, defaults filled in."""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, prefix: str = "") -> Any:
        data = data or {}
        hints = typing.get_type_hints(cls)
        values = {}
        for f in dataclasses.fields(cls):  # type: ignore[arg-type]
            if f.name not in data:
                continue
            hint = hints[f.name]
            value = data[f.name]
            if typing.get_origin(hint) in (typing.Union, types.UnionType):
                # "X | None": coerce to X unless the value is None.
                hint = next(a for a in typing.get_args(hint) if a is not type(None))
            elif value is None:
                # An empty YAML value ("jar:") on a field that can't be None
                # means empty for text, lists and switches, and the default
                # for numbers.
                empty = _EMPTY.get(typing.get_origin(hint) or hint)
                if empty is None:
                    continue
                value = empty()
            values[f.name] = _coerce(f"{prefix}.{f.name}".strip("."), hint, value)
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)  # type: ignore[call-overload]


@dataclass(frozen=True)
class ServerSettings(Section):
    id: str = "main"
    name: str = "Minecraft Server"
    # No default: the folder differs on every machine, and guessing one
    # would silently manage the wrong place. Set it in config/config.yaml.
    directory: str = ""
    # What kind of server this is (agent/servertypes): vanilla, fabric,
    # quilt, forge, neoforge, paper or purpur. Servers from before server
    # types are Fabric.
    type: str = "fabric"
    # For a type the notes file added (agent/notes.py): the built-in type it
    # copies, so the server still loads before the notes do.
    like: str = ""
    jar: str = "fabric-server-launch.jar"
    # The owner's own server jar, run as the type above says it's based on.
    # The app never checks or updates it (agent/servertypes/custom.py).
    custom_jar: bool = False
    # Forge and NeoForge are launched from the argument file their
    # installer writes (java @libraries/.../win_args.txt) instead of -jar.
    # Set by the app when it installs them; empty means "-jar <jar>".
    args_file: str = ""
    java: str = "java"
    jvm_args: list[str] = field(default_factory=lambda: ["-Xmx6G"])
    server_args: list[str] = field(default_factory=lambda: ["nogui"])
    # raw_command, if set, replaces the whole argv. Used by tests and by
    # people with an existing start script. It is a list, never a shell
    # string, and is never taken from the API.
    raw_command: list[str] | None = None
    port: int = 25565
    max_players: int = 20
    stop_timeout: float = 90
    start_timeout: float = 300
    autostart_minecraft: bool = False
    # Logical CPU cores this server may use, counted from 0 (Task Manager's
    # "Set affinity" order). Empty: every core. See agent/minecraft/cpu.py.
    cpu_cores: list[int] = field(default_factory=list)
    # Run Java at "below normal" priority, so the PC stays usable when it's
    # busy (Technical, off by default). See agent/minecraft/cpu.py.
    low_priority: bool = False
    # Let Bedrock players join through Geyser and Floodgate, and the UDP
    # port Geyser listens on (0: none picked yet). See agent/crossplay.py.
    crossplay: bool = False
    bedrock_port: int = 0
    # Stop this server once nobody has been playing for a while (off by
    # default). It is never started again on its own: see agent/autosleep.py.
    autosleep: bool = False
    autosleep_minutes: int = 30
    # Bedrock only: put a newer Bedrock server in by itself once nobody is
    # online (off by default; agent/softwarecheck.py).
    bedrock_auto_update: bool = False
    # Who the server is for: "friends", "kids" or "community" (first run's
    # "Who's this server for?"), "" when not answered. Picks Simple mode's
    # one add-on suggestion (agent/suggestions.py).
    played_by: str = ""
    # "Let friends join from the internet": the router sends the game ports
    # to this PC by UPnP while the server runs (agent/internet.py).
    internet: bool = False
    # Join protection (agent/joining/): the guard in front of a Java
    # server, off by default. Size "" picks small or big by itself; limits
    # the owner changed in Technical; only home network and Tailscale.
    join_protection: bool = False
    join_size: str = ""
    join_limits: dict[str, int] = field(default_factory=dict)
    join_home_only: bool = False
    # Launch mode: Slow mode with raised limits until this time (0: off).
    launch_until: float = 0
    launch_players: int = 0
    # Start a server auto-sleep stopped when someone tries to join.
    start_on_join: bool = False
    # A Test server (Technical): no default schedules, hidden from the
    # Discord bot. Its build folder's jars are copied in at each start
    # (agent/testserver.py).
    test: bool = False
    build_folder: str = ""


@dataclass(frozen=True)
class MonitorSettings(Section):
    auto_restart: bool = True
    restart_delay: float = 10
    max_crashes: int = 5
    crash_window_minutes: float = 10
    sample_interval: float = 10
    tps_poll_interval: float = 60
    # "auto" detects tick query / tps / spark tps once per server start.
    # Any other value is used as-is; "" or "off" disables TPS monitoring.
    tps_command: str = "auto"
    history_days: int = 14
    # Exit codes that mean "stopped", not "crashed" (Technical), for example
    # "1, 130" from a plugin's own restart command: no crash alert, no restart.
    ignored_exit_codes: str = ""


@dataclass(frozen=True)
class ThresholdSettings(Section):
    cpu_percent: float = 90.0
    ram_percent: float = 90.0
    disk_free_gb: float = 20.0
    tps_min: float = 18.0
    mspt_max: float = 50.0
    # CPU and memory alerts wait until it has stayed high this long.
    high_minutes: float = 5.0


@dataclass(frozen=True)
class NetworkSettings(Section):
    host: str = "127.0.0.1"
    port: int = 8765
    allowed_origins: list[str] = field(default_factory=list)
    trust_proxy_headers: bool = False
    # At boot the Tailscale address can appear seconds after the agent
    # starts. Wait this long for it rather than exiting.
    bind_wait_seconds: float = 300
    # Where apps meet this PC when they aren't on the same Wi-Fi
    # (agent/meetingpoint.py). Empty means off.
    meeting_point: str = ""
    # "How apps reach this PC": Relay means through the meeting point. Off
    # with Tailscale off too means home network only.
    relay: bool = True
    # Off: moderators' apps get only relay candidates, so they never learn
    # this PC's home IP. The owner's own apps always may connect directly.
    moderators_direct: bool = False


@dataclass(frozen=True)
class TlsSettings(Section):
    # HTTPS is the production interface. Turning this off is only
    # appropriate for local development on 127.0.0.1.
    enabled: bool = True
    certificate: str = "certs/agent.crt"  # relative paths resolve inside data_dir
    private_key: str = "certs/agent.key"
    ca_certificate: str = "certs/ca.crt"  # empty when Tailscale issued the cert
    # The name the apps connect to. Used to check that the
    # certificate covers it, and for the HTTPS self-test.
    hostname: str = ""
    http_redirect: bool = True  # small HTTP listener that only redirects
    http_redirect_port: int = 8080
    hsts: bool = True  # only ever sent over HTTPS, never over HTTP
    hsts_max_age: int = 31536000
    hsts_include_subdomains: bool = False
    expiry_warn_days: float = 14
    check_interval_hours: float = 6


@dataclass(frozen=True)
class SecuritySettings(Section):
    session_hours: float = 12
    # "Keep me signed in on this device": how long such a sign-in lasts
    # without being used. Each use starts the count again.
    remember_days: float = 90
    max_failed_logins: int = 5
    lockout_minutes: float = 15
    rate_limit_requests: int = 120
    rate_limit_window: float = 60
    # The chat spam rule (agent/watchers.py): this many names new to the
    # server saying the same line within this many seconds turns the
    # whitelist on and sends an alert.
    chat_spam_rule: bool = True
    chat_spam_names: int = 5
    chat_spam_seconds: float = 60
    # Servers (and Chunker, the Forge installer) run as the hidden Windows
    # account CommandBlockServer (agent/serveruser.py). The installer turns
    # it on for new installs; upgrades turn it on in Settings.
    separate_windows_user: bool = False


@dataclass(frozen=True)
class BackupSettings(Section):
    directory: str = "backups"
    include: list[str] = field(
        default_factory=lambda: [
            "world",
            "world_nether",
            "world_the_end",
            "server.properties",
            "config",
            "mods",
            # The player lists, so a world brought back keeps its whitelist.
            "whitelist.json",
            "ops.json",
            "banned-players.json",
            "banned-ips.json",
            "allowlist.json",
            "permissions.json",
        ]
    )
    keep_daily: int = 7
    keep_weekly: int = 4
    keep_monthly: int = 3
    compression: str = "deflate"
    stop_server_for_backup: bool = False
    # A second copy of each backup off the PC: another drive or a synced
    # cloud folder (OneDrive, Google Drive, Dropbox). Empty: no second copy.
    # See agent/backups/offsite.py.
    offsite_directory: str = ""
    # Folders left out of manual and scheduled backups, as paths inside the
    # server folder ("plugins/dynmap/web/tiles"): map tiles the map add-on
    # can draw again. Backups made before a change always hold everything.
    exclude: list[str] = field(default_factory=list)
    # Back up after a planned stop if someone played since the last backup
    # (off by default: weak mini PCs stop quicker without it).
    on_stop: bool = False


@dataclass(frozen=True)
class ModSettings(Section):
    directory: str = "mods"
    backup_directory: str = "mod-backups"
    trash_directory: str = "mod-trash"
    quarantine_directory: str = "mod-quarantine"
    modrinth_api: str = "https://api.modrinth.com/v2"
    # CurseForge through our relay (agent/mods/curseforge.py). The web key
    # only names the Firebase project for its anonymous sign-in; it isn't a
    # secret and it isn't CurseForge's key, which the app never has.
    curseforge_relay: str = "https://europe-west1-command-block-d4526.cloudfunctions.net/curseforge"
    firebase_web_key: str = "AIzaSyDUobgN-1BPbhI4jsLAASFU2Mf6rp3So_g"
    # Sign in with Modrinth's function (agent/modrinthshare.py): it only
    # swaps the sign-in code for a token, with a secret the app never has.
    modrinth_sign_in: str = "https://europe-west1-command-block-d4526.cloudfunctions.net/modrinth"
    user_agent: str = "command-block (self-hosted)"
    backup_before_install: bool = True
    update_check_hours: float = 12
    # Update hold: a version out for fewer days than this is left out of
    # Update all and the update notices (0 to 14, 0 is no hold).
    update_hold_days: int = 3
    # Jar check: look every jar up again once a week, and check a jar
    # as soon as it changes.
    rescan_weekly: bool = True
    rescan_on_change: bool = True
    # Look at changed jars before each start, and wait for it.
    check_before_start: bool = False
    # Known bad found while the server runs: tell the owner and keep it
    # running instead of stopping it after a minute.
    ask_before_stop: bool = False
    # Deep scan with the scanners that are already there: before each
    # start, and/or on a schedule ("off", "daily" or "weekly").
    deep_scan_before_start: bool = False
    deep_scan_schedule: str = "off"
    deep_scan_time: str = "04:00"
    deep_scan_day: str = "sun"


@dataclass(frozen=True)
class EmailSettings(Section):
    host: str = ""
    port: int = 587
    use_tls: bool = True
    use_ssl: bool = False
    from_address: str = ""
    to_addresses: list[str] = field(default_factory=list)
    attach_crash_report: bool = True
    attach_log_tail: bool = True


@dataclass(frozen=True)
class NotificationSettings(Section):
    discord_enabled: bool = False
    # The webhook too while the Discord bot posts alerts (each alert twice).
    webhook_with_bot: bool = False
    email_enabled: bool = False
    # The old browser alerts switch. Nothing reads it now; older configs still have it.
    push_enabled: bool = False
    # Which events send an alert. An event type not listed here sends none.
    events: dict[str, bool] = field(
        default_factory=lambda: {
            "server_started": True,
            "server_stopped": True,
            "server_crashed": True,
            "server_restarted": True,
            "server_recovered": True,
            "player_joined": True,
            "player_left": False,
            "high_ram": True,
            "high_cpu": True,
            "low_disk": True,
            "low_tps": True,
            "high_mspt": True,
            "backup_completed": True,
            "backup_failed": True,
            "mod_installed": True,
            "mod_removed": True,
            "jar_scan_found": True,
            "jar_changed": True,
            "mod_updated": True,
            "mod_dependency_problem": True,
            "auth_failure": True,
            "maintenance_mode": True,
            "certificate_expiring": True,
            "app_updates": True,
            "servers_changed": True,
            "cpu_cores_failed": True,
            "game_settings_changed": False,
            "player_managed": True,
            "modpack_imported": True,
            "autosleep": True,
            "backup_copy_failed": True,
            "world_imported": True,
            "helper_added": True,
            "helper_removed": True,
            "tailscale": True,
            "discord_bot": True,
            "start_requests": True,
            "quests": True,
            "whitelist_requests": True,
            "reports": True,
            "server_software": True,
            "ops_changed": True,
            "lists_changed": True,
            "chat_spam": True,
            "companion_checks": True,
            "join_protection": True,
            "your_pcs": True,
        }
    )
    email: EmailSettings = field(default_factory=EmailSettings)
    min_interval_seconds: float = 300

    def event_enabled(self, key: str) -> bool:
        return bool(self.events.get(key, False))


@dataclass(frozen=True)
class LoggingSettings(Section):
    directory: str = "logs"
    level: str = "INFO"


@dataclass(frozen=True)
class PathSettings(Section):
    # Where the agent keeps its own data. Empty means the fixed app-data
    # folder (see default_data_root); an existing <server>/mcsc-data is
    # copied there once on first run (agent/datafolder.py).
    data_dir: str = ""
    database: str = "mcsc.sqlite3"


@dataclass(frozen=True)
class PowerSettings(Section):
    # Ask Windows not to sleep while any server is running (agent/keepawake.py).
    keep_awake: bool = True


@dataclass(frozen=True)
class UpdateSettings(Section):
    # Look at this app's GitHub releases once a day and say when a newer
    # version is out (agent/updates.py). Nothing is installed without the
    # owner starting it.
    check: bool = True


@dataclass(frozen=True)
class MaintenanceSettings(Section):
    enabled: bool = False
    block_auto_restart: bool = True
    block_scheduled_tasks: bool = True
    message: str = "Maintenance in progress"


SECTIONS: dict[str, type[Section]] = {
    "server": ServerSettings,
    "monitor": MonitorSettings,
    "thresholds": ThresholdSettings,
    "network": NetworkSettings,
    "tls": TlsSettings,
    "security": SecuritySettings,
    "backups": BackupSettings,
    "mods": ModSettings,
    "notifications": NotificationSettings,
    "logging": LoggingSettings,
    "paths": PathSettings,
    "maintenance": MaintenanceSettings,
    "power": PowerSettings,
    "updates": UpdateSettings,
}

# Agent-wide sections. "server" is not one of them: each entry of the
# servers list is its own ServerSettings.
GLOBAL_SECTIONS = tuple(name for name in SECTIONS if name != "server")

# Sections a server entry may override, key by key, e.g.
#   servers:
#     - id: creative
#       monitor: {auto_restart: false}
SERVER_OVERRIDES = ("monitor", "backups", "mods")

# The same defaults as a plain nested dict, for merging with config.yaml.
DEFAULTS: dict[str, Any] = {name: cls().to_dict() for name, cls in SECTIONS.items()}
