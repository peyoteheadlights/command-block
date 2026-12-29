"""Server status and control: start, stop, restart, console commands,
performance, health, worlds and TPS monitoring."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import downtime, joining
from ...core import ServerContext
from ...events import Event
from ...minecraft.commands import CommandError, ValidatedCommand, validate
from ...minecraft.java import memory_limit_mb
from ...minecraft.process import ServerError
from ...minecraft.state import ExitReason
from ...security.auth import Principal
from ..deps import (
    CanChangeServerSettings,
    CanControlServer,
    CanDiagnoseServer,
    CanSendCommands,
    CanViewServer,
    Server,
    audit,
)
from ..errors import audit_failure
from ..models import Job, Ok, Open

router = APIRouter()


class CommandRequest(BaseModel):
    command: str = Field(max_length=512)
    confirm: bool = False


class StopRequest(BaseModel):
    timeout: float | None = Field(default=None, ge=1, le=1800)
    force: bool = False


class TpsCommandRequest(BaseModel):
    command: str = Field(max_length=100, description='"auto", "off", or a Minecraft command')


class StartRequestAnswer(BaseModel):
    answer: Literal["start", "no"]


class ServerStatus(Open):
    """One server's state, as the Overview shows it."""

    server_id: str | None = None
    name: str | None = None
    state: str
    label: str | None = Field(None, description="what every app shows: a state.* word")
    can: list[str] = Field(default_factory=list, description="the buttons the agent takes now")
    state_verified: bool | None = None
    uptime: float | None = None
    minecraft_version: str | None = None
    server_type: str | None = None
    server_type_name: str | None = None
    players_online: int | None = None
    players_verified: bool | None = None
    players: list[Any] = []
    max_players: int | None = None
    metrics: dict[str, Any] | None = None
    job: Job | None = None
    # What changed since it started that it only reads at start ("mods",
    # "settings", "memory", "files", "addons", "join", "icon").
    restart_waiting: list[str] = []
    restart_when_empty: bool = False
    checking_jars: bool | None = None


class ServerAction(Open):
    """Start, stop and restart. ``result`` says how sure the agent is:
    REQUESTED, IN_PROGRESS or VERIFIED."""

    result: str
    detail: str | None = None
    state: str
    startup_confirmed: bool | None = None


class CrashBlockCleared(Open):
    ok: bool
    auto_restart_blocked: bool


class CommandCheck(Open):
    valid: bool = Field(description="Whether the command may be sent at all")
    error: str | None = Field(None, description="Why it can't be sent; null when it can")
    danger_reason: str | None = Field(
        None, description="Why it needs confirming first; null when it doesn't"
    )


class CommandSent(Open):
    result: str = Field(
        description="SENT: written to the console, not yet answered. BLOCKED: ban-ip went "
        "to Join protection instead"
    )
    detail: str
    command: str
    name: str = Field(description="The command's first word")
    dangerous: bool
    danger_reason: str | None = None


class World(Open):
    key: str
    label: str
    exists: bool
    size_bytes: int | None = None
    modified: float | None = None
    last_backup: dict[str, Any] | None = Field(None, description="name and created_at")


class WorldList(Open):
    worlds: list[World]


class Requested(Open):
    """Written to the server console; Minecraft gives no answer to check."""

    result: str = Field(description="REQUESTED")
    detail: str


class Snapshot(Open):
    """The values now. Each is null when it couldn't be measured."""

    ts: float
    cpu_percent: float | None = None
    process_cpu_percent: float | None = None
    ram_used_mb: float | None = None
    ram_total_mb: float | None = None
    ram_percent: float | None = None
    proc_ram_mb: float | None = Field(None, description="null while the server isn't running")
    disk_free_gb: float | None = None
    disk_unknown_reason: str | None = None
    net_sent_mb_s: float | None = None
    net_recv_mb_s: float | None = None
    tps: float | None = None
    mspt: float | None = None


class SeriesPoint(Open):
    """One time bucket's averages. A value nobody measured is null: a gap."""

    ts: float
    cpu_percent: float | None = None
    ram_used_mb: float | None = None
    ram_total_mb: float | None = None
    proc_ram_mb: float | None = None
    tps: float | None = None
    mspt: float | None = None
    players: float | None = None
    players_max: float | None = None


class Series(Open):
    points: list[SeriesPoint] = Field(description="Oldest first; empty buckets left out")
    hours: float
    bucket_seconds: float


