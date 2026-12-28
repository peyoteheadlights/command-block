"""The folder picker. Lists folder names only; owner only (files.browse)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from ... import filebrowse
from ...security.auth import Principal
from ...security.permissions import FILES_BROWSE, require
from ..responses import FolderListing

router = APIRouter()


@router.get("/folders", response_model=FolderListing)
async def browse_folders(path: str = "", principal: Principal = Depends(require(FILES_BROWSE))):
    return await asyncio.to_thread(filebrowse.listing, path or None)
