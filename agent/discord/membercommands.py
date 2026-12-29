"""Commands for a member: linking their Minecraft account, their stats and
Level, asking to be on the whitelist, and reporting a player.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from .. import levels
from ..events import Event
from ..minecraft.playeractions import DONE, SENT, PlayerActionError, check_name
from ..stats import player_stats
from ..whitelist import settled, settled_words
from . import botpc, client, layout, progress
from .calls import NAME_RE, Call, Refused
from .links import CODE_LIFE

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("msc.discord")


REPORT_LINES = 20  # chat lines in a report
REPORTS_AN_HOUR = 3  # per member
REPORT_LIFE = 30 * 86400.0
PRIVATE_THREAD = 12


async def link(bot: Bot, call: Call) -> str:
    assert call.ctx is not None
    name = str(call.options.get("name") or "").strip()
    if not NAME_RE.match(name):
        raise Refused("That isn't a Minecraft name: letters, numbers and _ only, up to 16.")
    links = bot.core.links
    if not call.ctx.config.server_type.reads_chat:
        links.request(call.ctx.server_id, name, call.member_id, call.member_name, call.channel_id)
        await call.ctx.bus.publish(
            Event(
                type="discord_link_request",
                message=f"{call.member_name} on Discord asks to link the player {name}",
                data={"discord_name": call.member_name, "name": name},
            )
        )
        return (
            f"Sent. {call.ctx.name} can't show its chat to Command Block, so the owner or a "
            "moderator will pick you from the server's players and approve it."
        )
    code = links.new_code(
        call.ctx.server_id,
        name,
        call.member_id,
        call.member_name,
        bot.answers.edit_reply(call.interaction),
    )
    return (
        f"Join {call.ctx.name} as {name} and type this in the game chat within "
        f"{int(CODE_LIFE // 60)} minutes: {code}\nOnly you can see this message."
    )


async def show_stats(bot: Bot, call: Call) -> str:
    """/stats [player]: that player, or your own linked accounts here."""
    ctx = call.ctx
    assert ctx is not None
    name = str(call.options.get("player") or "").strip()
    if name:
        if not NAME_RE.match(name):
            raise Refused("That isn't a Minecraft name: letters, numbers and _ only, up to 16.")
        names = [name]
    else:
        names = [r["name"] for r in bot.core.links.of_member(call.member_id)]
        if not names:
            raise Refused("Add a player name, or link your account with /link first.")
    answers = []
    for wanted in names:
        found = await player_stats(ctx, wanted)
        if found is not None:
            answers.append(progress.stats(found, ctx.name))
    if not answers:
        who = names[0] if len(names) == 1 else "your linked accounts"
        raise Refused(f"Nobody called {who} has played on {ctx.name}.")
    return "\n\n".join(answers)


async def show_level(bot: Bot, call: Call) -> str:
    """/level: across every linked account, so no server is picked."""
    if not bot.core.links.of_member(call.member_id) and not bot.core.botpc.remote_links(
        call.member_id
    ):
        raise Refused("Link your Minecraft account with /link first; Levels come from playing.")
    xp = bot.xp().get(call.member_id, 0)
    roles = layout.level_roles(bot.core.db, call.guild_id)
    try:
        # Also sets their Level role here, for someone who joined this
        # Discord server after their Level last changed.
        found = {
            r["id"]: r for r in await bot.rest.request("GET", f"/guilds/{call.guild_id}/roles")
        }
        await bot.roles.set_level_role(
            call.guild_id, call.member_id, levels.level_of(xp), roles, found
        )
    except client.DiscordError as exc:
        log.info("couldn't set a Level role: %s", exc)
        found = {}
    names = {rid: r["name"] for rid, r in found.items()}
    return progress.level(xp, roles, names)


async def my_links(bot: Bot, call: Call) -> str:
    """On every PC: the other PCs say theirs in bot_news."""
    rows = [
        {"name": r["name"], "server": r["server_id"]}
        for r in bot.core.links.of_member(call.member_id)
    ] + bot.core.botpc.remote_links(call.member_id)
    if not rows:
        return "You have no linked Minecraft accounts. Use /link to add one."
    names = {sid: ctx.name for sid, ctx in bot.core.discord_servers.items()}
    names.update({r: s["name"] for r, s in bot.core.botpc.remote().items()})
    lines = [f"{r['name']} (linked on {names.get(r['server'], r['server'])})" for r in rows]
    return "Your linked Minecraft accounts:\n" + "\n".join(lines)


async def unlink(bot: Bot, call: Call) -> str:
    name = str(call.options.get("name") or "").strip()
    for row in bot.core.links.of_member(call.member_id):
        if row["name"].lower() == name.lower():
            bot.core.links.unlink(row["uuid"])
            return f"{row['name']} isn't linked to you any more."
    for row in bot.core.botpc.remote_links(call.member_id):
        if row["name"].lower() == name.lower():
            asked = {"member": call.member_id, "name": row["name"]}
            found = await bot.core.botpc.call(row["pc"], "unlink", asked)
            if found is botpc.WAITING:
                raise Refused(f"{bot.core.botpc.waiting_words(row['server'])} Try again later.")
            if found is None:
                raise Refused(f"{bot.core.botpc.off_words(row['server'], False)} Try again later.")
            return f"{row['name']} isn't linked to you any more."
    raise Refused(f"{name} isn't one of your linked accounts. /links lists them.")


# -- the whitelist and reports --------------------------------------------------------
async def whitelist_add(bot: Bot, call: Call) -> str:
    """/whitelist add, for Discord roles with Players: "Sent" until the
    server's console says it's done (the add-on's command where one is used)."""
    from ..whitelist import online_mode

    ctx = call.ctx
    assert ctx is not None
    call.arg = str(call.options.get("name") or "").strip()
    pending = await ctx.player_actions.send("whitelist_add", call.arg)
    await bot.rest.request(
        "PATCH",
        bot.answers.original(call.interaction),
        {"content": f"Sent to {ctx.name}; waiting for the server to confirm it."},
    )
    words = settled_words(ctx, pending.name, await settled(pending))
    if online_mode(ctx) is False:
        words += (
            f"\n{ctx.name} doesn't check accounts (offline mode), so anyone can join "
            "with a name that's on the whitelist."
        )
    return words


async def whitelist_ask(bot: Bot, call: Call) -> str:
    """/whitelist ask: a request the owner and moderators answer."""
    ctx = call.ctx
    assert ctx is not None
    form = bot.core.whitelist.ask(
        ctx,
        str(call.options.get("name") or ""),
        str(call.options.get("why") or ""),
        call.member_id,
        call.member_name,
        call.channel_id,
    )
    call.arg = form["name"]
    await ctx.bus.publish(
        Event(
            type="whitelist_form",
            message=f"{call.member_name} on Discord asks to join as {form['name']}: {form['why']}",
            data={
                "form_id": form["id"],
                "name": form["name"],
                "discord_name": call.member_name,
                "why": form["why"],
            },
        )
    )
    return (
        f"Sent. The owner and moderators of {ctx.name} will see your request; "
        "you'll hear here when they answer."
    )


async def answer_form(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    form, pending = await bot.core.whitelist.answer(ctx, call.arg, call.button == "form_yes")
    if pending is None:
        return f"Turned down: {form['name']}."
    return settled_words(ctx, form["name"], await settled(pending))


async def answer_address(bot: Bot, call: Call) -> str:
    ctx = call.ctx
    assert ctx is not None
    found = bot.core.whitelist
    if call.button == "address_ignore":
        found.ignore(ctx, call.arg, call.principal.user)
        return "Left as it was. Nobody will be asked about that address again."
    pending = await settled(await found.allow(ctx, call.arg, call.principal.user))
    if pending.state == DONE:
        return f"Allowed: {pending.name} can join {ctx.name} from the new address."
    if pending.state == SENT:
        return f"Sent to {ctx.name}; the add-on hasn't confirmed it yet."
    said = pending.to_dict()["message"]  # with the address masked
    return f"{ctx.name} answered: {said or 'it did nothing.'}"


async def report(bot: Bot, call: Call) -> str:
    """/report: a private thread off the alerts channel with the reason and
    the last 20 chat lines. The reporter is in it; the owner and moderators
    get an alert whose "See the report" button adds them."""
    from ..whitelist import one_line

    ctx = call.ctx
    assert ctx is not None
    try:
        player = check_name(str(call.options.get("player") or ""), ctx.config.server_type.dialect)
    except PlayerActionError as exc:
        raise Refused(str(exc)) from None
    reason = one_line(call.options.get("reason"), 300)
    if not reason:
        raise Refused("Say what happened.")
    db, now = bot.core.db, time.time()
    db.execute("DELETE FROM discord_reports WHERE created_at < ?", (now - REPORT_LIFE,))
    recent = db.query_one(
        "SELECT COUNT(*) AS n FROM discord_reports WHERE reporter_id = ? AND created_at > ?",
        (call.member_id, now - 3600),
    )
    if recent and recent["n"] >= REPORTS_AN_HOUR:
        raise Refused(f"You've sent {REPORTS_AN_HOUR} reports in the last hour. Try later.")
    parent = next(iter(layout.alert_channels(db, ctx.server_id, [call.guild_id])), None)
    if parent is None:
        raise Refused(
            f"There's no alerts channel for {ctx.name} here yet, so there's nowhere private "
            "to put a report. Ask the owner to pick one."
        )
    thread = await bot.rest.request(
        "POST",
        f"/channels/{parent}/threads",
        {
            "name": f"Report: {player}"[:100],
            "type": PRIVATE_THREAD,
            "invitable": False,
            "auto_archive_duration": 10080,
        },
    )
    thread_id = str(thread["id"])
    await bot.rest.request("PUT", f"/channels/{thread_id}/thread-members/{call.member_id}")
    lines = ctx.chat.tail(REPORT_LINES) if ctx.config.server_type.reads_chat else None
    await bot.rest.say(thread_id, progress.report(ctx.name, player, call.member_id, reason, lines))
    made = db.execute(
        "INSERT INTO discord_reports (server_id, guild_id, thread_id, reporter_id, player, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (ctx.server_id, call.guild_id, thread_id, call.member_id, player, now),
    ).lastrowid
    call.arg = player
    await ctx.bus.publish(
        Event(
            type="player_report",
            level="warn",
            message=f"{call.member_name} reported {player} on Discord: {reason}",
            data={"report_id": made, "player": player, "reason": reason},
        )
    )
    return f"Thanks. Your report is in a private thread for you and the moderators: <#{thread_id}>"


async def see_report(bot: Bot, call: Call) -> str:
    """Adds whoever pressed it (with Players on that server) to the thread."""
    ctx = call.ctx
    assert ctx is not None
    try:
        wanted = int(call.arg)
    except ValueError:
        wanted = 0
    found = bot.core.db.query_one(
        "SELECT * FROM discord_reports WHERE id = ? AND server_id = ?", (wanted, ctx.server_id)
    )
    if found is None:
        raise Refused("That report isn't there any more (reports are kept 30 days).")
    if found["guild_id"] != call.guild_id:
        raise Refused("That report is in another Discord server.")
    await bot.rest.request("PUT", f"/channels/{found['thread_id']}/thread-members/{call.member_id}")
    return f"Added you to the report: <#{found['thread_id']}>"
