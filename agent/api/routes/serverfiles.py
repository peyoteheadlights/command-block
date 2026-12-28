"""A server's own files: look, download, upload. Owner only (files.browse),
everything checked by agent/serverfiles.py."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from ... import serverfiles
from ...security.paths import PathSafetyError
from ..deps import CanBrowseFiles, Server, audit
from ..models import Open

router = APIRouter()


class ServerFileEntry(Open):
    name: str
    folder: bool
    size: int | None = Field(None, description="Bytes; null for a folder")
    changed: float


class ServerFiles(Open):
    """One folder inside a server's folder. Paths use / and are relative
    to the server folder ("" is the server folder itself)."""

    path: str
    parent: str | None = Field(description="null in the server folder itself")
    entries: list[ServerFileEntry]
    truncated: bool = False


class ServerFileUploaded(Open):
    ok: bool = True
    path: str
    name: str
    size: int


@router.get("/files", response_model=ServerFiles)
async def server_files(principal: CanBrowseFiles, ctx: Server, path: str = "") -> dict[str, Any]:
    """What's in one folder of the server's folder."""
    try:
        return await asyncio.to_thread(serverfiles.listing, ctx, path)
    except (PathSafetyError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/files/download")
async def download_server_file(
    path: str, request: Request, principal: CanBrowseFiles, ctx: Server
) -> FileResponse:
    """One file from the server's folder, as it is (no JSON answer)."""
    try:
        found = await asyncio.to_thread(serverfiles.for_download, ctx, path)
    except (PathSafetyError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    audit(ctx, request, "file_download", target=path)
    return FileResponse(found, media_type="application/octet-stream", filename=found.name)


@router.post("/files/upload", response_model=ServerFileUploaded)
async def upload_server_file(
    request: Request,
    principal: CanBrowseFiles,
    ctx: Server,
    path: str = "",
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Puts a file into a folder of the server's folder. Never replaces one."""
    data = await file.read(serverfiles.MAX_UPLOAD_BYTES + 1)
    try:
        saved = await asyncio.to_thread(
            serverfiles.save_upload, ctx, path, file.filename or "", data
        )
    except (PathSafetyError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    audit(ctx, request, "file_upload", target=saved["path"], detail=f"{saved['size']} bytes")
    return saved