class Storage(Open):
    worlds_gb: float
    backups_gb: float
    mods_gb: float
    logs_gb: float
    other_gb: float
    free_gb: float | None = None
    free_unknown_reason: str | None = None


class Performance(Open):
    current: Snapshot
    series: Series
    sample_interval: float
    memory_limit_mb: int | None = Field(None, description="The -Xmx setting; null when none")
    storage: Storage | None = Field(None, description="null when asked with storage=false")


class PerformanceCsv(Open):
    filename: str
    text: str = Field(description="The graphs' points as CSV, one row per point, oldest first")


class HealthCheck(Open):
    name: str
    status: str = Field(description="ok, warn or unknown (never counted as passing)")
    value: Any = None
    threshold: Any = None
    detail: str | None = None
    source: str | None = None


class ServerHealth(Open):
    overall: str = Field(description="ALL CHECKS VERIFIED, PARTIALLY VERIFIED or ATTENTION NEEDED")
    note: str = ""
    checks: list[HealthCheck]
    generated_at: float


class TpsStatus(Open):
    """How the server's speed (TPS) is read, for "Speed readings"."""

    mode: str = Field(description="auto, manual, disabled or unsupported")
    state: str = Field(description="idle, detecting, active, unavailable or disabled")
    command: str | None = None
    detection: str | None = None
    message: str | None = None
    tried: list[dict[str, Any]] = []
    last_reading_at: float | None = None
    server_state: str


class StartRequestOpen(Open):
    request: dict[str, Any] | None = Field(
        description="The open start request (server_id, who, asked_at, expires_at), or null"
    )


class StartRequestAnswered(Open):
    answer: str = Field(description="started or no")


class DiagnoseLine(Open):
    group: str = Field(
        description="What the line belongs to, e.g. 'Join from this PC as CommandBlock'"
    )
    what: str
    ok: bool | None = Field(
        description="True worked, False failed, null not checked (detail says why)"
    )
    detail: str | None


class DiagnoseChange(Open):
    key: str
    title: str = Field(description="What changes, e.g. 'Accept the Minecraft EULA'")
    why: str
    safe: bool = Field(description="False: a risky change, made only by Apply all")


class DiagnoseDone(Open):
    title: str
    safe: bool
    outcome: str = Field(
        description="kept, put_back (didn't help), no_help (nothing to put back), failed or denied"
    )
    detail: str


class DiagnoseKnown(Open):
    id: str
    say: str = Field(description="What Diagnose recognised, in plain words")
    link: str | None = Field(description="An https page about it; shown only, never opened")
    change: str | None = Field(description="The title of the change offered for it, if any")


class Diagnosis(Open):
    running: bool
    started_at: float | None
    finished_at: float | None
    by: str | None
    lines: list[DiagnoseLine]
    sign_in: bool = Field(
        default=False, description="A join wasn't tried: nobody signed in with Microsoft yet"
    )
    round: int = Field(default=1, description="1, then one more after each Apply")
    changes: list[DiagnoseChange] = Field(
        default_factory=list,
        description="Offered, waiting for POST /server/diagnose/changes (Safe ones first)",
    )
    done: list[DiagnoseDone] = Field(default_factory=list)
    mods: bool = Field(default=False, description="The join with all mods runs, every round")
    sign_in_mods: bool = Field(
        default=False,
        description="The join with all mods wasn't tried: nobody signed in to HeadlessMC yet",
    )
    known: list[DiagnoseKnown] = Field(
        default_factory=list, description="Known problems this round saw, one line each"
    )


class DiagnoseStarted(Open):
    job_id: str | None = Field(description="null when nothing started: see ask")
    ask: str | None = Field(
        default=None,
        description="Not started: the owner is playing and a join would kick them out. "
        "Ask this, then POST again with go_ahead",
    )
    ask_mods: str | None = Field(
        default=None,
        description="Not started: a mod server. Ask this, then POST again with mods true or false",
    )


