"""Agent-wide routes: the server list (adding and removing servers), the
port suggestion, and the Windows startup test."""

from __future__ import annotations

import asyncio
import re
from functools import partial
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import colors
from ...config import PROJECT_ROOT, ConfigError
from ...core import AgentCore, ServerContext
from ...minecraft.state import ExitReason
from ...ports import read_properties_port
from ...security.auth import Principal
from ...security.paths import PathSafetyError, check_server_folder
from ...security.permissions import (
    SERVER_CONTROL,
    can_see_server,
    on_server,
)
from ..deps import CanManageServers, CanViewServer, CanViewSystem, Core, audit
from ..errors import DOMAIN_ERRORS
from ..models import Ok, Open, ServerRow

router = APIRouter()


class ServerAddRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    # The folder that already holds the Minecraft server. Checked by
    # agent.security.paths.check_server_folder before anything is saved.
    directory: str = Field(min_length=1, max_length=400)
    # The server jar inside that folder. Empty: fabric-server-launch.jar or
    # server.jar, whichever is there.
    jar: str = Field(default="", max_length=180)
    # What kind of server is in the folder. Empty: Fabric, as before
    # server types existed.
    type: str | None = Field(default=None, max_length=32)
    id: str | None = Field(default=None, max_length=64)
    # A palette id or "#RRGGBB". Empty: the next color no server uses.
    color: str | None = Field(default=None, max_length=16)


class ServerOrderRequest(BaseModel):
    ids: list[str] = Field(max_length=500, description="Server ids, first to last")


class ServerIdsRequest(BaseModel):
    ids: list[str] | None = Field(
        default=None, max_length=500, description="Only these servers; null: all of them"
    )


class AllServersResult(Open):
    id: str
    name: str
    result: str = Field(description="started, already, stopped, stopping or failed")
    detail: str | None = None


class AllServersAction(Open):
    servers: list[AllServersResult]


class ServerList(Open):
    servers: list[ServerRow]
    default: str | None = None


class ServerRemoved(Open):
    """A server taken off the list. Nothing on disk was touched."""

    ok: bool
    removed: str
    name: str
    directory: str


class ServerAdded(Open):
    """A server folder already on the PC, now on the list. Nothing in it changed."""

    ok: bool
    server: ServerRow
    warnings: list[str] = Field(
        [], description="Said in the agent's own words: no port set, a shared port"
    )


class PowerStatus(Open):
    supported: bool
    enabled: bool
    active: bool
    running: list[str] = []
    problem: str | None = None
    battery: dict[str, Any] | None = None
    lid: dict[str, Any] | None = None
    still_sleeps: list[str] = []


class StartupReport(Open):
    """Read from Windows and the agent's startup log; nothing is guessed."""

    supported: bool
    verdict: str
    registered: bool | None = None
    points_to_current_app: bool | None = None
    mechanism: str | None = None
    problems: list[str] = []


class PortUse(Open):
    protocol: str
    port: int
    server_id: str


class PortSuggestion(Open):
    port: int | None = Field(None, description="null when no free port was found")
    protocol: str
    used: list[PortUse]


# Tried in this order when the add-server form leaves the jar empty.
DEFAULT_JARS = ("fabric-server-launch.jar", "server.jar")


@router.get("/servers", response_model=ServerList)
async def servers(principal: CanViewServer, core: Core) -> dict[str, Any]:
    """Every registered server with its measured state, players and uptime."""
    rows = []
    for row in _ordered(core):
        if not can_see_server(principal, row["id"]):
            continue  # a helper limited to other servers
        row["current"] = row["default"]
        rows.append(row)
    return {
        "servers": rows,
        "default": core.config.default_server_id,
        "palette": colors.palette(),
        "next_color": colors.next_unused(ctx.color for ctx in core.servers.values()),
    }


def _ordered(core: AgentCore) -> list[dict]:
    """Every server's summary in the owner's order; servers never moved
    keep the order they were added in, after the moved ones."""
    rows = [ctx.summary() for ctx in core.servers.values()]
    return sorted(rows, key=lambda r: (r["position"] is None, r["position"] or 0))


