"""One server's own settings: its name, memory flags, timeouts, and its
overrides of the crash-handling, backup and mod settings."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import colors, memory
from ...config import SERVER_OVERRIDES, Config, ConfigError, ServerConfig
from ...core import ServerContext
from ...events import Event
from ...minecraft import cpu, java
from ...security.auth import Principal
from ..deps import CanChangeServerSettings, CanViewSettings, Server, audit
from ..models import Open, PaletteColor

router = APIRouter()


class ServerSettingsRequest(BaseModel):
    updates: dict[str, Any]


class ServerGroupRequest(BaseModel):
    group: str = Field(max_length=40, description="The heading it goes under; empty: none")


class ServerColorRequest(BaseModel):
    color: str = Field(max_length=16, description='A palette id such as "teal", or "#RRGGBB"')


class MemoryRequest(BaseModel):
    memory_mb: int = Field(ge=512, le=1024 * 1024)


class ServerGroupSaved(Open):
    ok: bool
    group: str


class CpuStatus(Open):
    configured: list[int] | None = Field(None, description="null: every core")
    applied: list[int] | None = Field(
        None, description="Read from the running server; null when unknown"
    )
    applied_reason: str | None = None
    problems: list[str] = []


class CpuOther(Open):
    id: str
    name: str
    cores: list[int] = []


class CpuOverview(Open):
    logical_cores: int | None = None
    supported: bool
    unsupported_reason: str | None = None
    others: list[CpuOther] = []
    status: CpuStatus


class SleepStatus(Open):
    enabled: bool
    minutes: int
    players_online: int | None = None
    stops_in: float | None = None
    list_answered: bool | None = None


class ServerSettings(Open):
    """One server's own settings: name and launch settings under "server",
    then its crash, backup and mod settings with its overrides applied."""

    server_id: str
    server: dict[str, Any]
    color: str | None = None
    palette: list[PaletteColor]
    monitor: dict[str, Any]
    backups: dict[str, Any]
    mods: dict[str, Any]
    overrides: dict[str, Any]
    editable: list[str]
    cpu: CpuOverview
    sleep: SleepStatus | None = None


class CpuApplied(Open):
    ok: bool
    applied: list[int] | None = Field(None, description="Read back from the running server")
    reason: str | None = None


class ServerSettingsSaved(Open):
    ok: bool
    applied: dict[str, Any]
    rejected: dict[str, str] = Field(
        description="Each refused key with the reason, said to the person"
    )
    cpu_cores: CpuApplied | None = Field(None, description="Only when the server is running")


class ColorSaved(Open):
    ok: bool
    color: str


class MemoryServer(Open):
    id: str
    name: str
    limit_mb: int | None = Field(None, description="null: no -Xmx set")
    running: bool
    this: bool


class MemoryOverview(Open):
    """The memory slider: bounded by the PC's measured memory."""

    total_mb: int | None = Field(None, description="null when it couldn't be measured")
    limit_mb: int | None = None
    jvm_args: list[str]
    takes_memory_limit: bool
    min_mb: int
    max_mb: int | None = None
    step_mb: int
    together_mb: int
    servers: list[MemoryServer]
    over: bool
    running: bool


class MemorySaved(MemoryOverview):
    ok: bool


SERVER_SETTABLE = (
    "server.name",
    "server.max_players",
    "server.stop_timeout",
    "server.start_timeout",
    "server.autostart_minecraft",
    "server.jvm_args",
    "server.cpu_cores",
    "server.low_priority",
    "server.autosleep",
    "server.autosleep_minutes",
    "server.bedrock_auto_update",
    "server.join_protection",
    "server.join_size",
    "server.played_by",
    "server.join_limits",
    "server.join_home_only",
    "server.start_on_join",
    "server.build_folder",
    "monitor.",
    "backups.keep_",
    "backups.include",
    "backups.stop_server_for_backup",
    "backups.on_stop",
    "backups.exclude",
    "mods.backup_before_install",
    "mods.update_check_hours",
)


@router.get("/settings", response_model=ServerSettings)
async def get_server_settings(principal: CanViewSettings, ctx: Server) -> dict[str, Any]:
    return {
        "server_id": ctx.server_id,
        "server": ctx.config.server.to_dict(),
        "color": ctx.color,
        "palette": colors.palette(),
        **{name: ctx.config.section(name).to_dict() for name in SERVER_OVERRIDES},
        "overrides": {
            name: ctx.config.root.server_entry(ctx.server_id).get(name) or {}
            for name in SERVER_OVERRIDES
        },
        "editable": list(SERVER_SETTABLE),
        "cpu": _cpu_overview(ctx),
        "sleep": ctx.autosleep.status(),
        "join": ctx.core.guard.status(ctx),
    }


