"""Sessions, TLS certificate facts and the audit log."""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import protection, tailscale_share
from ...core import AgentCore
from ...databridge import FROM as RELAY_APP
from ...tailscale import tailscale_status
from ...tailscale_watch import TAILSCALE_RANGE
from ..deps import CanChangePcSettings, CanManageSecurity, CanViewSecurity, Core, audit
from ..models import Open

router = APIRouter()


class ShareKeyRequest(BaseModel):
    kind: Literal["oauth", "token"]
    secret: str = Field(min_length=10, max_length=300)
    client_id: str | None = Field(default=None, max_length=100)


class AppsReachRequest(BaseModel):
    relay: bool | None = None
    tailscale: bool | None = None
    moderators_direct: bool | None = None


class ShareKey(Open):
    saved: bool
    kind: str | None = Field(None, description="oauth or token")
    expires_at: float | None = Field(None, description="When an API token runs out, if known")
    expiring: bool = Field(False, description="Runs out within a week")
    revoke_page: str | None = Field(None, description="After Remove key: where to revoke it")


class ShareLink(Open):
    url: str = Field(description="A one-time Tailscale share link for this PC")


class FractureiserCheck(Open):
    found: list[str] = Field(description="Known markers found on this PC; empty: none found")
    checked: list[str] = Field(description="What was looked at")


class SecurityOverview(Open):
    agent_connected: bool
    tls: dict[str, Any] = Field(description="The certificate as read from disk")
    https_enabled: bool
    hostname: str | None = None
    tailscale: dict[str, Any]
    authentication: dict[str, Any]
    active_sessions: list[dict[str, Any]]
    failed_logins_24h: int
    bind_address: str


class AuditLog(Open):
    entries: list[dict[str, Any]] = Field(description="Newest first")


class SessionsRevoked(Open):
    ok: bool
    revoked: int


class TailscaleState(Open):
    moving: bool = Field(description="the desktop app's Tailscale step asked the agent to move")
    skipped: bool
    moved: bool = Field(description="the agent listens on its Tailscale address")
    restarting: bool = Field(False, description="it just moved and is restarting to listen there")
    address: str | None = None
    installed: bool | None = None
    connected: bool | None = Field(None, description="what Tailscale says; null when unknown")
    account: str | None = None
    error: str | None = None


class AppsReach(Open):
    relay: bool = Field(description="apps reach this PC through the meeting point")
    tailscale: bool = Field(description="the agent listens on its Tailscale address")
    tailscale_moving: bool
    moderators_direct: bool = Field(
        description="moderators' apps may get this PC's own addresses, not only relay ones"
    )
    meeting_point_set: bool = Field(description="network.meeting_point has an address")
    state: str = Field(
        description="the meeting point: off, connecting, connected, cant_reach, "
        "wrong_secret, replaced or broken"
    )
    usage: dict[str, Any] | None = Field(
        None, description="the meeting point's count for today: connections, turn, resetAt"
    )


@router.get("/security", response_model=SecurityOverview)
async def security_overview(principal: CanViewSecurity, core: Core) -> dict[str, Any]:
    return {
        "agent_connected": True,
        "tls": core.metrics.certificate_status(),
        "https_enabled": core.config.tls_enabled,
        "hostname": core.config.tls_hostname or None,
        "tailscale": await asyncio.to_thread(core.metrics.tailscale_status),
        "authentication": {
            "enabled": core.auth.configured,
            "session_hours": core.config.security.session_hours,
            "api_token_configured": bool(core.config.api_token),
        },
        "active_sessions": core.auth.sessions.active(),
        "failed_logins_24h": core.auth.lockouts.failed_count(24),
        "bind_address": f"{core.config.network.host}:{core.config.network.port}",
    }


@router.get("/security/audit", response_model=AuditLog)
async def audit_log(principal: CanViewSecurity, core: Core, limit: int = 100) -> dict[str, Any]:
    limit = max(1, min(int(limit), 500))
    return {"entries": core.db.audit_entries(limit)}


@router.post("/security/revoke-sessions", response_model=SessionsRevoked)
async def revoke_sessions(
    request: Request, principal: CanManageSecurity, core: Core
) -> dict[str, Any]:
    count = core.auth.sessions.revoke_all()
    audit(core, request, "revoke_all_sessions", detail=str(count))
    return {"ok": True, "revoked": count}


@router.get("/security/tls", deprecated=True, response_model=None)
async def tls_status(principal: CanViewSecurity, core: Core) -> dict[str, Any]:
    """Certificate facts read from disk.

    Only metadata is returned. The private key is never read into a response,
    never logged, and has no endpoint of its own - the only thing reported
    about it is whether its public half matches the certificate.
    """
    return {
        "enabled": core.config.tls_enabled,
        "certificate": core.metrics.certificate_status(),
        "hostname": core.config.tls_hostname or None,
        "hsts": core.config.tls.hsts,
        "http_redirect": core.config.tls.http_redirect,
        "renewal": "Run 'python -m installer.make_certs --renew' on the server PC. "
        "Tailscale-issued certificates renew automatically.",
    }


