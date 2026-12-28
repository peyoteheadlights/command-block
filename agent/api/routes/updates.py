"""The app's own version: update checks and installs, the version numbers a
client checks, the phone pairing code, and removing the old setup.ps1 copy.

Installing an update is the owner's alone (``app.update``), always confirmed
in the apps first, and only ever runs the installer's own update task
(see agent/updates.py and docs/security.md).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from ... import API_VERSION, __version__, appinfo, oldcopy, pairing
from ...jobs import JobConflict
from ...updates import UpdateError
from ..deps import CanUpdateApp, CanUseAccount, CanViewSettings, Core, audit
from ..responses import (
    OldCopyRemoveResult,
    OldCopyStatus,
    PairingCode,
    SafetyNotesStatus,
    UpdatePreflight,
    UpdateStarted,
    UpdateStatus,
    VersionInfo,
)

router = APIRouter()


@router.get("/version", response_model=VersionInfo)
async def version(principal: CanUseAccount):
    """The app's version and the API version a client talks to. A client
    that knows an older API version still works; see CHANGELOG.md."""
    return {
        "version": __version__,
        "api_version": API_VERSION,
        "agent_only": bool((appinfo.install_record() or {}).get("agent_only")),
    }


@router.get("/pairing", response_model=PairingCode)
async def pairing_code(principal: CanUseAccount, core: Core):
    """What the "Open on your phone" code holds: the address, port,
    certificate fingerprint and API version. No password or token."""
    return await asyncio.to_thread(pairing.pairing_code, core.config, True)


@router.get("/safety-notes", response_model=SafetyNotesStatus)
async def safety_notes(principal: CanViewSettings, core: Core):
    """What the agent knows from the signed notes file (agent/notes.py):
    good, expired, refused or none, with its age or the reason. Its warnings
    reach each server's Recommendations."""
    return core.notes.status()


@router.get("/updates", response_model=UpdateStatus)
async def update_status(principal: CanViewSettings, core: Core):
    return core.updates.status()


@router.post("/updates/check", response_model=UpdateStatus)
async def check_now(principal: CanUpdateApp, core: Core):
    """Ask GitHub for the newest release now."""
    return await core.updates.check()


@router.get("/updates/preflight", response_model=UpdatePreflight)
async def preflight(principal: CanUpdateApp, core: Core):
    """What the confirmation needs: the version and who is playing."""
    return core.updates.preflight()


@router.post("/updates/install", response_model=UpdateStarted)
async def install(request: Request, principal: CanUpdateApp, core: Core):
    """Download the newest release's setup file, check its SHA-256, save
    the settings and database, and hand over to the installer."""
    try:
        job = core.updates.start_install(principal.user)
    except (UpdateError, JobConflict) as exc:
        audit(core, request, "app_update", result="refused", detail=str(exc))
        if isinstance(exc, JobConflict):
            raise  # 409: an update is already running
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(core, request, "app_update", target=job.title)
    return {"ok": True, "job": job.to_dict()}


@router.get("/updates/old-copy", response_model=OldCopyStatus)
async def old_copy(principal: CanViewSettings, core: Core):
    """The setup.ps1 copy the installer moved from, if it is still there."""
    return {"old_copy": await asyncio.to_thread(oldcopy.status, core.config)}


@router.post("/updates/old-copy/remove", response_model=OldCopyRemoveResult)
async def remove_old_copy(request: Request, principal: CanUpdateApp, core: Core):
    """Remove the old copy's program files. Backups, server folders and
    anything the app doesn't know are kept (agent/oldcopy.py)."""
    try:
        result = await asyncio.to_thread(oldcopy.remove, core.config)
    except oldcopy.OldCopyError as exc:
        audit(core, request, "old_copy_remove", result="refused", detail=str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(
        core,
        request,
        "old_copy_remove",
        target=result["path"],
        result="ok" if result["ok"] else "failed",
        detail="; ".join(result["failed"]) or None,
    )
    return result
