"""Permissions: what each API route and WebSocket action needs, and who
holds which.

Every route declares the one permission it needs with ``require(...)``, and
``tests/test_building_blocks.py`` fails if a route declares none. There are
two kinds of account:

  * **Owner**: the account in .env (and the API token). Holds everything.
  * **Moderator** (still "helper" in code, the database and the API until
    a later rename): a friend's own login, made by the owner. The owner
    ticks what they may do on each server (SERVER_PERMISSIONS), usually by
    picking a level (LEVELS). A server with nothing ticked is hidden from
    them. On top of that every moderator holds MODERATOR_ACCOUNT: their own
    account and reading the agent's non-secret facts.
  * **Discord member** (kind "discord"): someone using the bot. What they
    may do on each server comes from their Discord roles' grants, made
    whole the same way, so never more than a moderator could. They never
    hold MODERATOR_ACCOUNT (agent/discord/members.py).

A permission in neither set is the owner's alone, so a new permission is
owner-only until someone adds it to SERVER_PERMISSIONS on purpose. Every
check runs on the agent, for every API route and WebSocket action; the apps
hiding a button is only a convenience.
"""

from __future__ import annotations

from functools import cache

from fastapi import Depends, Request

from .auth import AuthError, Principal

ACCOUNT = "account.self"  # sign out, rotate or read one's own session
SERVER_VIEW = "server.view"  # state, players online, performance, backups list
CONSOLE_READ = "console.read"  # the console, chat log, Activity and crashes
SERVER_CONTROL = "server.control"  # start, stop, restart, save the world
# Diagnose server: a test player joins (and a stopped server is started).
# The owner can tick it for a moderator or a Discord role; risky changes
# stay the owner's (agent/api/routes/server.py).
SERVER_DIAGNOSE = "server.diagnose"
# Sign in with Microsoft for Diagnose server's joins, and sign out. Owner only:
# it is the owner's own game account.
MICROSOFT_ACCOUNT = "microsoft.account"
CONSOLE_SEND = "console.send"  # type commands into the Minecraft console
PLAYERS_MANAGE = "players.manage"  # whitelist, kick, ban and unban
# Making someone an op (or taking it away) is its own permission: an op can
# type any command in the game, so it is console access by another door.
PLAYERS_OP = "players.op"
CHAT_SEND = "chat.send"  # say something to everyone in the game
MODS_MANAGE = "mods.manage"  # install, remove, enable, update, roll back mods
# "Add own .jar": a jar no site lists, by hand or from a modpack. It runs with
# the server's rights on the PC and nothing can tell what it does, so it is
# in no level: the owner ticks it on purpose.
MODS_OWN_JAR = "mods.own_jar"
# "Reload plugins": change a plugin while the server runs, through PlugManX.
# Plugins that need each other can break, so it is in no level either.
PLUGINS_RELOAD = "mods.reload"
# Run a deep scan and move what it lists to quarantine. In no level: the
# owner ticks it on purpose, since a whole-folder scan reads every file.
DEEP_SCAN = "deepscan.run"
BACKUPS_CREATE = "backups.create"
BACKUPS_DOWNLOAD = "backups.download"
BACKUPS_RESTORE = "backups.restore"  # also Undo and Redo, which restore
BACKUPS_DELETE = "backups.delete"
SCHEDULES_MANAGE = "schedules.manage"
SETTINGS_VIEW = "settings.view"
SETTINGS_GAME = "settings.game"  # Game settings: server.properties
# Server settings: how Command Block runs one server, including its version,
# server type, memory and crossplay.
SETTINGS_SERVER = "settings.server"
# PC settings: alerts, maintenance, keeping the PC awake, Wake-on-LAN and
# a server's off-PC backup folder (a folder on the PC). Owner only.
PC_SETTINGS = "pc.settings"
SERVERS_MANAGE = "servers.manage"  # add, duplicate or remove a server
SECURITY_VIEW = "security.view"  # sessions, certificate facts, audit log
SECURITY_MANAGE = "security.manage"  # revoke every session
SYSTEM_VIEW = "system.view"  # agent-wide facts, such as the Windows startup test
USERS_MANAGE = "users.manage"  # add, change and remove moderators
FILES_BROWSE = "files.browse"  # list folders on the PC, for the folder picker
WORLD_REPLACE = "world.replace"  # import a world over a server's own
DATA_EXPORT = "data.export"  # "Export everything" for moving to a new PC
HELP_BUNDLE = "help.bundle"  # the "Get help" file of logs and checks
SUPPORT_ASK = "support.ask"  # the one Donate / No thanks card
QUESTS_MANAGE = "quests.manage"  # "Manage quests": quests, events, Level roles
DISCORD_MANAGE = "discord.manage"  # the bot: token, setup, channels, Discord role grants
APP_UPDATE = "app.update"  # check for, and install, a new version; remove the old copy
# "Start the agent": wake the PC (Wake-on-LAN) so the agent runs again. The
# owner can give it to a moderator for the whole PC (PC_PERMISSIONS).
AGENT_START = "agent.start"

