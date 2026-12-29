"""One server's events and polls (agent/game_events.py): make them, call
them off, approve and fix attendance, close polls early. Under /quests,
because /events is the Activity feed. All of it takes "Manage quests"
(quests.manage)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ...core import ServerContext
from ...game_events import allowed_kinds
from ..deps import CanManageQuests, Server, audit
from ..models import Open, QuestReward
from .quests import checked_rewards

router = APIRouter(prefix="/quests")


class NewEvent(BaseModel):
    title: str = Field(max_length=200)
    details: str = Field("", max_length=600)
    kind: Literal["advancement", "online", "approval"] = "online"
    goal: str = Field("", max_length=100)
    starts_at: float
    ends_at: float
    start_server: bool = False
    # Only players with an entry from a quest reward can come (Events roleplay feature).
    entry_only: bool = False
    rewards: list[QuestReward] = Field(default_factory=list, max_length=4)


class EventFix(BaseModel):
    attended: bool


class NewPoll(BaseModel):
    question: str = Field(max_length=300)
    answers: list[str] = Field(max_length=5)
    closes_at: float


class EventsPage(Open):
    """The events and polls on the Roleplay and Quests page for one server."""

    events: list[dict[str, Any]] = Field(
        description="Events coming up or ended in the last 8 days: id, title, details, kind "
        "(advancement, online, approval), goal, starts_at, ends_at, start_server, entry_only (only players with an entry "
        "can come), rewards, "
        "state (coming, on, counting, approving, ended, cancelled), answers (going, maybe, no "
        "counts), going (discord_id, discord_name, answer), attendance (discord_id, "
        "discord_name, minutes, attended, how: measured, suggested or fixed, fixed_by) and "
        "fixable (attendance can still be fixed)"
    )
    polls: list[dict[str, Any]] = Field(
        description="Polls open or closed in the last 8 days: id, question, answers, votes "
        "(a count per answer), total, closes_at, closed_at, open"
    )
    kinds: list[str] = Field(description="The event kinds this server can check")
    bot: bool = Field(description="The Discord bot is connected (events are answered there)")


def page_of(ctx: ServerContext, changed: bool = True) -> dict:
    found, bot = ctx.core.game_events, ctx.core.discord
    if bot is not None and changed:
        bot.spawn(bot.posts.update_events())  # Discord's posts follow the change
    return {
        "events": found.page(ctx.server_id),
        "polls": found.poll_page(ctx.server_id),
        "kinds": allowed_kinds(ctx),
        "bot": bot is not None and bot.connected,
    }


@router.get("/events", response_model=EventsPage)
async def list_events(principal: CanManageQuests, ctx: Server) -> dict[str, Any]:
    return page_of(ctx, changed=False)


@router.post("/events", response_model=EventsPage)
async def make_event(
    payload: NewEvent, request: Request, principal: CanManageQuests, ctx: Server
) -> dict[str, Any]:
    """Rewards only from the templates (ADR 0004)."""
    rewards = await checked_rewards(ctx, payload.rewards)
    made = await ctx.core.game_events.make(
        ctx, {**payload.model_dump(), "rewards": rewards}, principal.user
    )
    audit(ctx, request, "event_make", target=made["title"])
    return page_of(ctx)


@router.delete("/events/{event_id}", response_model=EventsPage)
async def call_off(
    event_id: int, request: Request, principal: CanManageQuests, ctx: Server
) -> dict[str, Any]:
    event = ctx.core.game_events.cancel(ctx.server_id, event_id)
    audit(ctx, request, "event_cancel", target=event["title"])
    return page_of(ctx)


@router.post("/events/{event_id}/approve", response_model=EventsPage)
async def approve(event_id: int, principal: CanManageQuests, ctx: Server) -> dict[str, Any]:
    """The suggested list of an approval event is right: rewards go out."""
    ctx.core.game_events.approve(ctx, event_id, principal.user)
    return page_of(ctx)


@router.put("/events/{event_id}/attendance/{discord_id}", response_model=EventsPage)
async def fix_attendance(
    event_id: int, discord_id: str, payload: EventFix, principal: CanManageQuests, ctx: Server
) -> dict[str, Any]:
    """Tick or untick one member, up to 7 days after the end (audited)."""
    ctx.core.game_events.fix(ctx, event_id, discord_id, payload.attended, principal.user)
    return page_of(ctx)


@router.post("/polls", response_model=EventsPage)
async def make_poll(
    payload: NewPoll, request: Request, principal: CanManageQuests, ctx: Server
) -> dict[str, Any]:
    made = await ctx.core.game_events.make_poll(ctx, payload.model_dump(), principal.user)
    audit(ctx, request, "poll_make", target=made["question"])
    return page_of(ctx)


@router.delete("/polls/{poll_id}", response_model=EventsPage)
async def close_poll(
    poll_id: int, request: Request, principal: CanManageQuests, ctx: Server
) -> dict[str, Any]:
    """Closes it now; the result is posted."""
    poll = ctx.core.game_events.close_poll(ctx.server_id, poll_id)
    audit(ctx, request, "poll_close", target=poll["question"])
    return page_of(ctx)
