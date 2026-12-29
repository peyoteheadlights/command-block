"""Changing plugins on a running server, two ways.

"live": PlugManX (an MIT plugin the owner installs from Modrinth) unloads a
plugin before its jar changes and loads the new one after, with console
commands, so the server keeps running. Technical mode only, and only on
Paper, Spigot and Purpur. A plugin with paper-plugin.yml can't be loaded
this way, so it is refused.

"restart": warn the players, stop the server, make the change, start it.

Both run inside the change's job, so the jar check, Deep scan, backup and
Undo are the same as for a change made while the server is stopped.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..minecraft.process import ServerError
from ..minecraft.state import ExitReason, ServerState
from .jarinfo import ModInfo, parse_version
from .rules import LIVE, ModError

if TYPE_CHECKING:
    from ..core import ServerContext

HOWS = (None, "live", "restart")
TYPES = ("paper", "spigot", "purpur")
PLUGMANX_IDS = ("plugmanx", "plugman")
# Players get this long between the warning and the stop.
WARN_SECONDS = 10.0
LOADED_DETAIL = "PlugManX was asked to load it. The console shows whether it did."


def is_plugmanx(info: ModInfo) -> bool:
    return info.mod_id.lower() in PLUGMANX_IDS or info.name.lower() in PLUGMANX_IDS


def _version_has_build(version: str | None) -> bool:
    """PlugManX has builds for Minecraft 1.21 and newer (26.x included)."""
    if not version:
        return False  # unknown is not "yes"
    major, minor, _, _ = parse_version(version)
    return (major, minor) >= (1, 21)


def readiness(ctx: ServerContext) -> dict[str, Any]:
    """Whether "Reload live" can be offered on this server now, and if not,
    why. ``can_install`` is true when PlugManX could be installed here."""
    supported = ctx.config.server_type.id in TYPES and _version_has_build(ctx.server.mc_version)
    if not supported:
        return {"ready": False, "can_install": False, "reason": None}
    installed = any(m.enabled and is_plugmanx(m) for m in ctx.mods.scan(use_cache=True))
    if not installed:
        return {
            "ready": False,
            "can_install": True,
            "reason": "Install PlugManX from Modrinth to change plugins without a restart.",
        }
    if ctx.server.state != ServerState.ONLINE:
        return {"ready": False, "can_install": False, "reason": "The server isn't running."}
    return {"ready": True, "can_install": False, "reason": None}


def check(ctx: ServerContext, how: str | None, action: str) -> None:
    """Refuse before the job starts when ``how`` can't be used now."""
    if how not in HOWS:
        raise ModError("That way of making the change isn't known.")
    if how is None:
        ctx.mods.require_server_offline(action)
    elif how == "live":
        ready = readiness(ctx)
        if not ready["ready"]:
            raise ModError(ready["reason"] or "Reload live isn't offered on this server.")
    elif not ctx.server.running:
        raise ModError("The server isn't running any more. Use Install instead.")


def check_target(ctx: ServerContext, filename: str) -> ModInfo:
    """A plugin that PlugManX can't unload and load again is refused."""
    info = ctx.mods.find(filename)
    if is_plugmanx(info):
        raise ModError("PlugManX can't reload itself. Change it with a restart.")
    if "paper" in info.loaders:
        raise ModError(
            f"{info.name} is a Paper plugin (it has paper-plugin.yml), which PlugManX "
            "can't reload. Change it with a restart."
        )
    return info


def _enabled(ctx: ServerContext) -> dict[str, ModInfo]:
    return {m.mod_id: m for m in ctx.mods.scan() if m.enabled}


def _dependencies_first(plugins: list[ModInfo]) -> list[ModInfo]:
    """Order ``plugins`` so each comes after the ones it depends on."""
    by_id = {p.mod_id: p for p in plugins}
    done: list[ModInfo] = []

    def visit(p: ModInfo, seen: set[str]) -> None:
        if p in done or p.mod_id in seen:
            return
        seen.add(p.mod_id)
        for dep in p.dependencies:
            if dep.mod_id in by_id:
                visit(by_id[dep.mod_id], seen)
        done.append(p)

    for p in plugins:
        visit(p, set())
    return done


async def live(
    ctx: ServerContext, change: Callable[[], Awaitable[Any]], targets: tuple[str, ...] = ()
) -> Any:
    """Unload ``targets`` (file names), make the change with the server
    running, then ask PlugManX to load every plugin that is new or changed.
    A failed change loads the unloaded plugins again."""
    server = ctx.server
    unloaded = [await asyncio.to_thread(check_target, ctx, name) for name in targets]
    before = await asyncio.to_thread(_enabled, ctx)
    for info in unloaded:
        if info.enabled:
            await server.send_command(f"plugman unload {info.mod_id}")
    token = LIVE.set(True)
    try:
        result = await change()
    except BaseException:
        for info in unloaded:
            if info.enabled:
                await server.send_command(f"plugman load {info.mod_id}")
        raise
    finally:
        LIVE.reset(token)
    after = await asyncio.to_thread(_enabled, ctx)
    changed = [
        m for m in after.values() if m.mod_id not in before or before[m.mod_id].sha256 != m.sha256
    ]
    for info in _dependencies_first(changed):
        await server.send_command(f"plugman load {info.mod_id}")
    if isinstance(result, dict) and changed:
        result["loaded_detail"] = LOADED_DETAIL
    return result


async def reload_datapacks(ctx: ServerContext) -> str:
    """Minecraft's own /reload reads a datapack added to a running world.
    Returns the words for the result."""
    await ctx.server.send_command("minecraft:reload", internal=True)
    return (
        "Minecraft was asked to /reload, which turns the datapack on. "
        "/datapack list shows whether it did."
    )


async def warn_players(ctx: ServerContext) -> None:
    """Tell the players a restart is coming, and give them time to hear it."""
    # Unknown (None) counts as maybe someone: warn rather than guess.
    if ctx.server.running and ctx.players.online_count() != 0:
        await ctx.server.send_command(
            f"say This server restarts in {WARN_SECONDS:.0f} seconds. "
            "It's back in a minute or two.",
            internal=True,
        )
        await asyncio.sleep(WARN_SECONDS)


async def restarting(
    ctx: ServerContext,
    change: Callable[[], Awaitable[Any]],
    user: str,
    job_id: str | None = None,
) -> Any:
    """Warn the players, stop the server, make the change and start it
    again, even when the change failed (it was undone then)."""
    server = ctx.server
    await warn_players(ctx)
    if server.running:
        await server.stop(actor=user, reason=ExitReason.USER_STOP)
    try:
        result = await change()
    finally:
        started = False
        try:
            await server.start(actor=user, job_id=job_id)
            started = await server.wait_online()
        except ServerError as exc:
            await ctx.bus.publish(
                Event(
                    type="restore_start_failed",
                    level="error",
                    message=f"The server did not start after the change: {exc}",
                )
            )
    if isinstance(result, dict):
        result["server_started"] = started
    return result
