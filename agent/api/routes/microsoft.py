"""Sign in with Microsoft, for Diagnose server's joins with the owner's own
account (agent/microsoft.py). Owner only; no answer ever holds the sign-in
itself, only the names and the code to type.

HeadlessMC's own sign-in, for the join with all mods (agent/headlessmc.py),
is here too: same rules."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import Field

from ..deps import CanUseMicrosoft, Core, audit
from ..models import Open

router = APIRouter()


class MicrosoftStatus(Open):
    signed_in: bool
    java_name: str | None = Field(
        description="Minecraft: Java Edition name, if the account has one"
    )
    gamertag: str | None = Field(description="Xbox gamertag, if it could be read")
    code: str | None = Field(description="While signing in: the code to type on Microsoft's page")
    url: str | None = Field(description="While signing in: where to type it")
    error: str | None = Field(description="Why the last sign-in didn't finish")


class HeadlessMcStatus(Open):
    signed_in: bool
    name: str | None = Field(description="The Minecraft name HeadlessMC signed in with")
    code: str | None = Field(description="While signing in: the code to type on Microsoft's page")
    url: str | None = Field(description="While signing in: the page to open (holds the code)")
    error: str | None = Field(description="Why the last sign-in didn't finish")


@router.get("/microsoft", response_model=MicrosoftStatus)
async def microsoft_status(principal: CanUseMicrosoft, core: Core) -> dict[str, Any]:
    """Signed in or not, the names, and the code while a sign-in waits for it."""
    return core.microsoft.status()


@router.post("/microsoft/sign-in", response_model=MicrosoftStatus)
async def microsoft_sign_in(
    request: Request, principal: CanUseMicrosoft, core: Core
) -> dict[str, Any]:
    """Start a sign-in: answers with the code to type on Microsoft's page.
    Ask GET /microsoft until signed_in (or error)."""
    status = await core.microsoft.sign_in()
    audit(core, request, "microsoft_sign_in", result="ok" if not status["error"] else "failed")
    return status


@router.post("/microsoft/sign-out", response_model=MicrosoftStatus)
async def microsoft_sign_out(
    request: Request, principal: CanUseMicrosoft, core: Core
) -> dict[str, Any]:
    """Forget the sign-in on this PC."""
    core.microsoft.sign_out()
    audit(core, request, "microsoft_sign_out")
    return core.microsoft.status()


@router.get("/headlessmc", response_model=HeadlessMcStatus)
async def headlessmc_status(principal: CanUseMicrosoft, core: Core) -> dict[str, Any]:
    """HeadlessMC signed in or not, its name, and the page while a sign-in waits."""
    return core.headlessmc.status()


@router.post("/headlessmc/sign-in", response_model=HeadlessMcStatus)
async def headlessmc_sign_in(
    request: Request, principal: CanUseMicrosoft, core: Core
) -> dict[str, Any]:
    """Start HeadlessMC's sign-in (it is downloaded first, the first time):
    answers with the page to open. Ask GET /headlessmc until signed_in."""
    status = await core.headlessmc.sign_in()
    audit(core, request, "headlessmc_sign_in", result="ok" if not status["error"] else "failed")
    return status


@router.post("/headlessmc/sign-out", response_model=HeadlessMcStatus)
async def headlessmc_sign_out(
    request: Request, principal: CanUseMicrosoft, core: Core
) -> dict[str, Any]:
    """Forget HeadlessMC's sign-in on this PC."""
    core.headlessmc.sign_out()
    audit(core, request, "headlessmc_sign_out")
    return core.headlessmc.status()
