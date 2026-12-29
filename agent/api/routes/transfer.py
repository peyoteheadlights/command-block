"""Move to a new PC: "Export everything" to one file. Owner only
(data.export). The other side is the installer's "Import from another PC"
(installer/import_from_pc.py), which runs on the new PC, not over the
network."""

from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ... import filebrowse, transfer
from ...config import PROJECT_ROOT
from ...jobs import JobHandle
from ..deps import CanExportData, Core, audit
from ..models import Open

router = APIRouter()


class ExportRequest(BaseModel):
    worlds: bool = False
    backups: bool = False
    # Passwords and keys only go in encrypted, with this passphrase.
    secrets: bool = False
    passphrase: str | None = Field(default=None, max_length=256)
    # A folder on the PC to save the file in (the phones' Export everything).
    folder: str | None = Field(default=None, max_length=1024)


class ExportServerSizes(Open):
    id: str
    name: str
    files: int
    worlds: int
    backups: int


class ExportSizes(Open):
    servers: list[ExportServerSizes]


class ExportStarted(Open):
    ok: bool
    job_id: str


TOKEN_RE = re.compile(transfer.TOKEN_RE_TEXT)


@router.get("/export", response_model=ExportSizes)
async def export_sizes(principal: CanExportData, core: Core) -> dict[str, Any]:
    """How big each part would be, measured from disk, before choosing."""
    return await asyncio.to_thread(transfer.estimate, core)


@router.post("/export", response_model=ExportStarted)
async def start_export(
    payload: ExportRequest, request: Request, principal: CanExportData, core: Core
) -> dict[str, Any]:
    """Start writing the export file as a job. Its result has the token to
    download it with, or, with ``folder`` (picked with the PC folder picker),
    where on the PC it was saved: the phones never download it."""
    options = transfer.Options(
        worlds=payload.worlds,
        backups=payload.backups,
        secrets=payload.secrets,
        passphrase=payload.passphrase or "",
    )
    if options.secrets and len(options.passphrase) < transfer.MIN_PASSPHRASE:
        raise HTTPException(
            status_code=400,
            detail=f"Choose a passphrase of at least {transfer.MIN_PASSPHRASE} characters to "
            "lock the passwords and keys with.",
        )
    save_in = None
    if payload.folder:
        # Not inside a server, its backups or this app: the next export would
        # pack the file saved there.
        protected = [PROJECT_ROOT, core.config.data_dir]
        for ctx in core.servers.values():
            protected += [ctx.config.server_dir, ctx.config.backup_dir]
        save_in = await asyncio.to_thread(filebrowse.writable_folder, payload.folder, protected)
    token = secrets.token_hex(16)
    filename = f"command-block-export-{time.strftime('%Y%m%d')}.zip"
    # Also deletes old exports there that were never downloaded.
    exports = await asyncio.to_thread(transfer.folder, core.config)
    # Written straight into the picked folder under a ".part" name, so a
    # full drive never leaves a cut-off file with an export's name.
    if save_in is not None:
        target = save_in / f"{filename}.{token[:8]}.part"
    else:
        target = exports / f"{token}.zip"

    async def run(job: JobHandle) -> dict[str, Any]:
        if save_in is not None:
            # Left by an export the agent was stopped in the middle of.
            parts = save_in.glob("command-block-export-*.zip.*.part")
            await asyncio.to_thread(transfer.remove_old, parts)
        total = await asyncio.to_thread(transfer.count_items, core, options)
        job.step("Writing the export file", total=total, unit="files")
        try:
            manifest = await asyncio.to_thread(transfer.export, core, target, options, job.advance)
            result: dict[str, Any] = {
                "size_bytes": target.stat().st_size,
                "servers": len(manifest["servers"]),
                "filename": filename,
            }
            if save_in is None:
                result["token"] = token
            else:
                saved = await asyncio.to_thread(transfer.place, target, save_in, filename)
                result["saved_to"] = str(saved)
        except BaseException:
            # Windows refuses while a stopped export still writes it: an
            # export into this folder a day later deletes it.
            with contextlib.suppress(OSError):
                target.unlink(missing_ok=True)
            raise
        return result

    job = core.jobs.start("export", "Exporting everything", run, user=principal.user)
    audit(
        core,
        request,
        "export",
        detail=f"worlds={options.worlds} backups={options.backups} secrets={options.secrets}",
    )
    return {"ok": True, "job_id": job.id}


@router.get("/export/{token}")
async def download_export(
    token: str, principal: CanExportData, core: Core, filename: str = "export.zip"
) -> FileResponse:
    path = transfer.folder(core.config) / f"{token}.zip"
    if not TOKEN_RE.match(token) or not path.is_file():
        raise HTTPException(status_code=404, detail="That file isn't there any more. Export again.")
    safe = "".join(c for c in filename if c.isalnum() or c in "._-") or "export.zip"
    if not safe.endswith(".zip"):
        safe += ".zip"
    return FileResponse(path, media_type="application/zip", filename=safe)
