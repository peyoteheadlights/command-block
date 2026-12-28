"""The "How friends join" card's addresses, and "Let friends join from the
internet" (agent/internet.py)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import internet, joininfo, playit, protection
from ...config import ConfigError
from ...core import AgentCore, ServerContext
from ...security.auth import Principal
from ..deps import (
    CanChangePcSettings,
    CanChangeServerSettings,
    CanViewServer,
    Core,
    Server,
    audit,
)
from ..errors import respond_as
from ..models import Open

router = APIRouter()
# DuckDNS and No-IP names are the PC's, not one server's (agent/ddns.py).
global_router = APIRouter()


class InternetRequest(BaseModel):
    """Turn "Let friends join from the internet" on or off."""

    on: bool


class InternetTestRequest(BaseModel):
    # True when the owner said yes to sending the address to mcsrvstat.us
    # (asked once, kept for this PC).
    allow_mcsrvstat: bool = False


class WaterdogRequest(BaseModel):
    # playit's config.yml box (tunnel page, Configuration help, WaterdogPE tab).
    # It holds the tunnel's token: never logged or sent back.
    box: str = Field(min_length=1, max_length=64 * 1024)


class DuckDnsRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    token: str = Field(min_length=1, max_length=80)


class NoIpRequest(BaseModel):
    name: str = Field(min_length=1, max_length=253)
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class PhoneTestRequest(BaseModel):
    """The phone app's ping over mobile data."""

    address: str = Field(min_length=1, max_length=64)
    port: int = Field(ge=1, le=65535)
    works: bool


class JoinAddress(Open):
    address: str
    adapter: str
    virtual: bool = Field(description="A virtual adapter, like a VPN or a virtual machine's")


class TailscaleAddress(Open):
    address: str | None = None
    dns_name: str | None = None
    connected: bool | None = Field(None, description="null when it couldn't be read")
    verified: bool
    source: str | None = None
    detail: str | None = None


class JavaJoin(Open):
    port: int
    port_source: str = Field(description="Where the port number was read, in words")
    default_port: bool
    local: list[JoinAddress]
    tailscale: TailscaleAddress


class BedrockJoin(Open):
    port: int | None = Field(None, description="null when it isn't set up yet")
    port_source: str | None = None
    protocol: str
    default_port: bool | None = None
    ready: bool | None = None
    address: str | None = Field(None, description="The Tailscale address; null when unknown")
    local: list[JoinAddress]
    tailscale: TailscaleAddress | None = None
    consoles_note: bool | None = None
    own_server: bool | None = Field(None, description="true for a Bedrock server of its own")


class DdnsNameShort(Open):
    provider: str = Field(description="duckdns or noip")
    name: str


class DdnsName(Open):
    name: str = Field(description="The whole name friends type, like myserver.duckdns.org")
    ip: str | None = Field(None, description="The address the site last set")
    updated_at: float | None = None
    problem: str | None = Field(None, description="Why updates stopped; null when working")


class NoIpName(DdnsName):
    confirm_by: float = Field(description="When No-IP deletes the free name unless confirmed")
    confirm_soon: bool = Field(description="Within a week of confirm_by")


class DdnsState(Open):
    """DuckDNS and No-IP names for this PC's internet address (agent/ddns.py)."""

    duckdns: DdnsName | None = None
    noip: NoIpName | None = None
    duckdns_site: str
    noip_site: str


class InternetReach(Open):
    """ "Let friends join from the internet" (agent/internet.py)."""

    on: bool = False
    known: bool = Field(description="True only once an outside test answered")
    works: bool | None = Field(None, description="The outside test's answer, null when not known")
    tested_by: str | None = Field(None, description="phone or mcsrvstat")
    reason: str | None = Field(
        None,
        description="tested, off, not_running, not_open, no_router, refused, shared (carrier-"
        "grade NAT), private (another router in front), not_tested, not_checked, no_address",
    )
    address: str | None = Field(None, description="The router's internet address, when public")
    port: int | None = None
    local_address: str | None = Field(
        None, description="This PC's home address, for port forwarding"
    )
    problem: str | None = None
    mcsrvstat_ok: bool = False
    playit: str | None = None
    names: list[DdnsNameShort] = Field(
        default_factory=list, description="This PC's DuckDNS / No-IP names that work"
    )


