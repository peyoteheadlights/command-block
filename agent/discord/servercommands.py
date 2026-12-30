"""Commands and buttons for a server: its status, starting it, a backup,
kicking a player, and the rented servers.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .. import diagnose, store
from ..minecraft.playeractions import DONE, SENT
from ..minecraft.process import ServerError
from ..startrequests import STOPPED
from ..whitelist import settled
from . import layout, live
from .calls import Call, Refused

if TYPE_CHECKING:
    from ..core import ServerContext
    from ..rented import RentedServer
    from .bot import Bot

log = logging.getLogger("msc.discord")


START_COOLDOWN = 300.0  # seconds between starts of one server from Discord
# /diagnose: how often its result is read, and when to stop waiting (Discord
# lets a reply be changed for 15 minutes).
DIAGNOSE_EVERY = 2.0
DIAGNOSE_WAIT = 14 * 60.0


# -- the commands -------------------------------------------------------------------
async def status(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    return live.status(call.ctx)


async def players(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    return live.players(call.ctx)


async def ip(bot: Bot, call: Call) -> str:
    from ..joininfo import join_info

    assert call.ctx is not None
    shared = layout.addresses(bot.core.db).get(call.ctx.server_id)
    info = await asyncio.to_thread(join_info, call.ctx)  # asks Tailscale
    return live.ip(call.ctx, shared, info)


async def store_link(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    link = store.link_of(ctx)
    if not link:
        raise Refused(f"{ctx.name} has no store.")
    return f"Support {ctx.name} here: {link}\nIn the game, type /{store.BUY_COMMAND}."


async def start_server(ctx: ServerContext, actor: str) -> None:
    """The apps' start path. Why a start failed stays on the PC: it can name
    folders and programs, which a Discord server shouldn't see."""
    try:
        await ctx.server.start(actor=actor)
    except ServerError as exc:
        log.info("a start from Discord failed: %s", exc)
        raise Refused(f"{ctx.name} didn't start. The owner can see why in Command Block.") from None


