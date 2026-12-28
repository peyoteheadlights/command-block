"""Clean-up: what a server folder no longer needs (agent/cleanup.py).
Moving things to the clean-up bin, Undo and emptying the bin need the right
to delete backups, the closest right to "delete what the server made"."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import cleanup
from ..deps import CanDeleteBackups, CanViewServer, Server
from ..errors import audit_failure
from ..models import Open

router = APIRouter()


class CleanupRequest(BaseModel):
    paths: list[str] = Field(max_length=500)


class CleanupBatchRequest(BaseModel):
    batch: str | None = Field(default=None, max_length=40)


class CleanupList(Open):
    """What the clean-up offers, and what's in its bin."""

    items: list[dict[str, Any]] = Field(
        description="path, kind (old_log, crash_report, set_aside, unused_dimension), "
        "size_bytes, modified"
    )
    total_bytes: int
    dimensions_checked: bool = Field(
        description="False when unused dimensions couldn't be told (a mod couldn't be read)"
    )
    free_bytes: int
    bin: list[dict[str, Any]] = Field(
        description="batch, created_at, items, size_bytes, empties_at"
    )


class CleanupDone(Open):
    ok: bool
    batch: str | None = Field(None, description="The batch Undo puts back; null when nothing moved")
    moved: list[str]
    skipped: list[dict[str, Any]]
    size_bytes: int
    bin_days: int


class CleanupUndone(Open):
    ok: bool
    put_back: list[str]
    left_in_bin: list[str]


class CleanupEmptied(Open):
    ok: bool
    emptied: int
    freed_bytes: int


@router.get("/cleanup", response_model=CleanupList)
async def cleanup_list(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """What could go, with sizes. Measured now in a worker thread."""
    return await asyncio.to_thread(cleanup.scan, ctx)


@router.post("/cleanup", response_model=CleanupDone)
async def cleanup_remove(
    payload: CleanupRequest, request: Request, principal: CanDeleteBackups, ctx: Server
) -> dict[str, Any]:
    """Move the picked items into the clean-up bin, as one batch Undo puts back."""
    with audit_failure(ctx, request, "cleanup"):
        result = await asyncio.to_thread(cleanup.remove, ctx, payload.paths, principal.user)
    request.state.audited = True
    return {"ok": True, **result}


@router.post("/cleanup/undo", response_model=CleanupUndone)
async def cleanup_undo(
    payload: CleanupBatchRequest, request: Request, principal: CanDeleteBackups, ctx: Server
) -> dict[str, Any]:
    with audit_failure(ctx, request, "cleanup_undo"):
        result = await asyncio.to_thread(cleanup.undo, ctx, payload.batch or "", principal.user)
    request.state.audited = True
    return {"ok": True, **result}


@router.post("/cleanup/empty", response_model=CleanupEmptied)
async def cleanup_empty(
    payload: CleanupBatchRequest, request: Request, principal: CanDeleteBackups, ctx: Server
) -> dict[str, Any]:
    """Empty one batch (or the whole bin, with no batch) for good."""
    with audit_failure(ctx, request, "cleanup_empty"):
        result = await asyncio.to_thread(cleanup.empty, ctx, payload.batch, principal.user)
    request.state.audited = True
    return {"ok": True, **result}
