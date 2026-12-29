"""What the guard reads from one server and changes on it: its proxy
add-on, server.properties, and which limits fit it.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..minecraft.properties import FILENAME, PropertiesFile
from .rules import LIMIT_KEYS, PRESETS

if TYPE_CHECKING:
    from ..core import ServerContext


NEW_SERVER_DAYS = 7
BIG_AT = 20  # players online at once, measured within 30 days
PEAK_DAYS = 30
# Tests run the fake server from a start command; real start commands
# might not pass --port on, so the guard leaves them alone.
RAW_COMMAND_OK = False


# ---------------------------------------------------------------- the add-on
def _jars(folder: Path) -> list[str]:
    try:
        return [p.name.lower().replace("-", "").replace("_", "") for p in folder.glob("*.jar")]
    except OSError:
        return []


def _json_value(path: Path, key: str, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        return None
    return data.get(key, default) if isinstance(data, dict) else None


def _toml_on(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return True  # written on first start; on by default
    except OSError:
        return False
    found = re.search(r"^\s*enabled\s*=\s*(true|false)", text, re.MULTILINE)
    return not found or found[1] == "true"


def proxy_addon(ctx: ServerContext) -> str | None:
    """The add-on (or built-in setting) that makes this server read PROXY
    headers, when it is there and on, or None (the Vanilla fallback).
    research/login-antibot-addons.md has where each keeps its setting."""
    from .. import gamesettings

    server_type = ctx.config.server_type
    directory = Path(ctx.config.server_dir)
    if server_type.content == "plugins" and server_type.changes_farms:
        on = gamesettings.read_yaml(directory / "config/paper-global.yml", "proxies.proxy-protocol")
        return "Paper" if on is True else None
    jars = _jars(directory / (server_type.content_folder or "mods"))
    if not server_type.content_folder:
        return None

    def has(word: str) -> bool:
        return any(word in jar for jar in jars)

    config = directory / "config"
    if server_type.id in ("fabric", "quilt"):
        if has("proxyprotocolsupport") and (
            _json_value(config / "proxy_protocol_support.json", "enableProxyProtocol", True) is True
        ):
            return "Proxy Protocol Support"
        if has("haproxycompat") and _json_value(config / "haproxycompat.json", "enabled", True):
            return "HAProxyCompat"
    if server_type.id == "neoforge" and has("haproxycompat"):
        return "HAProxyCompat" if _toml_on(config / "haproxycompat-common.toml") else None
    if server_type.id == "forge" and has("properproxyprotocol"):
        # Its settings file isn't documented where we could read it: the
        # jar alone counts.
        return "ProperProxyProtocol"
    return None


# ---------------------------------------------------------------- server.properties
RESTORE_KEY = "join_restore"
# What the guard writes while it runs.
BEHIND_GUARD = {"server-ip": "127.0.0.1", "prevent-proxy-connections": "false"}


def move_server(ctx: ServerContext, fallback: bool) -> str:
    """Put the server behind the guard for this run: server-ip 127.0.0.1,
    and with the Vanilla fallback prevent-proxy-connections off (every
    player arrives from 127.0.0.1). The old values are kept to put back.
    Returns the address the guard listens on ("" for every one)."""
    path = Path(ctx.config.server_dir) / FILENAME
    props = PropertiesFile.read(path) if path.is_file() else PropertiesFile()
    restore: dict[str, str] = ctx.db.get_setting(RESTORE_KEY) or {}
    want = {"server-ip": BEHIND_GUARD["server-ip"]}
    if fallback and (props.get("prevent-proxy-connections") or "").strip() == "true":
        want["prevent-proxy-connections"] = BEHIND_GUARD["prevent-proxy-connections"]
    elif not fallback and "prevent-proxy-connections" in restore:
        props.set("prevent-proxy-connections", restore.pop("prevent-proxy-connections"))
    for k, v in want.items():
        now = props.get(k) or ""
        if k not in restore or now.strip() != v:  # not the guard's: the owner changed it
            restore[k] = now
        props.set(k, v)
    ctx.db.set_setting(RESTORE_KEY, restore)
    props.write(path)
    return guard_host(ctx)


def guard_host(ctx: ServerContext) -> str:
    """The address the guard listens on: the owner's own server-ip, kept
    by move_server ("" for every address)."""
    host = (ctx.db.get_setting(RESTORE_KEY) or {}).get("server-ip", "").strip()
    return "" if host in ("", "0.0.0.0", "127.0.0.1") else host


def restore_server(ctx: ServerContext) -> None:
    """Put back what move_server changed, so the server starts direct."""
    restore = ctx.db.get_setting(RESTORE_KEY) or {}
    if not restore:
        return
    path = Path(ctx.config.server_dir) / FILENAME
    if path.is_file():
        props = PropertiesFile.read(path)
        for k, v in restore.items():
            if (props.get(k) or "").strip() == BEHIND_GUARD[k]:  # else the owner changed it
                props.set(k, v)
        props.write(path)
    ctx.db.set_setting(RESTORE_KEY, {})


# ---------------------------------------------------------------- the agent side
def why_not(ctx: ServerContext) -> str | None:
    """Why Join protection can't run for this server, or None."""
    if ctx.config.server_type.edition != "java" or not ctx.config.server_type.wakes_on_join:
        return "java_only"
    if ctx.config.server.raw_command and not RAW_COMMAND_OK:
        return "start_command"
    return None