async def start(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    state = ctx.server.state.value
    if state not in STOPPED:
        raise Refused(f"{ctx.name} is {live.state_words(state)} already.")
    wait = bot.started.get(ctx.server_id, 0) + START_COOLDOWN - time.time()
    if wait > 0:
        raise Refused(
            f"{ctx.name} was started from Discord a moment ago. "
            f"Try again in {math.ceil(wait / 60)} min."
        )
    await start_server(ctx, call.principal.user)
    bot.started[ctx.server_id] = time.time()
    return f"Starting {ctx.name}. It takes a minute or two; /status says when it's online."


async def request_start(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    reply = (
        {"channel_id": call.channel_id, "member_id": call.member_id} if call.channel_id else None
    )
    await bot.core.start_requests.ask(ctx, f"{call.member_name} (Discord)", reply)
    return (
        f"Asked. The owner and moderators of {ctx.name} have been told; "
        "you'll hear here within 15 minutes."
    )


RENTED_STATES = {
    "ONLINE": "online",
    "OFFLINE": "stopped",
    "STARTING": "starting",
    "STOPPING": "stopping",
}


def rented_server(bot: Bot, call: Call, control: bool) -> RentedServer:
    """The picked rented server, if the owner put it on Discord (and, for
    start and stop, allowed those)."""
    found = bot.core.rented.servers.get(str(call.options.get("rented") or ""))
    if found is None or found.discord == "off":
        raise Refused("That rented server isn't on Discord.")
    if control and found.discord != "control":
        raise Refused(
            f"{found.name} can't be started or stopped from Discord. "
            "The owner can allow it in Command Block."
        )
    return found


def rented_words(server: RentedServer) -> str:
    if server.state == "UNKNOWN":
        return "in an unknown state: the host's panel didn't answer"
    return RENTED_STATES.get(server.state, "in an unknown state")


async def rented_status(bot: Bot, call: Call) -> str:
    server = rented_server(bot, call, control=False)
    return f"{server.name} is {rented_words(server)}."


async def rented_power(bot: Bot, call: Call, signal: str, wanted: str) -> str:
    from ..rented import PanelError

    server = rented_server(bot, call, control=True)
    if server.state != wanted:
        raise Refused(f"{server.name} is {rented_words(server)}.")
    wait = bot.started.get(server.id, 0) + START_COOLDOWN - time.time()
    if wait > 0:
        raise Refused(
            f"{server.name} was started or stopped from Discord a moment ago. "
            f"Try again in {math.ceil(wait / 60)} min."
        )
    try:
        await bot.core.rented.power(server, signal)
    except PanelError as exc:
        # Why stays on the PC: the panel's words can name the host's setup.
        log.info("a rented %s from Discord failed: %s", signal, exc)
        raise Refused("The host didn't take it. The owner can see why in Command Block.") from None
    bot.started[server.id] = time.time()
    bot.core.db.audit(
        f"rented_{signal}", user=call.principal.user, target=server.id, detail="discord"
    )
    return f"Asked the host to {signal} {server.name}. /rented status says when it's done."


async def rented_start(bot: Bot, call: Call) -> str:
    return await rented_power(bot, call, "start", "OFFLINE")


async def rented_stop(bot: Bot, call: Call) -> str:
    return await rented_power(bot, call, "stop", "ONLINE")


# -- the buttons ---------------------------------------------------------------------
async def kick_or_ban(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    action = call.button
    pending = await ctx.player_actions.send(action, call.arg, confirm=True)
    # "Sent" until the server's console confirms it (like the Players page).
    await settled(pending, 5)
    done = {"kick": "was kicked", "ban": "was banned"}[action]
    if pending.state == DONE:
        return f"{pending.name} {done} from {ctx.name}."
    if pending.state == SENT:
        return f"Sent to {ctx.name}; the server hasn't confirmed it yet."
    return f"{ctx.name} answered: {pending.message or 'it did nothing.'}"


async def restart(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    try:
        result = await ctx.server.restart(actor=call.principal.user)
    except ServerError as exc:
        log.info("a restart from Discord failed: %s", exc)
        raise Refused(
            f"{ctx.name} didn't restart. The owner can see why in Command Block."
        ) from None
    if result.get("called_off"):
        return f"{ctx.name} was stopped during the restart, so it stays off."
    if not result.get("restarted"):
        return (
            f"{ctx.name} stopped but didn't come back up. The owner can see why in Command Block."
        )
    return f"{ctx.name} is restarting."


async def diagnose_server(bot: Bot, call: Call) -> str:
    """/diagnose: the same run as the apps' button. Discord can't be asked
    "kick the owner?" or "the join with all mods too?", so a playing owner
    refuses it and the join with all mods is left to the apps. The changes
    it finds are applied in the apps (risky ones by the owner)."""
    ctx = call.ctx
    assert ctx is not None
    if (ctx.diagnosis or {}).get("running"):
        raise Refused(f"Diagnose server is already running on {ctx.name}.")
    if diagnose.owner_playing(ctx):
        raise Refused(
            f"The owner is playing on {ctx.name}, and the test joins with their account, "
            "so it would kick them out. Try again when they're off."
        )
    diagnose.start(ctx, call.principal.user)
    bot.spawn(_diagnose_summary(ctx, bot.answers.edit_reply(call.interaction)))
    return (
        f"Testing {ctx.name}: a test player joins the ways the server is shared. "
        "The summary comes here when it's done (a few minutes)."
    )


async def _diagnose_summary(ctx: ServerContext, edit: Callable[[str], None]) -> None:
    waited = 0.0
    while (ctx.diagnosis or {}).get("running") and waited < DIAGNOSE_WAIT:
        await asyncio.sleep(DIAGNOSE_EVERY)
        waited += DIAGNOSE_EVERY
    edit(diagnose_words(ctx.name, ctx.diagnosis or {}))


def diagnose_words(name: str, result: dict[str, Any]) -> str:
    """The summary for Discord: one line per way in, the known problems and
    how many changes wait. Each line's detail stays in the apps: it can hold
    addresses and what the server said."""
    if result.get("running"):
        return f"Still testing {name}. The owner and moderators see the rest in Command Block."
    groups: dict[str, list[bool | None]] = {}
    for line in result.get("lines") or []:
        groups.setdefault(line["group"], []).append(line["ok"])
    out = [f"Diagnose server on {name}:"]
    for group, oks in groups.items():
        if False in oks:
            out.append(f"{group}: failed")
        elif None in oks:
            out.append(f"{group}: not checked")
        else:
            out.append(f"{group}: worked")
    out += [f"- {known['say']}" for known in result.get("known") or []]
    changes = len(result.get("changes") or [])
    if changes:
        out.append(
            f"{changes} change{'s' if changes != 1 else ''} may fix it. "
            "Apply them in Command Block (risky ones only the owner)."
        )
    return "\n".join(out)


async def backup(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    ctx.require_free()
    made = await ctx.backups.create(user=call.principal.user)
    return f"Backup of {ctx.name} done: {made.get('name') or 'saved'}."


async def answer_request(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    yes = call.button == "start_yes"
    try:
        await bot.core.start_requests.answer(ctx, yes, call.principal.user)
    except ServerError as exc:
        log.info("a start from a start request failed: %s", exc)
        raise Refused(f"{ctx.name} didn't start. The owner can see why in Command Block.") from None
    return f"Starting {ctx.name}." if yes else "Told them no."
