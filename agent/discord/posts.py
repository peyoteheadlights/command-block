"""The messages the bot keeps up to date: the status messages, the quest boards,
the weekly leaderboards, and the events and polls.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import time
from typing import TYPE_CHECKING, Any

from .. import levels
from . import botpc, client, layout, live, progress
from .commands import (
    rsvp_buttons,
    vote_buttons,
)

if TYPE_CHECKING:
    from .bot import Bot

BOARD_HOUR = 18  # on the PC's clock
BOARDS_KEY = "discord_leaderboards"  # guild id -> the day its leaderboard was last posted
POSTS_KEY = "discord_status_posts"  # status channel id -> {"message", "words"}
QUEST_BOARDS_KEY = "discord_quest_boards"  # quests channel id -> {"message", "words"}


class Posts:
    """Posts each message once, then edits it when its words change."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        # Event and poll posts: two quick presses can't leave older counts showing.
        self._posts_lock = asyncio.Lock()

    async def update_live(self) -> None:
        """Edit what changed, and nothing else (weak mini PCs, and Discord's
        rate limits)."""
        self.bot.chat.consoles = layout.consoles(self.bot.core.db, set(self.bot.guilds))
        if not self.bot.rest_only:
            remote = self.bot.core.botpc.remote()
            tied = sorted({r for gid in self.bot.guilds for r in self.bot.server_names(gid, True)})
            line = live.presence(
                [
                    live.seen(self.bot.core.discord_servers[r])
                    if r in self.bot.core.discord_servers
                    else remote[r]
                    for r in tied
                ]
            )
            if line and line != self.bot.gateway.presence:
                await self.bot.gateway.set_presence(line)
        shared = layout.addresses(self.bot.core.db)
        posts = self.bot.core.db.get_setting(POSTS_KEY, {}) or {}
        changed = False
        for gid in list(self.bot.guilds):
            for row in layout.channels(self.bot.core.db, gid):
                ctx = self.bot.core.discord_servers.get(row["server_id"])
                if row["kind"] != "status" or ctx is None:
                    continue
                words = live.status_message(ctx, shared.get(ctx.server_id))
                post = posts.get(row["channel_id"]) or {}
                if post.get("words") == words:
                    continue
                posts[row["channel_id"]] = {
                    "message": await self._post_or_edit(
                        row["channel_id"], post.get("message"), words
                    ),
                    "words": words,
                }
                changed = True
        if changed:
            self.bot.core.db.set_setting(POSTS_KEY, posts)

    async def _post_or_edit(
        self,
        channel_id: str,
        message_id: str | None,
        words: str,
        components: list[dict] | None = None,
    ) -> str:
        body: dict[str, Any] = {"content": words, "allowed_mentions": {"parse": []}}
        if components is not None:
            body["components"] = components
        if message_id:
            try:
                await self.bot.rest.request(
                    "PATCH", f"/channels/{channel_id}/messages/{message_id}", body
                )
                return message_id
            except client.DiscordError as exc:
                if exc.status != 404:  # deleted by someone: post a new one
                    raise
        made = await self.bot.rest.request("POST", f"/channels/{channel_id}/messages", body)
        return str(made["id"])

    async def post_leaderboards(self, now: datetime.datetime | None = None) -> None:
        """Each Discord server's weekly leaderboard, on its day from 18:00,
        once (remembered, so a restart doesn't post it twice)."""
        now = now or datetime.datetime.now()
        if now.hour < BOARD_HOUR:
            return
        db = self.bot.core.db
        posted = db.get_setting(BOARDS_KEY, {}) or {}
        today = now.date().isoformat()
        for gid in list(self.bot.guilds):
            channel = layout.levels_channel(db, gid)
            day = layout.level_settings(db, gid)["leaderboard_day"]
            if day != now.weekday() or not channel or posted.get(gid) == today:
                continue
            names = self.bot.server_names(gid, True)
            if not names:
                continue
            ids = sorted(r for r in names if r in self.bot.core.discord_servers)
            played = levels.weekly_playtime(db, ids, now.timestamp())
            members = levels.members_on(db, ids)
            off = []
            for pc in sorted({r.partition("@")[2] for r in names} - {""}):
                sids = [r.partition("@")[0] for r in names if r.endswith(f"@{pc}")]
                found = await self.bot.core.botpc.call(
                    pc, "leaderboard", {"servers": sids, "until": now.timestamp()}
                )
                if found is None or found is botpc.WAITING:
                    off.append(self.bot.core.botpc.name_of(pc))
                    continue
                played += found.get("played") or []
                members |= set(found.get("members") or [])
            words = progress.leaderboard(
                " and ".join(sorted(names.values())),
                levels.most_played(played),
                levels.top_levels(members, self.bot.xp()),
                off,
            )
            await self.bot.rest.say(channel, words[:2000])
            posted[gid] = today
            db.set_setting(BOARDS_KEY, posted)

    # -- quests ------------------------------------------------------------------
    async def update_quests(self) -> None:
        """Everyone's quest progress, the Discord roles quests gave, then
        each Discord server's board, edited only when its words changed."""
        quests = self.bot.core.quests
        await quests.progress.check()
        await self.bot.roles.give_roles()
        db = self.bot.core.db
        boards = db.get_setting(QUEST_BOARDS_KEY, {}) or {}
        changed = False
        for gid in list(self.bot.guilds):
            channel = layout.shared_channel(db, gid, "quests")
            names = self.bot.server_names(gid)
            if not channel or not names:
                continue
            tops = []
            for sid in sorted(names):
                ctx = self.bot.core.servers.get(sid)
                if ctx is not None:
                    tops.append((names[sid], await quests.boards.tops(ctx)))
            words = progress.board(
                [(names[sid], quests.board(sid)) for sid in sorted(names)],
                ideas=any(quests.ideas_on(sid) for sid in names),
                tops=tops,
            )
            post = boards.get(channel) or {}
            if post.get("words") == words:
                continue
            boards[channel] = {
                "message": await self._post_or_edit(channel, post.get("message"), words),
                "words": words,
            }
            changed = True
        if changed:
            db.set_setting(QUEST_BOARDS_KEY, boards)

    # -- events and polls -----------------------------------------------------------
    async def update_events(self) -> None:
        """Each event's and poll's message in the events channels (edited
        only when its words change), the reminder an hour before, and a
        poll's result when it closes."""
        async with self._posts_lock:
            found = self.bot.core.game_events
            now = time.time()
            # recent() and polls() only list servers that are still there.
            servers = self.bot.core.discord_servers
            for event in found.recent():
                view = found.view(event)
                if view["state"] == "coming" and not event["reminded_at"]:
                    await self._remind(event, view, now)
                await self._show(
                    "game_events",
                    event,
                    progress.event_post(view, servers[event["server_id"]].name),
                    rsvp_buttons(view, self.bot.core.botpc.to_discord(event["server_id"])),
                    new=view["state"] in ("coming", "on"),
                )
            for poll in found.polls():
                view = found.poll_view(poll)
                await self._show(
                    "polls",
                    poll,
                    progress.poll_post(view, servers[poll["server_id"]].name),
                    vote_buttons(view, self.bot.core.botpc.to_discord(poll["server_id"])),
                    None if view["open"] else progress.poll_result(view),
                    new=view["open"],
                )

    async def _show(
        self,
        table: str,
        row: dict[str, Any],
        words: str,
        buttons: list[dict],
        result: str | None = None,
        new: bool = True,
    ) -> None:
        """Post or edit one event's or poll's message in each events channel
        of the Discord servers set up for its server; ``result`` is posted
        once below it. With ``new`` False only an earlier message is edited
        (a Discord server set up later doesn't get last week's events)."""
        db = self.bot.core.db
        posts = json.loads(row["posts"] or "{}")
        before = json.dumps(posts, sort_keys=True)
        for gid in list(self.bot.guilds):
            channel = layout.shared_channel(db, gid, "events")
            if not channel or row["server_id"] not in layout.servers_of(db, gid):
                continue
            post = posts.get(channel) or {}
            if not post and not new:
                continue
            if post.get("words") != words:
                message = await self._post_or_edit(channel, post.get("message"), words, buttons)
                post = posts[channel] = {**post, "message": message, "words": words}
            if result and not post.get("result"):
                await self.bot.rest.say(channel, result)
                post["result"] = True
        if json.dumps(posts, sort_keys=True) != before:
            db.execute(f"UPDATE {table} SET posts = ? WHERE id = ?", (json.dumps(posts), row["id"]))

    async def _remind(self, event: dict[str, Any], view: dict[str, Any], now: float) -> None:
        """An hour before: one message pinging only the members who said
        Going, or (the Discord server's choice) a private message to each;
        anyone who blocks those is pinged instead. An event made less than
        an hour ahead gets none."""
        from ..game_events import REMIND_BEFORE

        if now < event["starts_at"] - REMIND_BEFORE:
            return
        db = self.bot.core.db
        if not db.execute(
            "UPDATE game_events SET reminded_at = ? WHERE id = ? AND reminded_at IS NULL",
            (now, event["id"]),
        ).rowcount:
            return
        going = [r["discord_id"] for r in view["going"]]
        if not going or event["created_at"] > event["starts_at"] - REMIND_BEFORE:
            return
        messaged: set[str] = set()  # once, even when two Discord servers want it private
        for gid in list(self.bot.guilds):
            channel = layout.shared_channel(db, gid, "events")
            if not channel or event["server_id"] not in layout.servers_of(db, gid):
                continue
            pinged = going
            if layout.guild_options(db, gid)["reminders"] == "private":
                server = self.bot.core.discord_servers[event["server_id"]].name
                words = progress.private_reminder(event, server, self.bot.guilds[gid]["name"])
                pinged = []
                for member in going:
                    if member in messaged:
                        continue
                    if await self.bot.whisper(member, words):
                        messaged.add(member)
                    else:
                        pinged.append(member)
            for i in range(0, len(pinged), 50):  # Discord pings at most 100 a message
                some = pinged[i : i + 50]
                await self.bot.rest.say(channel, progress.reminder(event, some), ping=some)
