"""The old browser alerts, now gone. The routes stay,
deprecated, until a release has said so (scripts/api_contract.py). The
desktop app and the phone apps get alerts from /api/alerts instead."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ...security.permissions import PC_SETTINGS, SETTINGS_VIEW
from ..deps import require

router = APIRouter()

GONE = "Browser alerts were removed. Use the desktop app or a phone app."


@router.get("/push", deprecated=True, dependencies=[Depends(require(SETTINGS_VIEW))])
async def push_status() -> None:
    raise HTTPException(status_code=410, detail=GONE)


@router.post("/push/subscribe", deprecated=True, dependencies=[Depends(require(PC_SETTINGS))])
async def subscribe() -> None:
    raise HTTPException(status_code=410, detail=GONE)


@router.post("/push/unsubscribe", deprecated=True, dependencies=[Depends(require(PC_SETTINGS))])
async def unsubscribe() -> None:
    raise HTTPException(status_code=410, detail=GONE)


@router.post("/push/test", deprecated=True, dependencies=[Depends(require(PC_SETTINGS))])
async def test_push() -> None:
    raise HTTPException(status_code=410, detail=GONE)
