"""Edit settings: the config files in a server's folder. Viewing them needs
"Change mods" too, because they can hold tokens and passwords."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from ... import configfiles
from ..deps import CanManageMods, Server, audit
from ..responses import ConfigFile, ConfigFileList, ConfigFileSaved
from .models import ConfigFileRequest, ConfigFileSaveRequest

router = APIRouter()


@router.get("/config-files", response_model=ConfigFileList)
async def list_files(principal: CanManageMods, ctx: Server, addon: str = ""):
    """One add-on's files (``addon`` = its jar's file name), or every other
    config file in the server folder."""
    if addon:
        return await asyncio.to_thread(configfiles.addon_files, ctx, addon)
    return await asyncio.to_thread(configfiles.server_files, ctx)


@router.get("/config-files/file", response_model=ConfigFile)
async def read_file(path: str, principal: CanManageMods, ctx: Server):
    """The file's text with its hidden values as ••••••."""
    return await asyncio.to_thread(configfiles.read, ctx, path)


@router.post("/config-files/show", response_model=ConfigFile)
async def show_hidden(
    payload: ConfigFileRequest, request: Request, principal: CanManageMods, ctx: Server
):
    """The file with its hidden values in it. Each look is in the audit log."""
    result = await asyncio.to_thread(configfiles.read, ctx, payload.path, True)
    audit(ctx, request, "config_file_show", target=payload.path)
    return result


@router.post("/config-files/save", response_model=ConfigFileSaved)
async def save_file(
    payload: ConfigFileSaveRequest, request: Request, principal: CanManageMods, ctx: Server
):
    """Check the text as its format, back up the file, write it, read it
    back. One Undo."""
    result = await configfiles.save(
        ctx, payload.path, payload.text, payload.version, user=principal.user
    )
    audit(ctx, request, "config_file_save", target=payload.path)
    return {"ok": True, **result}
