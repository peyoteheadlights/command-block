"""The Store tab (agent/store.py). Owner only: the key and everything to
do with money stay away from moderators. No answer ever holds the key."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ... import store
from ..deps import CanManageServers, Server, audit
from ..responses import StoreChecked, StoreView

router = APIRouter()


class StoreKey(BaseModel):
    key: str = Field(max_length=200)


@router.get("/store", response_model=StoreView)
async def store_tab(principal: CanManageServers, ctx: Server):
    return store.view(ctx)


@router.post("/store/connect", response_model=StoreView)
async def connect_store(
    payload: StoreKey, request: Request, principal: CanManageServers, ctx: Server
):
    """Check the secret key with Tebex, then install the plugin and
    LuckPerms and make the Store ranks (backup first, one Undo)."""
    result = await store.connect(ctx, payload.key, principal.user)
    audit(ctx, request, "store_connect")  # never the key
    return result


@router.post("/store/check", response_model=StoreChecked)
async def check_store(request: Request, principal: CanManageServers, ctx: Server):
    result = await store.check_store(ctx)
    audit(ctx, request, "store_check")
    return result
