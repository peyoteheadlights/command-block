"""Moderator accounts ("helpers" in code for now): friends' own
logins, with the permissions the owner ticked on each server.

Only the owner manages them (users.manage). A helper changes their own
password through /account/password in auth.py. The owner's own password is
not managed here at all: it is reset on the PC (installer/reset_password.py).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import pairing
from ...core import AgentCore
from ...events import Event
from ...security.auth import AccountError
from ...security.permissions import (
    HELPER,
    PC_PERMISSIONS,
    catalogue,
    grant,
    level_of,
)
from ..deps import CanManageUsers, Core, audit
from ..errors import respond_as
from ..models import Ok, Open

router = APIRouter()


class AccountCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    # Left out: the moderator chooses it with the invite the answer carries.
    password: str | None = Field(default=None, min_length=1, max_length=256)
    # The server ids this moderator may use; None means every server, now
    # and later.
    servers: list[str] | None = None
    # What they may do on each of those servers; None is "Look after it".
    permissions: list[str] | None = None


class AccountUpdateRequest(BaseModel):
    # Every server, now and later (True), or only the servers given
    # permissions (False). Left out: as it is.
    all_servers: bool | None = None
    # The older form: limit the moderator to these servers, keeping what
    # they had on each.
    servers: list[str] | None = None
    # The permissions on each named server ("Save for this server", "Save
    # for…", "Apply to all"); an empty list hides that server.
    grants: dict[str, list[str]] | None = None
    # What an "All servers" moderator gets on the servers not named, and on
    # each new server.
    new_server: list[str] | None = None
    # A new password, which signs the helper out everywhere.
    password: str | None = Field(default=None, max_length=256)
    # PC-wide permissions ("Start the agent"); left out: as they are.
    pc: list[str] | None = None


class InviteRequest(BaseModel):
    # Also clear the password they have and sign them out ("Reset password").
    forget_password: bool = False


class Described(Open):
    permissions: list[str]
    level: str = Field(description="start_and_stop, look_after_it, run_it, custom or none")


class ServerAccess(Described):
    id: str
    name: str


class OpenInvite(Open):
    created_at: float
    expires_at: float


class Moderator(Open):
    username: str
    role: str
    servers: list[str] | None = Field(None, description="null: every server, now and later")
    all_servers: bool
    new_server: Described = Field(description="What a new server gives an all-servers moderator")
    access: list[ServerAccess] = Field(description="What they may do on each server")
    pc: list[str] = Field(default_factory=list, description="PC-wide permissions")
    invite_waiting: bool = Field(description="True until they choose a password with an invite")
    invite: OpenInvite | None = None
    created_at: float
    active_sessions: int
    last_used: float | None = None
    last_sign_in: float | None = None


class PermissionLevel(Open):
    id: str
    permissions: list[str]


class PermissionGroup(Open):
    id: str
    permissions: list[str]


class PermissionCatalogue(Open):
    levels: list[PermissionLevel] = Field(description="Smallest first")
    default_level: str
    groups: list[PermissionGroup] = Field(description="The switches, as the apps group them")
    technical: list[str] = Field(description="Switches shown only in Technical mode")
    warn: list[str] = Field(description="Switches that let someone do anything in the game")
    needs: dict[str, list[str]] = Field(description="A switch brings these along")
    pc: list[str] = Field(default_factory=list, description="Switches for the whole PC")


class ServerName(Open):
    id: str
    name: str


class ModeratorList(Open):
    owner: str
    helpers: list[Moderator]
    permissions: PermissionCatalogue
    servers: list[ServerName]


class InviteCode(Open):
    ok: bool = Field(description="False when the PC has no pairing code; reason says why")
    username: str
    expires_at: float
    url: str | None = Field(None, description="The pairing link with the one-time invite")
    qr: list[str] | None = Field(None, description="QR rows, 1 = dark square, no border")
    reason: str | None = None
    tailscale: bool = Field(
        False, description="this PC is in Tailscale mode, so a Tailscale share link can help"
    )


class ModeratorAdded(Open):
    ok: bool
    username: str
    invite: InviteCode | None = Field(None, description="Present when no password was given")


class ModeratorChanged(Open):
    ok: bool
    username: str


class ModeratorRemoved(Open):
    ok: bool
    removed: str


def _servers(core: AgentCore, ids: list[str] | None) -> list[str] | None:
    if ids is None:
        return None
    unknown = [i for i in ids if i not in core.server_names()]
    if unknown:
        raise HTTPException(status_code=400, detail=f"There is no server '{unknown[0]}'.")
    if not ids:
        raise HTTPException(status_code=400, detail="Pick at least one server, or every server.")
    return sorted(set(ids))


def _grant(permissions: list[str]) -> frozenset[str]:
    try:
        return grant(permissions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _described(permissions: frozenset[str]) -> dict:
    return {"permissions": sorted(permissions), "level": level_of(permissions)}


def _moderator(core: AgentCore, account: dict) -> dict:
    """One moderator as the owner's screens show them: what they may do on
    each server, and what new servers give them."""
    access = account.pop("access")
    return {
        **account,
        "all_servers": access.all_servers,
        "new_server": _described(access.new_server),
        "pc": sorted(access.pc),
        "access": [
            {"id": sid, "name": name, **_described(access.on(sid))}
            for sid, name in core.server_names().items()
        ],
    }


@router.get("/accounts", response_model=ModeratorList)
async def list_accounts(principal: CanManageUsers, core: Core) -> dict[str, Any]:
    return {
        "owner": core.auth.owner_username,
        "helpers": [_moderator(core, account) for account in core.auth.moderators.all()],
        "permissions": catalogue(),
        "servers": [{"id": sid, "name": name} for sid, name in core.server_names().items()],
    }


@router.post("/accounts", response_model=ModeratorAdded)
async def add_account(
    payload: AccountCreateRequest, request: Request, principal: CanManageUsers, core: Core
) -> dict[str, Any]:
    servers = _servers(core, payload.servers)
    given = _grant(payload.permissions) if payload.permissions is not None else None
    if given is not None and not given:
        raise HTTPException(status_code=400, detail="Tick at least one thing they may do.")
    try:
        account = core.auth.moderators.create(
            payload.username, payload.password, servers, by=principal.user, permissions=given
        )
    except AccountError as exc:
        audit(
            core, request, "helper_add", target=payload.username, result="refused", detail=str(exc)
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(core, request, "helper_add", target=account["username"])
    await core.bus.publish(
        Event(
            type="helper_added",
            level="info",
            message=f"{principal.user} added the moderator {account['username']}",
            data={"username": account["username"], "role": HELPER},
        )
    )
    invite = None
    if payload.password is None:
        invite = _invite_code(core, core.auth.invites.make(account["username"], by=principal.user))
    return {"ok": True, "username": account["username"], "invite": invite}


def _invite_code(core: AgentCore, made: dict) -> dict:
    code = pairing.invite_code(core.config, made["token"], made["username"])
    return {
        "ok": code["ok"],
        "username": made["username"],
        "expires_at": made["expires_at"],
        "url": code.get("url"),
        "qr": code.get("qr"),
        "reason": code.get("reason"),
        "tailscale": core.tailscale.moved,
    }


@router.post("/accounts/{username}/invite", response_model=InviteCode)
async def new_invite(
    username: str,
    request: Request,
    principal: CanManageUsers,
    core: Core,
    payload: InviteRequest | None = None,
) -> dict[str, Any]:
    """A new invite for a moderator who hasn't chosen a password, or, with
    ``forget_password``, for one who forgot theirs: that also signs them
    out everywhere. Older invites stop working."""
    forget = bool(payload and payload.forget_password)
    if forget:  # a reset signs them out: only once the new link can be made
        code = pairing.pairing_code(core.config)
        if not code["ok"]:
            raise HTTPException(status_code=400, detail=code["reason"])
    made = core.auth.invites.make(username, by=principal.user, forget_password=forget)
    audit(
        core, request, "helper_invite", target=made["username"], detail="reset" if forget else None
    )
    return _invite_code(core, made)


@router.delete("/accounts/{username}/invite", response_model=Ok)
async def cancel_invite(
    username: str, request: Request, principal: CanManageUsers, core: Core
) -> dict[str, Any]:
    with respond_as(404):
        core.auth.invites.cancel(username, by=principal.user)
    audit(core, request, "helper_invite_cancel", target=username)
    return {"ok": True}


@router.put("/accounts/{username}", response_model=ModeratorChanged)
async def change_account(
    username: str,
    payload: AccountUpdateRequest,
    request: Request,
    principal: CanManageUsers,
    core: Core,
) -> dict[str, Any]:
    """Change a moderator. Their next request already follows the change:
    nobody is signed out, except by a new password."""
    servers: list[str] | None | bool = False
    if payload.servers is not None:
        servers = _servers(core, payload.servers)
    elif payload.all_servers is True and payload.grants is None and payload.new_server is None:
        servers = None  # the older form: every server
    grants = None
    if payload.grants is not None:
        if payload.grants:
            _servers(core, list(payload.grants))
        grants = {sid: _grant(perms) for sid, perms in payload.grants.items()}
    new_server = _grant(payload.new_server) if payload.new_server is not None else None
    pc = None
    if payload.pc is not None:
        unknown = set(payload.pc) - PC_PERMISSIONS
        if unknown:
            raise HTTPException(status_code=400, detail=f"{sorted(unknown)[0]!r} isn't for the PC.")
        pc = frozenset(payload.pc)
    account = core.auth.moderators.update(
        username,
        by=principal.user,
        servers=servers,
        password=payload.password,
        grants=grants,
        all_servers=payload.all_servers if servers is False else None,
        new_server=new_server,
        pc=pc,
    )
    audit(core, request, "helper_change", target=account["username"])
    if account.get("removed"):
        # Taken off their last server on any of the owner's PCs.
        await core.bus.publish(
            Event(
                type="helper_removed",
                level="warn",
                message=f"{account['username']} has no servers left on any PC, so they were removed",
                data={"username": account["username"]},
            )
        )
        return {"ok": True, "username": account["username"], "removed": True}
    return {"ok": True, "username": account["username"]}


@router.delete("/accounts/{username}", response_model=ModeratorRemoved)
async def remove_account(
    username: str, request: Request, principal: CanManageUsers, core: Core
) -> dict[str, Any]:
    with respond_as(404):
        name = core.auth.moderators.delete(username, by=principal.user)
    audit(core, request, "helper_remove", target=name)
    await core.bus.publish(
        Event(
            type="helper_removed",
            level="warn",
            message=f"{principal.user} removed the moderator {name}",
            data={"username": name},
        )
    )
    return {"ok": True, "removed": name}
