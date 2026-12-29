"""Who is online and who has played, and the Players page's buttons."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import playerhours
from ...minecraft import playeractions
from ...security.permissions import (
    PLAYERS_OP,
    check,
)
from ..deps import CanManagePlayers, CanReadConsole, CanViewServer, Server, audit
from ..models import Open, PlayerAction

router = APIRouter()


class PlayerActionRequest(BaseModel):
    action: Literal["whitelist_add", "whitelist_remove", "op", "deop", "kick", "ban", "pardon"]
    name: str = Field(min_length=1, max_length=32)
    reason: str | None = Field(default=None, max_length=100)
    confirm: bool = False


class PlayerActionResult(Open):
    result: str = Field(description="SENT; the action's state says when it is confirmed")
    action: PlayerAction


class PlayerActionStatus(Open):
    action: PlayerAction


class OnlinePlayer(Open):
    username: str
    uuid: str | None = None
    session_started: float | None = None
    total_seconds: float = Field(description="Time played before this session")
    sessions: int
    first_seen: float | None = None
    last_seen: float | None = None
    edition: str | None = Field(None, description="java or bedrock; null when it can't be told")
    session_seconds: float = Field(description="0 when the session's start isn't known")
    modpack_version: str | None = Field(
        None, description="From the Companion's last check; empty: none. null: never checked"
    )
    modpack_ok: int | None = Field(None, description="1 if that check passed")


class KnownPlayer(OnlinePlayer):
    server_id: str
    online: int = Field(description="1 while the agent counts them as online")
    total_seconds_live: float = Field(description="Total time played, this session included")


class PlayerList(Open):
    players: list[dict[str, Any]] | None = Field(
        None, description="null when the file isn't there or can't be read; reason says why"
    )
    file: str | None = None
    reason: str | None = None
    not_applicable: bool | None = Field(None, description="true for a list this edition lacks")


class PlayerLists(Open):
    whitelist: PlayerList
    ops: PlayerList
    banned: PlayerList


class Players(Open):
    online: list[OnlinePlayer]
    online_count: int | None = Field(None, description="null until the list has been read")
    verified: bool | None = None
    source: str | None = Field(None, description="How the online list was learned")
    known: list[KnownPlayer] = Field(description="Everyone seen, last seen first")
    max_players: int | None = None
    lists: PlayerLists = Field(description="From Minecraft's own files")
    bans: bool = Field(description="false where the server has no ban list")
    edition: str = Field(description="java or bedrock")
    running: bool | None = None
    actions: list[PlayerAction] = Field(description="The latest sent, newest first")


class PlayerHour(Open):
    hour: int = Field(description="0 to 23, this PC's time")
    average: float | None = Field(None, description="null: never measured (Unknown)")
    busiest: int | None = None
    measured_days: int


class PlayerHours(Open):
    days: int
    hours: list[PlayerHour]
    quietest_hour: int | None = Field(None, description="null: no hour measured yet")
    measured_hours: int
    total_hours: int


class PlayerStats(Open):
    player: str
    server_id: str
    source: str = Field(description="files (the world's stats files) or console (Bedrock)")
    values: dict[str, int] = Field(
        description="Only what was found: playtime (seconds), deaths, mobs, blocks, "
        "advancements, or on Bedrock playtime and joins"
    )
    other: list[dict[str, Any]] = Field(description="A mod's own stats: name and value")
    saved_at: float | None = Field(
        description="When the stats files were last saved; null when there are none (or Bedrock)"
    )


# An operator can type any command in the game, so these need players.op,
# which only the owner has.
OPERATOR_ACTIONS = ("op", "deop")


@router.get("/players", response_model=Players)
async def players(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    return {
        "online": ctx.players.online(),
        "online_count": ctx.players.online_count(),
        "verified": ctx.players.verified,
        "source": ctx.players.verified_source,
        "known": ctx.players.all_players(),
        "max_players": ctx.config.server.max_players,
        # Who is on the whitelist, an operator or banned, from Minecraft's
        # own files. null with a reason when a file isn't there yet.
        "lists": playeractions.lists(
            ctx.config.server_dir, ctx.config.server_type.dialect, ctx.players.names_by_id()
        ),
        # Bedrock servers have no ban list; the page hides ban and unban.
        "bans": ctx.config.server_type.bans,
        "edition": ctx.config.server_type.edition,
        "running": ctx.server.running and ctx.server.state.value == "ONLINE",
        # The page's own buttons only (a quest reward or an IP whitelist
        # add-on's command goes through the same sender).
        "actions": [
            a.to_dict() for a in ctx.player_actions.recent() if a.kind in playeractions.ACTIONS
        ][:10],
    }


@router.get("/players/hours", response_model=PlayerHours)
async def player_hours(principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """Players online by hour of the day over 4 weeks, and the quietest hour
    (for restart and backup times). Hours never measured are null."""
    return playerhours.profile(ctx.core.db, ctx.server_id)


@router.get("/players/{name}/stats", response_model=PlayerStats)
async def player_stats(name: str, principal: CanViewServer, ctx: Server) -> dict[str, Any]:
    """What /stats shows: from the world's stats files with the time they
    were saved, or (Bedrock) what the console showed."""
    from ...stats import player_stats as read

    found = await read(ctx, name[:17])
    if found is None:
        raise HTTPException(status_code=404, detail=f"Nobody called {name[:17]} has played here.")
    return found


@router.get("/players/sessions", deprecated=True, response_model=None)
async def player_sessions(
    principal: CanReadConsole, ctx: Server, username: str = "", limit: int = 100
) -> dict[str, Any]:
    return {"sessions": ctx.players.sessions(username or None, max(1, min(limit, 500)))}


@router.post("/players/actions", response_model=PlayerActionResult)
async def player_action(
    payload: PlayerActionRequest, request: Request, principal: CanManagePlayers, ctx: Server
) -> dict[str, Any]:
    """Send whitelist, op, kick, ban or unban for one player. The answer is
    "sent"; it becomes "done" once the server's console confirms it."""
    if payload.action in OPERATOR_ACTIONS:
        check(principal, PLAYERS_OP, ctx.server_id)
    pending = await ctx.player_actions.send(
        payload.action, payload.name, payload.reason or "", confirm=payload.confirm
    )
    audit(ctx, request, f"player_{payload.action}", target=pending.name, detail=pending.command)
    return {"result": "SENT", "action": pending.to_dict()}


@router.get("/players/actions/{action_id}", response_model=PlayerActionStatus)
async def player_action_status(
    action_id: str, principal: CanViewServer, ctx: Server
) -> dict[str, Any]:
    """Whether the server has confirmed an action yet."""
    pending = ctx.player_actions.get(action_id)
    if pending is None:
        raise HTTPException(status_code=404, detail="That action isn't on the list any more.")
    return {"action": pending.to_dict()}
