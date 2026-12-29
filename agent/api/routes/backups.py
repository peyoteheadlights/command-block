"""Creating, verifying, downloading, restoring and deleting backups."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ...backups import check_folder, target_folder, unavailable_reason
from ...config import PROJECT_ROOT
from ...security.paths import PathSafetyError
from ..deps import (
    CanChangePcSettings,
    CanCreateBackups,
    CanDeleteBackups,
    CanDownloadBackups,
    CanRestoreBackups,
    CanViewServer,
    Server,
    audit,
)
from ..errors import audit_failure, respond_as
from ..models import Open, Restored

router = APIRouter()


class BackupRequest(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    includes: list[str] | None = None
    note: str | None = Field(default=None, max_length=300)


class RestoreRequest(BaseModel):
    confirm: bool = False
    start_after: bool = False


class KeepRequest(BaseModel):
    keep: bool = True


class OffsiteRequest(BaseModel):
    # The folder for the second copies; empty turns them off.
    directory: str = Field(default="", max_length=400)


class BackupCopy(Open):
    """A backup's second copy off the PC, as found on the drive just now."""

    state: str = Field(description="ok, failed, unreachable, missing or none")
    reason: str | None = None
    path: str | None = None
    checked_at: float | None = None


class Backup(Open):
    id: int
    name: str
    kind: str | None = Field(None, description="manual, scheduled or safety")
    created_at: float | None = None
    size_bytes: int | None = None
    status: str | None = Field(None, description="ok (checked), unverified or failed")
    note: str | None = None
    includes: str | None = Field(None, description="Its top-level folders, comma-separated")
    exists: bool | None = Field(None, description="Whether its file is still on disk")
    copy_: BackupCopy | None = Field(None, alias="copy")
    kept: bool | None = Field(None, description="Keep this backup: the clean-up never deletes it")
    excludes: str | None = Field(None, description="Folders it left out, comma-separated")


class Retention(Open):
    daily: int
    weekly: int
    monthly: int


class BackupList(Open):
    backups: list[Backup] = Field(description="Newest first")
    directory: str | None = None
    retention: Retention | None = None


class BackupMade(Open):
    ok: bool
    id: int | None = None
    name: str
    size_bytes: int | None = None
    verified: bool | None = None
    verification: dict[str, Any] | None = None
    job_id: str | None = None


class BackupKept(Open):
    ok: bool
    id: int
    name: str
    kept: bool


class BackupSize(Open):
    """What a manual or scheduled backup would hold, measured now."""

    folders: list[dict[str, Any]] = Field(description="path, size_bytes, left_out")
    excluded: list[dict[str, Any]] = Field(description="path, exists, size_bytes, in_backup")
    suggested: list[dict[str, Any]] = Field(description="Map tile folders: path, name, size_bytes")
    total_bytes: int
    free_bytes: int


class BackupCheck(Open):
    """Opening the archive and checking it now. ``reason`` says why it failed."""

    ok: bool
    reason: str | None = None
    entries: int | None = None
    size_bytes: int | None = None
    checks: list[str] = []


class BackupDeleted(Open):
    ok: bool
    deleted: str


class Offsite(Open):
    directory: str = Field(description="Where second copies go; empty when they're off")
    unavailable: str | None = Field(None, description="Why that folder can't be reached now")
    subfolder: str | None = None


class OffsiteSaved(Open):
    ok: bool
    directory: str


class BackupCopied(Open):
    ok: bool
    copy_: BackupCopy = Field(alias="copy")


