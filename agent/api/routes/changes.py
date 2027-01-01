"""Undo and Redo: each server's two stacks of changes (agent/changes.py)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ...core import ServerContext
from ...worldundo import played_seconds
from ..deps import CanRestoreBackups, CanViewServer, Server, audit
from ..errors import audit_failure
from ..models import Open, SafetyBackup

router = APIRouter()


class UndoRequest(BaseModel):
    start_after: bool = False
    # The change the person was shown; refused if it is no longer the newest.
    change_id: int | None = None


class Change(Open):
    id: int
    title: str
    user: str | None = None
    made_at: float
    undone_at: float | None = Field(None, description="Set on the redo stack")
    scope: list[str] | None = Field(
        None, description="What Undo or Redo puts back; null for everything the backup holds"
    )
    backup_id: int
    backup: str
    backup_at: float = Field(description="When the backup that would be put back was made")
    played_seconds: float | None = Field(
        None,
        description="How long people played since that backup; null when no sessions were recorded",
    )


class Changes(Open):
    undo: list[Change] = Field(description="Newest first: Undo reverses the first one")
    redo: list[Change] = Field(description="Undone last first: Redo puts back the first one")
    server_running: bool
    blocked_by: str | None = None


class ChangeMoved(Open):
    ok: bool
    change: Change
    restored: str
    safety_backup: SafetyBackup | None = None
    job_id: str | None = None


def _with_play(ctx: ServerContext, entries: list[dict], now: float) -> list[dict]:
    """What putting each one back would lose: the play since its backup."""
    return [{**e, "played_seconds": played_seconds(ctx, e["backup_at"], now)} for e in entries]


@router.get("/changes", response_model=Changes)
async def list_changes(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    now = time.time()
    changes = ctx.backups.changes
    return {
        "undo": _with_play(ctx, await asyncio.to_thread(changes.undo_stack), now),
        "redo": _with_play(ctx, await asyncio.to_thread(changes.redo_stack), now),
        "server_running": ctx.server.running,
        "blocked_by": ctx.server.held_by,
    }


@router.post("/changes/undo", response_model=ChangeMoved)
async def undo_change(
    payload: UndoRequest, request: Request, principal: CanRestoreBackups, ctx: Server
) -> dict[str, Any]:
    """Reverse the newest change. Pressing it again reverses the one before."""
    with audit_failure(ctx, request, "change_undo"):
        result = await ctx.backups.changes.undo(
            principal.user, start_after=payload.start_after, change_id=payload.change_id
        )
    audit(ctx, request, "change_undo", target=result["change"]["title"])
    return {"ok": True, **result}


@router.post("/changes/redo", response_model=ChangeMoved)
async def redo_change(
    payload: UndoRequest, request: Request, principal: CanRestoreBackups, ctx: Server
) -> dict[str, Any]:
    """Put back the change undone last."""
    with audit_failure(ctx, request, "change_redo"):
        result = await ctx.backups.changes.redo(
            principal.user, start_after=payload.start_after, change_id=payload.change_id
        )
    audit(ctx, request, "change_redo", target=result["change"]["title"])
    return {"ok": True, **result}
