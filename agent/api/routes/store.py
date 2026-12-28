"""The Store tab (agent/store.py). Owner only: the key and everything to
do with money stay away from moderators. No answer ever holds the key."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import store
from ..deps import CanManageServers, Server, audit
from ..models import Open

router = APIRouter()


class StoreView(Open):
    offered: bool = Field(
        description="False: no Store tab (kids, Test, not for a community, Bedrock)"
    )
    reason: str | None
    needs_type: bool = Field(
        description="Not Paper, Purpur, Leaf or Fabric: offer Change server type"
    )
    connected: bool
    installed: dict[str, bool]
    ranks: list[dict[str, Any]]
    store: dict[str, Any] = Field(description="What the last check read from Tebex; never the key")
    packages: list[dict[str, Any]] | None
    checklist: str


class StoreChecked(StoreView):
    remind: list[str] = Field(description="Packages the app didn't make, seen for the first time")


class StoreKey(BaseModel):
    key: str = Field(max_length=200)


@router.get("/store", response_model=StoreView)
async def store_tab(principal: CanManageServers, ctx: Server) -> dict[str, Any]:
    return store.view(ctx)


@router.post("/store/connect", response_model=StoreView)
async def connect_store(
    payload: StoreKey, request: Request, principal: CanManageServers, ctx: Server
) -> dict[str, Any]:
    """Check the secret key with Tebex, then install the plugin and
    LuckPerms and make the Store ranks (backup first, one Undo)."""
    result = await store.connect(ctx, payload.key, principal.user)
    audit(ctx, request, "store_connect")  # never the key
    return result


@router.post("/store/check", response_model=StoreChecked)
async def check_store(request: Request, principal: CanManageServers, ctx: Server) -> dict[str, Any]:
    result = await store.check_store(ctx)
    audit(ctx, request, "store_check")
    return result
