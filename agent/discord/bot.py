"""The Discord bot: its connection, the alerts it posts and what the apps see.

Made by AgentCore only when a bot token is set (MCSC_DISCORD_BOT_TOKEN in
.env). Every slash command becomes a sign-in of kind "discord" built from
the member's Discord roles (layout.member_principal) and is checked with
``permissions.check``, exactly like an API route, then rate-limited per
member and written to the audit log (answers.py). Each command in
commands.py declares the permission it needs, and tests/test_discord.py walks them all.

What it says in Discord is plain English here: Discord shows one language
to everyone, and the apps' words table is for the apps.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
import urllib.parse
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

import httpx

from .. import levels
from ..config import PROJECT_ROOT
from ..events import OWNER_ONLY_EVENTS, Event
from ..minecraft.playeractions import PlayerActionError
from ..startrequests import TOLD, StartRequest
from ..tasks import stop_tasks
from ..whitelist import settled, settled_words
from . import client, layout
from .answers import Answers
from .calls import Refused
from .chat import Chat
from .commands import (
    alert_buttons,
    command_list,
)
from .posts import Posts
from .roles import Roles

if TYPE_CHECKING:
    from ..core import AgentCore, ServerContext

log = logging.getLogger("msc.discord")

DEFAULT_NAME = "Command Block"
LOGO = PROJECT_ROOT / "desktop" / "images" / "icon-192.png"
# Guild events, plus messages when the Message Content switch is on (the
# chat bridge's Discord to game half). Asking for a switch that's off would
# stop the bot, so it's only asked for once Discord says it's on.
INTENTS = client.GUILDS
MESSAGE_INTENTS = client.GUILD_MESSAGES | client.MESSAGE_CONTENT
PROFILE_KEY = "discord_profile"
LIVE_FIRST = 5.0  # seconds after logging in (the Discord servers arrive first)
LIVE_EVERY = 60.0  # seconds between status message and presence checks
# A quest's screenshot only comes from Discord's own image servers.
SCREENSHOT_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")
MAX_SCREENSHOT = 8 * 1024 * 1024


class Bot:
    """``rest_only``: on a PC that isn't the Bot PC (agent/discord/botpc.py).
    No live connection; it posts this PC's own servers' alerts, chat, status
    messages and events, and answers what the Bot PC passes on."""

    def __init__(self, core: AgentCore, token: str, rest_only: bool = False):
        self.core = core
        self.token = token
        self.rest_only = rest_only
        self.ready = False  # rest_only: Discord answered with the bot's facts
        self.rest = client.Rest(token)
        self.gateway = client.Gateway(self.rest, token, INTENTS, self._event, self._before_login)
        self.user: dict = {}
        self.app: dict = {}  # the application, with its switches (flags)
        self.guilds: dict[str, dict] = {}  # id -> {"id", "name"}
        self.reports: dict[str, dict] = {}  # id -> layout.inspect's answer
        self.started: dict[str, float] = {}  # server id -> last /start from Discord
        self._task: asyncio.Task | None = None
        self._live: asyncio.Task | None = None
        self._jobs: set[asyncio.Task] = set()
        self._setting_up = asyncio.Lock()  # one "Set up this server" at a time
        core.start_requests.on_close = self.request_closed
        core.whitelist.on_answer = self.form_answered
        self.roles = Roles(self)
        self.posts = Posts(self)
        self.chat = Chat(self)
        self.answers = Answers(self)
        core.bus.subscribe(self.chat.from_game)

    @property
    def connected(self) -> bool:
        return self.ready if self.rest_only else self.gateway.state == "connected"

    # -- running -------------------------------------------------------------
    def start(self) -> None:
        work = self._rest() if self.rest_only else self._run()
        self._task = asyncio.create_task(work, name="discord-bot")

    async def _rest(self) -> None:
        while not self.ready:  # Discord or the network down: a minute later
            try:
                self.app = await self.rest.request("GET", "/applications/@me")
                self.user = await self.rest.request("GET", "/users/@me")
                break
            except client.TokenRejected:
                self.gateway.state, self.gateway.detail = (
                    "token_rejected",
                    "Discord refused the token.",
                )
                return
            except client.DiscordError as exc:
                log.info("Discord didn't answer this PC's bot: %s", exc)
                self.gateway.detail = str(exc)
                await asyncio.sleep(LIVE_EVERY)
        self.core.botpc.restore()  # the Discord servers and their settings
        self.ready = True
        await self._live_loop()

    async def _run(self) -> None:
        await self.gateway.run()
        if self.gateway.state == "token_rejected":
            await self.core.bus.publish(
                Event(
                    type="discord_token_rejected",
                    level="error",
                    message="Discord refused the bot's token. Paste a new one on the Discord page.",
                )
            )

    async def stop(self) -> None:
        if self.core.start_requests.on_close == self.request_closed:
            self.core.start_requests.on_close = None
        if self.core.whitelist.on_answer == self.form_answered:
            self.core.whitelist.on_answer = None
        self.core.bus.unsubscribe(self.chat.from_game)
        for task in [self._live, *self._jobs]:
            if task:
                task.cancel()
        await stop_tasks(self._task)
        await self.rest.close()

    def spawn(self, work: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(work)
        self._jobs.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task) -> None:
        self._jobs.discard(task)
        if not task.cancelled() and task.exception():
            exc = task.exception()
            log.warning(
                "Discord work failed: %s",
                exc if isinstance(exc, client.DiscordError) else type(exc).__name__,
            )

    async def _before_login(self) -> None:
        """Before each fresh login: read the switches, ask for what's on."""
        self.app = await self.rest.request("GET", "/applications/@me")
        on = self.switches()["message_content"]
        self.gateway.intents = (
            INTENTS
            | (MESSAGE_INTENTS if on else 0)
            | (client.GUILD_MEMBERS if self.wants_members() else 0)
        )

    def wants_members(self) -> bool:
        """The Server Members switch is on and a Discord server takes people
        off the whitelist when they leave (only then is "left" asked for)."""
        options = self.core.db.get_setting(layout.OPTIONS_KEY, {}) or {}
        return bool(self.switches()["members"]) and any(
            o.get("remove_on_leave") for o in options.values()
        )

    async def _event(self, name: str, data: dict) -> None:
        if name == "READY":
            self.user = data.get("user") or {}
            self.spawn(self._after_ready())
            if self._live is None:
                self._live = asyncio.create_task(self._live_loop(), name="discord-live")
        elif name in ("GUILD_CREATE", "GUILD_UPDATE"):
            self.guilds[data["id"]] = {"id": data["id"], "name": data.get("name", "")}
            if name == "GUILD_CREATE":
                self.spawn(self.refresh(data["id"]))
        elif name == "GUILD_DELETE" and not data.get("unavailable"):
            self.guilds.pop(data["id"], None)
            self.reports.pop(data["id"], None)
        elif name == "INTERACTION_CREATE":
            self.spawn(self.answers.handle(data))
        elif name == "MESSAGE_CREATE":
            self.spawn(self.chat.from_discord(data))
        elif name == "GUILD_MEMBER_REMOVE":
            self.spawn(self.member_left(data))
        elif name == "CHANNEL_UPDATE":
            self.spawn(self.chat.channel_changed(data))

    # -- the status messages and the presence line ------------------------------
    async def _live_loop(self) -> None:
        """Once a minute: the status messages, Level roles and level-ups,
        and the weekly leaderboards. One failing doesn't stop the others."""
        await asyncio.sleep(0 if self.rest_only else LIVE_FIRST)
        while True:
            # Levels and leaderboards count every PC's servers: the Bot PC's job.
            works = [
                self.posts.update_live,
                self.posts.update_quests,
                self.posts.update_events,
                self.minute,
            ]
            if not self.rest_only:
                works += [
                    self.roles.update_levels,
                    self.posts.post_leaderboards,
                    self.roles.update_store_roles,
                ]
            for work in works:
                try:
                    await work()
                except client.DiscordError as exc:
                    log.info("Discord %s didn't work: %s", work.__name__, exc)
                except Exception:
                    log.exception("Discord %s didn't work", work.__name__)
            await asyncio.sleep(LIVE_EVERY)

    async def minute(self) -> None:
        self.core.botpc.minute(self)

    async def whisper(self, member_id: str, words: str) -> bool:
        """A private message; False when it couldn't be sent (the member
        blocks them, left, or Discord didn't answer): they're pinged then."""
        try:
            dm = await self.rest.request("POST", "/users/@me/channels", {"recipient_id": member_id})
            await self.rest.say(dm["id"], words)
        except client.DiscordError as exc:
            log.info("couldn't send a private reminder: %s", exc)
            return False
        return True

    async def screenshot(self, attachment: dict) -> tuple[bytes, str]:
        """A screenshot sent with /quest done, from Discord's own image
        servers only, at most 8 MB, and only a real PNG or JPEG."""
        url = str(attachment.get("url") or "")
        where = urllib.parse.urlsplit(url)
        if where.scheme != "https" or where.hostname not in SCREENSHOT_HOSTS:
            raise Refused("That picture didn't come from Discord.")
        if int(attachment.get("size") or 0) > MAX_SCREENSHOT:
            raise Refused("The screenshot is too big: 8 MB at most.")
        data = bytearray()
        async with httpx.AsyncClient(transport=client.TRANSPORT, timeout=20) as http:
            async with http.stream("GET", url) as answer:
                if answer.status_code != 200:
                    raise Refused("Discord didn't hand over the screenshot. Try again.")
                async for chunk in answer.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_SCREENSHOT:
                        raise Refused("The screenshot is too big: 8 MB at most.")
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return bytes(data), "png"
        if data.startswith(b"\xff\xd8\xff"):
            return bytes(data), "jpg"
        raise Refused("The screenshot has to be a PNG or JPEG picture.")

    # -- alerts ------------------------------------------------------------------
    def owner_id(self) -> str | None:
        """The Discord account that made the bot's application: the owner,
        who set the bot up. A team's owner when a team holds it."""
        team = self.app.get("team") or {}
        if team.get("owner_user_id"):
            return str(team["owner_user_id"])
        owner = (self.app.get("owner") or {}).get("id")
        return str(owner) if owner else None

    async def tell_owner(self, words: str) -> bool:
        """A private message to the owner. False when it couldn't be sent."""
        owner = self.owner_id()
        if not self.connected or owner is None:
            return False
        return await self.whisper(owner, words)

    def posts_alert(self, event: Event) -> bool:
        """Whether this alert goes to an alerts channel: only a Minecraft
        server's own alerts, never the ones about the PC (owner only)."""
        return (
            self.connected
            and event.server_id in self.core.discord_servers
            and event.type not in OWNER_ONLY_EVENTS
            and bool(layout.alert_channels(self.core.db, event.server_id, self.guilds))
        )

    async def post_alert(self, event: Event, embed: dict) -> int:
        assert event.server_id is not None
        request = (
            self.core.start_requests.get(event.server_id) if event.type == "start_request" else None
        )
        body = {
            "embeds": [embed],
            "components": alert_buttons(event, self.core.discord_servers[event.server_id]),
            "allowed_mentions": {"parse": []},
        }
        sent = 0
        for channel_id in layout.alert_channels(self.core.db, event.server_id, self.guilds):
            made = await self.rest.request("POST", f"/channels/{channel_id}/messages", body)
            sent += 1
            if request is not None:
                request.posts.append([channel_id, str(made["id"])])
        if request is not None:
            self.core.start_requests.save()
        return sent

    async def request_closed(self, request: StartRequest, how: str) -> None:
        """A start request ended: the asker hears it where they asked, and
        its alerts lose their buttons and say how."""
        reply = request.reply or {}
        if reply.get("channel_id") and reply.get("member_id"):
            ctx = self.core.discord_servers.get(request.server_id)
            told = TOLD[how].format(server=ctx.name if ctx else request.server_id)
            self.spawn(self.tell(reply["channel_id"], reply["member_id"], told))
        words = {
            "started": "Answered: started.",
            "no": "Answered: not now.",
            "expired": "Nobody answered.",
            "online": "Started another way.",
        }[how]
        for channel_id, message_id in request.posts:
            self.spawn(
                self.rest.request(
                    "PATCH",
                    f"/channels/{channel_id}/messages/{message_id}",
                    {"content": words, "components": []},
                )
            )

    # -- the whitelist ------------------------------------------------------------------
    async def member_left(self, data: dict) -> None:
        """Someone left a Discord server that takes people off the whitelist
        when they leave: each of their linked accounts on its Minecraft
        servers goes (once the server is online, if it's stopped)."""
        gid = str(data.get("guild_id") or "")
        member = str((data.get("user") or {}).get("id") or "")
        db = self.core.db
        if gid not in self.guilds or not layout.guild_options(db, gid)["remove_on_leave"]:
            return
        if not self.rest_only:  # the other PCs' servers too
            self.core.botpc.member_left(self, data)
        servers = set(layout.servers_of(db, gid))
        for row in self.core.links.of_member(member):
            ctx = self.core.discord_servers.get(row["server_id"])
            if ctx is None or row["server_id"] not in servers:
                continue
            try:
                await self.core.whitelist.remove(
                    ctx, row["name"], f"{row['discord_name']} (left Discord)"
                )
            except PlayerActionError as exc:
                log.info("couldn't take someone who left Discord off the whitelist: %s", exc)

    async def form_answered(self, ctx: ServerContext, form: dict, pending: Any) -> None:
        """A whitelist request was answered (here or in the app): the asker
        hears it in the channel they asked in, once the server answered."""
        if form.get("channel_id"):
            self.spawn(self._tell_form(ctx, form, pending))

    async def _tell_form(self, ctx: ServerContext, form: dict, pending: Any) -> None:
        if pending is None:
            words = f"your request to join {ctx.name} was turned down."
        else:
            words = settled_words(ctx, form["name"], await settled(pending))
        await self.tell(str(form["channel_id"]), str(form["discord_id"]), words)

    async def _after_ready(self) -> None:
        saved = self.core.db.get_setting(PROFILE_KEY, {}) or {}
        if saved.get("user") != self.user.get("id"):
            # Named "Command Block" with the logo the first time, once per bot.
            self.core.db.set_setting(PROFILE_KEY, {"user": self.user.get("id")})
            try:
                await self.set_profile(DEFAULT_NAME, logo())
            except client.DiscordError as exc:
                log.info("couldn't set the bot's name and picture: %s", exc)

    async def refresh(self, guild_id: str) -> None:
        """Register the commands in a Discord server, then check it."""
        self.chat.consoles = layout.consoles(self.core.db, set(self.guilds))
        await self.rest.request(
            "PUT",
            f"/applications/{self.app['id']}/guilds/{guild_id}/commands",
            command_list(self.choices(guild_id), self.rented_choices()),
        )
        await self.check(guild_id)

    async def check(self, guild_id: str | None = None) -> None:
        names = {sid: ctx.name for sid, ctx in self.core.discord_servers.items()}
        names.update({r: s["name"] for r, s in self.core.botpc.remote().items()})
        for gid in [guild_id] if guild_id else list(self.guilds):
            try:
                report = await layout.inspect(self.rest, self.core.db, gid, self.user["id"], names)
            except client.DiscordError as exc:
                report = {"problems": [{"id": "unreadable", "detail": str(exc)}]}
            self.reports[gid] = {**report, "checked_at": time.time()}

    def server_names(self, guild_id: str, everywhere: bool = False) -> dict[str, str]:
        """The Minecraft servers this Discord server is for, id -> name.
        ``everywhere``: on the Bot PC, with those on the other PCs too
        ("survival@<pc>")."""
        remote = self.core.botpc.remote() if everywhere and not self.rest_only else {}
        return {
            sid: self.core.discord_servers[sid].name
            if sid in self.core.discord_servers
            else remote[sid]["name"]
            for sid in layout.servers_of(self.core.db, guild_id)
            if sid in self.core.discord_servers or sid in remote
        }

    def choices(self, guild_id: str) -> dict[str, str]:
        """The server option's choices, as Discord names them; two servers
        with one name say which PC each is on."""
        names = self.server_names(guild_id, True)
        remote = self.core.botpc.remote()
        joined = self.core.pcs.joined()
        twice = {n for n in names.values() if joined and list(names.values()).count(n) > 1}
        here = self.core.pcs.name()
        return {
            self.core.botpc.to_discord(r): (
                f"{n} ({remote[r]['pc_name'] if r in remote else here})" if n in twice else n
            )
            for r, n in names.items()
        }

    def rented_choices(self) -> dict[str, str]:
        """Rented servers the owner put on Discord (agent/rented.py)."""
        return {
            s.id: f"{s.name} ({self.core.rented.panels[s.panel_id]['host']})"
            for s in self.core.rented.servers.values()
            if s.discord != "off"
        }

    def xp(self) -> dict[str, int]:
        """Levels XP, on every PC (the other PCs say theirs in bot_news)."""
        found = levels.all_xp(self.core.db)
        for member, more in self.core.botpc.remote_xp().items():
            found[member] = found.get(member, 0) + more
        return found

    # -- what the apps see --------------------------------------------------------
    def switches(self) -> dict[str, bool | None]:
        flags = self.app.get("flags")
        if flags is None:
            return {"message_content": None, "members": None}
        return {
            "message_content": bool(flags & client.FLAG_MESSAGE_CONTENT),
            "members": bool(flags & client.FLAG_MEMBERS),
        }

    def status(self) -> dict[str, Any]:
        switches = self.switches()
        off = []
        if switches["message_content"] is False:
            off.append("chat_from_discord")
        if switches["members"] is False:
            off.append("remove_on_leave")
        app_id = self.app.get("id")
        remote = self.core.botpc.remote()
        return {
            "token_set": True,
            "state": "elsewhere" if self.rest_only else self.gateway.state,
            "bot_pc": self.core.botpc.status(),
            "servers": [
                {"id": sid, "name": ctx.name}
                for sid, ctx in sorted(self.core.discord_servers.items())
            ]
            + [
                {"id": r, "name": f"{s['name']} ({s['pc_name']})"}
                for r, s in sorted(remote.items())
            ],
            "detail": self.gateway.detail,
            "connected_at": self.gateway.connected_at,
            "name": self.user.get("username"),
            "application_id": app_id,
            "invite_url": layout.invite_url(app_id) if app_id else None,
            "switches": switches,
            "features_off": off,
            "no_game_chat": sorted(
                sid
                for sid, ctx in self.core.discord_servers.items()
                if not ctx.config.server_type.reads_chat
            ),
            "addresses": layout.addresses(self.core.db),
            "webhook_with_bot": self.core.config.notifications.webhook_with_bot,
            "guilds": [
                {
                    **guild,
                    "servers": layout.servers_of(self.core.db, guild["id"]),
                    "grants": layout.grants(self.core.db, guild["id"]),
                    "levels": self.levels_of(guild["id"]),
                    "options": layout.guild_options(self.core.db, guild["id"]),
                    "report": self.reports.get(guild["id"]),
                }
                for guild in sorted(self.guilds.values(), key=lambda g: g["name"].lower())
            ],
        }

    def levels_of(self, guild_id: str) -> dict[str, Any]:
        """A Discord server's Level settings and Level roles, with names."""
        names = {r["id"]: r["name"] for r in (self.reports.get(guild_id) or {}).get("roles") or []}
        settings = layout.level_settings(self.core.db, guild_id)
        return {
            "announce": settings["announce"],
            "leaderboard_day": settings["leaderboard_day"],
            "roles": [
                {"level": at, "role_id": rid, "name": names.get(rid)}
                for at, rid in layout.level_roles(self.core.db, guild_id)
            ],
            "store_ranks": self.roles.store_ranks_of(guild_id),
        }

    def problem(self) -> dict[str, Any] | None:
        """The first thing wrong, for the Recommendations card and the
        checklist; None when nothing is (or nothing is known yet)."""
        if self.gateway.state in ("token_rejected", "intents_refused", "refused"):
            return {"id": self.gateway.state}
        for gid, report in self.reports.items():
            for problem in report.get("problems") or []:
                if problem["id"] in (
                    "manage_roles",
                    "role_too_low",
                    "channel_blocked",
                    "console_public",
                ):
                    return {**problem, "guild": self.guilds.get(gid, {}).get("name", "")}
        return None

    async def set_profile(self, name: str | None = None, avatar: bytes | None = None) -> None:
        body: dict[str, Any] = {}
        if name:
            body["username"] = name
        if avatar:
            kind = "png" if avatar.startswith(b"\x89PNG") else "jpeg"
            body["avatar"] = f"data:image/{kind};base64,{base64.b64encode(avatar).decode()}"
        if body:
            self.user = await self.rest.request("PATCH", "/users/@me", body) or self.user

    async def set_up(self, guild_id: str, server_ids: list[str]) -> dict[str, Any]:
        names = {s["id"]: s["name"] for s in self.status()["servers"]}
        servers = {sid: names[sid] for sid in server_ids}
        async with self._setting_up:  # a double click waits, then finds it all made
            made = await layout.set_up(self.rest, self.core.db, guild_id, servers)
        await self.refresh(guild_id)
        return made

    async def tell(self, channel_id: str, member_id: str, words: str) -> None:
        """A message in a channel that pings only that member."""
        await self.rest.say(channel_id, f"<@{member_id}> {words}", ping=[member_id])


def logo() -> bytes | None:
    try:
        return LOGO.read_bytes()
    except OSError:
        return None
