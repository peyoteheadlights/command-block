"""Commands and buttons for quests, events and polls."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from ..events import Event
from . import progress
from .calls import Call, Refused

if TYPE_CHECKING:
    from .bot import Bot


# -- quests ---------------------------------------------------------------------------
async def quest_join(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    quest = await bot.core.quests.join(call.ctx, call.options.get("quest"), call.member_id)
    return (
        f"You're on quest {quest['id']}, {quest['title']}: {progress.task(bot.core.quests.view(quest))}. "
        "It counts from now. /quest progress shows how far you are."
    )


async def quest_progress(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    found = bot.core.quests.of_member(call.ctx.server_id, call.member_id)
    wanted = call.options.get("quest")
    if wanted is not None:
        found = [q for q in found if str(q["id"]) == str(wanted)]
    return progress.my_quests(found, call.ctx.name)


async def quest_done(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    picture = None
    wanted = call.options.get("screenshot")
    if wanted:
        attachments = ((call.interaction.get("data") or {}).get("resolved") or {}).get(
            "attachments"
        ) or {}
        if str(wanted) not in attachments:
            raise Refused("That screenshot didn't come through. Try again.")
        picture = await bot.screenshot(attachments[str(wanted)])
    return await bot.core.quests.claims.done(
        call.ctx,
        call.options.get("quest"),
        call.member_id,
        call.member_name,
        str(call.options.get("note") or ""),
        call.channel_id,
        picture,
    )


async def quest_suggest(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    bot.core.quests.suggest(
        call.ctx,
        call.member_id,
        call.member_name,
        str(call.options.get("title") or ""),
        str(call.options.get("details") or ""),
        call.channel_id,
    )
    await call.ctx.bus.publish(
        Event(
            type="quest_suggested",
            message=f"{call.member_name} suggested a quest on Discord",
            data={"discord_name": call.member_name, "title": call.options.get("title")},
        )
    )
    return "Thanks! The owner and moderators will see your idea in Command Block."


async def quest_create(bot: Bot, call: Call) -> str:
    """/quest create, for Discord roles given "Manage quests": the same
    checks as the apps, rewards only from the templates."""
    ctx = call.ctx
    assert ctx is not None
    o = call.options
    rewards = await rewards_from(bot, ctx.server_id, o)
    quest = await bot.core.quests.make(
        ctx,
        {
            "title": o.get("title"),
            "details": o.get("details"),
            "kind": o.get("kind"),
            "goal": o.get("goal"),
            "count": o.get("count"),
            "repeat": o.get("repeat"),
            "ends": o.get("ends"),
            "rewards": rewards,
        },
        call.principal.user,
    )
    return f"Made {progress.quest_line(bot.core.quests.view(quest))}. It's on the board within a minute."


async def rewards_from(bot: Bot, server_id: str, o: dict[str, Any]) -> list[dict[str, Any]]:
    """The reward options of /quest create and /event create, as templates."""
    rewards: list[dict[str, Any]] = []
    if o.get("role"):
        await bot.roles.reward_role(server_id, str(o["role"]))
        rewards.append({"kind": "role", "role_id": str(o["role"])})
    if o.get("item"):
        rewards.append({"kind": "item", "item": o["item"], "count": o.get("item_count") or 1})
    if o.get("xp_levels"):
        rewards.append({"kind": "xp", "levels": o["xp_levels"]})
    if o.get("level_xp"):
        rewards.append({"kind": "level_xp", "amount": o["level_xp"]})
    return rewards


async def answer_claim(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    yes = call.button == "claim_yes"
    claim = await bot.core.quests.claims.answer(ctx, call.arg, yes, call.principal.user)
    return f"{'Approved' if yes else 'Refused'}: {claim['discord_name']}, {claim['title']}."


# -- events and polls -------------------------------------------------------------------
async def event_create(bot: Bot, call: Call) -> str:
    """/event create: the same checks as the apps; the start is typed on the
    PC's clock."""
    from ..game_events import parse_time

    ctx = call.ctx
    assert ctx is not None
    o = call.options
    starts = parse_time(o.get("start"))
    made = await bot.core.game_events.make(
        ctx,
        {
            "title": o.get("title"),
            "details": o.get("details"),
            "kind": o.get("kind"),
            "goal": o.get("goal"),
            "starts_at": starts,
            "ends_at": starts + 60 * int(o.get("minutes") or 60),
            "start_server": bool(o.get("start_server")),
            "rewards": await rewards_from(bot, ctx.server_id, o),
        },
        call.principal.user,
    )
    bot.spawn(bot.posts.update_events())
    return f"Made the event {made['title']}, <t:{int(starts)}:F>. It's in the events channel now."


async def poll_create(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    o = call.options
    made = await bot.core.game_events.make_poll(
        ctx,
        {
            "question": o.get("question"),
            "answers": [o.get(f"answer{i}") for i in range(1, 6)],
            "closes_at": time.time() + 3600 * int(o.get("hours") or 24),
        },
        call.principal.user,
    )
    bot.spawn(bot.posts.update_events())
    return f"Made the poll {made['question']}. It's in the events channel now."


async def rsvp(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    answer = call.button.removeprefix("rsvp_")
    words = bot.core.game_events.rsvp(
        call.ctx.server_id, call.arg, call.member_id, call.member_name, answer
    )
    bot.spawn(bot.posts.update_events())
    return words


async def vote(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    poll_id, _, answer = call.arg.partition(".")
    words = bot.core.game_events.vote(call.ctx.server_id, poll_id, call.member_id, answer)
    bot.spawn(bot.posts.update_events())
    return words
