"""Far view on the Mods page (agent/farview.py): Off / Distant Horizons /
Voxy, "generate unvisited land", "Load the world ahead" and "Rebuild far
view"."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import farview
from ...security.permissions import MODS_MANAGE, on_server
from ..deps import CanChangeServerSettings, CanManageMods, CanViewServer, Server, audit
from ..models import Open

router = APIRouter()


class FarViewChoiceRequest(BaseModel):
    choice: Literal["off", "distanthorizons", "voxy"]


class FarViewOptionsRequest(BaseModel):
    """Far view's settings: DH's "generate unvisited land" and Chunky's
    night load (how far out from 0, 0, and which world; empty: the main one)."""

    unvisited: bool = False
    load_ahead: bool = False
    radius: int = Field(2000, ge=100, le=30000)
    world: str = Field("", max_length=32, pattern=r"^[A-Za-z0-9_\-]*$")


class FarViewChoice(Open):
    id: str = Field(description="distanthorizons or voxy")
    name: str
    available: bool = Field(description="False: nothing fits this server; why says so")
    why: str | None = None
    server: list[str] = Field(description="What the server gets, by name, needs first")
    players: list[str] = Field(description="What the players' modpack gets beyond the server's")


class FarViewLoadAhead(Open):
    on: bool
    radius: int
    world: str = Field(description="Empty: the main world")
    chunky: bool = Field(description="Chunky is in (it does the loading)")
    running: bool = Field(description="Loading right now")
    night: str = Field(description="When it runs, like 1:00-6:00")
    main_world: str


class FarView(Open):
    supported: bool = Field(description="False: a server without mods or plugins")
    choice: str = Field(description="off, distanthorizons or voxy")
    choices: list[FarViewChoice]
    unvisited: bool = Field(description="DH builds land nobody has visited (off by default)")
    load_ahead: FarViewLoadAhead
    may_change: bool = False


class FarViewChanged(Open):
    ok: bool
    choice: str
    removed: list[str]
    added: list[str]


class FarViewRebuilt(Open):
    ok: bool
    files: int
    size_bytes: int


@router.get("/far-view", response_model=FarView)
async def far_view(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """Each choice with what it adds here, or why it can't."""
    return await farview.card(ctx, MODS_MANAGE in on_server(principal, ctx.server_id))


@router.post("/far-view", response_model=FarViewChanged)
async def far_view_choose(
    payload: FarViewChoiceRequest, request: Request, principal: CanManageMods, ctx: Server
) -> dict[str, Any]:
    """Turn far view off or to a choice: the mods it needs on the server
    and in Players only. The server has to be stopped."""
    result = await ctx.mod_change(
        "Changing far view",
        lambda: farview.choose(ctx, payload.choice, principal.user),
        principal.user,
    )
    audit(ctx, request, "far_view", target=payload.choice, detail=", ".join(result["added"]))
    return {"ok": True, **result}


@router.post("/far-view/options", response_model=FarView)
async def far_view_options(
    payload: FarViewOptionsRequest,
    request: Request,
    principal: CanChangeServerSettings,
    ctx: Server,
) -> dict[str, Any]:
    await asyncio.to_thread(
        farview.set_options,
        ctx,
        payload.unvisited,
        payload.load_ahead,
        payload.radius,
        payload.world,
    )
    audit(ctx, request, "far_view_options", detail=f"load ahead {payload.load_ahead}")
    return await farview.card(ctx, MODS_MANAGE in on_server(principal, ctx.server_id))


@router.post("/far-view/rebuild", response_model=FarViewRebuilt)
async def far_view_rebuild(
    request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """Delete the far-view data (it is built again from the world). The
    server has to be stopped."""
    result = await asyncio.to_thread(farview.rebuild, ctx, principal.user)
    audit(ctx, request, "far_view_rebuild", detail=f"{result['files']} files")
    return {"ok": True, **result}
