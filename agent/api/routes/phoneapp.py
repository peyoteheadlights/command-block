"""What the phone app (mobile/) uses that the desktop app doesn't: the alerts
the agent sent, for the app's Notifications tab, and the phone's address on
Google's push service (FCM) or Apple's (APNs), for lock-screen alerts.

The alerts are the same as everywhere else (``notifications.*`` decides
which events send one and how often), kept whether or not any other channel
is turned on. A push only wakes the phone; the words come from here
(agent/notifications/fcm.py).
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator

from ...core import AgentCore
from ...notifications import apns, fcm
from ...security.auth import Principal
from ...security.permissions import can_see_server, may_get_alert
from ..deps import CanUseAccount, CanViewServer, Core, audit
from ..models import Open

router = APIRouter()


class AlertsReadRequest(BaseModel):
    up_to: int = Field(ge=0)


class AppPhoneRequest(BaseModel):
    # The phone's address on Google's push service (FCM), or on Apple's
    # (APNs: hex, as it goes in the address the agent sends to).
    token: str = Field(min_length=20, max_length=4096, pattern=r"^[A-Za-z0-9_:\-]+$")
    platform: Literal["android", "ios"]
    label: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def _apple_address(self) -> AppPhoneRequest:
        if self.platform == "ios" and not all(c in "0123456789abcdefABCDEF" for c in self.token):
            raise ValueError("An iPhone's push address is hex.")
        return self


class DeviceAlertsRequest(BaseModel):
    own: bool
    events: list[str] = Field(default_factory=list, max_length=100)


class AppAlert(Open):
    id: int
    ts: float
    server_id: str | None = None
    event: str
    level: str = Field("info", description="info, success, warn or error")
    title: str
    body: str
    page: str = Field(description="The page in the apps the alert opens")
    url: str = Field(description="Its link, like /#survival/crashes")


class AppAlerts(Open):
    alerts: list[AppAlert]
    latest: int = Field(description="Ask with after=latest next time")
    more: bool = Field(False, description="More alerts are waiting after latest")
    enabled: bool = Field(description="Always false: browser alerts were removed")
    read_up_to: int = Field(0, description="This account has read every alert up to this id")


class AlertsRead(Open):
    read_up_to: int


class AppPhone(Open):
    configured: bool = Field(description="Whether this PC has a Firebase key to send with")
    registered: bool = Field(description="Whether this sign-in has a push address")
    phone: dict[str, Any] | None = None


class DeviceAlerts(Open):
    own: bool = Field(description="Whether this device chose its own alerts (else the shared list)")
    events: dict[str, bool] = Field(description="Each alert, and whether this device gets it")


@router.get("/alerts", response_model=AppAlerts)
async def alerts(
    principal: CanViewServer,
    core: Core,
    after: int | None = Query(None, ge=0, description="Only alerts newer than this id"),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    """Alerts newer than ``after``, oldest first.

    A helper sees only the servers they may use; alerts about the PC itself
    (failed sign-ins, the certificate, the PC's memory) are the owner's. A
    device that chose its own alerts sees only those.
    Without ``after`` nothing old is returned, only where the list is now,
    so a newly paired phone doesn't replay old alerts.
    """
    newest = latest = core.notifier.newest_alert()
    rows: list[dict] = []
    more = False
    if after is not None:
        found = core.notifier.alerts_after(after, limit)
        for row in found:
            if not core.notifier.device_wants(principal.token_hash, row["event"]):
                continue  # this device chose not to get these
            if row["server_id"] is None:
                if not principal.is_owner:
                    continue
            elif not can_see_server(principal, row["server_id"]):
                continue
            elif not may_get_alert(principal, row["event"], row["server_id"]):
                continue
            rows.append(row)
        if len(found) == limit:
            # More are waiting: the next read carries on after the last one.
            latest = found[-1]["id"]
            more = latest < newest
    return {
        "alerts": rows,
        "latest": latest,
        "more": more,
        "enabled": False,
        "read_up_to": core.auth.preferences.alerts_read(principal.user),
    }


@router.post("/alerts/read", response_model=AlertsRead)
async def mark_alerts_read(
    payload: AlertsReadRequest, principal: CanUseAccount, core: Core
) -> dict[str, Any]:
    """This account has read every alert up to ``up_to`` (never past the newest)."""
    newest = core.notifier.newest_alert()
    return {
        "read_up_to": core.auth.preferences.mark_alerts_read(
            principal.user, min(payload.up_to, newest)
        )
    }


async def _phone_state(core: AgentCore, principal: Principal, platform: str = "android") -> dict:
    row = fcm.of_session(core.db, principal.token_hash) if principal.token_hash else None
    service = apns if (row["platform"] if row else platform) == "ios" else fcm
    return {
        "configured": await asyncio.to_thread(service.configured, core.config),
        "registered": row is not None,
        "phone": row,
    }


@router.get("/app/phone", response_model=AppPhone)
async def phone(
    principal: CanUseAccount,
    core: Core,
    platform: Literal["android", "ios"] = Query("android", description="Which push service"),
) -> dict[str, Any]:
    """Whether this PC can send lock-screen alerts to this kind of phone,
    and whether this phone's sign-in has a push address registered."""
    return await _phone_state(core, principal, platform)


@router.put("/app/phone", response_model=AppPhone)
async def register_phone(
    payload: AppPhoneRequest, request: Request, principal: CanUseAccount, core: Core
) -> dict[str, Any]:
    """Remember this phone's push address for this sign-in. It is forgotten
    when the sign-in ends, however it ends."""
    if not principal.token_hash:
        raise HTTPException(status_code=400, detail="Sign in on the phone to get alerts there.")
    if fcm.count(core.db) >= fcm.MAX_PHONES:
        if not fcm.known(core.db, principal.token_hash, payload.token):
            raise HTTPException(
                status_code=409,
                detail=f"{fcm.MAX_PHONES} phones already get alerts. Sign one out first.",
            )
    fcm.register(
        core.db,
        principal.token_hash,
        principal.user,
        payload.token,
        payload.platform,
        payload.label,
    )
    audit(core, request, "app_phone_registered", detail=payload.platform)
    return await _phone_state(core, principal, payload.platform)


@router.delete("/app/phone", response_model=AppPhone)
async def forget_phone(request: Request, principal: CanUseAccount, core: Core) -> dict[str, Any]:
    """Stop lock-screen alerts to this phone (the app's switch turned off)."""
    if principal.token_hash and fcm.forget_session(core.db, principal.token_hash):
        audit(core, request, "app_phone_forgotten")
    return await _phone_state(core, principal)


def _device_alerts(core: AgentCore, principal: Principal) -> dict:
    shared = core.config.notifications.events
    chosen = core.notifier.device_list(principal.token_hash)
    return {
        "own": chosen is not None,
        "events": {
            key: bool(on if chosen is None else key in chosen) for key, on in shared.items()
        },
    }


@router.get("/account/alerts", response_model=DeviceAlerts)
async def device_alerts(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    """The alerts this device gets: the shared list, or its own choice."""
    return _device_alerts(core, principal)


@router.put("/account/alerts", response_model=DeviceAlerts)
async def choose_device_alerts(
    payload: DeviceAlertsRequest, principal: CanUseAccount, core: Core
) -> dict[str, Any]:
    """Follow the shared list again (own false), or pick this device's own."""
    if not principal.token_hash:
        raise HTTPException(status_code=400, detail="Sign in on the device to choose its alerts.")
    known = core.config.notifications.events
    unknown = [key for key in payload.events if key not in known]
    if unknown:
        raise HTTPException(status_code=400, detail=f"{unknown[0]!r} isn't an alert.")
    core.notifier.set_device_list(principal.token_hash, payload.events if payload.own else None)
    return _device_alerts(core, principal)