@router.get("/backups", response_model=BackupList)
async def list_backups(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return {
        "backups": ctx.backups.list_backups(),
        "directory": str(ctx.config.backup_dir),
        "retention": {
            "daily": ctx.config.backups.keep_daily,
            "weekly": ctx.config.backups.keep_weekly,
            "monthly": ctx.config.backups.keep_monthly,
        },
    }


@router.post("/backups", response_model=BackupMade)
async def create_backup(
    payload: BackupRequest, request: Request, principal: CanCreateBackups, ctx: Server
) -> dict[str, Any]:
    with audit_failure(ctx, request, "backup_create"):
        result = await ctx.backups.create(
            name=payload.name, includes=payload.includes, user=principal.user, note=payload.note
        )
    return {"ok": True, **result}


@router.get("/backups/size", response_model=BackupSize)
async def backup_size(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """How big a backup would be now, folder by folder, with what is left
    out and the map tile folders that could be. Walks the world, so it runs
    in a worker thread."""
    with respond_as(400):
        return await asyncio.to_thread(ctx.backups.size_preview)


@router.post("/backups/{backup_id}/keep", response_model=BackupKept)
async def keep_backup(
    backup_id: int, payload: KeepRequest, request: Request, principal: CanDeleteBackups, ctx: Server
) -> dict[str, Any]:
    """Keep this backup (or stop keeping it): the clean-up never deletes a
    kept one. Needs the right to delete backups, as it decides what goes."""
    with respond_as(404):
        result = ctx.backups.set_kept(backup_id, payload.keep, user=principal.user)
    request.state.audited = True  # set_kept writes its own entry
    return {"ok": True, **result}


@router.get("/backups/{backup_id}/verify", response_model=BackupCheck)
async def verify_backup(backup_id: int, principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    with respond_as(404):
        return ctx.backups.verify(backup_id)


@router.get("/backups/{backup_id}/download")
async def download_backup(
    backup_id: int, principal: CanDownloadBackups, ctx: Server
) -> FileResponse:
    with respond_as(404):
        path = ctx.backups.path_for_download(backup_id)
    return FileResponse(path, media_type="application/zip", filename=path.name)


@router.post("/backups/{backup_id}/restore", response_model=Restored)
async def restore_backup(
    backup_id: int,
    payload: RestoreRequest,
    request: Request,
    principal: CanRestoreBackups,
    ctx: Server,
) -> dict[str, Any]:
    if not payload.confirm:
        with respond_as(404):
            target = ctx.backups.get(backup_id)
        return {
            "confirmation_required": True,
            "backup": target,
            "will_happen": [
                "The Minecraft server will be stopped if it is running",
                "The backup will be verified before anything is replaced",
                "A safety backup of the current world will be created first",
                "Current folders will be moved aside until the restore checks out",
                "The server will start again"
                if payload.start_after
                else "The server will stay offline",
            ],
        }
    with audit_failure(ctx, request, "backup_restore"):
        result = await ctx.backups.restore(
            backup_id,
            user=principal.user,
            start_after=payload.start_after,
        )
    return {"ok": True, **result}


@router.delete("/backups/{backup_id}", response_model=BackupDeleted)
async def delete_backup(
    backup_id: int, request: Request, principal: CanDeleteBackups, ctx: Server
) -> dict[str, Any]:
    with respond_as(404):
        result = await ctx.backups.delete(backup_id, user=principal.user)
    return {"ok": True, **result}


@router.get("/backups/offsite", response_model=Offsite)
async def offsite_status(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """Where second copies go, and whether that folder can be reached now."""
    root = ctx.backups.offsite_root
    return {
        "directory": str(root) if root else "",
        "unavailable": unavailable_reason(root) if root else None,
        "subfolder": str(target_folder(root, ctx.server_id)) if root else None,
    }


@router.put("/backups/offsite", response_model=OffsiteSaved)
async def set_offsite(
    payload: OffsiteRequest, request: Request, principal: CanChangePcSettings, ctx: Server
) -> dict[str, Any]:
    """Choose (or clear) the folder for second copies. Existing backups are
    not copied by this; new ones are, and any one can be copied from the list."""
    value = ""
    if payload.directory.strip():
        protected = [PROJECT_ROOT, ctx.core.config.data_dir, ctx.config.backup_dir]
        protected += [other.config.server_dir for other in ctx.core.servers.values()]
        try:
            value = str(check_folder(payload.directory, protected))
        except PathSafetyError as exc:
            audit(ctx, request, "offsite_folder", result="refused", detail=str(exc))
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    previous = ctx.config.backups.offsite_directory
    ctx.config.set("backups.offsite_directory", value)
    try:
        ctx.config.save()
    except OSError as exc:
        ctx.config.set("backups.offsite_directory", previous)
        raise HTTPException(
            status_code=500, detail=f"The setting couldn't be saved: {exc}"
        ) from exc
    audit(ctx, request, "offsite_folder", detail=value or "off")
    return {"ok": True, "directory": value}


@router.post("/backups/{backup_id}/copy", response_model=BackupCopied)
async def copy_backup(
    backup_id: int, request: Request, principal: CanCreateBackups, ctx: Server
) -> dict[str, Any]:
    """Copy one backup off the PC now (again, if the last try failed)."""
    with audit_failure(ctx, request, "backup_copy", target=str(backup_id)):
        result = await ctx.backups.copy_again(backup_id, user=principal.user)
    request.state.audited = True  # copy_again writes its own entry
    return {"ok": result.get("state") == "ok", "copy": result}