class PlayitTunnel(Open):
    address: str = Field(description="What friends type, as playit shows it")
    destination: str = Field(description="Where playit sends it on this PC, like 127.0.0.1:25565")
    disabled: bool = False
    reason: str | None = Field(None, description="playit's words for why it's off")


class PlayitWay(Open):
    kind: str = Field(
        description="java, bedrock for Geyser's port, nethernet for WaterdogPE's (plain Bedrock)"
    )
    local_port: int = Field(description="The port the tunnel must send to")
    tunnel: PlayitTunnel | None = Field(None, description="null until made on playit.gg")


class WaterdogState(Open):
    """WaterdogPE in front of a plain Bedrock server (agent/waterdog.py). Never the token."""

    state: str = Field(description="server_off, starting, registered (playit sees it), stopped")
    listen_port: int = Field(description="WaterdogPE's port")
    media_port: int = Field(description="NetherNet's UDP port: the tunnel's local port")
    server_port: int = Field(description="The Bedrock server's own port now")
    list_on: bool = Field(description="The Companion plugin keeps the allow list")


class PlayitState(Open):
    """playit.gg on this PC, for one server (agent/playit.py)."""

    on: bool = Field(description="The owner chose Use playit.gg")
    phase: str | None = Field(
        None,
        description="playit's program: not_installed, stopped, waiting_for_secret (not "
        "linked), has_invalid_secret, disabled_over_limit, starting, running, stopping, error",
    )
    problem: str | None = Field(None, description="playit's own words when not running")
    down: bool = Field(False, description="It stopped after being in use (one alert was sent)")
    claim: dict[str, Any] | None = Field(
        None, description="The link step: url, state (waiting, rejected, expired, failed), detail"
    )
    ways: list[PlayitWay] = Field(default_factory=list)
    supported: bool = Field(True, description="Always true now (kept for older apps)")
    plain_bedrock: bool = Field(False, description="A Bedrock server: needs WaterdogPE first")
    waterdog: WaterdogState | None = Field(
        None, description="A plain Bedrock server behind WaterdogPE; null when not set up"
    )
    internet_off: bool = Field(
        False, description="Only after setting up WaterdogPE: the router switch was turned off"
    )
    proxy: str = Field(description="What Proxy Protocol the tunnel needs: v2 or none")
    new_tunnel: str = Field(description="The page that makes a tunnel")
    site: str
    test: dict[str, Any] | None = Field(None, description="The outside test on the tunnel")
    mcsrvstat_ok: bool = False
    stop_problem: str | None = Field(None, description="Only after Stop, when playit didn't answer")


class JoinInfo(Open):
    java: JavaJoin | None = Field(None, description="null for a Bedrock server")
    bedrock: BedrockJoin | None = Field(None, description="null when Bedrock players can't join")
    internet: InternetReach
    running: bool


