"""Edit settings: the config files in a server's folder. Viewing them needs
"Change mods" too, because they can hold tokens and passwords."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import configfiles
from ..deps import CanManageMods, Server, audit
from ..models import Open, Undo

router = APIRouter()


class ConfigFileRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)


class ConfigFileSaveRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    text: str = Field(max_length=512 * 1024)
    version: str = Field(min_length=64, max_length=64)


class ConfigFileRow(Open):
    path: str = Field(description="Inside the server folder, with / between folders")
    format: str = Field(description="json, toml, yaml, properties or text")
    size: int
    modified: float
    too_big: bool


class ConfigFileList(Open):
    name: str | None = Field(None, description="The add-on, for its own files")
    files: list[ConfigFileRow]
    truncated: bool = False


class ConfigFile(Open):
    path: str
    format: str
    text: str = Field(description="Hidden values show as ••••••")
    hidden: list[dict[str, Any]] = Field(description="line and key of each hidden value")
    version: str = Field(description="The file's sha256, sent back with a save")
    size: int
    running: bool


class ConfigFileSaved(Open):
    ok: bool
    path: str
    nothing_changed: bool | None = None
    version: str | None = None
    safety_backup: str | None = None
    undo: Undo | None = None
    running: bool
    restart_needed: bool = False


@router.get("/config-files", response_model=ConfigFileList)
async def list_files(principal: CanManageMods, ctx: Server, addon: str = "") -> dict[str, Any]:
    """One add-on's files (``addon`` = its jar's file name), or every other
    config file in the server folder."""
    if addon:
        return await asyncio.to_thread(configfiles.addon_files, ctx, addon)
    return await asyncio.to_thread(configfiles.server_files, ctx)


@router.get("/config-files/file", response_model=ConfigFile)
async def read_file(path: str, principal: CanManageMods, ctx: Server) -> dict[str, Any]:
    """The file's text with its hidden values as ••••••."""
    return await asyncio.to_thread(configfiles.read, ctx, path)


@router.post("/config-files/show", response_model=ConfigFile)
async def show_hidden(
    payload: ConfigFileRequest, request: Request, principal: CanManageMods, ctx: Server
) -> dict[str, Any]:
    """The file with its hidden values in it. Each look is in the audit log."""
    result = await asyncio.to_thread(configfiles.read, ctx, payload.path, True)
    audit(ctx, request, "config_file_show", target=payload.path)
    return result


@router.post("/config-files/save", response_model=ConfigFileSaved)
async def save_file(
    payload: ConfigFileSaveRequest, request: Request, principal: CanManageMods, ctx: Server
) -> dict[str, Any]:
    """Check the text as its format, back up the file, write it, read it
    back. One Undo."""
    result = await configfiles.save(
        ctx, payload.path, payload.text, payload.version, user=principal.user
    )
    audit(ctx, request, "config_file_save", target=payload.path)
    return {"ok": True, **result}