# The desktop app's Tailscale step. Installing and signing in to Tailscale is
# done by the desktop app; the agent only moves once Tailscale says connected.
@router.get("/tailscale", response_model=TailscaleState)
async def tailscale_state(principal: CanChangePcSettings, core: Core) -> dict[str, Any]:
    return await core.tailscale.status()


@router.post("/tailscale/move", response_model=TailscaleState)
async def tailscale_move(
    request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    state = await core.tailscale.start_move()
    audit(core, request, "tailscale_move", detail=state["address"] or "waiting")
    return state


@router.post("/tailscale/skip", response_model=TailscaleState)
async def tailscale_skip(
    request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    audit(core, request, "tailscale_skip")
    return core.tailscale.skip()


# "How apps reach this PC": Relay (the meeting point), Tailscale, both, or
# neither, which leaves home network only.
def _apps_reach(core: AgentCore) -> dict:
    network = core.config.network
    point = core.meeting_point.status()
    return {
        "relay": network.relay,
        "tailscale": core.tailscale.moved,
        "tailscale_moving": core.tailscale.moving,
        "moderators_direct": network.moderators_direct,
        "meeting_point_set": bool(network.meeting_point.strip()),
        "state": point["state"],
        "usage": point["usage"],
    }


@router.get("/apps-reach", response_model=AppsReach)
async def apps_reach(principal: CanChangePcSettings, core: Core) -> dict[str, Any]:
    return _apps_reach(core)


CUT_OFF = "This app is connected that way, so turning it off would cut it off. Do it on the home Wi-Fi or on the PC."


def _on_tailscale(host: str) -> bool:
    try:
        return ipaddress.ip_address(host) in TAILSCALE_RANGE
    except ValueError:
        return False


@router.put("/apps-reach", response_model=AppsReach)
async def set_apps_reach(
    payload: AppsReachRequest, request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    # Turning off the road this app came in on would cut it off with no way
    # back from afar, so that one has to be done at home or on the PC.
    came = request.client.host if request.client else ""
    if payload.relay is False and came == RELAY_APP:
        raise HTTPException(409, CUT_OFF)
    if payload.tailscale is False and _on_tailscale(came):
        raise HTTPException(409, CUT_OFF)
    if payload.relay is not None and payload.relay != core.config.network.relay:
        core.config.set("network.relay", payload.relay)
        await asyncio.to_thread(core.config.save)
        if payload.relay:
            core.meeting_point.start()
        else:
            await core.meeting_point.stop()
        audit(core, request, "apps_reach", detail=f"relay {'on' if payload.relay else 'off'}")
    if (
        payload.moderators_direct is not None
        and payload.moderators_direct != core.config.network.moderators_direct
    ):
        core.config.set("network.moderators_direct", payload.moderators_direct)
        await asyncio.to_thread(core.config.save)
        word = "on" if payload.moderators_direct else "off"
        audit(core, request, "apps_reach", detail=f"moderators direct {word}")
    if payload.tailscale is True:
        await core.tailscale.start_move()
        audit(core, request, "apps_reach", detail="tailscale on")
    elif payload.tailscale is False and (core.tailscale.moved or core.tailscale.moving):
        await core.tailscale.leave()
        audit(core, request, "apps_reach", detail="tailscale off")
    return _apps_reach(core)


# Share links for moderator invites, made through Tailscale's API with a key
# the owner saved once (Technical). agent/tailscale_share.py.
async def _tailscale_address(core: AgentCore) -> str:
    if core.tailscale.moved:
        return core.config.network.host
    report = await asyncio.to_thread(tailscale_status)
    ipv4 = next((a for a in report.get("addresses") or [] if ":" not in a), None)
    if not report.get("connected") or not ipv4:
        raise HTTPException(409, "Tailscale isn't connected on this PC.")
    return ipv4


@router.get("/tailscale/share-key", response_model=ShareKey)
async def share_key(principal: CanChangePcSettings, core: Core) -> dict[str, Any]:
    return tailscale_share.state(core.config)


@router.put("/tailscale/share-key", response_model=ShareKey)
async def save_share_key(
    payload: ShareKeyRequest, request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    """Checked with Tailscale first: it must find this PC with the key."""
    address = await _tailscale_address(core)
    state = await tailscale_share.save(
        core.config, address, payload.kind, payload.secret, payload.client_id
    )
    audit(core, request, "tailscale_key_saved", detail=payload.kind)
    return state


@router.delete("/tailscale/share-key", response_model=ShareKey)
async def remove_share_key(
    request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    audit(core, request, "tailscale_key_removed")
    return tailscale_share.remove(core.config)


@router.post("/tailscale/share-link", response_model=ShareLink)
async def make_share_link(
    request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    address = await _tailscale_address(core)
    url = await tailscale_share.make_link(core.config, address)
    audit(core, request, "tailscale_share_link")
    return {"url": url}


@router.post("/security/fractureiser-check", response_model=FractureiserCheck)
async def fractureiser_check(
    request: Request, principal: CanViewSecurity, core: Core
) -> dict[str, list[str]]:
    """Look for the known fractureiser markers on this PC. Read only: it
    never deletes or changes anything, and finding none isn't a clean bill."""
    result = await asyncio.to_thread(protection.fractureiser_check)
    audit(core, request, "fractureiser_check", detail=f"{len(result['found'])} found")
    return result