# The permission older apps look for. It is never
# checked; the sign-in answer lists it for anyone holding one of its parts.
LEGACY_SETTINGS_EDIT = "settings.edit"

ALL = frozenset(
    {
        ACCOUNT,
        SERVER_VIEW,
        CONSOLE_READ,
        SERVER_CONTROL,
        SERVER_DIAGNOSE,
        MICROSOFT_ACCOUNT,
        CONSOLE_SEND,
        PLAYERS_MANAGE,
        PLAYERS_OP,
        CHAT_SEND,
        MODS_MANAGE,
        MODS_OWN_JAR,
        PLUGINS_RELOAD,
        DEEP_SCAN,
        BACKUPS_CREATE,
        BACKUPS_DOWNLOAD,
        BACKUPS_RESTORE,
        BACKUPS_DELETE,
        SCHEDULES_MANAGE,
        SETTINGS_VIEW,
        SETTINGS_GAME,
        SETTINGS_SERVER,
        PC_SETTINGS,
        SERVERS_MANAGE,
        SECURITY_VIEW,
        SECURITY_MANAGE,
        SYSTEM_VIEW,
        USERS_MANAGE,
        FILES_BROWSE,
        WORLD_REPLACE,
        DATA_EXPORT,
        HELP_BUNDLE,
        SUPPORT_ASK,
        QUESTS_MANAGE,
        DISCORD_MANAGE,
        APP_UPDATE,
        AGENT_START,
    }
)

OWNER = "owner"
HELPER = "helper"

# What the owner can tick for a moderator on one server.
SERVER_PERMISSIONS = frozenset(
    {
        SERVER_VIEW,
        CONSOLE_READ,
        SERVER_CONTROL,
        SERVER_DIAGNOSE,
        CONSOLE_SEND,
        PLAYERS_MANAGE,
        PLAYERS_OP,
        CHAT_SEND,
        MODS_MANAGE,
        MODS_OWN_JAR,
        PLUGINS_RELOAD,
        DEEP_SCAN,
        BACKUPS_CREATE,
        BACKUPS_DOWNLOAD,
        BACKUPS_RESTORE,
        BACKUPS_DELETE,
        SCHEDULES_MANAGE,
        SETTINGS_GAME,
        SETTINGS_SERVER,
        WORLD_REPLACE,
        QUESTS_MANAGE,
    }
)

# What the owner can tick for a moderator for the whole PC, not one server.
PC_PERMISSIONS = frozenset({AGENT_START})

# What every moderator holds whatever their servers: their own account, and
# reading settings and the PC's facts (secrets are never in either).
MODERATOR_ACCOUNT = frozenset({ACCOUNT, SETTINGS_VIEW, SYSTEM_VIEW})

# The switches, grouped as the apps show them. Seeing the server is not a
# switch: it comes with anything ticked.
GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Diagnose server is in no level: the owner ticks it on purpose.
    ("server", (SERVER_CONTROL, SERVER_DIAGNOSE, CONSOLE_READ, CONSOLE_SEND)),
    ("players", (PLAYERS_MANAGE, CHAT_SEND, PLAYERS_OP)),
    ("addons", (MODS_MANAGE, MODS_OWN_JAR, PLUGINS_RELOAD)),
    # In no level: the owner ticks it on purpose.
    ("protection", (DEEP_SCAN,)),
    ("backups", (BACKUPS_CREATE, BACKUPS_RESTORE, BACKUPS_DOWNLOAD, BACKUPS_DELETE, WORLD_REPLACE)),
    ("settings", (SETTINGS_GAME, SETTINGS_SERVER, SCHEDULES_MANAGE)),
    # In no level: the owner ticks it on purpose (Phase 11).
    ("community", (QUESTS_MANAGE,)),
)