def _cpu_overview(ctx: ServerContext) -> dict:
    """What the CPU core picker needs: this PC's cores, whether limits work
    here, and which cores every other server is set to use."""
    supported, why = cpu.supported()
    others = []
    for other in ctx.core.servers.values():
        if other is ctx:
            continue
        others.append(
            {"id": other.server_id, "name": other.name, "cores": other.config.server.cpu_cores}
        )
    return {
        "logical_cores": cpu.logical_cores(),
        "supported": supported,
        "unsupported_reason": why,
        "others": others,
        "status": cpu.status(
            ctx.server.pid if ctx.server.running else None, ctx.config.server.cpu_cores
        ),
    }


class _Refused(Exception):
    """This value can't be saved; the text says why, to the person."""


def _sleep_minutes(ctx: ServerContext, principal: Principal, value: Any) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        minutes = 0
    if not 1 <= minutes <= 1440:
        raise _Refused("Pick between 1 minute and 24 hours.")
    return minutes


def _wakes_on_join(ctx: ServerContext, principal: Principal, value: Any) -> Any:
    if value and not ctx.config.server_type.wakes_on_join:
        raise _Refused("Bedrock servers can't use this yet.")
    return value


def _join_limits(ctx: ServerContext, principal: Principal, value: Any) -> dict[str, int]:
    from ...joining import LIMIT_KEYS

    refused = _Refused("Each limit has to be a whole number from 1 to 10000.")
    if not isinstance(value, dict) or not set(value) <= set(LIMIT_KEYS):
        raise refused
    try:
        found = {k: int(v) for k, v in value.items()}
    except (TypeError, ValueError):
        raise refused from None
    if not all(1 <= v <= 10000 for v in found.values()):
        raise refused
    return found


def _owner_only(ctx: ServerContext, principal: Principal, value: Any) -> Any:
    if not principal.is_owner:
        raise _Refused("Only the owner can turn this on or off.")
    return value


def _build_folder(ctx: ServerContext, principal: Principal, value: Any) -> str:
    from ...security.paths import PathSafetyError
    from ...testserver import check_build_folder

    _owner_only(ctx, principal, value)
    try:
        return check_build_folder(ctx, str(value or ""))
    except PathSafetyError as exc:
        raise _Refused(str(exc)) from exc


def _backup_excludes(ctx: ServerContext, principal: Principal, value: Any) -> list[str]:
    from ...backups import BackupError, check_excludes
    from ...minecraft.properties import world_folders

    base = ctx.config.server_dir
    try:
        return check_excludes(value, base, world_folders(base, ctx.config.server_type))
    except BackupError as exc:
        raise _Refused(str(exc)) from exc


def _jvm_args(ctx: ServerContext, principal: Principal, value: Any) -> Any:
    problem = java.jvm_args_problem(value, principal.is_owner)
    if problem:
        raise _Refused(problem)
    return value


def _cpu_cores(ctx: ServerContext, principal: Principal, value: Any) -> Any:
    found = cpu.shape_problems(value) or cpu.problems(value)
    if found:
        raise _Refused(found[0])
    return value


def _exit_codes(ctx: ServerContext, principal: Principal, value: Any) -> str:
    try:
        return ", ".join(str(c) for c in sorted(cpu.exit_codes(value)))
    except ValueError as exc:
        raise _Refused(str(exc)) from exc


# What a setting's new value has to pass; each returns the value to save.
# The rest are only checked by the config itself.
CHECKS: dict[str, Callable[[ServerContext, Principal, Any], Any]] = {
    "server.bedrock_auto_update": _owner_only,
    "server.build_folder": _build_folder,
    "server.autosleep_minutes": _sleep_minutes,
    "server.join_protection": _wakes_on_join,
    "server.start_on_join": _wakes_on_join,
    "server.join_limits": _join_limits,
    "server.jvm_args": _jvm_args,
    "server.cpu_cores": _cpu_cores,
    "backups.exclude": _backup_excludes,
    "monitor.ignored_exit_codes": _exit_codes,
}


