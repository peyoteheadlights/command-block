"""This server's world: the undo timeline, bringing a world in (a zip or a
folder on the PC), and taking it out as a zip for single-player."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ... import checklist, seasons, worldimport, worldundo
from ..deps import (
    CanChangeServerSettings,
    CanDownloadBackups,
    CanReplaceWorld,
    CanRestoreBackups,
    CanViewServer,
    Server,
    audit,
)
from ..errors import audit_failure
from ..models import Ok, Open, Restored, SafetyBackup, Undo

CHUNK = 1024 * 1024

router = APIRouter()


class NewSeasonRequest(BaseModel):
    # Empty: Minecraft picks a random seed.
    seed: str = Field(default="", max_length=32)
    # Tell Discord (and the other alert channels).
    announce: bool = True
    confirm: bool = False


class WorldUndoRequest(BaseModel):
    backup_id: int
    confirm: bool = False


class WorldFolderRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)


class WorldImportRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32)
    confirm: bool = False


class ChecklistItem(Open):
    id: str
    done: bool = Field(description="Ticked from what was measured, never from a click")
    page: str = Field(description="The page in the apps that does it")
    evidence_key: str
    evidence: dict[str, Any]


class Checklist(Open):
    items: list[ChecklistItem]
    done: int
    total: int
    show: bool
    dismissed: bool
    finished: bool


class WorldPoint(Open):
    backup_id: int
    name: str
    created_at: float
    age_seconds: float
    size_bytes: int | None = None
    kind: str | None = None
    note: str | None = None
    checked: bool = Field(description="Only a checked backup is offered")
    status: str | None = None
    played_seconds: float | None = Field(
        None, description="Time with players online since; null when sessions weren't recorded"
    )


class WorldTimeline(Open):
    points: list[WorldPoint] = Field(description="Newest first")
    server_running: bool
    can_restore: bool
    blocked_by: str | None = Field(None, description="The task holding the server, if any")
    sessions_recorded: bool


class WorldInfo(Open):
    """A world read before it replaces anything."""

    source: str = Field(description="zip or folder")
    folder_name: str
    name: str | None = Field(None, description="LevelName from level.dat; null when unreadable")
    version: str | None = Field(
        None, description="The game version that last saved it; null when unknown"
    )
    last_played: float | None = None
    size_bytes: int
    files: int
    read_problem: str | None = None
    edition: str = "java"


class WorldRead(Open):
    """An uploaded or picked world and whether it fits this server. Nothing
    changes until the import is confirmed with the token."""

    token: str
    world: WorldInfo
    edition_matches: bool
    server_edition: str
    server_version: str | None = None
    newer_than_server: bool | None = Field(None, description="null when either version isn't known")
    level_name: str | None = None


class SavedWorld(Open):
    folder: str
    path: str
    modified: float


class SavedWorlds(Open):
    folder: str | None = Field(
        None, description="Single-player's saves folder; null when it isn't on this PC"
    )
    worlds: list[SavedWorld]


class WorldImported(Open):
    ok: bool
    job_id: str
    world: WorldInfo
    safety_backup: SafetyBackup | None = None
    undo: Undo | None = None


class NewSeason(Open):
    ok: bool
    job_id: str
    seed: str | None = Field(None, description="null: Minecraft picks one on the next start")
    safety_backup: SafetyBackup | None = None
    undo: Undo | None = None


class WorldPacked(Open):
    """The world zipped for single-player; download it with the token."""

    ok: bool
    token: str
    files: int
    size_bytes: int
    filename: str


@router.get("/world/timeline", response_model=WorldTimeline)
async def world_timeline(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return await asyncio.to_thread(worldundo.timeline, ctx)


@router.post("/world/undo", response_model=Restored)
async def world_undo(
    payload: WorldUndoRequest, request: Request, principal: CanRestoreBackups, ctx: Server
) -> dict[str, Any]:
    """Put the world back to one point on the timeline. A fresh backup of
    the world as it is now is always taken first, so this can be undone."""
    if not payload.confirm:
        raise HTTPException(
            status_code=400, detail="Confirm this first: it replaces the world as it is now."
        )
    with audit_failure(ctx, request, "world_undo", target=str(payload.backup_id)):
        result = await worldundo.restore(ctx, payload.backup_id, user=principal.user)
    audit(ctx, request, "world_undo", target=result["point"]["name"])
    return {"ok": True, **result}


@router.get("/getting-started", response_model=Checklist)
async def getting_started(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """The first-visit checklist, each item ticked from measured state."""
    return await asyncio.to_thread(checklist.status, ctx)


@router.post("/getting-started/dismiss", response_model=Checklist)
async def dismiss_getting_started(
    request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    audit(ctx, request, "getting_started_dismiss")
    return await asyncio.to_thread(checklist.dismiss, ctx)


@router.post("/world/import/upload", response_model=WorldRead)
async def upload_world(
    request: Request, principal: CanReplaceWorld, ctx: Server, file: UploadFile = File(...)
) -> dict[str, Any]:
    """Upload a world zip and say what it is. Nothing changes until the
    import is confirmed."""
    if not (file.filename or "").lower().endswith(worldimport.UPLOAD_SUFFIXES):
        raise HTTPException(
            status_code=400,
            detail="Choose a world saved as a .zip file (or a .mcworld for a Bedrock server).",
        )
    token, path = worldimport.new_upload(ctx.core)
    size = 0
    try:
        with path.open("wb") as out:
            while chunk := await file.read(CHUNK):
                size += len(chunk)
                if size > worldimport.MAX_ZIP_BYTES:
                    raise HTTPException(
                        status_code=400, detail="That zip is bigger than 20 GB, so it wasn't read."
                    )
                await asyncio.to_thread(out.write, chunk)
        info, _ = await asyncio.to_thread(worldimport.inspect_zip, path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    audit(ctx, request, "world_upload", target=info.name or info.folder_name)
    return {"token": token, "world": info.to_dict(), **worldimport.fit(ctx, info)}


@router.post("/world/import/folder", response_model=WorldRead)
async def pick_world_folder(
    payload: WorldFolderRequest, principal: CanReplaceWorld, ctx: Server
) -> dict[str, Any]:
    """Read a world folder on the PC and say what it is."""
    info, path = await asyncio.to_thread(worldimport.inspect_folder, payload.path)
    token = worldimport.remember_folder(ctx.core, path)
    return {"token": token, "world": info.to_dict(), **worldimport.fit(ctx, info)}


@router.get("/world/saves", response_model=SavedWorlds)
async def single_player_worlds(principal: CanReplaceWorld, ctx: Server) -> dict[str, Any]:
    """The worlds in single-player Minecraft's saves folder on this PC."""
    folder = await asyncio.to_thread(worldimport.saves_folder)
    worlds = await asyncio.to_thread(worldimport.saved_worlds)
    return {"folder": str(folder) if folder else None, "worlds": worlds}


