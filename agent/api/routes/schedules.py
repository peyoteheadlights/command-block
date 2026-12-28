"""Scheduled tasks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ...core import ServerContext
from ...scheduler.scheduler import steps_of
from ...security.auth import Principal
from ...security.permissions import (
    CHAT_SEND,
    CONSOLE_SEND,
    check,
)
from ..deps import CanManageSchedules, CanViewServer, Server, audit
from ..errors import respond_as
from ..models import Ok, Open

router = APIRouter()


class ScheduleRequest(BaseModel):
    name: str = Field(max_length=80)
    task: str = Field(max_length=32)
    kind: str = Field(max_length=16)
    expr: str = Field(max_length=32)
    payload: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class Schedule(Open):
    id: int
    name: str
    task: str
    kind: str = Field(description="daily, weekly, interval, cron, once or event")
    expr: str
    payload: dict[str, Any] = {}
    enabled: bool
    last_run: float | None = None
    next_run: float | None = None
    last_result: str | None = None


class ScheduleList(Open):
    schedules: list[Schedule]
    tasks: list[str] = Field(description="What a schedule can run")


class ScheduleSaved(Open):
    ok: bool
    schedule: Schedule


class ScheduleRan(Open):
    ok: bool
    result: str = Field(description="What the task said, in its own words")


def may_save(principal: Principal, ctx: ServerContext, payload: ScheduleRequest) -> None:
    """A schedule that types in the console or chat needs that permission
    too, so a schedule is never a way around it."""
    for task, _step in steps_of(payload.task, payload.payload):
        if task == "command":
            check(principal, CONSOLE_SEND, ctx.server_id)
        elif task == "message":
            check(principal, CHAT_SEND, ctx.server_id)


@router.get("/schedules", response_model=ScheduleList)
async def list_schedules(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return {"schedules": ctx.scheduler.list_schedules(), "tasks": list(ctx.scheduler.handlers)}


@router.post("/schedules", response_model=ScheduleSaved)
async def create_schedule(
    payload: ScheduleRequest, request: Request, principal: CanManageSchedules, ctx: Server
) -> dict[str, Any]:
    may_save(principal, ctx, payload)
    row = ctx.scheduler.add(
        payload.name, payload.task, payload.kind, payload.expr, payload.payload, payload.enabled
    )
    audit(ctx, request, "schedule_create", target=payload.name)
    return {"ok": True, "schedule": row}


@router.put("/schedules/{schedule_id}", response_model=ScheduleSaved)
async def update_schedule(
    schedule_id: int,
    payload: ScheduleRequest,
    request: Request,
    principal: CanManageSchedules,
    ctx: Server,
) -> dict[str, Any]:
    may_save(principal, ctx, payload)
    row = ctx.scheduler.update(
        schedule_id,
        name=payload.name,
        task=payload.task,
        kind=payload.kind,
        expr=payload.expr,
        payload=payload.payload,
        enabled=payload.enabled,
    )
    audit(ctx, request, "schedule_update", target=str(schedule_id))
    return {"ok": True, "schedule": row}


@router.delete("/schedules/{schedule_id}", response_model=Ok)
async def delete_schedule(
    schedule_id: int, request: Request, principal: CanManageSchedules, ctx: Server
) -> dict[str, Any]:
    with respond_as(404):
        ctx.scheduler.delete(schedule_id)
    audit(ctx, request, "schedule_delete", target=str(schedule_id))
    return {"ok": True}


@router.post("/schedules/{schedule_id}/run", response_model=ScheduleRan)
async def run_schedule(
    schedule_id: int, request: Request, principal: CanManageSchedules, ctx: Server
) -> dict[str, Any]:
    with respond_as(404):
        row = ctx.scheduler.get(schedule_id)
        result = await ctx.scheduler.run_task(row)
    audit(ctx, request, "schedule_run_now", target=row["name"])
    return {"ok": True, "result": result}
