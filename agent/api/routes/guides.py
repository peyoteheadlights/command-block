"""Add-on guides and their command buttons."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ... import guides
from ...security.permissions import on_server
from ..deps import CanViewServer, Server, audit
from ..responses import GuideAnswer, GuideList
from .models import GuideButtonRequest

router = APIRouter()


@router.get("/guides", response_model=GuideList)
async def list_guides(principal: CanViewServer, ctx: Server):
    """The guides for this server's installed add-ons, each with the buttons
    this account may press."""
    return {"guides": guides.for_server(ctx, on_server(principal, ctx.server_id))}


@router.post("/guides/{guide_id}/{button_id}", response_model=GuideAnswer)
async def press_button(
    guide_id: str,
    button_id: str,
    payload: GuideButtonRequest,
    request: Request,
    principal: CanViewServer,
    ctx: Server,
):
    """Send one button's command. Each button needs its own permission
    (console, players or operators), checked here."""
    result = await guides.press(
        ctx,
        guide_id,
        button_id,
        payload.values,
        payload.confirm,
        on_server(principal, ctx.server_id),
    )
    audit(ctx, request, "guide_button", target=f"{guide_id}/{button_id}", detail=result["command"])
    return result
