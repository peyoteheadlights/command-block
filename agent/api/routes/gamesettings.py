"""One server's game settings: the common server.properties values, and
the server icon."""

from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import gamerules, gamesettings
from ..deps import CanChangeGameSettings, CanViewSettings, Server, audit
from ..models import GameSettingsSaved, Open, Undo

router = APIRouter()


class GameRulesRequest(BaseModel):
    rules: dict[str, bool | int] = Field(default_factory=dict, max_length=200)
    preset: str | None = Field(default=None, max_length=40)


class GameSettingsRequest(BaseModel):
    values: dict[str, Any] = Field(max_length=40)


class GameSettingsRawRequest(BaseModel):
    text: str = Field(max_length=256 * 1024)


class ServerIconRequest(BaseModel):
    png: str = Field(min_length=1, max_length=360 * 1024, description="The PNG, in base64")


class GameRule(Open):
    name: str
    value: bool | int | str


class GameRules(Open):
    """Every rule as the running server says it is. ``running`` false: none read."""

    running: bool
    rules: list[GameRule]
    presets: list[str]


class GameRulesSaved(Open):
    rules: list[GameRule]
    before: dict[str, bool | int | str] = Field(description="What each changed rule was, for Undo")
    skipped: list[str] = Field(description="Rules this server doesn't have, left out")


class GameSetting(Open):
    key: str
    kind: str = Field(description="choice, bool, int, text, port or seed")
    value: Any = Field(None, description="What the file says, typed; null when unset or unreadable")
    set: bool
    problem: str | None = Field(None, description="Why the file's value couldn't be read")
    raw: str | None = Field(None, description="The file's own text for it; null when unset")
    minecraft_default: str
    choices: list[str] = []
    min: int | None = None
    max: int | None = None
    max_length: int | None = None
    lines: int = Field(1, description="How many lines the value can have (the MOTD has 2)")
    read_only: str | None = Field(
        None, description='"world_exists" for the seed once there is a world'
    )


class GameSettings(Open):
    file: str
    exists: bool
    world_exists: bool
    fields: list[GameSetting]
    running: bool
    restart_needed: bool
    icon: bool | None = Field(
        None, description="Whether server-icon.png is there; null on Bedrock, which shows none"
    )


class ServerIcon(Open):
    png: str | None = Field(None, description="server-icon.png in base64; null when there is none")


class ServerIconSaved(Open):
    ok: bool
    icon: bool
    undo: Undo | None = None
    running: bool


@router.get("/game-settings", response_model=GameSettings)
async def get_game_settings(principal: CanViewSettings, ctx: Server) -> dict[str, Any]:
    """What server.properties says for each known key, and the whole file."""
    return gamesettings.view(ctx)


@router.put("/game-settings", response_model=GameSettingsSaved)
async def save_game_settings(
    payload: GameSettingsRequest, request: Request, principal: CanChangeGameSettings, ctx: Server
) -> dict[str, Any]:
    """Change known keys. Every value is checked first; nothing is written
    unless all of them pass."""
    result = await gamesettings.save(ctx, updates=payload.values, user=principal.user)
    audit(ctx, request, "game_settings", detail=", ".join(result["keys"])[:300])
    return {"ok": True, **result}


@router.put("/game-settings/raw", response_model=GameSettingsSaved)
async def save_game_settings_raw(
    payload: GameSettingsRawRequest, request: Request, principal: CanChangeGameSettings, ctx: Server
) -> dict[str, Any]:
    """Replace the whole file with text typed in Technical mode. The known
    keys in it are still checked like the form's."""
    result = await gamesettings.save(ctx, raw_text=payload.text, user=principal.user)
    audit(ctx, request, "game_settings_raw", detail=", ".join(result["keys"])[:300])
    return {"ok": True, **result}


@router.get("/server-icon", response_model=ServerIcon)
async def get_server_icon(principal: CanViewSettings, ctx: Server) -> dict[str, Any]:
    """The server's server-icon.png in base64, or null when it has none."""
    path = gamesettings.icon_path(ctx)
    return {"png": base64.b64encode(path.read_bytes()).decode() if path else None}


@router.put("/server-icon", response_model=ServerIconSaved)
async def save_server_icon(
    payload: ServerIconRequest, request: Request, principal: CanChangeGameSettings, ctx: Server
) -> dict[str, Any]:
    """A new icon: a 64 x 64 PNG, already resized by the app."""
    try:
        data = base64.b64decode(payload.png, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="The picture didn't arrive whole.") from None
    result = await gamesettings.save_icon(ctx, data, user=principal.user)
    audit(ctx, request, "server_icon", detail="changed")
    return result


@router.delete("/server-icon", response_model=ServerIconSaved)
async def remove_server_icon(
    request: Request, principal: CanChangeGameSettings, ctx: Server
) -> dict[str, Any]:
    result = await gamesettings.save_icon(ctx, None, user=principal.user)
    audit(ctx, request, "server_icon", detail="removed")
    return result


@router.get("/gamerules", response_model=GameRules)
async def get_game_rules(principal: CanViewSettings, ctx: Server) -> dict[str, Any]:
    """Every game rule as the running server says it is. Stopped: none."""
    running = ctx.server.state.value == "ONLINE"
    rules = await gamerules.read(ctx) if running else []
    return {"running": running, "rules": rules, "presets": list(gamerules.PRESETS)}


@router.put("/gamerules", response_model=GameRulesSaved)
async def save_game_rules(
    payload: GameRulesRequest, request: Request, principal: CanChangeGameSettings, ctx: Server
) -> dict[str, Any]:
    """Change rules (or apply a preset) on the running server. They change
    at once; the answer is read back from the server."""
    wanted = dict(payload.rules)
    if payload.preset is not None:
        if payload.preset not in gamerules.PRESETS:
            raise HTTPException(status_code=404, detail="There's no preset with that name.")
        wanted = {**gamerules.PRESETS[payload.preset], **wanted}
    if not wanted:
        raise HTTPException(status_code=400, detail="Pick a rule to change first.")
    result = await gamerules.change(ctx, wanted)
    audit(ctx, request, "game_rules", detail=", ".join(result["before"])[:300] or "no change")
    return result
