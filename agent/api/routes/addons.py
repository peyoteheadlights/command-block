"""Bedrock add-ons: the packs on a Bedrock server, uploading new ones, and
turning them on and off in its world (agent/addons.py)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, Request, UploadFile
from pydantic import BaseModel, Field

from ... import addons
from ...core import ServerContext
from ..deps import CanManageMods, CanViewServer, Server, audit
from ..errors import audit_failure
from ..models import Open, Undo

router = APIRouter()


class AddonToggleRequest(BaseModel):
    enabled: bool


class AddonRequiredRequest(BaseModel):
    required: bool


class Addon(Open):
    uuid: str
    version: str
    name: str
    description: str | None = None
    kind: str = Field(description="behavior or resource")
    folder: str
    enabled: bool


class AddonList(Open):
    addons: list[Addon]
    world: str | None = Field(None, description="The world the packs are enabled in")
    required: bool = Field(
        False, description="texturepack-required: players must take the packs to join"
    )
    running: bool
    restart_needed: bool | None = None


class AddonRequired(Open):
    ok: bool
    required: bool
    undo: Undo | None = None
    running: bool
    restart_needed: bool


class AddonResult(Open):
    ok: bool
    installed: list[Addon] = []
    restart_needed: bool | None = None


def _bedrock_only(ctx: ServerContext) -> None:
    if not ctx.config.server_type.addons:
        raise addons.AddonError(
            f"{ctx.config.server_type.name} servers don't use Bedrock add-ons. Their add-ons "
            "are on the Mods page."
        )


@router.get("/addons", response_model=AddonList)
async def list_addons(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """The packs someone added to this Bedrock server, and which are on."""
    _bedrock_only(ctx)
    return await asyncio.to_thread(addons.view, ctx)


@router.post("/addons/upload", response_model=AddonResult)
async def upload_addon(
    request: Request, principal: CanManageMods, ctx: Server, file: UploadFile = File(...)
) -> dict[str, Any]:
    """Install a .mcpack, .mcaddon or .mctemplate's packs and turn them on
    in this server's world (when it has one yet)."""
    _bedrock_only(ctx)
    data = await file.read(addons.MAX_UPLOAD_BYTES + 1)
    name = file.filename or ""
    with audit_failure(ctx, request, "addon_upload", target=name):

        async def change() -> dict[str, Any]:
            world_made = await asyncio.to_thread(lambda: addons.world_path(ctx).is_dir())
            return await asyncio.to_thread(addons.install, ctx, name, data, world_made)

        result = await ctx.mod_change(f"Adding {name[:60]}", change, principal.user)
    audit(ctx, request, "addon_upload", target=name)
    return {"ok": True, **result}


@router.put("/addons/required", response_model=AddonRequired)
async def set_addons_required(
    payload: AddonRequiredRequest, request: Request, principal: CanManageMods, ctx: Server
) -> dict[str, Any]:
    """Bedrock's "Required to join": players must take the server's packs."""
    _bedrock_only(ctx)
    with audit_failure(ctx, request, "addon_required"):
        result = await addons.set_required(ctx, payload.required, principal.user)
    audit(ctx, request, "addon_required", detail="on" if payload.required else "off")
    return {"ok": True, **result}


@router.put("/addons/{pack_uuid}", response_model=AddonResult)
async def toggle_addon(
    pack_uuid: str,
    payload: AddonToggleRequest,
    request: Request,
    principal: CanManageMods,
    ctx: Server,
) -> dict[str, Any]:
    """Turn a pack on or off in this server's world."""
    _bedrock_only(ctx)
    with audit_failure(ctx, request, "addon_toggle", target=pack_uuid):

        async def change() -> dict[str, Any]:
            return await asyncio.to_thread(addons.set_enabled, ctx, pack_uuid, payload.enabled)

        result = await ctx.mod_change("Changing an add-on", change, principal.user)
    audit(ctx, request, "addon_toggle", target=pack_uuid, detail="on" if payload.enabled else "off")
    return {"ok": True, **result}


@router.delete("/addons/{pack_uuid}", response_model=AddonResult)
async def remove_addon(
    pack_uuid: str, request: Request, principal: CanManageMods, ctx: Server
) -> dict[str, Any]:
    """Turn a pack off and move it out of the server folder."""
    _bedrock_only(ctx)
    with audit_failure(ctx, request, "addon_remove", target=pack_uuid):

        async def change() -> dict[str, Any]:
            return await asyncio.to_thread(addons.remove, ctx, pack_uuid)

        result = await ctx.mod_change("Removing an add-on", change, principal.user)
    audit(ctx, request, "addon_remove", target=pack_uuid)
    return {"ok": True, **result}