# Shown only in Technical mode: rarer, and riskier.
TECHNICAL = frozenset(
    {
        CONSOLE_SEND,
        PLAYERS_OP,
        BACKUPS_DOWNLOAD,
        BACKUPS_DELETE,
        WORLD_REPLACE,
        MODS_OWN_JAR,
        PLUGINS_RELOAD,
    }
)
# These let someone do anything in the game: the apps warn when they're ticked.
WARN = frozenset({CONSOLE_SEND, PLAYERS_OP})
# A switch that can't work without another one brings it along.
NEEDS: dict[str, frozenset[str]] = {
    PLAYERS_OP: frozenset({PLAYERS_MANAGE}),
    CONSOLE_SEND: frozenset({CONSOLE_READ}),
    MODS_OWN_JAR: frozenset({MODS_MANAGE}),
    PLUGINS_RELOAD: frozenset({MODS_MANAGE}),
}

START_AND_STOP = frozenset({SERVER_VIEW, SERVER_CONTROL})
LOOK_AFTER_IT = START_AND_STOP | {CONSOLE_READ, PLAYERS_MANAGE, CHAT_SEND, BACKUPS_CREATE}
RUN_IT = LOOK_AFTER_IT | {
    MODS_MANAGE,
    SETTINGS_GAME,
    SETTINGS_SERVER,
    BACKUPS_RESTORE,
    SCHEDULES_MANAGE,
}
# The levels, smallest first. A set that is none of them is "custom".
LEVELS: dict[str, frozenset[str]] = {
    "start_and_stop": START_AND_STOP,
    "look_after_it": LOOK_AFTER_IT,
    "run_it": RUN_IT,
}
DEFAULT_LEVEL = "look_after_it"

# The permission each WebSocket message type needs. ws.py refuses any
# message type that is not listed here.
WS_ACTIONS = {
    "tail": CONSOLE_READ,
    "status": SERVER_VIEW,
}

# What the Bot PC may ask of another of the owner's PCs over its Bot link
# (agent/discord/botpc.py): only what Discord can do there, a slash command
# or button from the bot's own list, a chat line, someone leaving Discord.
# Never the API, a console line or anything an owner does.
BOT_LINK_CALLS = frozenset({"interaction", "message", "member_left", "unlink", "leaderboard"})


def check_bot_link(call: str, discord_list: bool = True) -> None:
    """Refuse a Bot link call outside the Discord list. ``discord_list`` is
    False for an interaction whose command or button the bot doesn't have."""
    if call not in BOT_LINK_CALLS or not discord_list:
        raise AuthError("A Bot link can only do what Discord can.", status=403)


def grant(permissions) -> frozenset[str]:
    """A set the owner ticked for one server, made whole: anything ticked
    brings seeing the server and whatever it needs; nothing ticked stays
    nothing. Refuses a permission that isn't a per-server one."""
    wanted = frozenset(permissions or ())
    unknown = wanted - SERVER_PERMISSIONS
    if unknown:
        raise ValueError(f"{sorted(unknown)[0]!r} can't be given on a server.")
    if not wanted:
        return frozenset()
    out = set(wanted) | {SERVER_VIEW}
    for permission in wanted:
        out |= NEEDS.get(permission, frozenset())
    return frozenset(out)


def level_of(permissions) -> str:
    """The level a set matches, "custom" if none, "none" when empty."""
    held = frozenset(permissions or ())
    if not held:
        return "none"
    for name, level in LEVELS.items():
        if held == level:
            return name
    return "custom"


