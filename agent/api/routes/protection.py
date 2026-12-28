"""The Protection card and its one-click fixes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import anticheat, joinguard, protection
from ...security.permissions import on_server
from ..deps import CanChangeServerSettings, CanViewServer, Server, audit
from ..models import Ok, Open

router = APIRouter()


class ProtectionFixRequest(BaseModel):
    """One fix from the Protection card, and for "change_port" the port
    (else the next free one)."""

    fix: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    port: int | None = Field(None, ge=1024, le=65535)


class JoinLaunchRequest(BaseModel):
    """Launch mode: how long (1 hour to 7 days) and how many players are expected."""

    hours: float = Field(24, ge=1, le=168)
    players: int = Field(ge=1, le=100000)


class JoinBlockRequest(BaseModel):
    address: str = Field(min_length=2, max_length=64)


class ProtectionLine(Open):
    id: str
    level: str = Field(description="worst, problem, suggest or info")
    words: str = Field(description="Its key in shared/strings.json")
    values: dict[str, Any]
    fix: str | None = Field(None, description="The fix id this account may use, or null")
    permission: str | None = None
    addons: list[dict[str, Any]] = Field(
        description="Add-ons to offer: project, name, small (a small community project)"
    )
    link: str | None = None
    technical: bool = Field(description="Only shown in Technical mode")


class ProtectionCard(Open):
    lines: list[ProtectionLine]
    running: bool


class AntiCheatFree(Open):
    id: str
    name: str
    project: str = Field(description="Its Modrinth project, for the normal add-on install")
    on: bool = Field(description="It is in and turned on")
    warning: bool = Field(description="Fabric with mods players need: try it with a friend first")


class AntiCheatPaid(Open):
    id: str
    name: str
    on: bool
    link: str = Field(description="The seller's page")
    setup: str | None = Field(None, description="The seller's own setup steps")
    price: str | None = Field(None, description="Like 19.99 USD; null: no price was read")
    checked: str | None = Field(None, description="When the price was read, like 14 November 2026")


class AntiCheat(Open):
    supported: bool = Field(description="False: no anti-cheat runs on this server type")
    installed: list[str] = Field(description="The anti-cheats that are in, by name")
    free: list[AntiCheatFree]
    paid: list[AntiCheatPaid]
    may_install: bool = False
    may_add_own_jar: bool = False


class ProtectionFixed(Open):
    ok: bool
    fix: str
    undo: dict[str, Any] | None = None


class JoinProtectionStatus(Open):
    on: bool = Field(description="The setting")
    running: bool = Field(description="The guard holds the port for the running server now")
    restart_needed: bool
    why_not: str | None = Field(None, description="java_only or start_command, or null")
    blocked_today: int = Field(description="Connections turned away today")
    size: str = Field(description="small or big, as used now")
    limits: dict[str, int]
    launch_until: float | None = None
    real_addresses: bool | None = Field(
        None, description="The server gets PROXY headers; null when the guard isn't running"
    )
    playit_seen: bool = Field(description="playit sent a real address within 7 days")
    asleep: bool = Field(description="Answering for a slept server")


class JoinBlock(Open):
    address: str
    until: float | None = Field(None, description="null: stays until removed")
    why: str
    by: str


class JoinLogRow(Open):
    name: str
    address: str = Field(description="Masked, like 1.2.x.x")
    result: str
    ts: float


class JoinProtection(Open):
    status: JoinProtectionStatus
    blocks: list[JoinBlock]
    log: list[JoinLogRow]


@router.get("/protection", response_model=ProtectionCard)
async def protection_card(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """How this server is set up, read from its own files, with the fixes
    this account may use."""
    return await protection.card(ctx, on_server(principal, ctx.server_id))


@router.post("/protection/fix", response_model=ProtectionFixed)
async def protection_fix(
    payload: ProtectionFixRequest, request: Request, principal: CanViewServer, ctx: Server
) -> dict[str, Any]:
    """One fix from the card. Each fix needs its own permission, checked here."""
    body = {"port": payload.port} if payload.port else {}
    result = await protection.fix(
        ctx, payload.fix, on_server(principal, ctx.server_id), principal.user, body
    )
    audit(ctx, request, "protection_fix", target=payload.fix)
    return {"ok": True, "fix": payload.fix, **result}


@router.get("/anticheat", response_model=AntiCheat)
async def anticheat_picker(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """The anti-cheat picker: free ones to install, paid ones to buy on the
    seller's site (a price read at most once a day), or your own jar.
    Installing goes through /mods/install
    and /mods/upload, with their own permission checks."""
    await anticheat.read_prices(ctx)
    return await asyncio.to_thread(anticheat.picker, ctx, on_server(principal, ctx.server_id))


# ---------------------------------------------------------------- Join protection
@router.get("/join-protection", response_model=JoinProtection)
async def join_protection(principal: CanChangeServerSettings, ctx: Server) -> dict[str, Any]:
    """What Join protection is doing, its block list and the name-to-address
    log (addresses masked). Turning it on and off is in Server settings."""
    hub = ctx.core.guard
    status = await asyncio.to_thread(hub.status, ctx)
    return {"status": status, **await asyncio.to_thread(hub.technical, ctx)}


@router.post("/join-protection/launch", response_model=Ok)
async def start_launch(
    payload: JoinLaunchRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    if not await asyncio.to_thread(joinguard.set_up, ctx):
        raise HTTPException(
            status_code=400,
            detail="Launch mode is for a server that's already set up. Start it once so "
            "its world is made first.",
        )
    await ctx.core.guard.start_launch(ctx, payload.hours, payload.players)
    audit(ctx, request, "launch_mode", detail=f"{payload.hours:g} h, {payload.players} players")
    return {"ok": True}


@router.delete("/join-protection/launch", response_model=Ok)
async def end_launch(
    request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    await ctx.core.guard.end_launch(ctx)
    audit(ctx, request, "launch_mode_end")
    return {"ok": True}


def _address(text: str) -> str:
    try:
        return joinguard.address_key(text)
    except ValueError:
        raise HTTPException(status_code=400, detail="That isn't an address.") from None


@router.post("/join-protection/blocks", response_model=Ok)
async def add_block(
    payload: JoinBlockRequest, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """A block the owner adds: it stays until removed."""
    address = _address(payload.address)
    await asyncio.to_thread(ctx.core.guard.block, ctx, address, principal.user)
    return {"ok": True}


@router.delete("/join-protection/blocks", response_model=Ok)
async def remove_block(
    payload: JoinBlockRequest, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    address = _address(payload.address)
    await asyncio.to_thread(ctx.core.guard.unblock, ctx, address, principal.user)
    return {"ok": True}
