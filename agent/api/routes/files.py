"""The folder picker. Lists folder names only; owner only (files.browse)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter
from pydantic import Field

from ... import filebrowse
from ..deps import CanBrowseFiles
from ..models import Open

router = APIRouter()


class PcDrive(Open):
    name: str
    path: str


class PcShortcut(Open):
    key: str
    path: str


class PcFolder(Open):
    name: str
    path: str
    world: bool = Field(description="It holds a Minecraft world (a level.dat inside)")


class FolderListing(Open):
    """The folders inside one folder, names only. With no folder asked for:
    the PC's drives and the usual shortcuts, and path is null."""

    path: str | None
    parent: str | None = Field(description="null at a drive's root: going up shows the drives")
    folders: list[PcFolder]
    drives: list[PcDrive] = []
    shortcuts: list[PcShortcut] = []
    truncated: bool = False
    world: bool = False


@router.get("/folders", response_model=FolderListing)
async def browse_folders(principal: CanBrowseFiles, path: str = "") -> dict[str, Any]:
    return await asyncio.to_thread(filebrowse.listing, path or None)