def catalogue() -> dict:
    """The levels and switches, for the apps to show (they keep no copy)."""
    return {
        "levels": [{"id": name, "permissions": sorted(level)} for name, level in LEVELS.items()],
        "default_level": DEFAULT_LEVEL,
        "groups": [{"id": name, "permissions": list(group)} for name, group in GROUPS],
        "technical": sorted(TECHNICAL),
        "warn": sorted(WARN),
        "needs": {name: sorted(needed) for name, needed in NEEDS.items()},
        "pc": sorted(PC_PERMISSIONS),
    }


def account_extras(principal: Principal) -> frozenset[str]:
    """What a non-owner holds whatever their servers. A Discord member has
    no account here and reads nothing agent-wide."""
    assert principal.access is not None
    if principal.kind == "discord":
        return principal.access.pc
    return MODERATOR_ACCOUNT | principal.access.pc


def on_server(principal: Principal, server_id: str | None) -> frozenset[str]:
    """What this account may do on that server. The owner: everything."""
    if principal.access is None:
        return ALL
    if server_id is None:
        return frozenset()
    return principal.access.on(server_id)


def may_add_own_jar(principal: Principal, server_id: str | None) -> bool:
    """Whether this account holds "Add own .jar" on that server. Asked only
    once a jar turns out to be one no site lists."""
    return MODS_OWN_JAR in on_server(principal, server_id)


def held_anywhere(principal: Principal) -> frozenset[str]:
    """Every permission this account holds on at least one server, plus its
    account-wide ones: the flat list the sign-in answer has always given."""
    if principal.access is None:
        return ALL
    return principal.access.anywhere() | account_extras(principal)


def legacy_names(held: frozenset[str]) -> list[str]:
    """``held`` for older apps, which still look for the
    old single settings permission."""
    names = set(held)
    if held & {SETTINGS_GAME, SETTINGS_SERVER, PC_SETTINGS}:
        names.add(LEGACY_SETTINGS_EDIT)
    return sorted(names)


# Alerts that need a permission on top of seeing the server: Known bad
# and a jar changed outside the app go to moderators who can run the
# deep scan.
ALERT_NEEDS = {"jar_scan_found": DEEP_SCAN, "jar_changed": DEEP_SCAN}


def may_get_alert(principal: Principal, event_type: str | None, server_id: str | None) -> bool:
    """Whether this account is told about this kind of alert on that server."""
    need = ALERT_NEEDS.get(str(event_type))
    return need is None or need in on_server(principal, server_id)


def can_see_server(principal: Principal, server_id: str | None) -> bool:
    """Whether this account may see (and act on) that server at all: a
    moderator sees the servers where the owner ticked something."""
    if principal.access is None or server_id is None:
        return True
    return bool(principal.access.on(server_id))


def check_server(principal: Principal, server_id: str | None) -> None:
    if not can_see_server(principal, server_id):
        raise AuthError("Your account can't use this server.", status=403)


def check(principal: Principal, permission: str, server_id: str | None = None) -> None:
    """Refuse unless the account holds ``permission``: on ``server_id`` when
    one is named, else on at least one server (the agent-wide lists, which
    then show only that account's servers)."""
    if permission not in ALL:  # a typo in a route would otherwise lock everyone out
        raise ValueError(f"{permission!r} isn't a permission this app has.")
    if principal.access is None or permission in account_extras(principal):
        return
    if permission in SERVER_PERMISSIONS:
        held = principal.access.on(server_id) if server_id else principal.access.anywhere()
        if permission in held:
            return
    raise AuthError("Your account isn't allowed to do that.", status=403)


@cache
def require(permission: str):
    """A route dependency: sign-in, then the named permission.

    The same function object is returned for the same permission, and it
    carries ``.permission`` so the test can read what each route declared.
    """
    if permission not in ALL:
        raise ValueError(f"{permission!r} isn't a permission this app has.")
    from ..api.deps import require_auth

    async def dependency(request: Request, principal: Principal = Depends(require_auth)):
        # A per-server route's server, set by deps.server_access, which runs
        # first: the permission is checked on that server.
        check(principal, permission, getattr(request.state, "server_id", None))
        return principal

    dependency.permission = permission  # type: ignore[attr-defined]
    dependency.__name__ = f"require_{permission.replace('.', '_')}"
    return dependency
