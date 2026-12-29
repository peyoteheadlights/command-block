"""Counting how far each player is on a quest.

A quest that checks itself is counted once a minute from what the server
saved: the stats and advancement files, player sessions, or the files of a
jobs, claims or skills plugin or mod. A server goal adds up everyone's
progress and shows it on a bar in the game.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..minecraft.commands import CommandError
from ..minecraft.playeractions import PlayerActionError
from ..servertypes.versions import version_key
from ..stats import advancement_done, raw_files
from . import (
    characters,
    joblevels,
    landclaims,
    roleplay,
    roleplay_extras,
    rules,
    skillsmagic,
)
from .rules import (
    BAR_ADD,
    BAR_REMOVE,
    BAR_SET,
    BOSSBAR_FROM,
    CANT_CHECK,
    CHECKED,
    FROM_FILES,
    NO_ACCOUNT,
    NOT_SENDABLE_RE,
)

if TYPE_CHECKING:
    from ..core import ServerContext
    from .book import Quests

log = logging.getLogger("msc.quests")


class Progress:
    """The progress rows of every quest going on, and the server goals' bars."""

    def __init__(self, quests: Quests) -> None:
        self.quests = quests
        self.lock = asyncio.Lock()  # one check at a time
        # (world, uuid) -> (the files' times, stats, advancements, saved at):
        # a file is read again only when Minecraft saved it again.
        self._files: dict[tuple[str, str], tuple[Any, dict, dict, float | None]] = {}
        self._read_since: set[tuple[str, str]] = set()  # kept at the next check
        # quest id -> why its numbers couldn't be read at the last check
        self.cant_check: dict[int, str] = {}
        # server goal id -> (server, total, players online) its bar last showed
        self.bars: dict[int, tuple[str, int, int]] = {}

    async def row(
        self,
        quest: dict[str, Any],
        ctx: ServerContext,
        uuid: str,
        period: str,
        member: str | None = None,
    ) -> dict[str, Any]:
        """The player's progress row for a period, made (with today's
        numbers as the start) when it isn't there yet. ``member`` is the
        Discord member who joined for them, if one did."""
        key = (quest["id"], uuid, period)
        row = self.quests.db.query_one(
            "SELECT * FROM quest_progress WHERE quest_id = ? AND uuid = ? AND period = ?", key
        )
        if row is None:
            numbers, saved_at = await self._numbers(quest, ctx, uuid)
            self.quests.db.execute(
                "INSERT OR IGNORE INTO quest_progress (quest_id, uuid, period, discord_id, "
                "baseline, saved_at) VALUES (?, ?, ?, ?, ?, ?)",
                (*key, member, json.dumps(numbers), saved_at),
            )
            row = self.quests.db.query_one(
                "SELECT * FROM quest_progress WHERE quest_id = ? AND uuid = ? AND period = ?", key
            )
        assert row is not None
        return row

    async def _numbers(
        self, quest: dict[str, Any], ctx: ServerContext, uuid: str
    ) -> tuple[dict[str, int], float | None]:
        """The player's number for the quest now ({uuid: number}, empty
        until they have played here), and when the files it came from were
        saved."""
        out: dict[str, int] = {}
        saved: list[float] = []
        now = time.time()
        for account in self.quests.db.query(
            "SELECT uuid, total_seconds, online, session_started, sessions FROM players "
            "WHERE server_id = ? AND uuid = ?",
            (ctx.server_id, uuid),
        ):
            uuid = str(account["uuid"])
            kind = quest["kind"]
            if kind == "playtime":
                live = now - account["session_started"] if account["online"] else 0
                out[uuid] = int(float(account["total_seconds"] or 0) + max(live or 0, 0))
            elif kind == "joins":
                out[uuid] = int(account["sessions"] or 0)
            elif kind == "streak":  # the day counting starts from
                out[uuid] = datetime.date.today().toordinal()
            elif kind in ("bounty", "boss", "npc"):
                out[uuid] = roleplay_extras.counted(
                    self.quests.db, ctx.server_id, uuid, kind, quest["goal"]
                )
            elif kind == "dungeon":
                out[uuid] = roleplay_extras.dungeons_found(self.quests.db, ctx.server_id, uuid)
            elif kind == "event":
                out[uuid] = roleplay_extras.events_joined(self.quests.db, ctx.server_id, uuid)
            elif kind == "card":
                out[uuid] = int(characters.filled(self.quests.db, ctx.server_id, uuid))
            elif kind == "job":
                found = await asyncio.to_thread(joblevels.levels, ctx, uuid)
                if found is None:
                    self.cant_check[quest["id"]] = CANT_CHECK[kind]
                else:
                    out[uuid] = found.get(quest["goal"], 0)
            elif kind == "claims":
                claims = await asyncio.to_thread(landclaims.count, ctx, uuid)
                if claims is None:
                    self.cant_check[quest["id"]] = CANT_CHECK[kind]
                else:
                    out[uuid] = claims
            elif kind == "skill":
                levels = await asyncio.to_thread(skillsmagic.levels, ctx, uuid)
                if levels is None:
                    self.cant_check[quest["id"]] = CANT_CHECK[kind]
                else:
                    out[uuid] = levels.get(quest["goal"], 0)
            elif kind in ("sales", "town", "spells"):
                self.cant_check[quest["id"]] = CANT_CHECK[kind]
            if kind in ("npc", "dungeon") and not ctx.companion_kills:
                self.cant_check[quest["id"]] = CANT_CHECK[kind]
            elif kind in FROM_FILES:
                sections, earned, saved_at = await self.read(ctx, uuid)
                if saved_at:
                    saved.append(saved_at)
                if kind == "advancement":
                    out[uuid] = int(advancement_done(earned, quest["goal"]))
                else:
                    section, _, name = quest["goal"].partition(" ")
                    value = (sections.get(section) or {}).get(name)
                    out[uuid] = value if isinstance(value, int) else 0
        return out, max(saved) if saved else None

    async def read(self, ctx: ServerContext, uuid: str) -> tuple[dict, dict, float | None]:
        from ..addons import world_path

        world = world_path(ctx)

        def times() -> tuple[float | None, ...]:
            out: list[float | None] = []
            for folder in ("stats", "advancements"):
                try:
                    out.append(os.stat(world / folder / f"{uuid}.json").st_mtime)
                except (OSError, ValueError):
                    out.append(None)
            return tuple(out)

        key = (str(world), uuid)
        self._read_since.add(key)
        now = await asyncio.to_thread(times)
        cached = self._files.get(key)
        if cached is None or cached[0] != now:
            cached = (now, *await asyncio.to_thread(raw_files, Path(world), uuid))
            self._files[key] = cached
        return cached[1], cached[2], cached[3]

    def _streak(self, ctx: ServerContext, uuid: str, since: int) -> int:
        """Days in a row the player was on the server, up to today (or
        yesterday, when they haven't logged in yet today), counting no day
        before ``since``."""
        first = datetime.datetime.combine(datetime.date.fromordinal(since), datetime.time())
        player = self.quests.player(ctx, uuid) or {}
        days: set[int] = set()
        for s in self.quests.db.query(
            "SELECT joined_at, left_at FROM player_sessions WHERE server_id = ? "
            "AND (uuid = ? OR username = ?) AND COALESCE(left_at, joined_at) >= ?",
            (ctx.server_id, uuid, player.get("username") or "", first.timestamp()),
        ):
            day = datetime.date.fromtimestamp(s["joined_at"]).toordinal()
            last = datetime.date.fromtimestamp(s["left_at"] or s["joined_at"]).toordinal()
            days.update(range(max(day, since), last + 1))
        today = datetime.date.today().toordinal()
        if player.get("online"):
            days.add(today)
        day = today if today in days else today - 1
        count = 0
        while day in days:
            count += 1
            day -= 1
        return count

    @staticmethod
    def so_far(quest: dict[str, Any], numbers: dict[str, int], start: dict[str, int]) -> int:
        if quest["kind"] in ("advancement", "card"):
            return int(any(numbers.values()))
        if quest["kind"] in ("job", "skill"):  # a level the player has, not a gain
            return max(numbers.values(), default=0)
        gained = sum(max(v - start.get(uuid, v), 0) for uuid, v in numbers.items())
        return gained // 3600 if quest["kind"] == "playtime" else gained

    async def check(self) -> bool:
        """Once a minute: everyone's progress on the quests
        that check themselves, finishing the ones who got there. True when
        something changed (the board is edited then)."""
        changed = False
        async with self.lock:
            self._read_since = set()
            for quest in self.quests.active():
                ctx = self.quests.core.servers.get(quest["server_id"])
                if ctx is None or roleplay.paused(ctx, quest):
                    continue  # paused: nothing counted, ended or dropped
                period = rules.period_of(quest["repeat"])
                if quest["shared"]:
                    await self._join_online(quest, ctx, period)
                players = self.quests.db.query(
                    "SELECT uuid, MAX(discord_id) AS discord_id FROM quest_progress "
                    "WHERE quest_id = ? GROUP BY uuid",
                    (quest["id"],),
                )
                self.cant_check.pop(quest["id"], None)
                for player in players:
                    uuid = player["uuid"]
                    if uuid.startswith(NO_ACCOUNT):
                        continue
                    row = await self.row(quest, ctx, uuid, period, player["discord_id"])
                    if quest["kind"] not in CHECKED or row["finished_at"]:
                        continue
                    numbers, saved_at = await self._numbers(quest, ctx, uuid)
                    if quest["kind"] in CANT_CHECK and uuid not in numbers:
                        continue  # kept as it was until this player's numbers can be read
                    start = json.loads(row["baseline"])
                    if set(numbers) - set(start):  # first played here since: counts from now
                        start = {**numbers, **start}
                        self.quests.db.execute(
                            "UPDATE quest_progress SET baseline = ? WHERE quest_id = ? AND "
                            "uuid = ? AND period = ?",
                            (json.dumps(start), quest["id"], uuid, period),
                        )
                    if quest["kind"] == "streak":
                        now = self._streak(ctx, uuid, start[uuid]) if uuid in start else 0
                    else:
                        now = self.so_far(quest, numbers, start)
                    if now != row["progress"] or saved_at != row["saved_at"]:
                        self.quests.db.execute(
                            "UPDATE quest_progress SET progress = ?, saved_at = ? WHERE "
                            "quest_id = ? AND uuid = ? AND period = ?",
                            (now, saved_at, quest["id"], uuid, period),
                        )
                        changed = changed or now != row["progress"]
                    if now >= quest["count"] and not quest["shared"]:
                        changed = (
                            await self.quests.rewards.finish(quest, ctx, uuid, period) or changed
                        )
                if quest["shared"]:
                    changed = await self._goal(quest, ctx, period) or changed
                # Last period's unfinished rows say nothing any more.
                self.quests.db.execute(
                    "DELETE FROM quest_progress WHERE quest_id = ? AND period != ? "
                    "AND finished_at IS NULL",
                    (quest["id"], period),
                )
            # Only the files of people still on a quest stay cached.
            for key in set(self._files) - self._read_since:
                del self._files[key]
            # Bars of server goals that ran out
            going = {q["id"] for q in self.quests.active() if q["shared"]}
            for goal_id in set(self.bars) - going:
                ctx = self.quests.core.servers.get(self.bars[goal_id][0])
                if ctx is not None:
                    await self.remove_bar(ctx, goal_id)
                else:
                    del self.bars[goal_id]
        return changed

    # -- server goals ------------------------------------------------------------------
    async def _join_online(self, quest: dict[str, Any], ctx: ServerContext, period: str) -> None:
        """Everyone online is on a server goal: their row counts from now."""
        for player in self.quests.db.query(
            "SELECT p.uuid, (SELECT discord_id FROM discord_links l WHERE l.uuid = p.uuid) "
            "AS discord_id FROM players p WHERE p.server_id = ? AND p.online = 1",
            (ctx.server_id,),
        ):
            await self.row(quest, ctx, str(player["uuid"]), period, player["discord_id"])

    def total(self, quest: dict[str, Any], period: str) -> int:
        row = self.quests.db.query_one(
            "SELECT COALESCE(SUM(progress), 0) AS n FROM quest_progress "
            "WHERE quest_id = ? AND period = ?",
            (quest["id"], period),
        )
        return int(row["n"] if row else 0)

    async def _goal(self, quest: dict[str, Any], ctx: ServerContext, period: str) -> bool:
        """A server goal's total: when it gets there, everyone who helped
        this period finishes together. The bar shows how far it is."""
        total = self.total(quest, period)
        reached = (
            self.quests.db.query_one(
                "SELECT 1 FROM quest_progress WHERE quest_id = ? AND period = ? "
                "AND finished_at IS NOT NULL",
                (quest["id"], period),
            )
            is not None
        )
        changed = False
        if not reached and total >= quest["count"]:
            for helper in self.quests.db.query(
                "SELECT uuid FROM quest_progress WHERE quest_id = ? AND period = ? "
                "AND progress > 0 ORDER BY progress DESC",
                (quest["id"], period),
            ):
                changed = (
                    await self.quests.rewards.finish(quest, ctx, helper["uuid"], period) or changed
                )
            reached = changed
        if reached:
            if quest["id"] in self.bars:
                await self.remove_bar(ctx, quest["id"])
        else:
            await self._show_bar(ctx, quest, total)
        return changed

    @staticmethod
    def _has_bar(ctx: ServerContext) -> bool:
        version = ctx.server.mc_version
        return (
            ctx.config.server_type.dialect != "bedrock"
            and bool(version)
            and version_key(str(version)) >= version_key(BOSSBAR_FROM)
        )

    async def _show_bar(self, ctx: ServerContext, quest: dict[str, Any], total: int) -> None:
        """Java's bossbar for a server goal, sent again only when the total
        or the players online changed (new players see it then)."""
        if not self._has_bar(ctx):
            return
        row = self.quests.db.query_one(
            "SELECT COUNT(*) AS n FROM players WHERE server_id = ? AND online = 1",
            (ctx.server_id,),
        )
        online = int(row["n"] if row else 0)
        shown = self.bars.get(quest["id"])
        if shown == (ctx.server_id, total, online):
            return
        bar = f"commandblock:goal_{quest['id']}"
        title = NOT_SENDABLE_RE.sub("", f"Together: {quest['title']}")
        commands = [
            (BAR_SET, f"value {min(total, quest['count'])}"),
            (BAR_SET, "players @a"),
        ]
        if shown is None:  # first time since the agent started: made if it isn't there
            commands[:0] = [
                (BAR_ADD, json.dumps({"text": title})),
                (BAR_SET, "color green"),
                (BAR_SET, f"max {quest['count']}"),
            ]
        try:
            for action, part in commands:
                command = action.command.format(bar=bar, words=part, what=part)
                await ctx.player_actions.send_built("server_goal", "", command, action)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't show the server goal bar on %s: %s", ctx.name, exc)
            return
        self.bars[quest["id"]] = (ctx.server_id, total, online)

    async def remove_bar(self, ctx: ServerContext, goal_id: int) -> None:
        self.bars.pop(goal_id, None)
        if not self._has_bar(ctx):
            return
        command = BAR_REMOVE.command.format(bar=f"commandblock:goal_{goal_id}")
        try:
            await ctx.player_actions.send_built("server_goal", "", command, BAR_REMOVE)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't remove the server goal bar on %s: %s", ctx.name, exc)
