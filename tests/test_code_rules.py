"""Rules about the code itself that ruff and import-linter can't check.

Each list of names below holds the places that broke a rule when it was
written. A list may only get shorter: a new place fails, and so does a name
that no longer needs to be there.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path

from agent import config
from agent.downloads import ALLOWED_HOSTS
from agent.servertypes import TYPES
from scripts import check_style

ROOT = Path(__file__).resolve().parent.parent
APP = ("agent", "desktop", "installer")


def files(*folders: str) -> Iterator[tuple[str, ast.Module]]:
    for folder in folders:
        for path in sorted((ROOT / folder).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------- server types
# Comparisons with a type's name, per file. Most read a mod's or a server
# folder's own files, where the name is what the file says.
TYPE_NAMES = {
    "agent/anticheat.py": 1,
    "agent/bringin.py": 4,
    "agent/joinguard.py": 3,
    "agent/mods/jarinfo.py": 5,
    "agent/mods/live.py": 1,
    "agent/mods/manager.py": 1,
    "agent/mods/sides.py": 1,
    "agent/softwarecheck.py": 2,
    "agent/suggestions.py": 1,
}


def _names_a_type(node: ast.expr) -> bool:
    parts = node.elts if isinstance(node, (ast.Tuple, ast.List, ast.Set)) else [node]
    return any(isinstance(part, ast.Constant) and part.value in TYPES for part in parts)


def _is_dialect_or_edition(node: ast.expr) -> bool:
    name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")
    return name in ("dialect", "edition")


def _compares_a_type(node: ast.AST) -> bool:
    if not isinstance(node, ast.Compare):
        return False
    sides = [node.left, *node.comparators]
    return any(map(_names_a_type, sides)) and not any(map(_is_dialect_or_edition, sides))


def test_only_servertypes_knows_a_server_type_by_name():
    """What differs between types is a field of ServerType, so adding a type
    changes agent/servertypes/ and nothing else."""
    found = {
        name: count
        for name, tree in files("agent")
        if not name.startswith("agent/servertypes/")
        and (count := sum(map(_compares_a_type, ast.walk(tree))))
    }
    assert found == TYPE_NAMES


# ---------------------------------------------------------------- database
def test_routes_hold_no_database_queries():
    """A route asks the module that owns the table."""
    found = [
        f"{name}:{node.lineno}"
        for name, tree in files("agent/api/routes")
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.match(r"\s*(SELECT|INSERT|UPDATE|DELETE|REPLACE)\s+[\w*(]", node.value)
    ]
    assert found == []


# --------------------------------------------------------------- file size
MOST_LINES = 1000
LONG_FILES = {
    "agent/api/responses.py",
    "agent/api/routes/models.py",
    "agent/backups/manager.py",
    "agent/config.py",
    "agent/core.py",
    "agent/database/db.py",
    "agent/diagnostics.py",
    "agent/discord/bot.py",
    "agent/joinguard.py",
    "agent/minecraft/process.py",
    "agent/modpack.py",
    "agent/mods/deepscan.py",
    "agent/mods/manager.py",
    "agent/quests.py",
    "agent/security/auth.py",
    "desktop/gear.py",
    "desktop/mods.py",
    "desktop/new_server.py",
    "desktop/quests.py",
    "desktop/settings.py",
    "desktop/window.py",
    "installer/app/window.py",
    "installer/engine.py",
}


def test_no_new_file_over_a_thousand_lines():
    found = {
        path.relative_to(ROOT).as_posix()
        for folder in (*APP, "scripts")
        for path in (ROOT / folder).rglob("*.py")
        if len(path.read_text(encoding="utf-8").splitlines()) > MOST_LINES
    }
    assert found == LONG_FILES


# --------------------------------------------------------- outgoing requests
# The files that open connections themselves. Everything else goes through
# agent/downloads.py, which checks each address against its allow-list. The
# others talk to one fixed service, or to an address the owner typed.
NETWORK_FILES = {
    "agent/diagnostics.py",
    "agent/discord/bot.py",
    "agent/discord/botpc.py",
    "agent/discord/client.py",
    "agent/downloads.py",
    "agent/meetingclient.py",
    "agent/meetingpoint.py",
    "agent/minecraft/nethernet.py",
    "agent/mods/modrinth.py",
    "agent/notifications/apns.py",
    "agent/notifications/dispatcher.py",
    "agent/notifications/fcm.py",
    "agent/rented.py",
    "agent/tailscale_share.py",
    "agent/yourpcs.py",
    "desktop/agent.py",
    "desktop/feed.py",
    "installer/system.py",
}
NETWORK = {"aiohttp", "httpx", "requests", "urllib.request", "websockets"}


def test_only_known_files_open_connections():
    """It sees imports of the web libraries. A plain socket isn't seen, and
    what an allowed file contacts is for the address test below."""
    found = set()
    for name, tree in files(*APP):
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                modules = {node.module or ""} | {f"{node.module}.{a.name}" for a in node.names}
            else:
                continue
            if any(m == n or m.startswith(f"{n}.") for m in modules for n in NETWORK):
                found.add(name)
    assert found == NETWORK_FILES


# ---------------------------------------------------------------- settings
UNREAD_SETTINGS = {
    "BackupSettings.stop_server_for_backup",
    "LoggingSettings.backup_count",
    "ModSettings.auto_stop_for_install",
    "ModSettings.backup_before_install",
    "NotificationSettings.push_enabled",
    "TlsSettings.expiry_critical_days",
}


def test_every_setting_is_used():
    """A setting nothing reads is a promise the app doesn't keep. Only the
    name is looked for, so one that shares its name with something else
    (logging.max_bytes) isn't caught."""
    read = {
        node.attr
        for name, tree in files("agent")
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)
    }
    unread = {
        f"{name}.{field.name}"
        for name, kind in vars(config).items()
        if name.endswith("Settings")
        for field in fields(kind)
        if field.name not in read
    }
    assert unread == UNREAD_SETTINGS