@router.put("/servers/order", response_model=Ok)
async def set_order(
    payload: ServerOrderRequest, request: Request, principal: CanManageServers, core: Core
) -> dict[str, Any]:
    """The order of All servers, dragged by the owner. The same on every app."""
    ids = list(dict.fromkeys(payload.ids))
    unknown = [i for i in ids if i not in core.servers]
    if unknown:
        raise HTTPException(
            status_code=404, detail=f"No server called {unknown[0]!r} is on this PC."
        )
    # Servers the app didn't send (added meanwhile) go after, in their old order.
    rest = [r["id"] for r in _ordered(core) if r["id"] not in ids]
    core.db.set_server_order(ids + rest)
    audit(core, request, "server_order", detail=", ".join(ids)[:300])
    return {"ok": True}


def _controlled(principal: Principal, core: AgentCore, ids: list[str] | None) -> list:
    """The servers this account may start and stop, of the ones asked for
    (all of them when none are named), in the list's order."""
    chosen = [core.servers[r["id"]] for r in _ordered(core) if ids is None or r["id"] in ids]
    return [ctx for ctx in chosen if SERVER_CONTROL in on_server(principal, ctx.server_id)]


@router.post("/servers/start-all", response_model=AllServersAction)
async def start_all(
    payload: ServerIdsRequest, request: Request, principal: CanViewServer, core: Core
) -> dict[str, Any]:
    """Start every stopped server the account may start, one after another
    (each is only launched here; "Online" comes on the live feed later)."""
    results = []
    for ctx in _controlled(principal, core, payload.ids):
        row = {"id": ctx.server_id, "name": ctx.name}
        if ctx.server.running:
            results.append({**row, "result": "already"})
            continue
        try:
            await ctx.server.start(actor=principal.user)
        except DOMAIN_ERRORS as exc:
            audit(ctx, request, "server_start", result="failed", detail=str(exc))
            results.append({**row, "result": "failed", "detail": str(exc)})
            continue
        audit(ctx, request, "server_start", detail="start all")
        results.append({**row, "result": "started"})
    return {"servers": results}


@router.post("/servers/stop-all", response_model=AllServersAction)
async def stop_all(
    payload: ServerIdsRequest, request: Request, principal: CanViewServer, core: Core
) -> dict[str, Any]:
    """Stop every running server the account may stop, all at once, and
    wait for each to save and exit."""
    running = [
        ctx for ctx in _controlled(principal, core, payload.ids) if ctx.server.up_or_restarting
    ]

    async def stop(ctx: ServerContext) -> dict:
        row = {"id": ctx.server_id, "name": ctx.name}
        try:
            await ctx.server.stop(actor=principal.user, reason=ExitReason.USER_STOP)
        except DOMAIN_ERRORS as exc:
            audit(ctx, request, "server_stop", result="failed", detail=str(exc))
            return {**row, "result": "failed", "detail": str(exc)}
        audit(ctx, request, "server_stop", detail="stop all")
        stopped = ctx.server.state.value in ("OFFLINE", "CRASHED")
        return {**row, "result": "stopped" if stopped else "stopping"}

    return {"servers": list(await asyncio.gather(*(stop(ctx) for ctx in running)))}


