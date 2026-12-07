"""Moderator accounts ("helpers" in code for now): friends' own
logins, with the permissions the owner ticked on each server.

Only the owner manages them (users.manage). A helper changes their own
password through /account/password in auth.py. The owner's own password is
not managed here at all: it is reset on the PC (installer/reset_password.py).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ... import pairing
from ...events import Event
from ...security.auth import AccountError, Principal
from ...security.permissions import (
    HELPER,
    PC_PERMISSIONS,
    USERS_MANAGE,
    catalogue,
    grant,
    level_of,
    require,
)
from ..deps import audit, get_core
from ..responses import (
    InviteCode,
    ModeratorAdded,
    ModeratorChanged,
    ModeratorList,
    ModeratorRemoved,
    Ok,
)
from .models import AccountCreateRequest, AccountUpdateRequest, InviteRequest

router = APIRouter()


def _servers(core, ids: list[str] | None) -> list[str] | None:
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


def _moderator(core, account: dict) -> dict:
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
async def list_accounts(
    principal: Principal = Depends(require(USERS_MANAGE)), core=Depends(get_core)
):
    return {
        "owner": core.auth.owner_username,
        "helpers": [_moderator(core, account) for account in core.auth.accounts()],
        "permissions": catalogue(),
        "servers": [{"id": sid, "name": name} for sid, name in core.server_names().items()],
    }


@router.post("/accounts", response_model=ModeratorAdded)
async def add_account(
    payload: AccountCreateRequest,
    request: Request,
    principal: Principal = Depends(require(USERS_MANAGE)),
    core=Depends(get_core),
):
    servers = _servers(core, payload.servers)
    given = _grant(payload.permissions) if payload.permissions is not None else None
    if given is not None and not given:
        raise HTTPException(status_code=400, detail="Tick at least one thing they may do.")
    try:
        account = core.auth.create_account(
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
        invite = _invite_code(core, core.auth.invite(account["username"], by=principal.user))
    return {"ok": True, "username": account["username"], "invite": invite}


def _invite_code(core, made: dict) -> dict:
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
    payload: InviteRequest | None = None,
    principal: Principal = Depends(require(USERS_MANAGE)),
    core=Depends(get_core),
):
    """A new invite for a moderator who hasn't chosen a password, or, with
    ``forget_password``, for one who forgot theirs: that also signs them
    out everywhere. Older invites stop working."""
    forget = bool(payload and payload.forget_password)
    if forget:  # a reset signs them out: only once the new link can be made
        code = pairing.pairing_code(core.config)
        if not code["ok"]:
            raise HTTPException(status_code=400, detail=code["reason"])
    try:
        made = core.auth.invite(username, by=principal.user, forget_password=forget)
    except AccountError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(
        core, request, "helper_invite", target=made["username"], detail="reset" if forget else None
    )
    return _invite_code(core, made)


@router.delete("/accounts/{username}/invite", response_model=Ok)
async def cancel_invite(
    username: str,
    request: Request,
    principal: Principal = Depends(require(USERS_MANAGE)),
    core=Depends(get_core),
):
    try:
        core.auth.cancel_invite(username, by=principal.user)
    except AccountError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit(core, request, "helper_invite_cancel", target=username)
    return {"ok": True}


@router.put("/accounts/{username}", response_model=ModeratorChanged)
async def change_account(
    username: str,
    payload: AccountUpdateRequest,
    request: Request,
    principal: Principal = Depends(require(USERS_MANAGE)),
    core=Depends(get_core),
):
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
    try:
        account = core.auth.update_account(
            username,
            by=principal.user,
            servers=servers,
            password=payload.password,
            grants=grants,
            all_servers=payload.all_servers if servers is False else None,
            new_server=new_server,
            pc=pc,
        )
    except AccountError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
    username: str,
    request: Request,
    principal: Principal = Depends(require(USERS_MANAGE)),
    core=Depends(get_core),
):
    try:
        name = core.auth.delete_account(username, by=principal.user)
    except AccountError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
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
