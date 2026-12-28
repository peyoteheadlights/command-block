"""The Overview's Recommendations card: suggested fixes for one server,
from rules over measured data (agent/recommendations.py)."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ... import recommendations, suggestions
from ...core import ServerContext
from ..deps import CanChangeServerSettings, CanViewServer, Server, audit
from ..models import Open

router = APIRouter()


class RecommendationActionRequest(BaseModel):
    action: Literal["dismiss", "snooze", "restore"]


class Recommendations(Open):
    recommendations: list[dict[str, Any]]
    hidden: list[dict[str, Any]] = []


async def _found(ctx: ServerContext) -> list[recommendations.Recommendation]:
    # Reads the mods folder, the database and the disk, so off the event loop.
    facts = await asyncio.to_thread(recommendations.gather, ctx, suggestions.kept(ctx))
    return recommendations.evaluate(facts)


@router.get("/recommendations", response_model=Recommendations)
async def list_recommendations(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return recommendations.visible(ctx.db, await _found(ctx))


@router.post("/recommendations/{rec_id}", response_model=Recommendations)
async def act_on_recommendation(
    rec_id: str,
    payload: RecommendationActionRequest,
    request: Request,
    principal: CanChangeServerSettings,
    ctx: Server,
) -> dict[str, Any]:
    try:
        recommendations.act(ctx.db, await _found(ctx), rec_id, payload.action)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit(ctx, request, f"recommendation_{payload.action}", target=rec_id)
    return recommendations.visible(ctx.db, await _found(ctx))