def _new_id(name: str, taken: list[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "server"
    if not base[0].isalnum():
        base = f"server-{base}"
    candidate, number = base, 2
    lowered = {t.lower() for t in taken}
    while candidate in lowered or candidate in ("con", "prn", "aux", "nul"):
        candidate = f"{base}-{number}"
        number += 1
    return candidate


@router.post("/servers", response_model=ServerAdded)
async def add_server(
    payload: ServerAddRequest, request: Request, principal: CanManageServers, core: Core
) -> dict[str, Any]:
    """Register an existing Minecraft server folder. Nothing in the folder is
    changed and Minecraft is not started."""
    color = None
    if payload.color:
        color = colors.normalise(payload.color)
    from ... import servertypes
    from ...servertypes.install import find_args_file

    server_type = servertypes.get(payload.type)  # empty: Fabric, as before
    args_file = ""
    jar = payload.jar.strip()
    if server_type.launch == "args_file":
        # Forge and NeoForge start from the argument file their installer
        # wrote, not from a jar.
        jar = ""
    check = partial(
        check_server_folder,
        payload.directory,
        protected=[PROJECT_ROOT, core.config.data_dir],
        registered=[(ctx.name, ctx.config.server_dir) for ctx in core.servers.values()],
    )
    try:
        directory = check("")  # the folder first: nothing is looked for in one that's refused
        if server_type.launch != "args_file":
            if not jar:
                names = (server_type.jar, *DEFAULT_JARS) if server_type.jar else DEFAULT_JARS
                jar = next((j for j in names if (directory / j).is_file()), names[0])
            check(jar)
        if server_type.launch == "args_file":
            args_file = find_args_file(directory, server_type.id) or ""
            if not args_file:
                raise PathSafetyError(
                    f"{directory} has no {server_type.name} start file (libraries/.../"
                    "win_args.txt), so it doesn't look like a set-up "
                    f"{server_type.name} server. Run {server_type.name}'s installer there first."
                )
    except PathSafetyError as exc:
        audit(core, request, "server_add", target=payload.name, result="refused", detail=str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    server_id = payload.id.strip() if payload.id else _new_id(payload.name, core.config.server_ids)
    warnings = []
    port = read_properties_port(directory)
    if port is None:
        port = core.ports.suggest() or 25565
        warnings.append(
            "server.properties doesn't set a port yet, so Minecraft will use 25565 when it "
            f"first starts. Port {port} is free if you want to set server-port to it."
        )
    else:
        owner = core.ports.used().get(("tcp", port))
        if owner:
            warnings.append(
                f"server.properties uses port {port}, which the server "
                f"'{core.servers[owner].name}' also uses. Only one of them can run at a time "
                "until you change server-port in one of them."
            )
    entry = {
        "id": server_id,
        "name": payload.name.strip(),
        "directory": str(directory),
        "type": server_type.id,
        "jar": jar,
        "args_file": args_file,
        # The Java program is the agent's own setting, never the apps'.
        "java": core.config.server.java,
        "port": port,
    }
    try:
        ctx = await core.add_server(entry, user=principal.user)
    except ConfigError as exc:
        audit(core, request, "server_add", target=payload.name, result="failed", detail=str(exc))
        raise
    if color:
        core.db.set_server_color(ctx.server_id, color)
    return {"ok": True, "server": ctx.summary(), "warnings": warnings}


@router.delete("/servers/{server_id}", response_model=ServerRemoved)
async def remove_server(
    server_id: str, request: Request, principal: CanManageServers, core: Core
) -> dict[str, Any]:
    """Take a server off the list. Its folder, world and backups stay."""
    result = await core.remove_server(server_id, user=principal.user)
    return {"ok": True, **result}


@router.get("/ports/suggest", response_model=PortSuggestion)
async def suggest_port(
    principal: CanViewServer, core: Core, protocol: str = "tcp"
) -> dict[str, Any]:
    if protocol not in ("tcp", "udp"):
        raise HTTPException(status_code=400, detail="Pick tcp or udp.")
    port = core.ports.suggest(protocol)
    used = [
        {"protocol": proto, "port": number, "server_id": owner}
        for (proto, number), owner in sorted(core.ports.used().items())
    ]
    return {"port": port, "protocol": protocol, "used": used}


@router.get("/system/startup", response_model=StartupReport)
async def windows_startup_test(principal: CanViewSystem) -> dict[str, Any]:
    """Test Windows Startup.

    Reads the registered scheduled task back from Windows, compares it with
    this installation, checks for the old service and duplicate entries, and
    includes the agent's own record of its last startup. Read-only.
    """
    import asyncio

    try:
        from installer.autostart import report
    except ImportError as exc:
        raise HTTPException(
            status_code=500, detail=f"The startup inspector could not be loaded: {exc}"
        ) from exc
    return await asyncio.to_thread(report)


@router.get("/power", response_model=PowerStatus)
async def power(principal: CanViewSystem, core: Core) -> dict[str, Any]:
    """Whether the PC is being kept awake, and what can still make it sleep."""
    import asyncio

    return await asyncio.to_thread(core.keepawake.status)
