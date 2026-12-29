"""The roles the bot gives in Discord: for a Level, a Store rank or a quest.

Discord is only called for a change, and a role that has powers in Discord is
never given.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from .. import levels, store
from ..quests import MAX_STACK
from . import client, layout, progress
from .calls import Refused

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("msc.discord")

SEEN_KEY = "discord_levels_seen"  # guild id -> member id -> the Level their roles were last set for
STORE_EVERY = 3600.0  # Store rank roles are checked hourly, and soon after a player joins
STORE_SEEN_KEY = "discord_store_seen"  # guild id -> member id -> Store rank roles given
STORE_RETRY = 300.0  # after Discord failed: soon, not in an hour


class Roles:
    """Gives and takes the roles, on every Discord server the bot is in."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._levels_lock = asyncio.Lock()
        self._resync = False  # set when the Level roles changed: everyone's are set again
        self.store_due = 0.0  # when the Store rank roles are checked next

    # -- Levels ------------------------------------------------------------------
    def resync_levels(self) -> None:
        """The Level roles changed: set everyone's roles again, quietly."""
        self._resync = True
        self.bot.spawn(self.update_levels())

    async def update_levels(self) -> None:
        """Give each member whose Level changed the Level role that goes
        with it (and take the one before), and post their level-up. Discord
        is only called for a change, and a member seen for the first time
        gets their role without a message. Each Discord server keeps its
        own "seen", so one that fails doesn't post again in the others."""
        async with self._levels_lock:
            db = self.bot.core.db
            resync, self._resync = self._resync, False
            before = db.get_setting(SEEN_KEY, {}) or {}
            saved: dict = {} if resync else dict(before)
            if any(isinstance(v, int) for v in saved.values()):
                ids = {
                    r["guild_id"] for r in db.query("SELECT DISTINCT guild_id FROM discord_roles")
                }
                saved = {
                    gid: dict(saved) for gid in ids | set(self.bot.guilds)
                }  # one "seen" for all before
            levels_now = {m: levels.level_of(xp) for m, xp in self.bot.xp().items()}
            for gid in list(self.bot.guilds):
                seen: dict[str, int] = saved.get(gid, {})
                now = dict(levels_now)
                # Every account unlinked: back to no Level role, once.
                gone = {m for m in seen if m not in now}
                now.update({m: 0 for m in gone})
                changed = {m: lv for m, lv in now.items() if seen.get(m) != lv}
                roles = layout.level_roles(db, gid)
                retired = layout.level_settings(db, gid).get("retired") or []
                if not changed:
                    continue
                if roles or retired or self._announces(gid):
                    try:
                        await self._update_guild_levels(gid, seen, now, changed, roles, retired)
                    except client.DiscordError as exc:
                        log.info("couldn't update Levels in a Discord server: %s", exc)
                        continue  # try again next minute
                    if resync and retired:
                        layout.set_level_settings(db, gid, retired=[])
                # Kept: who's still linked, and (to try again) anyone Discord failed for.
                saved[gid] = {
                    m: lv for m, lv in now.items() if lv >= 0 and not (m in gone and lv == 0)
                }
            if saved != before:
                db.set_setting(SEEN_KEY, saved)

    async def _update_guild_levels(
        self,
        gid: str,
        seen: dict[str, int],
        now: dict[str, int],
        changed: dict[str, int],
        roles: list[tuple[int, str]],
        retired: list[str],
    ) -> None:
        db = self.bot.core.db
        found = {r["id"]: r for r in await self.bot.rest.request("GET", f"/guilds/{gid}/roles")}
        for member, level in changed.items():
            try:
                role = await self.set_level_role(gid, member, level, roles, found, retired)
            except client.DiscordError as exc:
                if exc.status not in (403, 404):
                    # Discord or the network: try again next minute.
                    now[member] = seen.get(member, -1)
                log.info("couldn't set a Level role: %s", exc)
                continue
            if role is False:
                continue  # not in this Discord server
            old = seen.get(member)
            channel = layout.levels_channel(db, gid)
            if old is not None and level > old and channel and self._announces(gid):
                name = found.get(role or "", {}).get("name") if role else None
                try:
                    await self.bot.rest.say(channel, progress.level_up(member, level, name))
                except client.DiscordError as exc:
                    if exc.status not in (403, 404):
                        now[member] = seen.get(member, -1)  # post it next minute
                    log.info("couldn't post a level-up: %s", exc)

    def _announces(self, guild_id: str) -> bool:
        return bool(
            layout.level_settings(self.bot.core.db, guild_id)["announce"]
            and layout.levels_channel(self.bot.core.db, guild_id)
        )

    async def set_level_role(
        self,
        guild_id: str,
        member_id: str,
        level: int,
        roles: list[tuple[int, str]],
        found: dict[str, dict],
        retired: Sequence[str] = (),
    ) -> str | None | bool:
        """The member gets the Level role for their Level and loses the other
        Level roles (and retired ones). Returns the role given (None for
        none), or False when they aren't in this Discord server."""
        try:
            member = await self.bot.rest.request("GET", f"/guilds/{guild_id}/members/{member_id}")
        except client.DiscordError as exc:
            if exc.status == 404:
                return False
            raise
        held = set(member.get("roles") or [])
        ours = layout.our_roles(self.bot.core.db, guild_id)
        wanted = layout.role_for(level, roles)
        # A role given powers in Discord since it was picked isn't handed out.
        if wanted and (
            wanted not in found or layout.level_role_refused(guild_id, found[wanted], ours)
        ):
            wanted = None
        path = f"/guilds/{guild_id}/members/{member_id}/roles"
        for role_id in [rid for _at, rid in roles] + list(retired):
            if role_id in held and role_id != wanted:
                await self.bot.rest.request("DELETE", f"{path}/{role_id}")
        if wanted and wanted not in held:
            await self.bot.rest.request("PUT", f"{path}/{wanted}")
        return wanted

    def resync_store(self) -> None:
        """The Store rank roles changed: check them on the next minute."""
        self.store_due = 0.0

    def store_ranks_of(self, guild_id: str) -> list[dict[str, Any]]:
        """The Store ranks, for the Level roles editor, when one of this
        Discord server's Minecraft servers has a store; with the paired role."""
        servers = [
            self.bot.core.servers.get(sid) for sid in layout.servers_of(self.bot.core.db, guild_id)
        ]
        if not any(ctx and store.key_of(ctx) for ctx in servers):
            return []
        pairs = layout.store_roles(self.bot.core.db, guild_id)
        return [
            {"rank": r["id"], "name": r["name"], "role_id": pairs.get(r["id"])} for r in store.RANKS
        ]

    async def update_store_roles(self) -> None:
        """Hourly, and two minutes after a player joins: each member whose
        linked Minecraft account holds a Store rank gets the paired Discord
        role, and loses the ones this bot gave when the rank goes (expiry,
        refund or chargeback). Read from LuckPerms' own files, never the
        console. Discord is only called for a change."""
        now = time.time()
        if now < self.store_due:
            return
        self.store_due = now + STORE_EVERY
        db = self.bot.core.db
        seen: dict[str, dict[str, list[str]]] = db.get_setting(STORE_SEEN_KEY, {}) or {}

        def plain(uuid: str) -> str:
            return uuid.replace("-", "").lower()

        for gid in list(self.bot.guilds):
            pairs = layout.store_roles(db, gid)
            before = seen.get(gid) or {}
            if not pairs and not before:
                continue
            held: dict[str, set[str]] = {}
            for sid in layout.servers_of(db, gid):
                ctx = self.bot.core.servers.get(sid)
                for uuid, ranks in (store.holders(ctx) if ctx else {}).items():
                    held.setdefault(plain(uuid), set()).update(ranks)
            try:
                found = {
                    r["id"]: r for r in await self.bot.rest.request("GET", f"/guilds/{gid}/roles")
                }
            except client.DiscordError:
                self.store_due = now + STORE_RETRY
                raise
            ours = layout.our_roles(db, gid)
            usable = {
                rank: rid
                for rank, rid in pairs.items()
                if rid in found and not layout.level_role_refused(gid, found[rid], ours)
            }
            wanted: dict[str, set[str]] = {}
            for row in db.query("SELECT discord_id, uuid FROM discord_links"):
                roles = {usable[r] for r in held.get(plain(row["uuid"]), ()) if r in usable}
                if roles:
                    wanted.setdefault(row["discord_id"], set()).update(roles)
            after: dict[str, list[str]] = {}
            for member in set(wanted) | set(before):
                want, had = wanted.get(member, set()), set(before.get(member) or [])
                path = f"/guilds/{gid}/members/{member}/roles"
                try:
                    for rid in sorted(want - had):
                        await self.bot.rest.request("PUT", f"{path}/{rid}")
                    for rid in sorted(had - want):
                        await self.bot.rest.request("DELETE", f"{path}/{rid}")
                except client.DiscordError as exc:
                    log.info("couldn't set a Store rank role: %s", exc)
                    if exc.status != 404:  # not in this Discord server: nothing to keep
                        after[member] = sorted(had)
                        self.store_due = min(self.store_due, now + STORE_RETRY)
                    continue
                if want:
                    after[member] = sorted(want)
            seen[gid] = after
        db.set_setting(STORE_SEEN_KEY, seen)

    async def reward_role(self, server_id: str, role_id: str) -> None:
        """A Discord role may be a quest reward: it's in a Discord server set
        up for this Minecraft server and gives no power in Discord."""
        db = self.bot.core.db
        for gid in list(self.bot.guilds):
            if server_id not in layout.servers_of(db, gid):
                continue
            roles = {r["id"]: r for r in await self.bot.rest.request("GET", f"/guilds/{gid}/roles")}
            if role_id in roles:
                why = layout.level_role_refused(
                    gid, roles[role_id], layout.our_roles(db, gid), "a quest reward"
                )
                if why:
                    raise Refused(why)
                return
        raise Refused("That Discord role isn't in a Discord server set up for this server.")

    async def give_roles(self) -> None:
        """Discord roles owed for quests. Finishing a quest again stacks the
        role: "Dragon Slayer ×2" (same colour, made the first time it's
        needed) replaces "Dragon Slayer", up to ×10."""
        db, quests = self.bot.core.db, self.bot.core.quests
        owed = quests.rewards.waiting_everywhere("role")
        found: dict[str, dict[str, dict]] = {}  # guild -> its roles, read once
        for reward in owed:
            base = json.loads(reward["value"])["role_id"]
            gid = None
            for guild in list(self.bot.guilds):
                if reward["server_id"] not in layout.servers_of(db, guild):
                    continue
                if guild not in found:
                    roles = await self.bot.rest.request("GET", f"/guilds/{guild}/roles")
                    found[guild] = {r["id"]: r for r in roles}
                if base in found[guild]:
                    gid = guild
                    break
            if gid is None:
                quests.rewards.set(reward["id"], "failed", "The Discord role isn't there any more.")
                continue
            ours = layout.our_roles(db, gid)
            why = layout.level_role_refused(gid, found[gid][base], ours, "a quest reward")
            if why:  # given powers in Discord since the quest was made
                quests.rewards.set(reward["id"], "failed", why)
                continue
            times = (
                1  # an event's role doesn't stack
                if reward["event_id"]
                else min(quests.times_finished(reward["quest_id"], reward["discord_id"]), MAX_STACK)
            )
            try:
                wanted = await self._stack_role(gid, base, times, found[gid])
                held = await self.bot.rest.request(
                    "GET", f"/guilds/{gid}/members/{reward['discord_id']}"
                )
                path = f"/guilds/{gid}/members/{reward['discord_id']}/roles"
                stack = {base, *(rid for k, rid in ours.items() if k.startswith(f"stack_{base}_"))}
                for role_id in set(held.get("roles") or []) & stack - {wanted}:
                    await self.bot.rest.request("DELETE", f"{path}/{role_id}")
                await self.bot.rest.request("PUT", f"{path}/{wanted}")
            except client.DiscordError as exc:
                if exc.status in (403, 404):
                    quests.rewards.set(reward["id"], "failed", str(exc))
                # Anything else: Discord or the network, tried again next minute.
                log.info("couldn't give a quest's Discord role: %s", exc)
                continue
            quests.rewards.set(reward["id"], "done")

    async def _stack_role(self, guild_id: str, base: str, times: int, roles: dict) -> str:
        if times <= 1:
            return base
        kind = f"stack_{base}_{times}"
        made = layout.our_roles(self.bot.core.db, guild_id).get(kind)
        if made in roles:
            return str(made)
        role = roles[base]
        created = await self.bot.rest.request(
            "POST",
            f"/guilds/{guild_id}/roles",
            {
                "name": f"{role['name']} ×{times}"[:100],
                "color": role.get("color") or 0,
                "permissions": "0",
                "mentionable": False,
            },
        )
        roles[created["id"]] = created
        self.bot.core.db.execute(
            "INSERT INTO discord_roles (guild_id, kind, role_id) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, kind) DO UPDATE SET role_id = excluded.role_id",
            (guild_id, kind, created["id"]),
        )
        return str(created["id"])
