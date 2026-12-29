"""Get help: the zip of logs and the system check to send to someone
helping. Its file list is shown first (GET), then it is made (POST) and
downloaded by token. Owner only (help.bundle). Also the one gentle ask
(agent/supportask.py), owner only (support.ask)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ... import helpbundle, supportask
from ..deps import CanAnswerSupport, CanMakeHelpFile, Core, audit
from ..models import Open

router = APIRouter()


class HelpBundleRequest(BaseModel):
    confirm: bool = False


class SupportAskAnswer(BaseModel):
    answer: Literal["donate", "no_thanks"]


class HelpBundleFile(Open):
    name: str
    size: int | None = None


class HelpBundleList(Open):
    files: list[HelpBundleFile]


class HelpBundleMade(Open):
    ok: bool
    token: str
    filename: str
    files: list[dict[str, Any]]


class SupportAsk(Open):
    show: bool
    reason: str = Field(description="answered, never_started, too_soon, something_wrong or ready")


@router.get("/help-bundle", response_model=HelpBundleList)
async def help_bundle_contents(principal: CanMakeHelpFile, core: Core) -> dict[str, Any]:
    items = await asyncio.to_thread(helpbundle.plan, core.config)
    return {"files": [item.to_dict() for item in items]}


@router.post("/help-bundle", response_model=HelpBundleMade)
async def make_help_bundle(
    payload: HelpBundleRequest, request: Request, principal: CanMakeHelpFile, core: Core
) -> dict[str, Any]:
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="Look over the file list, then confirm.")
    token, target = helpbundle.new_target(core.config)
    try:
        files = await asyncio.to_thread(helpbundle.build, core.config, target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    audit(core, request, "help_bundle")
    filename = f"command-block-help-{time.strftime('%Y%m%d-%H%M')}.zip"
    return {"ok": True, "token": token, "filename": filename, "files": files}


@router.get("/help-bundle/{token}")
async def download_help_bundle(
    token: str, principal: CanMakeHelpFile, core: Core, filename: str = "help.zip"
) -> FileResponse:
    path = helpbundle.path_for(core.config, token)
    if path is None:
        raise HTTPException(
            status_code=404, detail="That file isn't there any more. Make it again."
        )
    safe = "".join(c for c in filename if c.isalnum() or c in "._-") or "help.zip"
    if not safe.endswith(".zip"):
        safe += ".zip"
    return FileResponse(path, media_type="application/zip", filename=safe)


@router.get("/support-ask", response_model=SupportAsk)
async def support_ask(principal: CanAnswerSupport, core: Core) -> dict[str, Any]:
    # Reads every server's backups, mods and recommendations, so off the event loop.
    return await asyncio.to_thread(supportask.status, core)


@router.post("/support-ask", response_model=SupportAsk)
async def answer_support_ask(
    payload: SupportAskAnswer, request: Request, principal: CanAnswerSupport, core: Core
) -> dict[str, Any]:
    result = await asyncio.to_thread(supportask.answer, core, payload.answer)
    audit(core, request, "support_ask", target=payload.answer)
    return result
