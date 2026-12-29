"""One server's whitelist help (agent/whitelist.py): requests to join, the
addresses an IP whitelist add-on turned players away from (masked), and
whether a whitelist add-on is used. Personal data, so it takes the Players
permission (players.manage), like Linked accounts."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import whitelist
from ...core import ServerContext
from ...minecraft.playeractions import PendingAction
from ..deps import CanManagePlayers, Server, audit
from ..models import Open, PlayerAction

router = APIRouter(prefix="/whitelist")


class WhitelistAnswer(BaseModel):
    answer: Literal["approve", "refuse"]


class AddressAnswer(BaseModel):
    answer: Literal["allow", "ignore"]


class WhitelistHelp(Open):
    """The Players page's whitelist help for one server."""

    online_mode: bool | None = Field(None, description="null when server.properties isn't there")
    addon: str | None = Field(None, description="The whitelist add-on used (offline mode only)")
    suggested: list[str] = Field(description="Whitelist add-ons for an offline-mode server")
    ip_addon: str | None = Field(None, description="The IP whitelist add-on installed, if any")
    forms: list[dict[str, Any]] = Field(
        description="Requests to join: id, name, why, discord_name, created_at"
    )
    addresses: list[dict[str, Any]] = Field(
        description="Addresses turned away: id, name, masked (never the whole address), why "
        "(changed or new), state (new, allowed, ignored), seen_at, answered_by, answered_at"
    )
    action: PlayerAction | None = Field(None, description="The command an answer sent")


def help_of(ctx: ServerContext, action: PendingAction | None = None) -> dict:
    return {
        **whitelist.state(ctx),
        "forms": ctx.core.whitelist.forms(ctx.server_id),
        "addresses": ctx.core.whitelist.addresses(ctx),
        "action": action.to_dict() if action is not None else None,
    }


@router.get("", response_model=WhitelistHelp)
async def whitelist_help(principal: CanManagePlayers, ctx: Server) -> dict[str, Any]:
    return help_of(ctx)


@router.post("/forms/{form_id}", response_model=WhitelistHelp)
async def answer_form(
    form_id: int,
    payload: WhitelistAnswer,
    request: Request,
    principal: CanManagePlayers,
    ctx: Server,
) -> dict[str, Any]:
    """Approve sends the whitelist command ("Sent" until the console says so)."""
    form, pending = await ctx.core.whitelist.answer(ctx, form_id, payload.answer == "approve")
    audit(ctx, request, "whitelist_request_" + payload.answer, target=form["name"])
    return help_of(ctx, pending)


@router.post("/addresses/{address_id}", response_model=WhitelistHelp)
async def answer_address(
    address_id: int,
    payload: AddressAnswer,
    request: Request,
    principal: CanManagePlayers,
    ctx: Server,
) -> dict[str, Any]:
    """Allow adds the address to the IP whitelist add-on; Ignore stops asking."""
    found = ctx.core.whitelist
    pending = None
    if payload.answer == "allow":
        pending = await found.allow(ctx, address_id, principal.user)
    else:
        found.ignore(ctx, address_id, principal.user)
    audit(ctx, request, "ip_" + payload.answer, target=str(address_id))
    return help_of(ctx, pending)


@router.delete("/addresses/{address_id}", response_model=WhitelistHelp)
async def remove_address(
    address_id: int, request: Request, principal: CanManagePlayers, ctx: Server
) -> dict[str, Any]:
    """Off the add-on's list (if it was allowed) and deleted."""
    await ctx.core.whitelist.drop(ctx, address_id)
    audit(ctx, request, "ip_remove", target=str(address_id))
    return help_of(ctx)