@router.post("/world/import", response_model=WorldImported)
async def import_world(
    payload: WorldImportRequest, request: Request, principal: CanReplaceWorld, ctx: Server
) -> dict[str, Any]:
    """Replace this server's world with the uploaded or picked one."""
    if not payload.confirm:
        raise HTTPException(
            status_code=400, detail="Confirm this first: it replaces this server's world."
        )
    with audit_failure(ctx, request, "world_import"):
        result = await worldimport.import_world(ctx, payload.token, user=principal.user)
    request.state.audited = True  # import_world writes its own audit row
    return {"ok": True, **result}


@router.post("/world/new-season", response_model=NewSeason)
async def new_season(
    payload: NewSeasonRequest, request: Request, principal: CanReplaceWorld, ctx: Server
) -> dict[str, Any]:
    """A fresh world with the same settings, add-ons and whitelist. The old
    world is kept as a season backup the clean-up never deletes."""
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="Confirm this first: it starts a fresh world.")
    with audit_failure(ctx, request, "new_season"):
        result = await seasons.new_season(
            ctx, seed=payload.seed, announce=payload.announce, user=principal.user
        )
    request.state.audited = True  # new_season writes its own audit row
    return {"ok": True, **result}


@router.delete("/world/import/{token}", response_model=Ok)
async def forget_world(token: str, principal: CanReplaceWorld, ctx: Server) -> dict[str, Any]:
    """Throw an uploaded world away without importing it."""
    worldimport.forget(ctx.core, token)
    return {"ok": True}


@router.post("/world/download", response_model=WorldPacked)
async def pack_world(
    request: Request, principal: CanDownloadBackups, ctx: Server
) -> dict[str, Any]:
    """Pack the world as a zip for single-player. Download it with the token."""
    result = await worldimport.prepare_download(ctx, user=principal.user)
    audit(ctx, request, "world_download")
    return {"ok": True, **result}


@router.get("/world/download/{token}")
async def download_world(
    token: str, principal: CanDownloadBackups, ctx: Server, filename: str = "world.zip"
) -> FileResponse:
    path = worldimport.download_path(ctx.core, token)
    safe = "".join(c for c in filename if c.isalnum() or c in " ._-").strip() or "world.zip"
    # A Bedrock world is a .mcworld, which Bedrock opens with a double-click.
    if not safe.lower().endswith((".zip", ".mcworld")):
        safe += ".zip"
    return FileResponse(path, media_type="application/zip", filename=safe)
