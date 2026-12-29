"""The chat bridge between the game and Discord, and the console channels."""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..minecraft.chat import ChatError, say
from ..minecraft.commands import CommandError
from ..minecraft.process import ServerError
from ..security import permissions as P
from ..security.auth import AuthError, RateLimiter
from . import bridge, layout

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("msc.discord")

STORE_AFTER_JOIN = 120.0  # Tebex runs a purchase's commands within minutes of a join
BATCH = 1.0  # seconds game lines are gathered before they're posted
CONSOLE_BATCH = 2.0  # seconds console lines are gathered before they're posted
CONSOLE_KEPT = 40  # console lines waiting per channel; older ones are left out
REFUSED = "\N{NO ENTRY SIGN}"  # the reaction on a message that didn't go into the game


class Chat:
    """Game lines to Discord, and Discord messages to the game."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.chat_rate = RateLimiter(5, 10.0)  # the chat bridge, per member
        self._outbox: dict[str, list[str]] = {}  # chat channel id -> game lines to post
        self._console_lock = asyncio.Lock()
        # Each server's console channels, read from the database once a
        # minute and on a change, never per console line.
        self.consoles: dict[str, list[str]] = {}
        self._console_out: dict[str, list[str]] = {}  # channel id -> lines to post
        self._left_out: dict[str, int] = {}  # channel id -> lines dropped while busy

    # -- the chat bridge ------------------------------------------------------------
    def channels(self, guild_ids: Iterable[str]) -> list[dict[str, Any]]:
        return [
            row
            for gid in guild_ids
            for row in layout.channels(self.bot.core.db, gid)
            if row["kind"] == "chat"
        ]

    async def from_game(self, event: Event) -> None:
        """A bus event: chat and player lines go to the server's chat
        channels, gathered for a moment so a busy chat is one post; console
        lines to its console channels."""
        if not self.bot.connected or event.server_id not in self.bot.core.discord_servers:
            return
        if event.type == "console":
            self._to_console(event)
            return
        if event.type == "player_joined":
            self.bot.roles.store_due = min(self.bot.roles.store_due, time.time() + STORE_AFTER_JOIN)
        line = bridge.game_line(event)
        if line is None:
            return
        for row in self.channels(list(self.bot.guilds)):
            if row["server_id"] == event.server_id:
                waiting = self._outbox.setdefault(row["channel_id"], [])
                waiting.append(line)
                if len(waiting) == 1:
                    self.bot.spawn(self._post_lines(row["channel_id"]))

    async def channel_changed(self, channel: dict) -> None:
        """Someone turned a chat channel's slowmode off or down: it goes back."""
        gid = str(channel.get("guild_id") or "")
        if gid in self.bot.guilds and any(
            r["channel_id"] == channel.get("id") for r in self.channels([gid])
        ):
            if await layout.keep_slowmode(self.bot.rest, channel):
                log.info("set the chat channel's slowmode back to %s s", layout.SLOWMODE)

    async def _post_lines(self, channel_id: str) -> None:
        await asyncio.sleep(BATCH)
        for words in bridge.batches(self._outbox.pop(channel_id, [])):
            await self.bot.rest.say(channel_id, words)

    # -- the console channel ---------------------------------------------------------
    def _to_console(self, event: Event) -> None:
        """Read only: nothing typed in a console channel goes anywhere."""
        channels = self.consoles.get(event.server_id or "")
        if not channels:
            return
        line = bridge.console_line(str((event.data or {}).get("raw") or event.message))
        if line is None:
            return
        for channel_id in channels:
            waiting = self._console_out.setdefault(channel_id, [])
            waiting.append(line)
            if len(waiting) > CONSOLE_KEPT:
                del waiting[0]
                self._left_out[channel_id] = self._left_out.get(channel_id, 0) + 1
            if len(waiting) == 1:
                self.bot.spawn(self._post_console(channel_id))

    async def _post_console(self, channel_id: str) -> None:
        await asyncio.sleep(CONSOLE_BATCH)
        async with self._console_lock:  # posts stay in the console's order
            lines = self._console_out.pop(channel_id, [])
            left_out = self._left_out.pop(channel_id, 0)
            for words in bridge.console_posts(lines, left_out):
                await self.bot.rest.say(channel_id, words)

    async def from_discord(self, message: dict) -> None:
        """A message in a chat channel goes into the game, cleaned to one
        plain line. Bots and webhooks (the alerts webhook too) are left out."""
        guild_id, author = message.get("guild_id"), message.get("author") or {}
        if (
            not guild_id
            or author.get("bot")
            or message.get("webhook_id")
            or message.get("type") not in (0, 19)  # a plain message or a reply
        ):
            return
        channel_id = str(message.get("channel_id"))
        server_id = next(
            (
                r["server_id"]
                for r in self.channels([str(guild_id)])
                if r["channel_id"] == channel_id
            ),
            None,
        )
        if server_id and "@" in server_id and not self.bot.rest_only:  # on another PC
            found = await self.bot.core.botpc.call(
                server_id.partition("@")[2], "message", {"message": message}
            )
            if found is None:
                log.info("a Discord message didn't reach a server on a PC that's off")
            return
        ctx = self.bot.core.discord_servers.get(server_id or "")
        if ctx is None or ctx.server.state.value != "ONLINE":
            return
        roles = [str(r) for r in (message.get("member") or {}).get("roles") or []]
        try:
            principal = layout.member_principal(self.bot.core.db, str(guild_id), author, roles)
            P.check(principal, P.SERVER_VIEW, ctx.server_id)
            self.chat_rate.check(f"chat:{author.get('id')}")
        except AuthError:
            return  # too fast: dropped, quietly (a reaction each would be a flood too)
        report = self.bot.reports.get(str(guild_id)) or {}
        names = {
            x["id"]: x["name"] for x in [*report.get("roles", []), *report.get("channels", [])]
        }
        text = bridge.to_game(message, names)
        if not text:
            return
        if bridge.looks_like_console(text):
            emoji = urllib.parse.quote(REFUSED)
            await self.bot.rest.request(
                "PUT", f"/channels/{channel_id}/messages/{message['id']}/reactions/{emoji}/@me"
            )
            return
        name = bridge.display_name(message, [self.bot.core.auth.owner_username])
        line = bridge.say_line(name, text)
        if not line:
            return
        # The console prints it back as "[Server] [Discord] Sam: hi": the
        # chat log reads that as a Discord line, which isn't posted again.
        try:
            await say(ctx.server, line, discord=True)
        except (ChatError, CommandError, ServerError) as exc:
            log.info("a Discord message didn't reach %s: %s", ctx.name, exc)
