"""Answering a slash command, a button or a pop-up form."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..security import permissions as P
from ..security.auth import AuthError, RateLimiter
from . import client, layout
from .calls import EPHEMERAL, SAYS_WHY, Button, Call, Command, Refused
from .commands import (
    BUTTONS,
    COMMANDS,
    GROUPS,
    form_of,
    form_values,
    sure_buttons,
)

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("msc.discord")

ALREADY_ANSWERED = 40060  # Discord: this interaction already has its first answer
SAY_WAITING = 2.0  # another PC this slow: say "Still waiting" before Discord's 3 s run out


class Answers:
    """Checks who asked and what for, runs the command, and answers."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        # Per member, like the sign-in limiter: a burst is fine, a flood isn't.
        self.rate = RateLimiter(8, 60.0)

    # -- commands -------------------------------------------------------------------
    async def handle(self, data: dict, server: str | None = None) -> None:
        """A slash command (type 2), a button press (type 3) or a filled-in
        pop-up form (type 5): rate limit, pick the server, check the
        permission like a route, run, answer, audit. A server on another PC:
        passed on to that PC, which does all that itself. ``server``: the
        server the Bot PC picked, when it passed it on here."""
        kind = data.get("type")
        body = data.get("data") or {}
        member = data.get("member") or {}
        user = member.get("user") or {}
        guild_id = data.get("guild_id")
        if kind not in (2, 3, 5) or not guild_id or not user.get("id"):
            return
        call = Call(
            guild_id=str(guild_id),
            channel_id=data.get("channel_id"),
            user=user,
            principal=layout.member_principal(
                self.bot.core.db, str(guild_id), user, [str(r) for r in member.get("roles") or []]
            ),
            options={o["name"]: o.get("value") for o in body.get("options") or [] if "name" in o},
            interaction=data,
        )
        asking: Button | None = None  # a button that asks "Are you sure?" first
        on_prompt = False  # pressed on the "Are you sure?" message: edit it in place
        form: Command | None = None  # a command whose pop-up form opens first
        if kind == 5:  # "form:<command>:<server>", as the form was opened
            _, wanted_command, wanted = (str(body.get("custom_id")).split(":", 2) + ["", ""])[:3]
            command = COMMANDS.get(wanted_command)
            if command is None or not command.form:
                return
            call.options = {**form_values(body), "server": wanted}
            name, permission, handler = f"/{command.name}", command.permission, command.handler
            needs_server, slow = True, command.slow
        elif kind == 2:
            name = str(body.get("name"))
            if name in GROUPS:  # "/quest join": the part after the group is an option
                sub: dict = next(iter(body.get("options") or []), {})
                name = f"{name} {sub.get('name')}"
                call.options = {
                    o["name"]: o.get("value") for o in sub.get("options") or [] if "name" in o
                }
            command = COMMANDS.get(name)
            if command is None:
                return
            name, permission, handler = f"/{command.name}", command.permission, command.handler
            needs_server, slow = command.needs_server, command.slow
            form = command if command.form else None
        else:
            custom = str(body.get("custom_id") or "")
            if custom == "cancel":
                await self.respond(data, "Left as it was.", update=True)
                return
            on_prompt = custom.startswith("sure:")
            action, wanted, call.arg = (custom.removeprefix("sure:").split(":", 2) + ["", ""])[:3]
            button = BUTTONS.get(action)
            if button is None:
                return
            call.options = {"server": wanted}
            name, permission, handler = f"button {action}", button.permission, button.handler
            needs_server, slow = True, True
            asking = button if button.sure and not on_prompt else None
        result, deferred = "ok", False
        if server:
            call.options["server"] = server
        try:
            self.rate.check(f"discord:{call.member_id}")
            server_id = self.pick_server(call) if needs_server else None
            if server_id and server_id not in self.bot.core.discord_servers:  # on another PC
                await self.pass_on(data, server_id, name)
                return
            P.check(call.principal, permission, server_id)
            if server_id:
                call.ctx = self.bot.core.discord_servers[server_id]
            if asking and call.ctx is not None:
                question = str(asking.sure).format(name=call.arg, server=call.ctx.name)
                await self.respond(data, question, components=sure_buttons(asking, call))
                return
            if form and call.ctx is not None:
                await self._callback(data, {"type": 9, "data": form_of(form, call.ctx)})
                return
            if slow:
                await self.defer(data, update=on_prompt)
                deferred = True
            words = await handler(self.bot, call)
        except AuthError as exc:
            result = "refused"
            words = (
                f"Slow down a little: try again in {exc.retry_after} s."
                if exc.status == 429
                else "Your Discord roles don't allow that on this server."
            )
        except SAYS_WHY as exc:
            result = "refused"
            words = str(exc)
        except Exception:
            log.exception("%s failed", name)
            result = "failed"
            words = "Something went wrong on the PC. The owner can find it in the agent's log."
        # Logged before answering, so it's there even if Discord can't be reached.
        self.bot.core.db.audit(
            "discord_command",
            user=call.principal.user,
            target=f"{name} {call.arg}".strip(),
            result=result,
            detail=f"Discord member {call.member_id}",
            server_id=call.ctx.server_id if call.ctx else None,
        )
        if deferred:
            await self.bot.rest.request(
                "PATCH", self.original(data), {"content": words[:2000], "components": []}
            )
        else:
            await self.respond(data, words, update=on_prompt)

    async def pass_on(self, data: dict, ref: str, name: str) -> None:
        """A server on another of the owner's PCs: that PC answers Discord
        itself. "Still waiting" when it's slow (Discord wants a first answer
        within 3 s; that PC's answer then replaces it), "That PC is off"
        when it can't be reached."""
        sid, _, pc = ref.partition("@")
        asked = asyncio.ensure_future(
            self.bot.core.botpc.call(pc, "interaction", {"interaction": data, "server": ref})
        )
        said_waiting = False
        if not (await asyncio.wait({asked}, timeout=SAY_WAITING))[0]:
            body = {
                "type": 4,
                "data": {
                    "content": self.bot.core.botpc.waiting_words(ref),
                    "allowed_mentions": {"parse": []},
                    "flags": EPHEMERAL,
                },
            }
            try:
                # Straight to Discord, not _callback: an answer that PC
                # already gave is never edited over.
                await self.bot.rest.request(
                    "POST", f"/interactions/{data['id']}/{data['token']}/callback", body
                )
                said_waiting = True
            except client.DiscordError as exc:
                # ALREADY_ANSWERED: that PC answered first. Anything else
                # (Discord's 3 s ran out): that PC's answer still comes.
                log.info("couldn't say still waiting: %s", exc)
        if await asked is not None:
            return
        starting = name in ("/start", "button start_yes", "/request-start")
        words = self.bot.core.botpc.off_words(ref, starting)
        if said_waiting:
            await self.bot.rest.request("PATCH", self.original(data), {"content": words})
        else:
            await self.respond(data, words)

    def pick_server(self, call: Call) -> str:
        """The option if given, else the channel's Minecraft server, else
        the only one; with several, ask which. One on another PC is
        "survival@<pc>" (on the Bot PC)."""
        names = self.bot.server_names(call.guild_id, True)
        known = set(self.bot.core.discord_servers) | (set() if self.bot.rest_only else set(names))
        wanted = call.options.get("server")
        if wanted:
            wanted = self.bot.core.botpc.local(str(wanted))
            if wanted not in known:
                raise Refused("That server isn't there any more.")
            return wanted
        here = (
            layout.server_of_channel(self.bot.core.db, call.guild_id, call.channel_id)
            if call.channel_id
            else None
        )
        if here in known:
            return str(here)
        if len(names) == 1:
            return next(iter(names))
        if not names:
            raise Refused(
                "This Discord server isn't set up for a Minecraft server yet. "
                'The owner can press "Set up this Discord server" in Command Block.'
            )
        raise Refused("Which server? Add the server option: " + ", ".join(sorted(names.values())))

    async def respond(
        self,
        interaction: dict,
        words: str,
        update: bool = False,
        components: list[dict] | None = None,
    ) -> None:
        """Answer only the member sees, or (``update``) change the message
        the pressed button is on."""
        data: dict[str, Any] = {
            "content": words[:2000],
            "allowed_mentions": {"parse": []},
            "components": components or [],
        }
        if not update:
            data["flags"] = EPHEMERAL
        await self._callback(interaction, {"type": 7 if update else 4, "data": data})

    async def defer(self, interaction: dict, update: bool = False) -> None:
        """ "Thinking...", answered later through ``original``."""
        await self._callback(
            interaction, {"type": 6} if update else {"type": 5, "data": {"flags": EPHEMERAL}}
        )

    async def _callback(self, interaction: dict, body: dict) -> None:
        try:
            await self.bot.rest.request(
                "POST", f"/interactions/{interaction['id']}/{interaction['token']}/callback", body
            )
        except client.DiscordError as exc:
            # Passed on from the Bot PC after it said "Still waiting": edit that.
            if exc.code != ALREADY_ANSWERED:
                raise
            if "content" in (body.get("data") or {}):
                edit = {k: body["data"][k] for k in ("content", "components") if k in body["data"]}
                await self.bot.rest.request("PATCH", self.original(interaction), edit)

    def original(self, interaction: dict) -> str:
        return f"/webhooks/{self.bot.app.get('id')}/{interaction['token']}/messages/@original"

    def edit_reply(self, interaction: dict) -> Callable[[str], None]:
        """Changes the first reply later (within the 15 minutes Discord allows)."""
        path = self.original(interaction)

        def edit(words: str) -> None:
            self.bot.spawn(self.bot.rest.request("PATCH", path, {"content": words[:2000]}))

        return edit
