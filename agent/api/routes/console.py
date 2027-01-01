"""The console buffer, the event history and crash records."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ... import oldlogs
from ...core import ServerContext
from ...events import OWNER_ONLY_EVENTS
from ...minecraft.analyzer import fix_for
from ...minecraft.ask import command_list
from ...minecraft.commands import CommandError, describe_danger, validate
from ..deps import CanReadConsole, CanSendCommands, Server, audit
from ..errors import respond_as
from ..models import Ok, Open

router = APIRouter()


class CommandButton(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    command: str = Field(min_length=1, max_length=512)


class CommandButtonsRequest(BaseModel):
    buttons: list[CommandButton] = Field(max_length=12)


class ConsoleCommands(Open):
    commands: list[dict[str, str]] = Field(description="name and usage, as the server's help says")


class LogFile(Open):
    name: str
    size: int
    changed: float


class LogFiles(Open):
    files: list[LogFile]


class LogFileText(Open):
    name: str
    lines: list[str]
    cut: bool = Field(description="The file goes on after these lines")


class ConsoleLine(Open):
    seq: int = Field(description="Counts up per line; starts at 1 again when the agent restarts")
    ts: float
    raw: str = Field(description="The line exactly as the server printed it")
    level: str = Field(description="INFO, WARN, ERROR, DEBUG, FATAL or TRACE")
    thread: str = Field(description="The thread the line names; empty when it names none")
    message: str
    source: str = Field(description="stdout, agent, or command for a command sent from here")


class ConsoleLog(Open):
    lines: list[ConsoleLine]
    buffered: int = Field(description="How many lines the agent holds now")
    buffer_limit: int = Field(description="The most lines it keeps")


class EventRow(Open):
    id: int
    server_id: str = Field(description="The server, or _agent for the agent's own events")
    ts: float
    type: str
    level: str = Field(description="info, success, warn or error")
    message: str
    data: str | None = Field(None, description="JSON text, not an object; null when none")


class EventList(Open):
    events: list[EventRow] = Field(description="Newest first")


class Crash(Open):
    id: int
    server_id: str
    ts: float
    exit_code: int | None = Field(None, description="null when it isn't known")
    category: str | None = None
    confidence: str | None = Field(None, description="confirmed, likely, possible or unknown")
    summary: str | None = None
    evidence: list[str] = Field(description="The log lines the cause was read from")
    report_path: str | None = None
    log_path: str | None = None
    context: dict[str, Any] = Field(description="What was known when it crashed")
    fix: dict[str, Any] | None = Field(
        None, description="The fix, only for a confirmed or likely cause (analyzer.fix_for)"
    )
    restarted: int = Field(description="1 once it was started again after the crash")


class CrashList(Open):
    crashes: list[Crash] = Field(description="Newest first")


class CrashDetail(Crash):
    log_tail: list[str] | None = Field(
        None, description="The saved log's last lines; null when the file is gone"
    )


class CommandButtonRow(Open):
    name: str
    command: str
    danger_reason: str | None = Field(None, description="set: ask before sending it")


class CommandButtons(Open):
    buttons: list[CommandButtonRow]
    max: int


MAX_BUTTONS = 12


@router.get("/logs", response_model=ConsoleLog)
async def logs(
    principal: CanReadConsole,
    ctx: Server,
    lines: int = 100,
    since: int = 0,
    search: str = "",
    level: str = "",
) -> dict[str, Any]:
    lines = max(1, min(int(lines), 500))
    if search:
        found = ctx.server.console.search(search, limit=lines, level=level or None)
    elif since:
        found = ctx.server.console.since(since, limit=lines)
    elif level:
        found = ctx.server.console.by_level(level, limit=lines)
    else:
        found = ctx.server.console.tail(lines)
    return {
        "lines": [line.to_dict() for line in found],
        "buffered": len(ctx.server.console),
        "buffer_limit": ctx.server.console.maxlen,
    }


@router.get("/logs/download", deprecated=True, response_class=PlainTextResponse)
async def download_logs(principal: CanReadConsole, ctx: Server) -> PlainTextResponse:
    body = "\n".join(ctx.server.console.all_raw())
    filename = f"console-{time.strftime('%Y%m%d-%H%M%S')}.log"
    return PlainTextResponse(
        body, headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/logs/files", response_model=LogFiles)
async def log_files(principal: CanReadConsole, ctx: Server) -> dict[str, Any]:
    """Minecraft's own log files in the server's logs folder, newest first."""
    return {"files": oldlogs.listing(ctx)}


@router.get("/logs/files/{name}", response_model=LogFileText)
async def log_file(name: str, principal: CanReadConsole, ctx: Server) -> dict[str, Any]:
    """One of them, read-only (a .log.gz is unzipped here)."""
    import asyncio

    with respond_as(404):
        return await asyncio.to_thread(oldlogs.read, ctx, name)


@router.get("/console/commands", response_model=ConsoleCommands)
async def console_commands(principal: CanSendCommands, ctx: Server) -> dict[str, Any]:
    """The commands the running server says it has (its help), for the
    console's autocomplete. Empty while it's stopped."""
    return {"commands": await command_list(ctx)}


@router.post("/logs/clear", response_model=Ok)
async def clear_console(
    request: Request, principal: CanSendCommands, ctx: Server
) -> dict[str, Any]:
    """Clears the agent's in-memory view only. Minecraft's own log files are untouched."""
    ctx.server.console.clear()
    audit(ctx, request, "console_clear")
    return {"ok": True}


@router.get("/events", response_model=EventList)
async def events(principal: CanReadConsole, ctx: Server, limit: int = 100) -> dict[str, Any]:
    limit = max(1, min(int(limit), 500))
    await ctx.core.events.flush()
    rows = ctx.db.recent_events(ctx.server.server_id, limit)
    if not principal.is_owner:
        rows = [row for row in rows if row.get("type") not in OWNER_ONLY_EVENTS]
    return {"events": rows}


@router.get("/crashes", response_model=CrashList)
async def crashes(principal: CanReadConsole, ctx: Server, limit: int = 50) -> dict[str, Any]:
    rows = ctx.crashes.list_crashes(max(1, min(limit, 200)))
    mods = await asyncio.to_thread(ctx.mods.list_installed, use_cache=True)
    for row in rows:
        suspects = (row["context"].get("analysis") or {}).get("suspect_mods") or []
        row["fix"] = fix_for(row.get("category"), row.get("confidence"), suspects, mods)
    return {"crashes": rows}


@router.get("/crashes/{crash_id}", response_model=CrashDetail)
async def crash_detail(crash_id: int, principal: CanReadConsole, ctx: Server) -> dict[str, Any]:
    row = ctx.crashes.get_crash(crash_id)
    if not row:
        raise HTTPException(status_code=404, detail="That crash isn't on the list any more.")
    return row


# ---------------------------------------------------------------- command buttons
def _buttons(ctx: ServerContext) -> dict:
    rows = ctx.core.db.command_buttons(ctx.server_id)
    for row in rows:
        # The apps ask before a dangerous one, as when it's typed.
        row["danger_reason"] = describe_danger(row["command"])
    return {"buttons": rows, "max": MAX_BUTTONS}


@router.get("/command-buttons", response_model=CommandButtons)
async def command_buttons(principal: CanReadConsole, ctx: Server) -> dict[str, Any]:
    """The Console page's named buttons. A press sends the command through
    POST /server/command, with the same checks as a typed one."""
    return _buttons(ctx)


@router.put("/command-buttons", response_model=CommandButtons)
async def save_command_buttons(
    payload: CommandButtonsRequest, request: Request, principal: CanSendCommands, ctx: Server
) -> dict[str, Any]:
    """Replace this server's buttons (up to 12), each checked like a typed
    command before it is saved."""
    if len(payload.buttons) > MAX_BUTTONS:
        raise HTTPException(status_code=400, detail=f"A server can have {MAX_BUTTONS} buttons.")
    rows = []
    for button in payload.buttons:
        name = button.name.strip()
        if not name or not name.isprintable():
            raise HTTPException(status_code=400, detail="Give each button a name.")
        try:
            command = validate(button.command, confirm=True).raw
        except CommandError as exc:
            raise HTTPException(status_code=400, detail=f"{name}: {exc}") from exc
        rows.append((name, command))
    ctx.core.db.set_command_buttons(ctx.server_id, rows)
    audit(ctx, request, "command_buttons", detail=f"{len(rows)} buttons")
    return _buttons(ctx)
