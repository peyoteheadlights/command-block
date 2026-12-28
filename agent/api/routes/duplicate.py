"""Duplicating a server."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import duplicate as duplicate_module
from ..deps import CanManageServers, Server, audit
from ..models import DuplicateStarted, Open

router = APIRouter()


class DuplicateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    directory: str = Field(min_length=1, max_length=400)
    world: Literal["copy", "fresh"]
    # Make the copy a Test server.
    test: bool = False
    # Open an old season: the world comes from this season backup.
    # A backup to make the new server from (Restore as a new server).
    from_backup: int | None = None


class DuplicateOptions(Open):
    name: str
    directory: str
    running: bool
    crossplay: bool
    world_folders: list[str] = []


@router.get("/duplicate", response_model=DuplicateOptions)
async def duplicate_options(principal: CanManageServers, ctx: Server) -> dict[str, Any]:
    """A suggested name and folder for a copy of this server."""
    return duplicate_module.suggestion(ctx.core, ctx)


@router.post("/duplicate", response_model=DuplicateStarted)
async def duplicate_server(
    payload: DuplicateRequest, request: Request, principal: CanManageServers, ctx: Server
) -> dict[str, Any]:
    """Start copying this server into a new one. Runs as a job; the new
    server appears on the list when the copy has been checked."""
    job = await duplicate_module.start_duplicate(
        ctx.core,
        ctx,
        name=payload.name,
        directory=payload.directory,
        world=payload.world,
        user=principal.user,
        test=payload.test,
        from_backup=payload.from_backup,
    )
    audit(ctx, request, "server_duplicate", target=payload.name, detail=payload.world)
    return {"ok": True, "job": job.to_dict()}
