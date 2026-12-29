"""Liveness probe and sign-in. The only routes that need no token are
/api/health, /api/auth/login, the installer's one-time sign-in and the two
invite routes (an invite is what lets a new moderator in)."""

from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import API_VERSION
from ...core import AgentCore
from ...events import Event
from ...security.auth import (
    PLAYED_BY_DEFAULT,
    InviteError,
    Principal,
    token_hash,
)
from ...security.permissions import (
    SERVER_PERMISSIONS,
    can_see_server,
    held_anywhere,
    legacy_names,
    on_server,
)
from ..deps import CanChangePcSettings, CanUseAccount, Core, audit, client_ip
from ..models import Ok, Open

router = APIRouter()


class OneTimeSignInRequest(BaseModel):
    code: str = Field(max_length=128)
    device: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    label: str = Field(default="", max_length=80)
    # "Keep me signed in on this device", and what to call the device on
    # the Security page (the phone app sends its name; else label is used).
    remember: bool = False
    device: str = Field(default="", max_length=80)
    # Only the phone apps (phone) and the desktop app (app) send these: their
    # kept sign-in lasts until signed out. Any other sign-in ends after
    # remember_days.
    phone: bool = False
    app: bool = False


class PreferencesRequest(BaseModel):
    mode: Literal["simple", "technical"] | None = None
    theme: Literal["system", "light", "dark", "graphite", "contrast"] | None = None
    tips: Literal["on", "off"] | None = None


class WelcomeRequest(BaseModel):
    # None: "I know what I'm doing".
    first_time: bool | None = None
    kinds: list[Literal["vanilla", "mods", "plugins", "bedrock"]] = Field(
        default_factory=list, max_length=4
    )
    played_by: Literal["", "friends", "kids", "community"] = ""
    # False (PC settings): change the answers only, not the mode and tips.
    set_defaults: bool = True


class HideRequest(BaseModel):
    # A warning's or tip's words key, like "new.farms_warning".
    key: str = Field(pattern=r"^[a-z0-9_.]{1,80}$")


class InviteCheckRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class InviteAcceptRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    password: str = Field(max_length=256)
    # The phone's name, shown with the other signed-in devices.
    device: str = Field(default="", max_length=80)