# --------------------------------------------------------- outside addresses
# Each site the code contacts, by the end of its address, with its name in
# PRIVACY.md.
SERVICES = {
    "adoptium.net": "Adoptium",
    "api.github.com": "GitHub",
    "github.com": "GitHub",
    "githubusercontent.com": "GitHub",
    "api.leafmc.one": "Leaf",
    "api.mcsrvstat.us": "mcsrvstat.us",
    "api.playit.gg": "playit.gg",
    "playit.gg": "playit.gg",
    "push.apple.com": "Apple Push Notification",
    "europe-west1-command-block-d4526.cloudfunctions.net": "relay",
    "identitytoolkit.googleapis.com": "Firebase",
    "securetoken.googleapis.com": "Firebase",
    "fcm.googleapis.com": "Firebase Cloud Messaging",
    "oauth2.googleapis.com": "Firebase Cloud Messaging",
    "forgecdn.net": "forgecdn.net",
    "curseforge.com": "CurseForge",
    "discord.com": "Discord",
    "dynupdate.no-ip.com": "No-IP",
    "duckdns.org": "DuckDNS",
    "fabricmc.net": "Fabric",
    "quiltmc.org": "Quilt",
    "minecraftforge.net": "Forge",
    "neoforged.net": "NeoForge",
    "papermc.io": "PaperMC",
    "purpurmc.org": "Purpur",
    "geysermc.org": "GeyserMC",
    "maven.kosmx.dev": "jNeedle",
    "minecraft-services.net": "Mojang",
    "minecraft.azureedge.net": "Mojang",
    "minecraft.net": "Mojang",
    "mojang.com": "Mojang",
    "modrinth.com": "Modrinth",
    "plugin.tebex.io": "Tebex",
    "spiget.org": "Spiget",
    "tailscale.com": "Tailscale",
    "virustotal.com": "VirusTotal",
}
# Pages only a browser opens, examples and names, and what only building the
# installer downloads. The code never contacts these on someone's PC.
NOT_CONTACTED = {
    "aka.ms",
    "creator.tebex.io",
    "docs.polar.top",
    "go.microsoft.com",
    "my.noip.com",
    "name.workers.dev",
    "nodejs.org",
    "panel.example.com",
    "polar.top",
    "registry.npmjs.org",
    "sam-pc.tail1234.ts.net",
    "schemas.microsoft.com",
    "www.googleapis.com",
    "www.spigotmc.org",
    "www.w3.org",
}
ADDRESS = re.compile(r"(?:https?|wss?)://([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.I)


def _docstrings(tree: ast.Module) -> set[int]:
    kinds = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, kinds) and node.body and isinstance(node.body[0], ast.Expr)
    }


def test_every_outside_address_is_in_the_privacy_page():
    """Only addresses written out in the code are seen, so an address built
    from a setting, or one a separate program contacts, isn't."""
    hosts = set(ALLOWED_HOSTS)
    for _, tree in files(*APP):
        docs = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) not in docs:
                    hosts |= {host.lower() for host in ADDRESS.findall(node.value)}
    unknown = {
        host
        for host in hosts - NOT_CONTACTED
        if not any(host == end or host.endswith(f".{end}") for end in SERVICES)
    }
    assert unknown == set(), "Add each to PRIVACY.md and to SERVICES, or to NOT_CONTACTED."
    assert NOT_CONTACTED <= hosts, "Take the ones the code no longer names off NOT_CONTACTED."

    page = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    assert [name for name in set(SERVICES.values()) if name not in page] == []


# ------------------------------------------------------------------- words
def test_style_check_finds_what_the_style_page_forbids():
    text = "fine\na \u2014 b\nour Web App\n# Phase 3\n\U0001f600"
    rules = {**check_style.RULES, "word": f"(?i:{check_style.never_say()})"}
    assert [line for line, _ in check_style.hits(text, rules)] == [2, 3, 4, 5]