def size(ctx: ServerContext) -> str:
    """Small or big limits: the owner's pick in Technical, else big for a
    community or once 20+ players were online at once within 30 days."""
    picked = ctx.config.server.join_size
    if picked in PRESETS:
        return picked
    peak = ctx.db.get_setting("join_peak") or {}
    if peak.get("count", 0) >= BIG_AT and time.time() - peak.get("at", 0) < PEAK_DAYS * 86400:
        return "big"
    return "big" if ctx.config.server.played_by == "community" else "small"


def limits(ctx: ServerContext) -> dict[str, int]:
    found = dict(PRESETS[size(ctx)])
    for k, v in (ctx.config.server.join_limits or {}).items():
        if k in LIMIT_KEYS and int(v) > 0:
            found[k] = int(v)
    players = launch_players(ctx)
    if players:
        # Launch mode: room for the crowd the owner expects. Shared homes and
        # schools put several players on one address.
        found["connections"] *= 2
        found["pings"] *= 2
        found["new_names"] = max(found["new_names"], players // 2)
        found["slow_rate"] = max(found["slow_rate"], players // 2)
    return found


def launch_players(ctx: ServerContext) -> int:
    s = ctx.config.server
    return int(s.launch_players or 1) if s.launch_until > time.time() else 0


def new_server(ctx: ServerContext) -> bool:
    row = ctx.core.db.server_row(ctx.server_id) or {}
    return time.time() - float(row.get("created_at") or 0) < NEW_SERVER_DAYS * 86400


def set_up(ctx: ServerContext) -> bool:
    """A server that has made its world (Launch mode is for those only)."""
    from ..minecraft import properties

    directory = Path(ctx.config.server_dir)
    path = directory / FILENAME
    if not path.is_file():
        return False
    values = PropertiesFile.read(path).values()
    return properties.world_exists(directory, values, ctx.config.server_type)


def known_names(ctx: ServerContext) -> frozenset[str]:
    """Players this server knows: joined before, on the whitelist, or a
    linked account."""
    from ..minecraft.playeractions import read_list

    rows = ctx.db.query("SELECT username FROM players WHERE server_id = ?", (ctx.server_id,))
    names = {r["username"].lower() for r in rows}
    rows = ctx.db.query("SELECT name FROM discord_links WHERE server_id = ?", (ctx.server_id,))
    names |= {r["name"].lower() for r in rows}
    listed = read_list(Path(ctx.config.server_dir), "whitelist").get("players") or []
    names |= {str(p.get("name", "")).lower() for p in listed}
    return frozenset(n for n in names if n)