def _change(ctx: ServerContext, principal: Principal, key: str, value: Any) -> Any:
    """Check one setting and set it, not saved yet. Returns the value kept."""
    if not any(key == p or key.startswith(p) for p in SERVER_SETTABLE):
        raise _Refused("This setting can't be changed here.")
    if key in CHECKS:
        value = CHECKS[key](ctx, principal, value)
    target = _where(ctx, key)
    previous = target.get(key)
    target.set(key, value)
    try:
        ctx.config.section(key.split(".", 1)[0])
    except ConfigError as exc:
        target.set(key, previous)
        raise _Refused(str(exc)) from exc
    return value


@router.put("/settings", response_model=ServerSettingsSaved)
async def update_server_settings(
    payload: ServerSettingsRequest,
    request: Request,
    principal: CanChangeServerSettings,
    ctx: Server,
) -> dict[str, Any]:
    applied, rejected = {}, {}
    for key, value in payload.updates.items():
        try:
            applied[key] = _change(ctx, principal, key, value)
        except _Refused as exc:
            rejected[key] = str(exc)
    if applied:
        try:
            ctx.config.save()
        except OSError as exc:
            raise HTTPException(
                status_code=500, detail=f"Settings could not be written to disk: {exc}"
            ) from exc
        if "server.name" in applied:
            ctx.core.db.register_server(
                ctx.server_id,
                ctx.config.server.name,
                str(ctx.config.server_dir),
                ctx.config.server.type,
            )
            await _announce_change(ctx, f"Renamed the server to {ctx.name}")
        audit(ctx, request, "server_settings_update", detail=", ".join(applied))
    result: dict = {"ok": True, "applied": applied, "rejected": rejected}
    if "server.cpu_cores" in applied and ctx.server.running:
        # Applied to the running server at once, and read back from it.
        result["cpu_cores"] = await ctx.server.apply_cpu_cores()
    if "server.low_priority" in applied:
        ctx.server.apply_priority()  # at once on a running server
    return result


def _where(ctx: ServerContext, key: str) -> Config | ServerConfig:
    """Where a setting is saved. With one server, its crash, backup and mod
    settings stay the app-wide ones (unless it already has its own), so a
    config.yaml with a single server: block keeps its shape."""
    head = key.split(".", 1)[0]
    if len(ctx.core.servers) > 1 or head not in SERVER_OVERRIDES:
        return ctx.config
    own = ctx.config.root.server_entry(ctx.server_id).get(head) or {}
    return ctx.config if key.split(".", 1)[1].split(".")[0] in own else ctx.config.root


@router.put("/color", response_model=ColorSaved)
async def set_color(
    payload: ServerColorRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """Set this server's color: a palette color or the person's own hex."""
    color = colors.normalise(payload.color)
    ctx.core.db.set_server_color(ctx.server_id, color)
    audit(ctx, request, "server_color", detail=color)
    await _announce_change(ctx, f"Changed {ctx.name}'s color")
    return {"ok": True, "color": color}


@router.put("/group", response_model=ServerGroupSaved)
async def set_group(
    payload: ServerGroupRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """The heading this server is under on All servers. Empty: no group."""
    group = " ".join(payload.group.split())  # one line, single spaces
    ctx.core.db.set_server_group(ctx.server_id, group)
    audit(ctx, request, "server_group", detail=group or "none")
    await _announce_change(
        ctx, f"Moved {ctx.name} to a group" if group else f"Took {ctx.name} out of its group"
    )
    return {"ok": True, "group": group}


async def _announce_change(ctx: ServerContext, message: str) -> None:
    """Tells every open app to reload the server list (name, color)."""
    await ctx.bus.publish(
        Event(type="server_changed", message=message, data={"color": ctx.color, "name": ctx.name})
    )


@router.get("/memory", response_model=MemoryOverview)
async def get_memory(principal: CanViewSettings, ctx: Server) -> dict[str, Any]:
    """The memory slider: the PC's measured total and this server's limit."""
    return memory.overview(ctx)


@router.put("/memory", response_model=MemorySaved)
async def set_memory(
    payload: MemoryRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """Set the -Xmx limit, leaving every other launch flag as it is. Takes
    effect the next time the server starts."""
    mb = memory.check_limit(ctx, payload.memory_mb)
    previous = list(ctx.config.server.jvm_args)
    ctx.config.set("server.jvm_args", memory.with_limit(previous, mb))
    try:
        ctx.config.save()
    except OSError as exc:
        ctx.config.set("server.jvm_args", previous)
        raise HTTPException(
            status_code=500, detail=f"Settings could not be written to disk: {exc}"
        ) from exc
    audit(ctx, request, "memory_limit", detail=f"{mb} MB")
    return {"ok": True, **memory.overview(ctx)}
