"""Add-on guides and their command buttons."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import guides
from ...security.permissions import on_server
from ..deps import CanViewServer, Server, audit
from ..models import Open

router = APIRouter()


class GuideButtonRequest(BaseModel):
    """One guide button's typed values, by field id."""

    values: dict[str, int | bool | str] = Field(default_factory=dict, max_length=10)
    confirm: bool = False


class GuideField(Open):
    id: str
    kind: str = Field(description="number, player, toggle, choice, world or name")
    label: str
    min: int | None = None
    max: int | None = None
    default: int | None = None
    options: list[dict[str, str]] | None = Field(None, description="value and label, for choices")


class GuideButton(Open):
    id: str
    label: str
    help: str = ""
    command: str = Field(description="The template; Technical mode shows it")
    fields: list[GuideField] = []
    changes_world: bool = Field(description="Ask before pressing it")
    warning: str | None = None


class Guide(Open):
    id: str
    title: str
    what: str
    steps: list[str]
    source: str = Field(description="The add-on's own page the guide was written from")
    filename: str = Field(description="The installed add-on it is for")
    addon_version: str
    buttons: list[GuideButton]


class GuideList(Open):
    guides: list[Guide]


class GuideAnswer(Open):
    command: str = Field(description="What was sent to the console")
    lines: list[dict[str, str]] = Field(description="What the console said next: raw, level")
    answered: bool = Field(description="False: the console said nothing within a few seconds")


@router.get("/guides", response_model=GuideList)
async def list_guides(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """The guides for this server's installed add-ons, each with the buttons
    this account may press."""
    held = on_server(principal, ctx.server_id)
    return {"guides": await asyncio.to_thread(guides.for_server, ctx, held)}


@router.post("/guides/{guide_id}/{button_id}", response_model=GuideAnswer)
async def press_button(
    guide_id: str,
    button_id: str,
    payload: GuideButtonRequest,
    request: Request,
    principal: CanViewServer,
    ctx: Server,
) -> dict[str, Any]:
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
