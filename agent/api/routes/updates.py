"""The app's own version: update checks and installs, the version numbers a
client checks, the phone pairing code, and removing the old setup.ps1 copy.

Installing an update is the owner's alone (``app.update``), always confirmed
in the apps first, and only ever runs the installer's own update task
(see agent/updates.py and docs/security.md).
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from ... import API_VERSION, __version__, appinfo, oldcopy, pairing
from ...jobs import JobConflict
from ...updates import UpdateError
from ..deps import CanUpdateApp, CanUseAccount, CanViewSettings, Core, audit
from ..models import Job, Open

router = APIRouter()


class VersionInfo(Open):
    version: str = Field(description="The app's version, like 1.2.0")
    api_version: int = Field(description="Goes up only for a change a client must know about")
    agent_only: bool = Field(
        False, description="Installed as Agent only: the PC has no desktop app of its own"
    )


class PairingCode(Open):
    ok: bool
    address: str | None = None
    port: int | None = None
    fingerprint: str | None = Field(None, description="SHA-256 of the certificate, 64 hex digits")
    api_version: int | None = None
    url: str | None = Field(None, description="What the code holds; no password or token")
    qr: list[str] | None = Field(None, description="QR rows, 1 = dark square, no border")
    reason: str | None = None


class Release(Open):
    version: str
    page: str | None = None
    notes: str | None = None
    published_at: str | None = None


class UpdateResult(Open):
    ok: bool | None = None
    version: str | None = None
    message: str | None = None
    rolled_back: bool | None = None


class UpdateStatus(Open):
    current: str
    latest: Release | None = None
    available: bool
    checked_at: float | None = None
    error: str | None = None
    checking: bool
    install_kind: str = Field(description="installer, or project for a setup.ps1 copy")
    can_install: bool
    cannot_install_reason: str | None = None
    last_result: UpdateResult | None = None


class UpdatePreflight(UpdateStatus):
    players_online: int | None = Field(None, description="null when it couldn't be measured")
    players: list[dict[str, Any]] = []


class UpdateStarted(Open):
    ok: bool
    job: Job


class OldCopy(Open):
    path: str
    version: str | None = None
    moved_at: str | None = None
    offer: bool
    problems: list[str] = []
    removes: list[str] = []


class OldCopyStatus(Open):
    old_copy: OldCopy | None = None


class OldCopyRemoveResult(Open):
    ok: bool
    path: str
    removed: list[str]
    kept: list[str]
    failed: list[str]
    folder_removed: bool


class SafetyNotesStatus(Open):
    """The signed notes file as the agent knows it. With no good file the
    message is "Couldn't check for safety notes.", never "no problems"."""

    state: str = Field(description="good, expired, refused or none")
    message: str
    reason: str | None = Field(None, description="Why the newest try gave no good file")
    serial: int | None = None
    issued: str | None = None
    expires: str | None = None
    fetched_at: float | None = None
    checked_at: float | None = None
    needs_newer_app: bool = False
    update_app: str | None = None
    advisories: int = 0
    known_bad_files: int = 0


@router.get("/version", response_model=VersionInfo)
async def version(principal: CanUseAccount) -> dict[str, Any]:
    """The app's version and the API version a client talks to. A client
    that knows an older API version still works; see CHANGELOG.md."""
    return {
        "version": __version__,
        "api_version": API_VERSION,
        "agent_only": bool((appinfo.install_record() or {}).get("agent_only")),
    }


@router.get("/pairing", response_model=PairingCode)
async def pairing_code(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    """What the "Open on your phone" code holds: the address, port,
    certificate fingerprint and API version. No password or token."""
    return await asyncio.to_thread(pairing.pairing_code, core.config, True)


@router.get("/safety-notes", response_model=SafetyNotesStatus)
async def safety_notes(principal: CanViewSettings, core: Core) -> dict[str, Any]:
    """What the agent knows from the signed notes file (agent/notes.py):
    good, expired, refused or none, with its age or the reason. Its warnings
    reach each server's Recommendations."""
    return core.notes.status()


@router.get("/updates", response_model=UpdateStatus)
async def update_status(principal: CanViewSettings, core: Core) -> dict[str, Any]:
    return core.updates.status()


@router.post("/updates/check", response_model=UpdateStatus)
async def check_now(principal: CanUpdateApp, core: Core) -> dict[str, Any]:
    """Ask GitHub for the newest release now."""
    return await core.updates.check()


@router.get("/updates/preflight", response_model=UpdatePreflight)
async def preflight(principal: CanUpdateApp, core: Core) -> dict[str, Any]:
    """What the confirmation needs: the version and who is playing."""
    return core.updates.preflight()


@router.post("/updates/install", response_model=UpdateStarted)
async def install(request: Request, principal: CanUpdateApp, core: Core) -> dict[str, Any]:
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
async def old_copy(principal: CanViewSettings, core: Core) -> dict[str, Any]:
    """The setup.ps1 copy the installer moved from, if it is still there."""
    return {"old_copy": await asyncio.to_thread(oldcopy.status, core.config)}


@router.post("/updates/old-copy/remove", response_model=OldCopyRemoveResult)
async def remove_old_copy(request: Request, principal: CanUpdateApp, core: Core) -> dict[str, Any]:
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
