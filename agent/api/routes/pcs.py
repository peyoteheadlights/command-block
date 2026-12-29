"""Your PCs (agent/yourpcs.py): the owner's PCs that share one account.

The /pcs routes are for the apps. The /sync routes are for the owner's
other PCs only: a PC proves itself with its sync key (or, when joining, with
a join code and the owner's password), never with a sign-in.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import waysin
from ...core import AgentCore
from ...discord.botpc import LINK_HEADER
from ...monitoring import answering
from ...security.auth import AccountError
from ...security.permissions import check_bot_link
from ...yourpcs import KEY_HEADER, PC_HEADER, PcError, Refused
from ..deps import CanManageSecurity, CanUseAccount, Core, audit, client_ip
from ..models import Ok, Open

router = APIRouter()


class PcJoinRequest(BaseModel):
    """On the new PC: join the account the link is from."""

    link: str = Field(max_length=1024)
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class SyncJoinRequest(BaseModel):
    """From a new PC to a PC already in the account (agent/yourpcs.py)."""

    code: str = Field(max_length=128)
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    pc: dict[str, Any]
    sync_key: str = Field(max_length=128)


class SyncChangesRequest(BaseModel):
    records: list[dict[str, Any]] = Field(max_length=5000)


class SyncPingRequest(BaseModel):
    """From another of the owner's PCs, for Diagnose server: does this game
    port answer from here? Home network and Tailscale addresses only."""

    protocol: Literal["tcp", "raknet"]
    host: str = Field(max_length=15)
    port: int = Field(ge=1, le=65535)


class BotLinkRequest(BaseModel):
    """From the Bot PC, over a Bot link (agent/discord/botpc.py)."""

    interaction: dict[str, Any] | None = None
    server: str | None = Field(None, max_length=100)
    message: dict[str, Any] | None = None
    data: dict[str, Any] | None = None
    member: str | None = Field(None, max_length=25)
    name: str | None = Field(None, max_length=20)
    servers: list[str] = Field(default_factory=list, max_length=50)
    until: float | None = None


class PcReach(Open):
    state: str = Field(description="this, ok, sending, unreachable or unknown")
    since: float | None = Field(None, description="out of reach since; null when it answers")
    last_reached: float | None = None
    waiting: bool = Field(description="changes saved here that it hasn't got yet")


class PcRow(Open):
    id: str
    name: str
    address: str | None = None
    port: int | None = None
    fingerprint: str | None = None
    this: bool
    reach: PcReach


class PcList(Open):
    this_pc: str
    joined: bool
    pcs: list[PcRow]
    joins: list[dict[str, Any]] | None = Field(None, description="owner only: PCs asking to join")
    resets: list[dict[str, Any]] | None = Field(None, description="owner only: resets to confirm")
    joining: bool | None = None


class JoinLink(Open):
    ok: bool
    url: str
    qr: list[str]
    expires_at: float


class JoinAnswer(Open):
    ok: bool
    waiting: bool | None = None
    allowed: bool | None = None


class SyncChanges(Open):
    records: list[dict[str, Any]]
    seq: int


class BotLinkAnswer(Open):
    ok: bool
    done: bool | None = None
    played: list[dict[str, Any]] | None = None
    members: list[str] | None = None


class SyncTaken(Open):
    ok: bool
    taken: int


class SyncPing(Open):
    connected: bool | None = Field(description="TCP took the connection; null for UDP")
    answer: dict[str, Any] | None = Field(description="The server's own reply, null for none")


class SyncHello(Open):
    pc: str
    signing_key: str
    records: list[dict[str, Any]]
    seq: int


def _said(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/pcs", response_model=PcList)
async def list_pcs(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    return core.pcs.listing(principal)


@router.post("/pcs/link", response_model=JoinLink)
async def join_link(request: Request, principal: CanManageSecurity, core: Core) -> dict[str, Any]:
    """A join link for another PC: works once, for 10 minutes."""
    try:
        made = core.pcs.join_link()
    except PcError as exc:
        raise _said(exc) from exc
    audit(core, request, "pc_join_link")
    return made


@router.post("/pcs/join", response_model=JoinAnswer)
async def join(
    payload: PcJoinRequest, request: Request, principal: CanManageSecurity, core: Core
) -> dict[str, Any]:
    """On the new PC: ask the PC the link is from to take this one in."""
    try:
        answer = await core.pcs.join(payload.link, payload.username, payload.password)
    except PcError as exc:
        raise _said(exc) from exc
    audit(core, request, "pc_join")
    return answer


@router.post("/pcs/joins/{join_id}/{answer}", response_model=JoinAnswer)
async def answer_join(
    join_id: str, answer: str, request: Request, principal: CanManageSecurity, core: Core
) -> dict[str, Any]:
    """ "Allow <PC> to join your account?": allow or refuse."""
    if answer not in ("allow", "refuse"):
        raise HTTPException(status_code=404, detail="Answer allow or refuse.")
    try:
        return core.pcs.answer_join(principal, join_id, answer == "allow")
    except PcError as exc:
        raise _said(exc) from exc


@router.post("/pcs/resets/{pc}/confirm", response_model=Ok)
async def confirm_reset(
    pc: str, request: Request, principal: CanManageSecurity, core: Core
) -> dict[str, Any]:
    """A password reset made on another PC becomes the owner's password on
    every PC."""
    try:
        core.auth.confirm_reset(principal, pc)
    except AccountError as exc:
        raise _said(exc) from exc
    audit(core, request, "owner_reset_confirmed", target=pc)
    return {"ok": True}


@router.delete("/pcs/{pc}", response_model=Ok)
async def remove_pc(
    pc: str, request: Request, principal: CanManageSecurity, core: Core
) -> dict[str, Any]:
    """Remove a PC: its sync key stops working at once."""
    try:
        return core.pcs.remove(principal, pc)
    except PcError as exc:
        raise _said(exc) from exc


# -- from the owner's other PCs --------------------------------------------
def _peer(request: Request, core: AgentCore) -> str:
    core.auth.api_rate.check(f"api:{client_ip(request)}")
    pc = request.headers.get(PC_HEADER, "")
    try:
        core.pcs.check_peer(pc, request.headers.get(KEY_HEADER, ""))
    except Refused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    return pc


@router.post("/sync/join", response_model=JoinAnswer)
async def sync_join(payload: SyncJoinRequest, request: Request, core: Core) -> dict[str, Any]:
    try:
        return core.pcs.request_join(payload.model_dump(), client_ip(request))
    except PcError as exc:
        raise _said(exc) from exc


@router.post("/sync/ping", response_model=SyncPing)
async def sync_ping(payload: SyncPingRequest, request: Request, core: Core) -> dict[str, Any]:
    """Diagnose server on another of the owner's PCs: does this game port
    answer from here? Only home network and Tailscale addresses."""
    _peer(request, core)
    if not waysin.may_ping(payload.host):
        raise HTTPException(status_code=400, detail="Only home network and Tailscale addresses.")
    return await asyncio.to_thread(answering.ping, payload.protocol, payload.host, payload.port)


@router.get("/sync/hello", response_model=SyncHello)
async def sync_hello(request: Request, core: Core) -> dict[str, Any]:
    """A new PC asks whether it was allowed in. 404 tells it to stop asking:
    its request ran out or was refused here."""
    try:
        pc = _peer(request, core)
    except HTTPException as exc:
        if exc.status_code == 403 and not core.pcs.join_waiting(request.headers.get(PC_HEADER, "")):
            raise HTTPException(
                status_code=404, detail="That join request ran out or was refused."
            ) from exc
        raise
    return core.pcs.hello(pc)


@router.get("/sync/changes", response_model=SyncChanges)
async def sync_changes(request: Request, core: Core, since: int = 0) -> dict[str, Any]:
    """What changed here since ``since``, for one of the owner's PCs."""
    return core.pcs.changes_for(_peer(request, core), max(since, 0))


@router.post("/sync/changes", response_model=SyncTaken)
async def sync_receive(payload: SyncChangesRequest, request: Request, core: Core) -> dict[str, Any]:
    """Changes made on (or passed on by) one of the owner's PCs."""
    pc = _peer(request, core)
    return {"ok": True, "taken": core.pcs.receive(pc, payload.records)}


@router.post("/sync/bot/{what}", response_model=BotLinkAnswer)
async def bot_link_call(
    what: str, payload: BotLinkRequest, request: Request, core: Core
) -> dict[str, Any]:
    """What Discord asked about one of this PC's servers, passed on by the
    Bot PC over its Bot link: only what Discord can do (BOT_LINK_CALLS)."""
    core.auth.api_rate.check(f"api:{client_ip(request)}")
    core.botpc.check_link(request.headers.get(PC_HEADER, ""), request.headers.get(LINK_HEADER, ""))
    if what == "interaction":
        from ...discord.commands import on_the_list

        check_bot_link(what, on_the_list(payload.interaction or {}))
    else:
        check_bot_link(what)
    return core.botpc.answer(what, payload.model_dump())