class PasswordChangeRequest(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


class LoginResult(Open):
    token: str = Field(description="Send as 'Authorization: Bearer <token>'")
    user: str
    expires_at: float | None = Field(
        description="null for a phone's sign-in: it lasts until signed out"
    )
    role: str = Field(description="owner or helper")
    remember: bool


class Preferences(Open):
    mode: str = Field(description="simple or technical")
    theme: str = Field(description="system, light, dark, graphite or contrast")
    tips: str = Field(default="on", description="on or off")


class Welcome(Open):
    answered: bool = Field(description="The first-run questions were answered or skipped")
    first_time: bool | None = Field(description='null: "I know what I\'m doing"')
    kinds: list[str] = Field(description="Kinds made before: vanilla, mods, plugins, bedrock")
    played_by: str = Field(
        description="This PC's default for new servers: friends, kids, community or empty"
    )


class Hidden(Open):
    hidden: list[str] = Field(description='Warnings and tips hidden with "Don\'t show again"')


class Me(Open):
    user: str
    kind: str
    expires_at: float | None = None
    role: str = Field(description="owner or helper (a moderator)")
    servers: list[str] | None = Field(
        None, description="A moderator's servers; null for every server"
    )
    permissions: list[str] = Field(
        description="Every permission held on at least one server, plus the account's own; "
        "the list apps released before per-server permissions read"
    )
    account_permissions: list[str] = Field(
        description="Permissions that don't belong to one server"
    )
    server_permissions: dict[str, list[str]] = Field(
        description="What this account may do on each server it can see, by server id"
    )
    preferences: dict[str, Any]
    hidden: list[str] = Field(
        default_factory=list,
        description='Warnings and tips this account hid with "Don\'t show again"',
    )


class Health(Open):
    ok: bool
    auth_configured: bool | None = None
    api_version: int = Field(description="The API version; see /api/version and CHANGELOG.md")


class Device(Open):
    id: str = Field(description="Use it to sign this device out")
    user: str
    label: str | None = None
    created_at: float | None = None
    last_used: float | None = None
    expires_at: float | None = None
    source_ip: str | None = None
    remember: bool = False
    current: bool = False


class DeviceList(Open):
    sessions: list[Device]
    remember_days: float | None = None


class InviteCheck(Open):
    username: str
    expires_at: float


class Rotated(Open):
    token: str = Field(description="The new one; the old one stops working")
    expires_at: float | None = Field(description="null for a sign-in kept until signed out")


@router.get("/health", response_model=Health)
async def health(core: Core) -> dict[str, Any]:
    """Unauthenticated liveness probe. Deliberately reveals nothing."""
    return {
        "ok": True,
        "agent_uptime": time.time() - core.started_at,
        "auth_configured": core.auth.configured,
        # Lets a phone app say "update the app" before anyone signs in.
        "api_version": API_VERSION,
    }


@router.post("/auth/login", response_model=LoginResult)
async def login(payload: LoginRequest, request: Request, core: Core) -> dict[str, Any]:
    return core.auth.login(
        payload.username,
        payload.password,
        source_ip=client_ip(request),
        label=payload.device or payload.label,
        remember=payload.remember,
        # The apps keep their sign-in until signed out, so a phone signs in
        # once after scanning the code.
        until_signed_out=payload.remember and (payload.phone or payload.app),
    )


@router.post("/auth/once", response_model=LoginResult)
async def sign_in_once(
    payload: OneTimeSignInRequest, request: Request, core: Core
) -> dict[str, Any]:
    """The installer's one-time sign-in for the desktop app on this PC. The
    address the connection really came from is checked, never a header."""
    here = request.client.host if request.client else ""
    if here not in ("127.0.0.1", "::1"):
        raise HTTPException(status_code=403, detail="This only works on the agent's own PC.")
    return core.auth.sign_in_once(payload.code, source_ip=here, label=payload.device)


@router.post("/invite/check", response_model=InviteCheck)
async def check_invite(payload: InviteCheckRequest, request: Request, core: Core) -> dict[str, Any]:
    """Who an invite is for, before they choose a password. No sign-in: the
    invite is what lets them in. A wrong one counts as a failed sign-in."""
    try:
        return core.auth.invites.check(payload.token, source_ip=client_ip(request))
    except InviteError as exc:
        raise _invite_problem(exc) from exc


@router.post("/invite/accept", response_model=LoginResult)
async def accept_invite(
    payload: InviteAcceptRequest, request: Request, core: Core
) -> dict[str, Any]:
    """Choose the password an invite is for, and sign this phone in."""
    ip = client_ip(request)
    try:
        result = core.auth.invites.accept(
            payload.token, payload.password, source_ip=ip, label=payload.device
        )
    except InviteError as exc:
        raise _invite_problem(exc) from exc
    where = f" on {payload.device}" if payload.device else ""
    await core.bus.publish(
        Event(
            type="helper_invite_used",
            level="info",
            message=f"{result['user']} set up their account{where}",
            data={"username": result["user"], "device": payload.device},
        )
    )
    return result


def _invite_problem(exc: InviteError) -> HTTPException:
    # 410 Gone for an invite that was real once; 404 for one that never was.
    status = 404 if exc.reason == "unknown" else 410
    return HTTPException(status_code=status, detail=exc.message)


@router.post("/auth/logout", response_model=Ok)
async def logout(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    core.auth.sessions.logout(principal)
    return {"ok": True}


@router.post("/auth/rotate", response_model=Rotated)
async def rotate(request: Request, principal: CanUseAccount, core: Core) -> dict[str, Any]:
    result = core.auth.sessions.rotate(principal, source_ip=client_ip(request))
    core.wake.session_moved(principal.token_hash, token_hash(result["token"]))
    return result


@router.get("/sessions", response_model=DeviceList)
async def devices(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    """Signed-in devices: the owner sees every account's, a helper their own."""
    return {
        "sessions": core.auth.sessions.devices(principal),
        "remember_days": core.config.security.remember_days,
    }


@router.delete("/sessions/{session_id}", response_model=Ok)
async def sign_out_device(
    session_id: str, request: Request, principal: CanUseAccount, core: Core
) -> dict[str, Any]:
    """Sign one device out. Its next request is refused."""
    result = core.auth.sessions.sign_out_device(principal, session_id)
    audit(core, request, "device_signed_out", target=result["user"], detail=result["label"])
    return {"ok": True}


@router.get("/auth/me", response_model=Me)
async def me(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    held = held_anywhere(principal)
    seen = [sid for sid in core.servers if can_see_server(principal, sid)]
    access = principal.access
    # None means every server, now and later: the owner, or an "All servers"
    # moderator who sees all of today's servers and gets something on new ones.
    every = access is None or (
        access.all_servers and bool(access.new_server) and len(seen) == len(core.servers)
    )
    return {
        **principal.to_dict(),
        "servers": None if every else sorted(seen),
        "permissions": legacy_names(held),
        "account_permissions": sorted(held - SERVER_PERMISSIONS),
        "server_permissions": {
            sid: sorted(on_server(principal, sid) & SERVER_PERMISSIONS)
            for sid in core.server_names()  # rented servers too
            if can_see_server(principal, sid)
        },
        "preferences": core.auth.preferences.get(principal.user),
        "hidden": core.auth.preferences.hidden(principal.user),
    }


@router.post("/account/password", response_model=Ok)
async def change_password(
    payload: PasswordChangeRequest, request: Request, principal: CanUseAccount, core: Core
) -> dict[str, Any]:
    """A helper changes their own password. The owner's is reset on the PC."""
    core.auth.moderators.change_own_password(principal, payload.current, payload.new)
    audit(core, request, "password_change")
    return {"ok": True}


@router.get("/account/preferences", response_model=Preferences)
async def get_preferences(principal: CanUseAccount, core: Core) -> dict[str, str]:
    return core.auth.preferences.get(principal.user)


@router.put("/account/preferences", response_model=Preferences)
async def set_preferences(
    payload: PreferencesRequest, principal: CanUseAccount, core: Core
) -> dict[str, str]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    return core.auth.preferences.set(principal.user, updates)


# The first-run questions. The answers only set defaults; "played_by" is
# this PC's default for new servers, so answering is the owner's.


def _account(core: AgentCore, principal: Principal) -> str:
    # The installer on an "Agent only" PC answers with the API token, for the owner.
    return core.auth.owner_username if principal.kind == "api_token" else principal.user


def _welcome(core: AgentCore, user: str) -> dict:
    return {
        **core.auth.preferences.welcome(user),
        "played_by": core.db.get_setting(PLAYED_BY_DEFAULT, "") or "",
    }


@router.get("/account/welcome", response_model=Welcome)
async def get_welcome(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    return _welcome(core, _account(core, principal))


@router.put("/account/welcome", response_model=Welcome)
async def set_welcome(
    payload: WelcomeRequest, request: Request, principal: CanChangePcSettings, core: Core
) -> dict[str, Any]:
    """Saves the answers. First run (``set_defaults``) also picks the mode
    and tips from them; PC settings changes only the answers."""
    user = _account(core, principal)
    core.auth.preferences.set_welcome(user, payload.first_time, payload.kinds, payload.set_defaults)
    core.db.set_setting(PLAYED_BY_DEFAULT, payload.played_by)
    audit(core, request, "welcome_answered")
    return _welcome(core, user)


# "Don't show again" on a warning or tip, and PC settings' "Show all warnings
# again". /auth/me lists the hidden ones. Questions that protect a world
# never use this.


@router.post("/account/hidden", response_model=Hidden)
async def hide(payload: HideRequest, principal: CanUseAccount, core: Core) -> dict[str, Any]:
    return {"hidden": core.auth.preferences.hide(principal.user, payload.key)}


@router.delete("/account/hidden", response_model=Hidden)
async def show_all_again(principal: CanUseAccount, core: Core) -> dict[str, Any]:
    core.auth.preferences.show_all_again(principal.user)
    return {"hidden": []}
