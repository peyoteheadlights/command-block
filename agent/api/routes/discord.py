"""The Discord bot's settings (agent/discord), owner only (discord.manage):
the token, the connection and its checks, "Set up this Discord server",
which channel is used for what, and what each Discord role may do.

The token goes to .env and is never sent back."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ... import store
from ...core import AgentCore
from ...discord import layout
from ...security import permissions as P
from ...security.auth import AuthError, Principal
from ...security.permissions import SERVER_PERMISSIONS
from ..deps import CanManageDiscord, CanManageQuests, Core, audit
from ..errors import respond_as
from ..models import Open

if TYPE_CHECKING:
    from ...discord.bot import Bot

T = TypeVar("T")

router = APIRouter(prefix="/discord")


class DiscordToken(BaseModel):
    # A bot token is three dot-separated parts of base64; never logged.
    token: str = Field(
        min_length=50,
        max_length=120,
        pattern=r"^[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+$",
    )


class DiscordProfile(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=32)
    # A PNG or JPEG as base64, or "logo" for the Command Block logo. 8 MB is
    # 11.2 million letters here; the route refuses a picture over that in words.
    avatar: str | None = Field(None, max_length=16_000_000)


class DiscordSetup(BaseModel):
    servers: list[str] = Field(min_length=1, max_length=50)


class DiscordTie(BaseModel):
    kind: Literal["alerts", "quests", "levels", "events", "chat", "status", "console"]
    server_id: str = Field(default="", max_length=100)  # "survival@<pc>" on another PC
    channel_id: str | None = Field(None, pattern=r"^\d{1,25}$")


class DiscordRoleGrants(BaseModel):
    role_name: str = Field(default="", max_length=100)
    grants: dict[str, list[str]] = Field(max_length=50)


class DiscordLevelRole(BaseModel):
    level: int = Field(ge=1, le=1000)
    role_id: str = Field(pattern=r"^\d{1,25}$")


class DiscordStoreRole(BaseModel):
    rank: str = Field(pattern=r"^[a-z]{1,20}$")  # a Store rank id (agent/store.py)
    role_id: str = Field(pattern=r"^\d{1,25}$")


class DiscordLevelSettings(BaseModel):
    announce: bool = True
    # 0 (Monday) to 6 (Sunday); null: no weekly leaderboard.
    leaderboard_day: int | None = Field(None, ge=0, le=6)
    # Left out: the Level roles stay as they are.
    roles: list[DiscordLevelRole] | None = Field(None, max_length=20)
    # Left out: the Store rank roles stay as they are.
    store_roles: list[DiscordStoreRole] | None = Field(None, max_length=10)


class DiscordAddress(BaseModel):
    server_id: str = Field(max_length=100)
    # A name or address and maybe a port, as friends type it into Minecraft.
    address: str | None = Field(None, max_length=253, pattern=r"^[A-Za-z0-9.\-]+(:\d{1,5})?$")


class DiscordGuildOptions(BaseModel):
    # Left out: stays as it is.
    remove_on_leave: bool | None = None
    reminders: Literal["ping", "private"] | None = None


class DiscordStatus(Open):
    token_set: bool
    state: str = Field(
        description="off (no token), connecting, connected, token_rejected, intents_refused, refused, "
        "stopped, or elsewhere (another of the owner's PCs runs the bot)"
    )
    bot_pc: dict[str, Any] | None = Field(
        None,
        description="With several PCs: the Bot PC's id, name, this, and its reach "
        "(another PC) or each PC's Bot link (this PC)",
    )
    servers: list[dict[str, Any]] = Field(
        default_factory=list, description="Servers a Discord server can be set up for, every PC's"
    )
    detail: str = ""
    connected_at: float | None = None
    name: str | None = Field(None, description="The bot's name on Discord, once connected")
    application_id: str | None = None
    invite_url: str | None = None
    switches: dict[str, bool | None] = Field(
        default_factory=dict,
        description="message_content and members: on, off, or null until read from Discord",
    )
    features_off: list[str] = Field(default_factory=list)
    no_game_chat: list[str] = Field(
        default_factory=list,
        description="Servers whose game chat can't reach Discord (their console prints none)",
    )
    addresses: dict[str, str] = Field(
        default_factory=dict, description="The address to share in Discord, per server id"
    )
    webhook_with_bot: bool = Field(False, description="The webhook too while the bot posts alerts")
    guilds: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Each Discord server: id, name, servers it's for, grants, and report "
        "(problems, roles, channels, tied, checked_at) once checked",
    )


class DiscordLevels(Open):
    announce: bool = Field(description="Level-ups are posted in the quests channel")
    leaderboard_day: int | None = Field(
        description="The weekly leaderboard's day, 0 (Monday) to 6, or null for none"
    )
    roles: list[dict[str, Any]] = Field(
        description="Each Level role: level, role_id and name (null until the bot has read it)"
    )
    store_ranks: list[dict[str, Any]] = Field(
        default_factory=list,
        description="The Store ranks and their paired role_id, when a server here has a store",
    )


class DiscordSetupDone(Open):
    made: list[str]
    status: DiscordStatus


OFF = {"token_set": False, "state": "off"}


def status_of(core: AgentCore) -> dict:
    if core.discord is not None:
        if not core.discord.rest_only:
            core.botpc.save_settings()  # a change here reaches the other PCs at once
        return core.discord.status()
    return {**OFF, "bot_pc": core.botpc.status()}


def bot_of(core: AgentCore) -> Bot:
    bot: Bot | None = core.discord
    if bot is not None and bot.rest_only:
        name = core.botpc.name_of(core.botpc.bot_pc() or "")
        raise HTTPException(status_code=409, detail=f"The bot runs on {name}: change it there.")
    if bot is None or not bot.connected:
        raise HTTPException(status_code=409, detail="The bot has to be connected first.")
    return bot


def known(core: AgentCore, server_id: str) -> None:
    """A server on this PC, or one on another PC the bot can reach."""
    if server_id not in core.servers and server_id not in core.botpc.remote():
        raise HTTPException(status_code=404, detail=f"There is no server with the id '{server_id}'")


async def discord_call(work: Awaitable[T]) -> T:
    """Runs a call to Discord, turning its refusal into a 400 with its words."""
    from ...discord.client import DiscordError

    try:
        return await work
    except DiscordError as exc:
        raise HTTPException(status_code=400, detail=f"Discord said: {exc}") from None


def guild_of(bot: Bot, guild_id: str) -> str:
    if guild_id not in bot.guilds:
        raise HTTPException(status_code=404, detail="The bot isn't in that Discord server.")
    return guild_id


@router.get("", response_model=DiscordStatus)
async def discord_status(principal: CanManageDiscord, core: Core) -> dict[str, Any]:
    bot_pc = core.botpc.bot_pc()
    if bot_pc and bot_pc != core.botpc.me:
        await core.botpc.ping(bot_pc)  # "Bot offline: <PC> is off" is never a guess
    return status_of(core)


@router.post("/bot-pc", response_model=DiscordStatus)
async def run_bot_here(request: Request, principal: CanManageDiscord, core: Core) -> dict[str, Any]:
    """ "Run the bot on this PC instead": the same token and settings; the
    old Bot PC stops its bot as soon as it hears."""

    with respond_as(400):
        core.botpc.run_here()
    await core.botpc.update()
    audit(core, request, "discord_bot_pc", target=core.pcs.name())
    return status_of(core)


@router.put("/bot-links/{pc}", response_model=DiscordStatus)
async def add_bot_link(
    pc: str, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    bot_of(core)
    if pc not in {p["key"] for p in core.pcs.peers()}:
        raise HTTPException(status_code=404, detail="That PC isn't in Your PCs.")
    core.botpc.add_link(pc)
    audit(core, request, "discord_bot_link", target=core.botpc.name_of(pc), detail="added")
    return status_of(core)


@router.delete("/bot-links/{pc}", response_model=DiscordStatus)
async def remove_bot_link(
    pc: str, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    """ "Remove bot link": Discord can't reach that PC's servers any more."""
    bot_of(core)
    core.botpc.remove_link(pc)
    audit(core, request, "discord_bot_link", target=core.botpc.name_of(pc), detail="removed")
    return status_of(core)


@router.put("/token", response_model=DiscordStatus)
async def set_token(
    payload: DiscordToken, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    await core.set_discord_token(payload.token)
    audit(core, request, "discord_token", detail="set")
    return status_of(core)


@router.delete("/token", response_model=DiscordStatus)
async def remove_token(request: Request, principal: CanManageDiscord, core: Core) -> dict[str, Any]:
    await core.set_discord_token(None)
    audit(core, request, "discord_token", detail="removed")
    return status_of(core)


@router.post("/check", response_model=DiscordStatus)
async def check_again(principal: CanManageDiscord, core: Core) -> dict[str, Any]:
    await bot_of(core).check()
    return status_of(core)


@router.put("/profile", response_model=DiscordStatus)
async def set_profile(
    payload: DiscordProfile, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    from ...discord.bot import logo

    bot = bot_of(core)
    picture = None
    if payload.avatar == "logo":
        picture = logo()
    elif payload.avatar:
        try:
            picture = base64.b64decode(payload.avatar, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail="That picture couldn't be read.") from None
        if not (picture.startswith(b"\x89PNG") or picture.startswith(b"\xff\xd8")):
            raise HTTPException(status_code=400, detail="Use a PNG or JPEG picture.")
        if len(picture) > 8 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Use a picture under 8 MB.")
    await discord_call(bot.set_profile(payload.name, picture))
    audit(core, request, "discord_profile", detail=payload.name)
    return status_of(core)


@router.post("/guilds/{guild_id}/setup", response_model=DiscordSetupDone)
async def set_up(
    guild_id: str, payload: DiscordSetup, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    bot = bot_of(core)
    for sid in payload.servers:
        known(core, sid)
    made = await discord_call(bot.set_up(guild_of(bot, guild_id), payload.servers))
    audit(core, request, "discord_setup", target=guild_id, detail=", ".join(made["made"]))
    return {"made": made["made"], "status": status_of(core)}


@router.put("/guilds/{guild_id}/channels", response_model=DiscordStatus)
async def tie_channel(
    guild_id: str, payload: DiscordTie, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    bot = bot_of(core)
    guild_of(bot, guild_id)
    if payload.kind in (*layout.SERVER_CHANNELS, *layout.OPT_IN_CHANNELS) and not payload.server_id:
        raise HTTPException(status_code=400, detail="Pick the Minecraft server for this channel.")
    if payload.server_id:
        known(core, payload.server_id)
    layout.tie(core.db, guild_id, payload.kind, payload.server_id, payload.channel_id)
    audit(core, request, "discord_channel", target=f"{payload.kind}:{payload.server_id}")
    await discord_call(bot.refresh(guild_id))
    return status_of(core)


@router.put("/guilds/{guild_id}/options", response_model=DiscordStatus)
async def set_options(
    guild_id: str,
    payload: DiscordGuildOptions,
    request: Request,
    principal: CanManageDiscord,
    core: Core,
) -> dict[str, Any]:
    """Per Discord server choices: how event reminders are sent, and taking
    people off the whitelist when they leave. That needs Discord to say who
    left, which the bot only asks for while one Discord server uses it, so
    the bot logs in again to ask."""
    from ...discord import client

    bot = bot_of(core)
    guild_of(bot, guild_id)
    changes = payload.model_dump(exclude_none=True)
    layout.set_guild_options(core.db, guild_id, **changes)
    audit(
        core,
        request,
        "discord_options",
        target=guild_id,
        detail=", ".join(f"{k}={v}" for k, v in changes.items()),
    )
    if bot.wants_members() != bool(bot.gateway.intents & client.GUILD_MEMBERS):
        await bot.gateway.relogin()
    return status_of(core)


@router.put("/guilds/{guild_id}/roles/{role_id}", response_model=DiscordStatus)
async def grant_role(
    guild_id: str,
    role_id: str,
    payload: DiscordRoleGrants,
    request: Request,
    principal: CanManageDiscord,
    core: Core,
) -> dict[str, Any]:
    bot = bot_of(core)
    guild_of(bot, guild_id)
    if not role_id.isdigit():
        raise HTTPException(status_code=404, detail="There's no such Discord role.")
    for sid, wanted in payload.grants.items():
        known(core, sid)
        if set(wanted) - SERVER_PERMISSIONS:
            raise HTTPException(status_code=400, detail="A Discord role can't be given that.")
    for sid, wanted in payload.grants.items():
        layout.set_grant(core.db, guild_id, role_id, payload.role_name, sid, wanted)
    audit(core, request, "discord_role", target=f"{payload.role_name or role_id}")
    return status_of(core)


def may_change_levels(core: AgentCore, principal: Principal, guild_id: str) -> None:
    """The owner, or someone with "Manage quests" on one of the
    Minecraft servers this Discord server is for."""
    for sid in layout.servers_of(core.db, guild_id):
        try:
            P.check(principal, P.QUESTS_MANAGE, sid)
            return
        except AuthError:
            continue
    raise HTTPException(status_code=403, detail="Your account isn't allowed to do that.")


@router.get("/guilds/{guild_id}/levels", response_model=DiscordLevels)
async def get_levels(guild_id: str, principal: CanManageQuests, core: Core) -> dict[str, Any]:
    bot = bot_of(core)
    may_change_levels(core, principal, guild_of(bot, guild_id))
    return bot.levels_of(guild_id)


@router.put("/guilds/{guild_id}/levels", response_model=DiscordLevels)
async def set_levels(
    guild_id: str,
    payload: DiscordLevelSettings,
    request: Request,
    principal: CanManageQuests,
    core: Core,
) -> dict[str, Any]:
    """Level-up messages on or off, the weekly leaderboard's day, and (when
    given) which Discord role goes with which Level."""
    bot = bot_of(core)
    may_change_levels(core, principal, guild_of(bot, guild_id))
    if payload.roles is not None:
        wanted = sorted((r.level, r.role_id) for r in payload.roles)
        if len({at for at, _ in wanted}) != len(wanted) or len({r for _, r in wanted}) != len(
            wanted
        ):
            raise HTTPException(status_code=400, detail="Each Level and each role only once.")
        found = {
            r["id"]: r
            for r in await discord_call(bot.rest.request("GET", f"/guilds/{guild_id}/roles"))
        }
        ours = layout.our_roles(core.db, guild_id)
        for _at, role_id in wanted:
            if role_id not in found:
                raise HTTPException(status_code=404, detail="There's no such Discord role.")
            refused = layout.level_role_refused(guild_id, found[role_id], ours)
            if refused:
                raise HTTPException(status_code=400, detail=refused)
        layout.set_level_roles(core.db, guild_id, wanted)
    if payload.store_roles is not None:
        ranks = {r["id"] for r in store.RANKS}
        pairs = {r.rank: r.role_id for r in payload.store_roles}
        if set(pairs) - ranks or len(pairs) != len(payload.store_roles):
            raise HTTPException(status_code=400, detail="Each Store rank only once.")
        found = {
            r["id"]: r
            for r in await discord_call(bot.rest.request("GET", f"/guilds/{guild_id}/roles"))
        }
        ours = layout.our_roles(core.db, guild_id)
        for role_id in pairs.values():
            if role_id not in found:
                raise HTTPException(status_code=404, detail="There's no such Discord role.")
            refused = layout.level_role_refused(guild_id, found[role_id], ours, "a Store rank role")
            if refused:
                raise HTTPException(status_code=400, detail=refused)
        layout.set_store_roles(core.db, guild_id, pairs)
        bot.roles.resync_store()
    # Saved before waiting on Discord, so all of it is saved at once.
    layout.set_level_settings(
        core.db, guild_id, announce=payload.announce, leaderboard_day=payload.leaderboard_day
    )
    if payload.roles is not None:
        await discord_call(bot.check(guild_id))
        bot.roles.resync_levels()
    audit(core, request, "discord_levels", target=guild_id)
    return bot.levels_of(guild_id)


@router.put("/addresses", response_model=DiscordStatus)
async def set_address(
    payload: DiscordAddress, request: Request, principal: CanManageDiscord, core: Core
) -> dict[str, Any]:
    """The address /ip and the status message show for a server (empty: none)."""
    if core.discord is not None and core.discord.rest_only:
        bot_of(core)  # the Bot PC's setting
    known(core, payload.server_id)
    layout.set_address(core.db, payload.server_id, payload.address)
    audit(core, request, "discord_address", target=payload.server_id)
    return status_of(core)