@router.get("/status", response_model=ServerStatus)
async def status(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return ctx.status()


@router.get("/info", deprecated=True, response_model=None)
async def server_info(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    import platform

    import psutil

    status = ctx.server.status()
    storage = await ctx.metrics.storage()
    return {
        "server": status,
        "java": ctx.server.java_info.to_dict() if ctx.server.java_info else None,
        "java_compatibility": ctx.server.launch.java_compatibility(),
        "preflight": ctx.server.launch.preflight().to_dict(),
        "command": ctx.server.launch.build_command(),
        "storage": storage,
        "machine": {
            "os": f"{platform.system()} {platform.release()}",
            "hostname": platform.node(),
            "cpu": platform.processor() or "unknown",
            "cpu_cores": psutil.cpu_count(logical=True),
            "ram_total_gb": psutil.virtual_memory().total / 1024**3,
            "python": platform.python_version(),
        },
        "paths": {
            "server_directory": str(ctx.config.server_dir),
            "data_directory": str(ctx.config.data_dir),
            "mods_directory": str(ctx.config.mods_dir),
            "backup_directory": str(ctx.config.backup_dir),
            "log_directory": str(ctx.config.log_dir),
        },
    }


@router.post("/server/start", response_model=ServerAction)
async def server_start(
    request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    if ctx.jarscan.checks_before_start() and not ctx.server.running:
        _can_start(ctx)
        return _start_after_checks(ctx, request, "server_start", ctx.server.start(principal.user))
    with audit_failure(ctx, request, "server_start"):
        result = await ctx.server.start(actor=principal.user)
    audit(ctx, request, "server_start", detail=f"pid={result['pid']}")
    # The process was launched. That is not the same as the server being up:
    # "started successfully" is only reported once the startup line appears in
    # the console, which arrives as a server_started event.
    return {
        "result": "REQUESTED",
        "detail": "The Minecraft process was launched. Watch for the server_started event, "
        "or poll /api/status, to find out whether startup completes.",
        "pid": result["pid"],
        "command": result["command"],
        "state": ctx.server.state.value,
        "startup_confirmed": ctx.server.startup_confirmed,
    }


def _can_start(ctx: ServerContext) -> None:
    """What would stop a start, said now and not after the jar checks."""
    state = ctx.server.state.value
    if state in ("STARTING", "ONLINE", "STOPPING"):
        raise HTTPException(409, f"The server is already {state.lower()}; start ignored")
    if state == "RESTART_PENDING":
        raise HTTPException(
            409,
            "An automatic restart is already scheduled. "
            "Use Restart Now to start immediately, or Cancel to stay stopped.",
        )
    pre = ctx.server.launch.preflight()
    if not pre.ok:
        raise HTTPException(409, "; ".join(pre.problems))


def _start_after_checks(
    ctx: ServerContext, request: Request, action: str, starting: Coroutine[Any, Any, Any]
) -> dict:
    """The start waits for the jar checks before start, which can take
    minutes, so the answer comes now and the start goes on in the background.
    A start that then fails says so as a start_failed event."""
    if ctx.server.checking_jars or ctx.server.start_queued:
        starting.close()
        raise HTTPException(409, "The jars are being checked before a start already.")

    # Set now and kept until the start is over, so a second tap gets the
    # 409 above. checking_jars is only on while the checks really run.
    ctx.server.start_queued = True

    async def run() -> None:
        try:
            result = await starting
            called_off = result.get("called_off")
            if result.get("restarted") is False and not called_off:
                raise ServerError("it didn't come back up in time")
            audit(ctx, request, action, detail=result["error"] if called_off else None)
        except Exception as exc:
            audit(ctx, request, action, result="failed", detail=str(exc))
            await ctx.bus.publish(
                Event(type="start_failed", level="error", message=f"The server didn't start: {exc}")
            )
        finally:
            ctx.server.start_queued = False

    task = asyncio.create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)
    return {
        "result": "CHECKING",
        "detail": "The jars are checked first, then the server starts. Watch for the "
        "server_started or start_failed event.",
        "state": ctx.server.state.value,
        "startup_confirmed": False,
    }


_background: set[asyncio.Task] = set()


@router.post("/server/skip-check", response_model=Ok)
async def skip_check(request: Request, principal: CanControlServer, ctx: Server) -> dict[str, Any]:
    """Skip on "Checking jars...": the start goes on without waiting."""
    if not principal.is_owner:
        raise HTTPException(403, "Only the owner can skip the jar checks.")
    if not ctx.jarscan.skip():
        raise HTTPException(409, "No jar check is running before a start.")
    audit(ctx, request, "skip_jar_check")
    return {"ok": True}


@router.get("/start-request", response_model=StartRequestOpen)
async def start_request(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """A start request someone sent from Discord, while it's open."""
    found = ctx.core.start_requests.get(ctx.server_id)
    return {"request": found.to_dict() if found else None}


@router.post("/start-request", response_model=StartRequestAnswered)
async def answer_start_request(
    payload: StartRequestAnswer, request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    """Start (the same start as the Start button) or Say no."""
    answer = await ctx.core.start_requests.answer(ctx, payload.answer == "start", principal.user)
    audit(ctx, request, "start_request", detail=answer)
    return {"answer": answer}


@router.post("/server/stop", response_model=ServerAction)
async def server_stop(
    payload: StopRequest, request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    with audit_failure(ctx, request, "server_stop"):
        if payload.force:
            await ctx.server.kill(actor=principal.user)
            result = {"graceful": False, "forced": True}
        else:
            result = await ctx.server.stop(
                actor=principal.user, reason=ExitReason.USER_STOP, timeout=payload.timeout
            )
    audit(ctx, request, "server_stop", detail=str(result))
    stopped = ctx.server.state.value in ("OFFLINE", "CRASHED")
    return {
        "result": "VERIFIED" if stopped else "IN_PROGRESS",
        "detail": (
            "The process has exited and the agent observed it."
            if stopped
            else "The stop was requested but the process has not exited yet."
        ),
        **result,
        "state": ctx.server.state.value,
    }


@router.post("/server/restart", response_model=ServerAction)
async def server_restart(
    request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    if ctx.jarscan.checks_before_start():
        return _start_after_checks(
            ctx, request, "server_restart", ctx.server.restart(actor=principal.user)
        )
    with audit_failure(ctx, request, "server_restart"):
        result = await ctx.server.restart(actor=principal.user)
    audit(ctx, request, "server_restart")
    online = ctx.server.startup_confirmed and ctx.server.state.value == "ONLINE"
    return {
        "result": "VERIFIED" if online else "IN_PROGRESS",
        "detail": (
            "The server stopped and completed startup again."
            if online
            else "The restart was requested. Startup has not been confirmed yet; watch for "
            "the server_started event."
        ),
        **result,
        "state": ctx.server.state.value,
        "startup_confirmed": ctx.server.startup_confirmed,
    }


class DiagnoseForm(BaseModel):
    # The owner said yes to "a join kicks you out for about a minute".
    go_ahead: bool = False
    # The join with all mods: yes or no. Not given on a mod server: ask_mods.
    mods: bool | None = None


@router.post("/server/diagnose", response_model=DiagnoseStarted)
async def server_diagnose(
    request: Request, principal: CanDiagnoseServer, ctx: Server, form: DiagnoseForm | None = None
) -> dict[str, Any]:
    """Diagnose server: a test player joins and every step is listed. A
    stopped server is started. Follow it with GET /server/diagnose. When the
    owner is playing and a join uses their account, nothing starts and
    ``ask`` says so; POST again with go_ahead. On a mod server ``ask_mods``
    asks about the join with all mods first; POST again with mods."""
    from ... import diagnose, fullmods

    if (ctx.diagnosis or {}).get("running"):
        raise HTTPException(status_code=409, detail="Diagnose server is already running.")
    playing = diagnose.owner_playing(ctx)
    if playing and not (form and form.go_ahead):
        return {
            "job_id": None,
            "ask": f"You're playing on {ctx.name} as {playing}. The test joins with your "
            "account, so it kicks you out for about a minute. Go ahead?",
        }
    if (form is None or form.mods is None) and fullmods.wanted(ctx):
        return {"job_id": None, "ask_mods": fullmods.ASK}
    # running from now: a second click is refused
    job = diagnose.start(ctx, principal.user, mods=bool(form and form.mods))
    audit(ctx, request, "server_diagnose")
    return {"job_id": job.id}


class DiagnoseChangesForm(BaseModel):
    # "all", "safe", or "none" (Deny all).
    pick: Literal["all", "safe", "none"]


@router.post("/server/diagnose/changes", response_model=DiagnoseStarted)
async def server_diagnose_changes(
    form: DiagnoseChangesForm, request: Request, principal: CanDiagnoseServer, ctx: Server
) -> dict[str, Any]:
    """Apply all, Apply safe or Deny all on the changes the last Diagnose
    offered. Applying makes them (one backup, one Undo), then the joins run
    again and a change that didn't help is put back. Follow it with GET
    /server/diagnose. Risky changes: owner only."""
    from ... import diagnose, diagnosefix

    result = ctx.diagnosis or {}
    if result.get("running"):
        raise HTTPException(status_code=409, detail="Diagnose server is still running.")
    if not result.get("changes"):
        raise HTTPException(status_code=409, detail="There are no changes waiting.")
    risky = any(not change["safe"] for change in result["changes"])
    if form.pick == "all" and risky and not principal.is_owner:
        raise HTTPException(
            status_code=403, detail="Only the owner can make risky changes. Apply safe instead."
        )
    audit(ctx, request, "server_diagnose_changes", detail=form.pick)
    if form.pick == "none":
        diagnosefix.deny(result)
        return {"job_id": None}
    fixes = diagnosefix.picked(ctx, result, form.pick)
    job = diagnose.start(ctx, principal.user, before=result, fixes=fixes)
    return {"job_id": job.id}


@router.get("/server/diagnose", response_model=Diagnosis | None)
async def server_diagnosis(principal: CanDiagnoseServer, ctx: Server) -> dict[str, Any] | None:
    """The last Diagnose server result, or the one running (its lines so far)."""
    return ctx.diagnosis


@router.post("/server/restart-now", response_model=ServerAction)
async def restart_now(request: Request, principal: CanControlServer, ctx: Server) -> dict[str, Any]:
    """Skip the automatic-restart countdown and start immediately."""
    with audit_failure(ctx, request, "restart_now", result="refused"):
        await ctx.server.restarts.restart_now(actor=principal.user)
    audit(ctx, request, "restart_now")
    return {
        "result": "REQUESTED",
        "state": ctx.server.state.value,
        "detail": "The server is starting. It is online once startup completes.",
    }


@router.post("/server/cancel-restart", response_model=ServerAction)
async def cancel_restart(
    request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    """Stop the automatic-restart countdown. The server stays stopped."""
    with audit_failure(ctx, request, "cancel_restart", result="refused"):
        await ctx.server.restarts.cancel_pending_restart(actor=principal.user)
    audit(ctx, request, "cancel_restart")
    return {
        "result": "VERIFIED",
        "state": ctx.server.state.value,
        "detail": "Automatic restart cancelled. The server will stay stopped.",
    }


@router.post("/server/clear-crash-block", response_model=CrashBlockCleared)
async def clear_crash_block(
    request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    ctx.server.restarts.clear_crash_block()
    audit(ctx, request, "clear_crash_block")
    return {"ok": True, "auto_restart_blocked": ctx.server.auto_restart_blocked}


@router.post("/server/restart-when-empty", response_model=ServerAction)
async def restart_when_empty(
    request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    """Restart at the next moment nobody is playing, so the changes waiting
    for a restart are used without kicking anyone (agent/downtime.py)."""
    with audit_failure(ctx, request, "restart_when_empty", result="refused"):
        await downtime.restart_when_empty(ctx, principal.user)
    audit(ctx, request, "restart_when_empty")
    return {
        "result": "REQUESTED",
        "state": ctx.server.state.value,
        "detail": "The server restarts as soon as nobody is playing.",
    }


@router.post("/server/cancel-restart-when-empty", response_model=ServerAction)
async def cancel_restart_when_empty(
    request: Request, principal: CanControlServer, ctx: Server
) -> dict[str, Any]:
    await downtime.cancel_restart_when_empty(ctx, principal.user)
    audit(ctx, request, "cancel_restart_when_empty")
    return {
        "result": "VERIFIED",
        "state": ctx.server.state.value,
        "detail": "It won't restart by itself. The changes are used at the next start.",
    }


@router.post("/server/command", response_model=CommandSent)
async def server_command(
    payload: CommandRequest, request: Request, principal: CanSendCommands, ctx: Server
) -> dict[str, Any]:
    validated = validate(payload.command, confirm=payload.confirm)
    if validated.name in ("ban-ip", "pardon-ip") and ctx.core.guard.fallback(ctx):
        return await _guard_ban(ctx, request, principal, validated)
    await ctx.server.send_command(validated.raw)
    audit(ctx, request, "console_command", target=validated.name, detail=validated.raw)
    return {
        "result": "SENT",
        "detail": "The command was written to the Minecraft console. Read the console "
        "output to see what the server did with it.",
        **validated.to_dict(),
    }


async def _guard_ban(
    ctx: ServerContext, request: Request, principal: Principal, validated: ValidatedCommand
) -> dict:
    """Behind Join protection without the proxy add-on the server sees every
    player as this PC, so "ban-ip" would shut everyone out. The guard
    blocks the player's real address instead."""
    words = validated.raw.split()
    target = words[1] if len(words) > 1 else ""
    hub = ctx.core.guard
    try:
        address: str | None = joining.address_key(target)
    except ValueError:
        address = hub.address_of(ctx, target)
    if not address:
        raise HTTPException(
            status_code=400,
            detail=f"Join protection hasn't seen {target or 'that player'} join, so it doesn't "
            "know their address. Use their address instead.",
        )
    if validated.name == "ban-ip":
        hub.block(ctx, address, principal.user)
        detail = f"Join protection now blocks {address} (the server only sees this PC)."
    else:
        hub.unblock(ctx, address, principal.user)
        detail = f"Join protection no longer blocks {address}."
    audit(ctx, request, "console_command", target=validated.name, detail=validated.raw)
    return {"result": "BLOCKED", "detail": detail, **validated.to_dict()}


@router.get("/server/command/check", response_model=CommandCheck)
async def check_command(command: str, principal: CanSendCommands) -> dict[str, Any]:
    """Ask whether a command needs confirmation, before sending it."""
    from ...minecraft.commands import describe_danger

    try:
        validate(command, confirm=True)
        valid, error = True, None
    except CommandError as exc:
        valid, error = False, str(exc)
    return {"valid": valid, "error": error, "danger_reason": describe_danger(command)}


@router.get("/performance", response_model=Performance)
async def performance(
    principal: CanViewServer, ctx: Server, hours: float = 6, storage: bool = True
) -> dict[str, Any]:
    # storage=false skips the disk-use breakdown, which walks the whole
    # server folder; the Overview's hover summaries don't need it.
    hours = max(0.1, min(hours, 168))
    return {
        "current": ctx.metrics.snapshot(),
        "history": ctx.metrics.history(hours=hours),
        "series": ctx.metrics.series(hours=hours),
        "sample_interval": ctx.config.monitor.sample_interval,
        "memory_limit_mb": memory_limit_mb(ctx.config.server.jvm_args),
        "thresholds": ctx.config.thresholds.to_dict(),
        "storage": await ctx.metrics.storage() if storage else None,
    }


CSV_COLUMNS = (
    ("time", "ts"),
    ("pc_cpu_percent", "cpu_percent"),
    ("pc_memory_mb", "ram_used_mb"),
    ("server_memory_mb", "proc_ram_mb"),
    ("tps", "tps"),
    ("mspt", "mspt"),
    ("players", "players"),
)


@router.get("/performance/csv", response_model=PerformanceCsv)
async def performance_csv(
    principal: CanViewServer, ctx: Server, hours: float = 6
) -> dict[str, Any]:
    """The graphs' points as a CSV file's text, for a spreadsheet. A value
    nobody measured is an empty cell, never 0."""
    import csv
    import io
    from datetime import datetime

    hours = max(0.1, min(hours, 168))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(name for name, _ in CSV_COLUMNS)
    for point in ctx.metrics.series(hours=hours)["points"]:
        row = [datetime.fromtimestamp(point["ts"]).isoformat(timespec="seconds")]
        for _, key in CSV_COLUMNS[1:]:
            value = point.get(key)
            row.append("" if value is None else f"{value:.1f}")
        writer.writerow(row)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    safe = "".join(c if c.isalnum() else "-" for c in ctx.name).strip("-") or "server"
    return {"filename": f"{safe}-performance-{stamp}.csv", "text": out.getvalue()}


@router.get("/health/server", response_model=ServerHealth)
async def server_health(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    # online_count() returns None when the player list has not been
    # established, and the health page renders that as unknown.
    # The checks include `tailscale status` and a TCP connect, so they run
    # in a worker thread.
    return await asyncio.to_thread(ctx.metrics.health, player_count=ctx.players.online_count())


@router.get("/worlds", response_model=WorldList)
async def worlds(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return {"worlds": await asyncio.to_thread(ctx.backups.world_summary)}


@router.post("/worlds/save", response_model=Requested)
async def save_worlds(request: Request, principal: CanControlServer, ctx: Server) -> dict[str, Any]:
    await ctx.server.send_command("save-all flush")
    audit(ctx, request, "world_save")
    return {
        "result": "REQUESTED",
        "detail": "save-all flush was written to the server console. Minecraft does not "
        "acknowledge it in a way the agent can verify.",
    }


@router.get("/tps", response_model=TpsStatus)
async def tps_status(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return ctx.tps.status()


@router.post("/tps/detect", response_model=TpsStatus)
async def tps_detect(request: Request, principal: CanControlServer, ctx: Server) -> dict[str, Any]:
    try:
        result = await ctx.tps.redetect()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit(ctx, request, "tps_redetect")
    return result


@router.put("/tps", response_model=TpsStatus)
async def tps_set_command(
    payload: TpsCommandRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    try:
        result = await ctx.tps.set_command(payload.command)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(ctx, request, "tps_command_set", detail=payload.command or "off")
    return result
