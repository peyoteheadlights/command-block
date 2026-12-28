"""The folder picker. Lists folder names only; owner only (files.browse)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from ... import filebrowse
from ..deps import CanBrowseFiles
from ..responses import FolderListing

router = APIRouter()


@router.get("/folders", response_model=FolderListing)
async def browse_folders(principal: CanBrowseFiles, path: str = ""):
    return await asyncio.to_thread(filebrowse.listing, path or None)