@router.get("/join", response_model=JoinInfo)
async def how_to_join(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """The addresses and port friends type into Minecraft, read from this
    PC. Asking Tailscale runs its command, so not on the event loop."""
    return await asyncio.to_thread(joininfo.join_info, ctx)


def _owner(principal: Principal) -> None:
    if not principal.is_owner:
        raise HTTPException(status_code=403, detail="Only the owner can open the router port.")


@router.get("/internet", response_model=InternetReach)
async def internet_status(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return await asyncio.to_thread(internet.summary, ctx)


@router.put("/internet", response_model=InternetReach)
async def internet_switch(
    payload: InternetRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """On: the router opens the game ports now if the server runs, and on
    every start. Off: closed at once."""
    _owner(principal)
    if payload.on and ctx.core.waterdog.of(ctx):
        raise HTTPException(
            status_code=409,
            detail="This server is behind WaterdogPE for playit.gg. Its own port lets players "
            "in without the Xbox sign-in check, so the router won't open it.",
        )
    previous = ctx.config.server.internet
    ctx.config.set("server.internet", payload.on)
    try:
        ctx.config.section("server")
        ctx.config.save()
    except (ConfigError, OSError) as exc:
        ctx.config.set("server.internet", previous)
        raise HTTPException(status_code=500, detail=f"Couldn't save the setting: {exc}") from exc
    audit(ctx, request, "internet_on" if payload.on else "internet_off")
    if payload.on and ctx.server.running:
        await protection.router_open(ctx)
    elif not payload.on:
        await protection.router_close(ctx)
    await ctx.core.download_link.ensure()  # the link's own router port, server running or not
    return await asyncio.to_thread(internet.summary, ctx)


def _allow_mcsrvstat(ctx: ServerContext, payload: InternetTestRequest) -> None:
    """The owner says yes once: the test sends the server's address there."""
    if payload.allow_mcsrvstat:
        ctx.core.db.set_setting(internet.MCSRVSTAT_OK, True)
    if not ctx.core.db.get_setting(internet.MCSRVSTAT_OK, False):
        raise HTTPException(status_code=409, detail="Say yes to asking mcsrvstat.us first.")


@router.post("/internet/test", response_model=InternetReach)
async def internet_test(
    payload: InternetTestRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """Test from the internet through mcsrvstat.us. Asked once: it sends the
    server's internet address to that site (PRIVACY.md)."""
    _owner(principal)
    _allow_mcsrvstat(ctx, payload)
    if not internet.public_address(ctx):
        raise HTTPException(
            status_code=409, detail="The router hasn't given an internet address yet."
        )
    await internet.test_with_mcsrvstat(ctx)
    audit(ctx, request, "internet_test")
    return await asyncio.to_thread(internet.summary, ctx)


@router.post("/internet/phone-test", response_model=InternetReach)
async def internet_phone_test(
    payload: PhoneTestRequest, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """The phone app pinged the internet address over mobile data (Wi-Fi off)."""
    internet.phone_test(ctx, payload.address, payload.port, payload.works)
    return await asyncio.to_thread(internet.summary, ctx)


# ---------------------------------------------------------------- playit.gg
# One program for the whole PC; each server asks for its own tunnels.
async def _playit(ctx: ServerContext, principal: Principal) -> dict:
    try:
        await ctx.core.playit.refresh()
    except TimeoutError:
        pass  # the program hangs: the last answer stands
    found = ctx.core.playit.summary(ctx)
    if not principal.is_owner:
        # Whoever opens the claim page links the program to their own playit
        # account, and a guest account's login link opens it: owner only.
        found["claim"] = found["claim"] and {**found["claim"], "url": ""}
        found["new_tunnel"] = playit.NEW_TUNNEL
    return found


@router.get("/playit", response_model=PlayitState)
async def playit_status(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return await _playit(ctx, principal)


@router.post("/playit/{action}", response_model=PlayitState)
async def playit_action(
    action: Literal["use", "reconnect", "stop"],
    request: Request,
    principal: CanChangePcSettings,
    ctx: Server,
) -> dict[str, Any]:
    """use: link the installed program (or carry on if it is linked).
    reconnect: playit's own ``playit start``. stop: unlink it, its tunnels stop."""
    _owner(principal)
    found = ctx.core.playit
    problem = None
    try:
        if action == "use":
            await found.use()
        elif action == "reconnect":
            await found.reconnect()
        else:
            problem = await found.stop()
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="playit didn't answer.") from exc
    audit(ctx.core, request, f"playit_{action}")
    return {**await _playit(ctx, principal), "stop_problem": problem}


@router.post("/playit-test", response_model=PlayitState)
async def playit_test(
    payload: InternetTestRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """Test the tunnel from the internet through mcsrvstat.us (asked once, as above)."""
    _owner(principal)
    _allow_mcsrvstat(ctx, payload)
    if ctx.config.server_type.edition == "bedrock":
        # mcsrvstat.us asks the old Bedrock way (RakNet), which a NetherNet
        # tunnel doesn't answer: its "no" would be a guess.
        raise HTTPException(
            status_code=409,
            detail="mcsrvstat.us can't test Bedrock's new connection (NetherNet). Join from a "
            "phone on mobile data instead.",
        )
    await _playit(ctx, principal)
    address = ctx.core.playit.tunnel_address(ctx)
    if not address:
        raise HTTPException(status_code=409, detail="This server has no playit tunnel yet.")
    await playit.test_tunnel(ctx, address)
    audit(ctx, request, "playit_test")
    return ctx.core.playit.summary(ctx)


@router.post("/playit-bedrock", response_model=PlayitState)
async def playit_bedrock(
    payload: WaterdogRequest, request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """A plain Bedrock server goes behind WaterdogPE for playit's NetherNet
    tunnel: downloads WaterdogPE and the Companion's allow list plugin (the
    owner's click, house rule 2) and moves the server to the box's port."""
    _owner(principal)
    ctx.require_free()
    done = await ctx.core.waterdog.use(ctx, payload.box, principal.user)
    audit(ctx, request, "waterdog_on")
    return {**await _playit(ctx, principal), "internet_off": done["internet_off"]}


@router.delete("/playit-bedrock", response_model=PlayitState)
async def playit_bedrock_off(
    request: Request, principal: CanChangeServerSettings, ctx: Server
) -> dict[str, Any]:
    """Back to the server's own port and allow list; WaterdogPE's folder goes."""
    _owner(principal)
    ctx.require_free()
    await ctx.core.waterdog.stop_using(ctx, principal.user)
    audit(ctx, request, "waterdog_off")
    return await _playit(ctx, principal)


# ---------------------------------------------------------------- DuckDNS and No-IP
@global_router.get("/ddns", response_model=DdnsState)
async def ddns_status(principal: CanViewServer, core: Core) -> dict[str, Any]:
    return core.ddns.status()


async def _ddns_save(
    core: AgentCore, request: Request, action: str, save: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    found = await save()
    core.ddns.ensure_running()
    audit(core, request, action)
    return found


@global_router.put("/ddns/duckdns", response_model=DdnsState)
async def ddns_duckdns(
    payload: DuckDnsRequest, request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    """Saved only after DuckDNS said OK to the name and token."""
    _owner(principal)
    save = partial(core.ddns.save_duckdns, payload.name, payload.token)
    return await _ddns_save(core, request, "duckdns_saved", save)


@global_router.put("/ddns/noip", response_model=DdnsState)
async def ddns_noip(
    payload: NoIpRequest, request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    """Saved only after No-IP said good (or nochg) to the name and sign-in."""
    _owner(principal)
    save = partial(core.ddns.save_noip, payload.name, payload.username, payload.password)
    return await _ddns_save(core, request, "noip_saved", save)


@global_router.post("/ddns/noip/confirmed", response_model=DdnsState)
async def ddns_noip_confirmed(principal: CanChangePcSettings, core: Core) -> dict[str, Any]:
    """The owner confirmed the name on noip.com: the 30 days start again."""
    _owner(principal)
    with respond_as(409):
        return core.ddns.noip_confirmed()


@global_router.delete("/ddns/{kind}", response_model=DdnsState)
async def ddns_remove(
    kind: str, request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    """Forgets the name and its token or sign-in. The name stays on the site."""
    _owner(principal)
    if kind not in ("duckdns", "noip"):
        raise HTTPException(status_code=404, detail="No such name.")
    audit(core, request, f"{kind}_removed")
    return core.ddns.remove(kind)
