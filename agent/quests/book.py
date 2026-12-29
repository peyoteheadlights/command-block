"""Quests: things to do on a Minecraft server for a reward.

The owner and people with "Manage quests" make them (desktop app, phone
app or /quest create); progress belongs to the Minecraft player on that server (by UUID), and a
Discord member joins with /quest join for each of their linked accounts.
Progress only comes from what Command Block can measure: a stat or an advancement in the
world's stats files, hours played and joins from our own player sessions,
items in the inventory (counted with ``clear <name> <item> 0``, which never
takes anything), a job level from the jobs plugin or mod's own files
(agent/quests/joblevels.py), land claims from the claims plugin or mod's own files
(agent/quests/landclaims.py), a skill level from the skills plugin or mod's own files
(agent/quests/skillsmagic.py), or a person pressing Approve. It's counted from when the
player joined (from the start of the day, week, month or year for a quest
that repeats).

Rewards only come from fixed templates (ADR 0004): a Discord role, an item,
Minecraft XP, Level XP, or what a roleplay feature that is on adds: coins
(agent/quests/coins.py), a title, a boss trophy, an event entry or a double-reward
hour (agent/quests/roleplay_extras.py), job XP, a job pay boost, bonus claim blocks, skill XP
or a wand or spell book. A quest never holds a command; the item, XP and coin
commands are built here from validated values and pass the console's own
validation. A player who is offline gets them on their next join.

Nothing here knows about Discord: Discord roles and the board are the bot's
(agent/discord/bot.py), which reads ``quest_rewards`` and ``board``.
"""

from __future__ import annotations

import asyncio
import base64
import datetime
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import levels
from ..events import Event
from ..minecraft.commands import CommandError
from ..minecraft.playeractions import (
    DONE,
    FAILED,
    SENT,
    UNCHANGED,
    PlayerActionError,
    check_name,
)
from ..servertypes.versions import version_key
from ..stats import advancement_done, raw_files
from . import (
    characters,
    coins,
    economy,
    joblevels,
    landclaims,
    leaderboards,
    modswap,
    playerguide,
    roleplay,
    roleplay_extras,
    rules,
    skillsmagic,
)
from .rules import (
    BAR_ADD,
    BAR_REMOVE,
    BAR_SET,
    BEDROCK_REWARDS,
    BOSSBAR_FROM,
    CANT_CHECK,
    CHAT_COMMANDS,
    CHAT_SAY,
    CHECKED,
    DETAILS_MAX,
    FORM,
    FORM_MOST,
    FROM_FILES,
    GAME_PLAYER,
    ITEM_CHECK,
    JAVA_REWARDS,
    MAX_ACTIVE,
    MAX_SHOWN,
    MENU_PARTS,
    MENU_WORDS,
    NO_ACCOUNT,
    NOT_SENDABLE_RE,
    PLAYER_REWARDS,
    ROLEPLAY_COMMANDS,
    SCREENSHOTS,
    SLASH_SAY,
    SUGGESTIONS_PER_MEMBER,
    SUGGESTIONS_PER_SERVER,
    TELL,
    TITLE_MAX,
    QuestError,
    _cut,
    check_quest,
    one_line,
)

if TYPE_CHECKING:
    from ..core import AgentCore, ServerContext

log = logging.getLogger("msc.quests")


class Quests:
    def __init__(self, core: AgentCore):
        self.core = core
        self.db = core.db
        self._lock = asyncio.Lock()  # one check at a time
        # (world, uuid) -> (the files' times, stats, advancements, saved at):
        # a file is read again only when Minecraft saved it again.
        self._files: dict[tuple[str, str], tuple[Any, dict, dict, float | None]] = {}
        self._read_since: set[tuple[str, str]] = set()  # kept at the next check
        self._jobs: set[asyncio.Task] = set()
        # (server, uuid, menu page or "") -> when that player last asked
        self._heard: dict[tuple[str, str, str], float] = {}
        # quest id -> why its numbers couldn't be read at the last check
        self._cant_check: dict[int, str] = {}
        # server goal id -> (server, total, players online) its bar last showed
        self._bars: dict[int, tuple[str, int, int]] = {}
        self.coins = coins.Coins(self)
        self.extras = roleplay_extras.Extras(self)
        self.characters = characters.Characters(self)
        self.boards = leaderboards.Boards(self)
        # A reward still "sending" was cut off by a stop: maybe given, maybe
        # not, so it is never sent again (same as no answer below).
        self.db.execute(
            "UPDATE quest_rewards SET state = 'sent', answer = ? WHERE state = 'sending'",
            ("The agent stopped before the server answered.",),
        )
        core.bus.subscribe(self.handle)

    def start(self) -> None:
        self.spawn(self._check_loop())

    async def _check_loop(self) -> None:
        """Progress is counted here too, so play while the bot is down
        still counts before a day or week ends."""
        while True:
            await asyncio.sleep(rules.CHECK_EVERY)
            try:
                await self.check()
            except Exception:
                log.exception("couldn't check quest progress")
            await self.boards.tick()

    def stop(self) -> None:
        self.core.bus.unsubscribe(self.handle)
        for task in list(self._jobs):
            task.cancel()

    def spawn(self, work) -> None:
        task = asyncio.ensure_future(work)
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    # -- reading ----------------------------------------------------------------
    def active(self, server_id: str | None = None) -> list[dict[str, Any]]:
        """Quests going on now, on servers that are still there."""
        rows = self.db.query(
            "SELECT * FROM quests WHERE ended_at IS NULL AND (ends_at IS NULL OR ends_at > ?) "
            + ("AND server_id = ? " if server_id else "")
            + "ORDER BY id",
            (time.time(), server_id) if server_id else (time.time(),),
        )
        return [r for r in rows if r["server_id"] in self.core.servers]

    def get(self, server_id: str, quest_id: Any) -> dict[str, Any]:
        found = next((q for q in self.active(server_id) if str(q["id"]) == str(quest_id)), None)
        if found is None:
            raise QuestError(f"There's no quest {quest_id} going on here. The board lists them.")
        return found

    def view(self, quest: dict[str, Any]) -> dict[str, Any]:
        """A quest as the apps and the board show it: its rewards, the
        players on it and how far each is in this period."""
        period = rules.period_of(quest["repeat"])
        rows = self.db.query(
            "SELECT p.uuid, p.discord_id, p.progress, p.saved_at, p.finished_at, "
            "COALESCE((SELECT username FROM players WHERE server_id = ? AND uuid = p.uuid), "
            "(SELECT name FROM discord_links l WHERE l.uuid = p.uuid)) AS name "
            "FROM quest_progress p WHERE p.quest_id = ? AND p.period = ? "
            "ORDER BY p.finished_at IS NULL, p.finished_at, p.progress DESC",
            (quest["server_id"], quest["id"], period),
        )
        joined = self.db.query_one(
            "SELECT COUNT(DISTINCT uuid) AS n FROM quest_progress WHERE quest_id = ?",
            (quest["id"],),
        )
        saved = [r["saved_at"] for r in rows if r["saved_at"]]
        ctx = self.core.servers.get(quest["server_id"])
        return {
            **quest,
            "paused": (roleplay.paused(ctx, quest) if ctx else None)
            or self._cant_check.get(quest["id"]),
            "rewards": json.loads(quest["rewards"]),
            "money_name": coins.settings(self.db, quest["server_id"])["name"],
            "period": period,
            "joined": int(joined["n"] if joined else 0),
            "saved_at": max(saved) if saved and quest["kind"] in FROM_FILES else None,
            "total": min(sum(r["progress"] for r in rows), quest["count"])
            if quest["shared"]
            else None,
            "helpers": sum(1 for r in rows if r["progress"] > 0),
            "members": [
                {
                    "uuid": r["uuid"],
                    "discord_id": r["discord_id"] or "",
                    "name": r["name"] or "",
                    "progress": min(r["progress"], quest["count"]),
                    "finished_at": r["finished_at"],
                }
                for r in rows[:MAX_SHOWN]
            ],
        }

    def board(self, server_id: str) -> list[dict[str, Any]]:
        return [self.view(q) for q in self.active(server_id)]

    def of_member(self, server_id: str, member: str) -> list[dict[str, Any]]:
        """The member's quests going on here, with this period's progress:
        the progress of their linked account that's furthest on."""
        uuids = self.uuids(member)
        if not uuids:
            return []
        marks = ",".join("?" * len(uuids))
        out = []
        for quest in self.active(server_id):
            row = self.db.query_one(
                f"SELECT * FROM quest_progress WHERE quest_id = ? AND uuid IN ({marks}) "
                "ORDER BY period = ? DESC, finished_at IS NULL, progress DESC LIMIT 1",
                (quest["id"], *uuids, rules.period_of(quest["repeat"])),
            )
            if row is not None:
                current = row["period"] == rules.period_of(quest["repeat"])
                out.append(
                    {
                        **quest,
                        "progress": row["progress"] if current else 0,
                        "saved_at": row["saved_at"] if current else None,
                        "finished_at": row["finished_at"] if current else None,
                        "times": self.times_finished(quest["id"], member),
                    }
                )
        return out

    def times_finished(self, quest_id: int, member: str) -> int:
        """Periods the member finished in, on any of their accounts."""
        row = self.db.query_one(
            "SELECT COUNT(DISTINCT period) AS n FROM quest_progress WHERE quest_id = ? "
            "AND discord_id = ? AND finished_at IS NOT NULL",
            (quest_id, member),
        )
        return int(row["n"] if row else 0)

    # -- chains ----------------------------------------------------------------------
    def locked(self, quest: dict[str, Any], uuids: list[str]) -> str | None:
        """Why none of these accounts can take the quest yet, or None: the
        quest it starts after isn't finished, or (a choice) another quest
        of the same choice was taken."""
        if quest.get("after_id") is None or not uuids:
            return None
        marks = ",".join("?" * len(uuids))
        if quest["choice"]:
            taken = self.db.query_one(
                f"SELECT q.id, q.title FROM quests q JOIN quest_progress p ON p.quest_id = q.id "
                f"WHERE q.after_id = ? AND q.choice = 1 AND q.id != ? AND p.uuid IN ({marks}) "
                "LIMIT 1",
                (quest["after_id"], quest["id"], *uuids),
            )
            if taken:
                return f"You took quest {taken['id']}: {taken['title']}, so this path is closed."
        if self.db.query_one(
            f"SELECT 1 FROM quest_progress WHERE quest_id = ? AND uuid IN ({marks}) "
            "AND finished_at IS NOT NULL LIMIT 1",
            (quest["after_id"], *uuids),
        ):
            return None
        before = self.db.query_one("SELECT title FROM quests WHERE id = ?", (quest["after_id"],))
        title = before["title"] if before else ""
        return f"Quest {quest['id']} opens after you finish quest {quest['after_id']}: {title}."

    def opened_by(self, quest: dict[str, Any], uuid: str) -> list[str]:
        """What to tell a player who just finished ``quest`` (once, the
        first time): the quests that start after it, with their story."""
        if self.db.query_one(
            "SELECT 1 FROM quest_progress WHERE quest_id = ? AND uuid = ? "
            "AND finished_at IS NOT NULL AND period != ?",
            (quest["id"], uuid, rules.period_of(quest["repeat"])),
        ):
            return []
        nexts = [q for q in self.active(quest["server_id"]) if q["after_id"] == quest["id"]]
        lines = []
        for q in nexts:
            pick = " (pick one path)" if q["choice"] else ""
            lines.append(f"Quest {q['id']} is open now: {q['title']}{pick}.")
            if q["story"]:
                lines.append(q["story"])
        return lines

    @staticmethod
    def chains(quests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The quests that are in a chain, in chain order: id, title,
        depth (0 for the first step), choice."""
        ids = {q["id"] for q in quests}
        after = {q["id"]: q["after_id"] if q["after_id"] in ids else None for q in quests}
        followed = {a for a in after.values() if a is not None}
        out: list[dict[str, Any]] = []

        def add(quest_id: int, depth: int) -> None:
            q = next(q for q in quests if q["id"] == quest_id)
            out.append(
                {"id": q["id"], "title": q["title"], "depth": depth, "choice": bool(q["choice"])}
            )
            for q2 in quests:
                if after[q2["id"]] == quest_id:
                    add(q2["id"], depth + 1)

        for q in quests:
            if after[q["id"]] is None and q["id"] in followed:
                add(q["id"], 0)
        return out

    # -- making and ending ------------------------------------------------------------
    async def make(self, ctx: ServerContext, wanted: dict[str, Any], by: str) -> dict[str, Any]:
        quest = check_quest(ctx, wanted)
        if len(self.active(ctx.server_id)) >= MAX_ACTIVE:
            raise QuestError(f"{ctx.name} has {MAX_ACTIVE} quests going on. End one first.")
        if quest["after_id"] is not None:
            self.get(ctx.server_id, quest["after_id"])
        suggestion = wanted.get("suggestion_id")
        asked = self.drop_suggestion(ctx.server_id, suggestion) if suggestion else None
        made = self.db.insert(
            "quests",
            {
                **quest,
                "server_id": ctx.server_id,
                "rewards": json.dumps(quest["rewards"]),
                "created_at": time.time(),
                "created_by": by,
            },
        )
        found = self.get(ctx.server_id, made)
        if asked:
            self.tell(
                asked,
                f'your quest idea "{asked["title"]}" is quest {made} on {ctx.name} now. '
                f"Join it with /quest join {made}.",
            )
        await ctx.bus.publish(
            Event(
                type="quest_added",
                message=f"New quest on {ctx.name}: {quest['title']}",
                data={"quest_id": made, "title": quest["title"], "by": by},
            )
        )
        return found

    async def add_chain(self, ctx: ServerContext, starter: roleplay.StarterSet, by: str) -> None:
        """A starter set's quest chain, unless it's going on already or
        there's no room for all of it."""
        going = self.active(ctx.server_id)
        if not starter.chain or any(q["title"] == starter.chain[0]["title"] for q in going):
            return
        if len(going) + len(starter.chain) > MAX_ACTIVE:
            return
        made: list[int] = []
        try:
            for step in starter.chain:
                after = step.get("after")
                wanted = {**step, "after": made[after] if after is not None else None}
                made.append((await self.make(ctx, wanted, by))["id"])
        except QuestError:
            log.warning("couldn't add the %s quest chain on %s", starter.name, ctx.name)

    def end(self, server_id: str, quest_id: Any) -> dict[str, Any]:
        """Ended, not deleted: finished quests still count for stacked
        Discord roles. Its waiting claims and their screenshots go."""
        quest = self.get(server_id, quest_id)
        self.db.execute("UPDATE quests SET ended_at = ? WHERE id = ?", (time.time(), quest["id"]))
        ctx = self.core.servers.get(server_id)
        if ctx is not None and quest["id"] in self._bars:
            self.spawn(self._remove_bar(ctx, quest["id"]))
        for claim in self.db.query("SELECT * FROM quest_claims WHERE quest_id = ?", (quest["id"],)):
            self._drop_claim(claim)
        return quest

    # -- members ---------------------------------------------------------------------
    def accounts(self, member: str, server_id: str) -> list[dict[str, Any]]:
        """The member's linked accounts that played on this server."""
        return self.db.query(
            "SELECT p.username, p.uuid, p.total_seconds, p.online, p.session_started, p.sessions "
            "FROM discord_links l JOIN players p ON p.uuid = l.uuid AND p.server_id = ? "
            "WHERE l.discord_id = ? ORDER BY p.username",
            (server_id, member),
        )

    def player(self, ctx: ServerContext, uuid: str) -> dict[str, Any] | None:
        """The player's row on this server (name, online), if they've played here."""
        return self.db.query_one(
            "SELECT username, uuid, online FROM players WHERE server_id = ? AND uuid = ?",
            (ctx.server_id, uuid),
        )

    def uuids(self, member: str) -> list[str]:
        """The Minecraft accounts the member linked, oldest link first."""
        return [str(link["uuid"]) for link in self.core.links.of_member(member)]

    def linked(self, member: str) -> list[str]:
        """Discord only: quests count the play of a linked account."""
        uuids = self.uuids(member)
        if not uuids:
            raise QuestError(
                "Link your Minecraft account with /link first: quests count your play."
            )
        return uuids

    async def join(self, ctx: ServerContext, quest_id: Any, member: str) -> dict[str, Any]:
        """/quest join: each of the member's linked accounts joins."""
        quest = self.get(ctx.server_id, quest_id)
        note = roleplay.paused(ctx, quest)
        if note:
            raise QuestError(note)
        uuids = self.linked(member)
        marks = ",".join("?" * len(uuids))
        if self.db.query_one(
            f"SELECT 1 FROM quest_progress WHERE quest_id = ? AND uuid IN ({marks})",
            (quest["id"], *uuids),
        ):
            raise QuestError(
                f"You're on quest {quest['id']} already. /quest progress shows how far you are."
            )
        why = self.locked(quest, uuids)
        if why:
            raise QuestError(why)
        async with self._lock:
            for uuid in uuids:
                await self._row(quest, ctx, uuid, rules.period_of(quest["repeat"]), member)
        return quest

    async def _row(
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
        row = self.db.query_one(
            "SELECT * FROM quest_progress WHERE quest_id = ? AND uuid = ? AND period = ?", key
        )
        if row is None:
            numbers, saved_at = await self._numbers(quest, ctx, uuid)
            self.db.execute(
                "INSERT OR IGNORE INTO quest_progress (quest_id, uuid, period, discord_id, "
                "baseline, saved_at) VALUES (?, ?, ?, ?, ?, ?)",
                (*key, member, json.dumps(numbers), saved_at),
            )
            row = self.db.query_one(
                "SELECT * FROM quest_progress WHERE quest_id = ? AND uuid = ? AND period = ?", key
            )
        assert row is not None
        return row

    # -- measuring ---------------------------------------------------------------------
    async def _numbers(
        self, quest: dict[str, Any], ctx: ServerContext, uuid: str
    ) -> tuple[dict[str, int], float | None]:
        """The player's number for the quest now ({uuid: number}, empty
        until they have played here), and when the files it came from were
        saved."""
        out: dict[str, int] = {}
        saved: list[float] = []
        now = time.time()
        for account in self.db.query(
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
                    self.db, ctx.server_id, uuid, kind, quest["goal"]
                )
            elif kind == "dungeon":
                out[uuid] = roleplay_extras.dungeons_found(self.db, ctx.server_id, uuid)
            elif kind == "event":
                out[uuid] = roleplay_extras.events_joined(self.db, ctx.server_id, uuid)
            elif kind == "card":
                out[uuid] = int(characters.filled(self.db, ctx.server_id, uuid))
            elif kind == "job":
                found = await asyncio.to_thread(joblevels.levels, ctx, uuid)
                if found is None:
                    self._cant_check[quest["id"]] = CANT_CHECK[kind]
                else:
                    out[uuid] = found.get(quest["goal"], 0)
            elif kind == "claims":
                claims = await asyncio.to_thread(landclaims.count, ctx, uuid)
                if claims is None:
                    self._cant_check[quest["id"]] = CANT_CHECK[kind]
                else:
                    out[uuid] = claims
            elif kind == "skill":
                levels = await asyncio.to_thread(skillsmagic.levels, ctx, uuid)
                if levels is None:
                    self._cant_check[quest["id"]] = CANT_CHECK[kind]
                else:
                    out[uuid] = levels.get(quest["goal"], 0)
            elif kind in ("sales", "town", "spells"):
                self._cant_check[quest["id"]] = CANT_CHECK[kind]
            if kind in ("npc", "dungeon") and not ctx.companion_kills:
                self._cant_check[quest["id"]] = CANT_CHECK[kind]
            elif kind in FROM_FILES:
                sections, earned, saved_at = await self._read(ctx, uuid)
                if saved_at:
                    saved.append(saved_at)
                if kind == "advancement":
                    out[uuid] = int(advancement_done(earned, quest["goal"]))
                else:
                    section, _, name = quest["goal"].partition(" ")
                    value = (sections.get(section) or {}).get(name)
                    out[uuid] = value if isinstance(value, int) else 0
        return out, max(saved) if saved else None

    async def _read(self, ctx: ServerContext, uuid: str) -> tuple[dict, dict, float | None]:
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
        player = self.player(ctx, uuid) or {}
        days: set[int] = set()
        for s in self.db.query(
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
    def progress(quest: dict[str, Any], numbers: dict[str, int], start: dict[str, int]) -> int:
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
        async with self._lock:
            self._read_since = set()
            for quest in self.active():
                ctx = self.core.servers.get(quest["server_id"])
                if ctx is None or roleplay.paused(ctx, quest):
                    continue  # paused: nothing counted, ended or dropped
                period = rules.period_of(quest["repeat"])
                if quest["shared"]:
                    await self._join_online(quest, ctx, period)
                players = self.db.query(
                    "SELECT uuid, MAX(discord_id) AS discord_id FROM quest_progress "
                    "WHERE quest_id = ? GROUP BY uuid",
                    (quest["id"],),
                )
                self._cant_check.pop(quest["id"], None)
                for player in players:
                    uuid = player["uuid"]
                    if uuid.startswith(NO_ACCOUNT):
                        continue
                    row = await self._row(quest, ctx, uuid, period, player["discord_id"])
                    if quest["kind"] not in CHECKED or row["finished_at"]:
                        continue
                    numbers, saved_at = await self._numbers(quest, ctx, uuid)
                    if quest["kind"] in CANT_CHECK and uuid not in numbers:
                        continue  # kept as it was until this player's numbers can be read
                    start = json.loads(row["baseline"])
                    if set(numbers) - set(start):  # first played here since: counts from now
                        start = {**numbers, **start}
                        self.db.execute(
                            "UPDATE quest_progress SET baseline = ? WHERE quest_id = ? AND "
                            "uuid = ? AND period = ?",
                            (json.dumps(start), quest["id"], uuid, period),
                        )
                    if quest["kind"] == "streak":
                        now = self._streak(ctx, uuid, start[uuid]) if uuid in start else 0
                    else:
                        now = self.progress(quest, numbers, start)
                    if now != row["progress"] or saved_at != row["saved_at"]:
                        self.db.execute(
                            "UPDATE quest_progress SET progress = ?, saved_at = ? WHERE "
                            "quest_id = ? AND uuid = ? AND period = ?",
                            (now, saved_at, quest["id"], uuid, period),
                        )
                        changed = changed or now != row["progress"]
                    if now >= quest["count"] and not quest["shared"]:
                        changed = await self.finish(quest, ctx, uuid, period) or changed
                if quest["shared"]:
                    changed = await self._goal(quest, ctx, period) or changed
                # Last period's unfinished rows say nothing any more.
                self.db.execute(
                    "DELETE FROM quest_progress WHERE quest_id = ? AND period != ? "
                    "AND finished_at IS NULL",
                    (quest["id"], period),
                )
            # Only the files of people still on a quest stay cached.
            for key in set(self._files) - self._read_since:
                del self._files[key]
            # Bars of server goals that ran out
            going = {q["id"] for q in self.active() if q["shared"]}
            for goal_id in set(self._bars) - going:
                ctx = self.core.servers.get(self._bars[goal_id][0])
                if ctx is not None:
                    await self._remove_bar(ctx, goal_id)
                else:
                    del self._bars[goal_id]
        return changed

    # -- server goals ------------------------------------------------------------------
    async def _join_online(self, quest: dict[str, Any], ctx: ServerContext, period: str) -> None:
        """Everyone online is on a server goal: their row counts from now."""
        for player in self.db.query(
            "SELECT p.uuid, (SELECT discord_id FROM discord_links l WHERE l.uuid = p.uuid) "
            "AS discord_id FROM players p WHERE p.server_id = ? AND p.online = 1",
            (ctx.server_id,),
        ):
            await self._row(quest, ctx, str(player["uuid"]), period, player["discord_id"])

    def total(self, quest: dict[str, Any], period: str) -> int:
        row = self.db.query_one(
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
            self.db.query_one(
                "SELECT 1 FROM quest_progress WHERE quest_id = ? AND period = ? "
                "AND finished_at IS NOT NULL",
                (quest["id"], period),
            )
            is not None
        )
        changed = False
        if not reached and total >= quest["count"]:
            for helper in self.db.query(
                "SELECT uuid FROM quest_progress WHERE quest_id = ? AND period = ? "
                "AND progress > 0 ORDER BY progress DESC",
                (quest["id"], period),
            ):
                changed = await self.finish(quest, ctx, helper["uuid"], period) or changed
            reached = changed
        if reached:
            if quest["id"] in self._bars:
                await self._remove_bar(ctx, quest["id"])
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
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM players WHERE server_id = ? AND online = 1",
            (ctx.server_id,),
        )
        online = int(row["n"] if row else 0)
        shown = self._bars.get(quest["id"])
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
        self._bars[quest["id"]] = (ctx.server_id, total, online)

    async def _remove_bar(self, ctx: ServerContext, goal_id: int) -> None:
        self._bars.pop(goal_id, None)
        if not self._has_bar(ctx):
            return
        command = BAR_REMOVE.command.format(bar=f"commandblock:goal_{goal_id}")
        try:
            await ctx.player_actions.send_built("server_goal", "", command, BAR_REMOVE)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't remove the server goal bar on %s: %s", ctx.name, exc)

    async def finish(
        self, quest: dict[str, Any], ctx: ServerContext, uuid: str, period: str
    ) -> bool:
        """The player finished: the rewards are owed, once a period to the
        Discord member who joined for them, or to the player when no member
        did (items, Minecraft XP and coins only: Discord roles and Level XP
        need Discord). Coins are cut to what's left of the player's daily
        cap. False when they had finished this period already."""
        done = self.db.execute(
            "UPDATE quest_progress SET finished_at = ?, progress = MAX(progress, ?) "
            "WHERE quest_id = ? AND uuid = ? AND period = ? AND finished_at IS NULL",
            (time.time(), 0 if quest["shared"] else quest["count"], quest["id"], uuid, period),
        )
        if not done.rowcount:
            return False
        row = self.db.query_one(
            "SELECT discord_id FROM quest_progress WHERE quest_id = ? AND uuid = ? AND period = ?",
            (quest["id"], uuid, period),
        )
        member = row["discord_id"] if row else None
        if member is None and uuid.startswith(NO_ACCOUNT):
            return True
        now = time.time()
        notes = []
        boost = roleplay_extras.boosted(ctx, uuid)
        if boost:
            notes.append("Double-reward hour: your rewards count twice.")
        for reward in json.loads(quest["rewards"]):
            state = "waiting"
            if member is None and reward["kind"] not in PLAYER_REWARDS:
                continue
            if boost:
                reward = roleplay_extras.doubled(reward)
            if reward["kind"] == "title":
                roleplay_extras.keep_title(ctx, uuid, reward["title"], quest["id"])
            if reward["kind"] == "money":
                reward, note = coins.capped(ctx, uuid, reward)
                notes += [note] if note else []
                if reward is None:
                    continue
            if reward["kind"] == "level_xp" and member is not None:
                levels.award(self.db, member, reward["amount"], "quest", f"{quest['id']}:{period}")
                state = "done"
            self.db.execute(
                "INSERT OR IGNORE INTO quest_rewards (quest_id, discord_id, uuid, period, "
                "server_id, kind, value, state, created_at, given_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    quest["id"],
                    member,
                    uuid,
                    period,
                    ctx.server_id,
                    reward["kind"],
                    json.dumps(reward),
                    state,
                    now,
                    now if state == "done" else None,
                ),
            )
        player = self.player(ctx, uuid)
        name = next(
            (r["name"] for r in self.core.links.of_member(member or "")),
            player["username"] if player else "Someone",
        )
        if player and player["online"]:
            notes += self.opened_by(quest, uuid)
            done_words = (
                f"The server reached goal {quest['id']}: {quest['title']}! You helped."
                if quest["shared"]
                else f"You finished quest {quest['id']}: {quest['title']}!"
            )
            for words in [done_words, *notes]:
                self.spawn(self.whisper(ctx, player["username"], words))
        await ctx.bus.publish(
            Event(
                type="quest_finished",
                level="success",
                message=f"{name} finished the quest {quest['title']}",
                data={
                    "quest_id": quest["id"],
                    "title": quest["title"],
                    "uuid": uuid,
                    "discord_id": member,
                },
            )
        )
        self.spawn(self.give_waiting(ctx, member))
        return True

    # -- claims: "I'm done" -----------------------------------------------------------
    async def done(
        self,
        ctx: ServerContext,
        quest_id: Any,
        member: str,
        member_name: str,
        note: str = "",
        channel_id: str | None = None,
        screenshot: tuple[bytes, str] | None = None,
    ) -> str:
        """/quest done: count the items, or send the claim for approval.
        Returns what to tell the member."""
        quest = self.get(ctx.server_id, quest_id)
        if quest["kind"] in CHECKED:
            raise QuestError(
                "This quest checks itself when Minecraft saves your progress (every few "
                "minutes, and when you leave). /quest progress shows how far you are."
            )
        uuids = self.linked(member)
        why = self.locked(quest, uuids)
        if why:
            raise QuestError(why)
        period = rules.period_of(quest["repeat"])
        async with self._lock:
            rows = [await self._row(quest, ctx, uuid, period, member) for uuid in uuids]
        if any(row["finished_at"] for row in rows):
            raise QuestError(f"You've finished quest {quest['id']} already{self._again(quest)}.")
        if quest["kind"] == "items":
            online = [a for a in self.accounts(member, ctx.server_id) if a["online"]]
            if not online or ctx.server.state.value != "ONLINE":
                raise QuestError(
                    f"Join {ctx.name} as one of your linked accounts, with the items on you, "
                    "then try again."
                )
            return await self._count_items(quest, ctx, online, period)
        note = one_line(note, DETAILS_MAX, "note")
        claim_id = await self._send_claim(
            ctx, quest, member, member_name, uuids[0], period, note, channel_id
        )
        if screenshot:
            data, ext = screenshot
            folder = Path(self.core.config.data_dir) / SCREENSHOTS
            name = f"{claim_id}.{ext}"  # our own number: never a name from Discord
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread((folder / name).write_bytes, data)
            self.db.execute("UPDATE quest_claims SET screenshot = ? WHERE id = ?", (name, claim_id))
        return (
            f"Sent. The owner or a moderator of {ctx.name} will look at it; "
            "you'll hear here when they do."
        )

    async def _send_claim(
        self,
        ctx: ServerContext,
        quest: dict[str, Any],
        member: str | None,
        name: str,
        uuid: str,
        period: str,
        note: str = "",
        channel_id: str | None = None,
    ) -> int:
        """A claim waiting for Approve or Refuse, from a Discord member or
        (with no member) a player in the game's chat."""
        made = self.db.execute(
            "INSERT OR IGNORE INTO quest_claims (quest_id, discord_id, discord_name, uuid, "
            "period, note, channel_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                quest["id"],
                member,
                name[:100],
                uuid,
                period,
                note,
                channel_id,
                time.time(),
            ),
        )
        if not made.rowcount:
            raise QuestError("Your claim is already waiting for the owner or a moderator.")
        claim_id = int(made.lastrowid or 0)
        await ctx.bus.publish(
            Event(
                type="quest_claim",
                level="info",
                message=f"{name} says they finished {quest['title']}",
                data={
                    "claim_id": claim_id,
                    "quest_id": quest["id"],
                    "title": quest["title"],
                    "discord_name": name,
                },
            )
        )
        return claim_id

    @staticmethod
    def _again(quest: dict[str, Any]) -> str:
        return {
            "once": "",
            "daily": "; it comes back tomorrow",
            "weekly": "; it comes back on Monday",
            "monthly": "; it comes back next month",
            "yearly": "; it comes back next year",
        }[quest["repeat"]]

    async def _count_items(
        self, quest: dict[str, Any], ctx: ServerContext, online: list[dict], period: str
    ) -> str:
        """Ask the server how many of the item each of these online
        accounts holds (clear with a count of 0 takes nothing)."""
        best, holder = None, ""
        for account in online:
            name = account["username"]
            command = ITEM_CHECK.command.format(name=name, item=quest["goal"])
            pending = await ctx.player_actions.send_built("item_check", name, command, ITEM_CHECK)
            state = await self.answer(pending, 5.0)
            if state == DONE:
                found = re.search(r"Found (\d+)", pending.message or "")
                count = int(found.group(1)) if found else None
            elif state == UNCHANGED:
                count = 0
            else:
                continue  # left, or no answer: never a guess
            if count is not None and (best is None or count > best):
                best, holder = count, str(account["uuid"])
        if best is None:
            raise QuestError(f"{ctx.name} didn't answer. Try again in a moment.")
        self.db.execute(
            "UPDATE quest_progress SET progress = ?, saved_at = ? WHERE quest_id = ? AND "
            "uuid = ? AND period = ? AND finished_at IS NULL",
            (min(best, quest["count"]), time.time(), quest["id"], holder, period),
        )
        item = quest["goal"].removeprefix("minecraft:")
        if best < quest["count"]:
            return f"You have {best} of the {quest['count']} {item} the quest asks for. Keep going!"
        await self.finish(quest, ctx, holder, period)
        return f"You have {best} {item}: quest {quest['id']} done! Your items stay with you."

    @staticmethod
    async def answer(pending, wait: float) -> str:
        """The console's answer to a command we sent, waiting up to ``wait``."""
        for _ in range(int(wait * 10)):
            if pending.state != SENT:
                break
            await asyncio.sleep(0.1)
        return pending.state

    def claims(self, server_id: str) -> list[dict[str, Any]]:
        return self.db.query(
            "SELECT c.*, q.title, q.details FROM quest_claims c JOIN quests q ON q.id = c.quest_id "
            "WHERE q.server_id = ? ORDER BY c.created_at",
            (server_id,),
        )

    def claim(self, server_id: str, claim_id: Any) -> dict[str, Any]:
        found = next((c for c in self.claims(server_id) if str(c["id"]) == str(claim_id)), None)
        if found is None:
            raise QuestError("That claim isn't there any more.")
        return found

    def screenshot(self, server_id: str, claim_id: Any) -> Path | None:
        claim = self.claim(server_id, claim_id)
        if not claim["screenshot"]:
            return None
        path = Path(self.core.config.data_dir) / SCREENSHOTS / claim["screenshot"]
        return path if path.is_file() else None

    async def answer_claim(
        self, ctx: ServerContext, claim_id: Any, approve: bool, by: str
    ) -> dict[str, Any]:
        """Approve or Refuse. The claim is taken away first, so the app and
        a Discord button pressed at once can't both answer it."""
        claim = self.claim(ctx.server_id, claim_id)
        if not self._drop_claim(claim):
            raise QuestError("That claim isn't there any more.")
        quest = self.db.query_one("SELECT * FROM quests WHERE id = ?", (claim["quest_id"],))
        if approve and quest is not None:
            uuid = claim["uuid"] or NO_ACCOUNT + claim["discord_id"]
            async with self._lock:
                await self._row(quest, ctx, uuid, claim["period"], claim["discord_id"])
            await self.finish(quest, ctx, uuid, claim["period"])
        self.tell(
            claim,
            f'well done: "{claim["title"]}" is approved!'
            if approve
            else f'your claim for "{claim["title"]}" wasn\'t approved this time.',
        )
        player = self.player(ctx, claim["uuid"] or "")
        if not approve and player and player["online"]:
            self.spawn(
                self.whisper(
                    ctx,
                    player["username"],
                    f"Your claim for quest {claim['quest_id']} wasn't approved this time.",
                )
            )
        ctx.db.audit(
            "quest_claim_" + ("approve" if approve else "refuse"),
            user=by,
            target=claim["title"],
            detail=f"Discord member {claim['discord_id']}"
            if claim["discord_id"]
            else f"Player {claim['discord_name']}",
        )
        return claim

    def _drop_claim(self, claim: dict[str, Any]) -> bool:
        gone = self.db.execute("DELETE FROM quest_claims WHERE id = ?", (claim["id"],)).rowcount
        if claim.get("screenshot"):
            path = Path(self.core.config.data_dir) / SCREENSHOTS / claim["screenshot"]
            path.unlink(missing_ok=True)
        return bool(gone)

    # -- suggested quests (agent/quests/modquests.py) ----------------------------------------
    def taken_keys(self, server_id: str) -> set[str]:
        """ "kind|goal" of every quest this server has made, and of each
        suggested quest dismissed, so neither is offered again."""
        rows = self.db.query(
            "SELECT kind || '|' || goal AS key FROM quests WHERE server_id = ? "
            "UNION SELECT key FROM quest_dismissed WHERE server_id = ?",
            (server_id, server_id),
        )
        return {r["key"] for r in rows}

    def dismiss(self, server_id: str, key: str, by: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO quest_dismissed (server_id, key, dismissed_at, dismissed_by) "
            "VALUES (?, ?, ?, ?)",
            (server_id, key, time.time(), by),
        )

    # -- suggestions -------------------------------------------------------------------
    def ideas_on(self, server_id: str) -> bool:
        """The "Let players suggest quests" setting (off when never set)."""
        row = self.db.query_one(
            "SELECT player_ideas FROM quest_settings WHERE server_id = ?", (server_id,)
        )
        return bool(row and row["player_ideas"])

    def let_players_suggest(self, server_id: str, on: bool, by: str) -> None:
        self.db.execute(
            "INSERT INTO quest_settings (server_id, player_ideas, changed_at, changed_by) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(server_id) DO UPDATE SET "
            "player_ideas = excluded.player_ideas, changed_at = excluded.changed_at, "
            "changed_by = excluded.changed_by",
            (server_id, int(on), time.time(), by),
        )

    def suggest(
        self,
        ctx: ServerContext,
        member: str,
        member_name: str,
        title: str,
        details: str,
        channel_id: str | None,
    ) -> int:
        """A player's quest idea, from Discord or the game: all go in one list.
        member is the Discord id, or "player:<uuid>" for a player with no
        linked Discord."""
        if not self.ideas_on(ctx.server_id):
            raise QuestError(f"The owner hasn't turned on quest ideas from players on {ctx.name}.")
        title = one_line(title, TITLE_MAX, "title")
        if not title:
            raise QuestError("Give your idea a title.")
        details = one_line(details, DETAILS_MAX, "details")
        open_ = self.suggestions(ctx.server_id)
        if sum(s["discord_id"] == member for s in open_) >= SUGGESTIONS_PER_MEMBER:
            raise QuestError(
                f"You have {SUGGESTIONS_PER_MEMBER} ideas waiting already. "
                "Wait until the owner or a moderator looks at them."
            )
        if len(open_) >= SUGGESTIONS_PER_SERVER:
            raise QuestError("There are lots of ideas waiting already. Try again later.")
        return self.db.insert(
            "quest_suggestions",
            {
                "server_id": ctx.server_id,
                "discord_id": member,
                "discord_name": member_name[:100],
                "title": title,
                "details": details,
                "channel_id": channel_id,
                "created_at": time.time(),
            },
        )

    def suggestions(self, server_id: str) -> list[dict[str, Any]]:
        return self.db.query(
            "SELECT * FROM quest_suggestions WHERE server_id = ? ORDER BY created_at", (server_id,)
        )

    def drop_suggestion(self, server_id: str, suggestion_id: Any) -> dict[str, Any]:
        found = next(
            (s for s in self.suggestions(server_id) if str(s["id"]) == str(suggestion_id)), None
        )
        if (
            found is None
            or not self.db.execute(
                "DELETE FROM quest_suggestions WHERE id = ?", (found["id"],)
            ).rowcount
        ):
            raise QuestError("That idea isn't there any more.")
        return found

    def tell(self, asked: dict[str, Any], words: str) -> None:
        """Answer a member in the channel they asked in, when the bot runs."""
        bot = self.core.discord
        if bot is not None and asked.get("channel_id"):
            bot.spawn(bot.tell(asked["channel_id"], asked["discord_id"], words))

    # -- chat commands: players with no Discord --------------------------------------
    async def heard(self, ctx: ServerContext, name: str, text: str) -> None:
        """Said in the game's chat: "!quests" or "!claim <number>". Only an
        online player's own line counts (the name is the one the server
        printed), and the answer goes only to them."""
        words = text.split()
        if not words or words[0].lower() not in CHAT_COMMANDS:
            return
        player = self.db.query_one(
            "SELECT username, uuid, online FROM players WHERE server_id = ? AND username = ? "
            "AND online = 1",
            (ctx.server_id, name),
        )
        await self._answer(ctx, player, words, CHAT_SAY)

    async def asked(self, ctx: ServerContext, uuid: str, text: str) -> None:
        """/quests from the Companion mod: "/quests" lists, "/quests claim
        <number>" claims, "/quests suggest <idea>" sends an idea and
        "/quests guide" gives the player guide. "/quests menu", "/quests
        howtoplay" and "/quests guidepart <number>" open the Bedrock menu's
        pages. The server names the player by id, so nobody can ask for
        someone else."""
        player = self.db.query_one(
            "SELECT username, uuid, online FROM players WHERE server_id = ? AND uuid = ? "
            "AND online = 1",
            (ctx.server_id, uuid),
        )
        words = text.split()
        asked = words[0].lower() if words else "list"
        command = asked if asked in MENU_WORDS else CHAT_SAY.get(asked, "")
        await self._answer(ctx, player, [command, *words[1:]], SLASH_SAY)

    async def _answer(
        self, ctx: ServerContext, player: dict | None, words: list[str], say: dict[str, str]
    ) -> None:
        if player is None:
            return
        uuid, asked = str(player["uuid"]), words[0].lower()
        # Menu pages wait apart from the rest, so a quick tap through the
        # menu isn't lost; every chat command shares one wait.
        key = (ctx.server_id, uuid, asked if asked in MENU_WORDS else "")
        now = time.monotonic()
        if now - self._heard.get(key, -rules.CHAT_EVERY) < rules.CHAT_EVERY:
            return
        self._heard[key] = now
        try:
            if asked in MENU_WORDS:
                lines = []
                await self._menu(ctx, uuid, words)
            elif words[0].lower() in ("!shop", "!buy") and (kept_in := economy.source(ctx)):
                lines = [f"Money is kept in {kept_in.name} here: /balance shows yours."]
            elif words[0].lower() in ("!shop", "!buy"):
                lines = await self.coins.heard(ctx, player, words)
            elif words[0].lower() in ROLEPLAY_COMMANDS:
                lines = await self.characters.heard(ctx, player, words)
            elif words[0].lower() == "!quests":
                lines = self._chat_list(ctx, player["uuid"], say)
            elif words[0].lower() == "!claim":
                number = words[1] if len(words) > 1 else ""
                lines = [await self._chat_claim(ctx, player, number, say)]
            elif words[0].lower() == "!suggest":
                lines = [await self._chat_suggest(ctx, player, " ".join(words[1:]), say)]
            elif words[0].lower() == "!guide":
                lines = [await playerguide.give(ctx, str(player["uuid"]), player["username"])]
            elif words[0].lower() == "!top":
                lines = await self.boards.heard(ctx, player, words, say["top"])
            else:
                lines = [f"{say['list']} lists the quests here. {say['claim']} 1 claims quest 1."]
                if self.ideas_on(ctx.server_id):
                    lines.append(f"{say['suggest']} and your idea sends a quest idea.")
                if playerguide.is_on(ctx):
                    lines.append(f"{say['guide']} gives you the player guide.")
                lines.append(f"{say['top']} shows the leaderboards.")
        except (QuestError, playerguide.GuideError, PlayerActionError, CommandError) as exc:
            lines = [str(exc)]
        for line in lines:
            await self.whisper(ctx, player["username"], line)

    def _chat_list(
        self, ctx: ServerContext, uuid: str, say: dict[str, str] = CHAT_SAY
    ) -> list[str]:
        quests = self.active(ctx.server_id)
        if not quests:
            return [f"There are no quests on {ctx.name} right now."]
        lines = [
            f"Quests on {ctx.name}. Say {say['claim']} and a number to join one or say it's done:"
        ]
        lines += [self._quest_line(ctx, quest, uuid) for quest in quests]
        return lines

    def _quest_line(self, ctx: ServerContext, quest: dict[str, Any], uuid: str) -> str:
        """One quest and how far this player is with it."""
        row = self.db.query_one(
            "SELECT * FROM quest_progress WHERE quest_id = ? AND uuid = ? "
            "ORDER BY period = ? DESC LIMIT 1",
            (quest["id"], uuid, rules.period_of(quest["repeat"])),
        )
        current = row is not None and row["period"] == rules.period_of(quest["repeat"])
        if roleplay.paused(ctx, quest):
            where = "paused"
        elif quest["shared"]:
            total = self.total(quest, rules.period_of(quest["repeat"]))
            where = (
                "reached" if total >= quest["count"] else f"together {total} of {quest['count']}"
            )
        elif row is None and self.locked(quest, [uuid]):
            where = "locked"
        elif row is None:
            where = "not joined"
        elif current and row["finished_at"]:
            where = "done"
        elif quest["kind"] == "approval":
            where = "joined"
        else:
            where = f"{row['progress'] if current else 0} of {quest['count']}"
        return f"{quest['id']}. {quest['title']} ({where})"

    async def _menu(self, ctx: ServerContext, uuid: str, words: list[str]) -> None:
        """A page of the Bedrock menu: the quests, the guide's sections, or
        one section. Each button sends the words of a chat command."""
        if words[0].lower() == "menu":
            quests = self.active(ctx.server_id)
            text = (
                "Pick a quest to join it or say it's done."
                if quests
                else f"There are no quests on {ctx.name} right now."
            )
            buttons = [  # MAX_ACTIVE quests and three more fit in a menu
                {"text": self._quest_line(ctx, quest, uuid), "words": f"claim {quest['id']}"}
                for quest in quests
            ]
            if self.ideas_on(ctx.server_id):
                buttons.append(
                    {"text": "Suggest a quest", "words": "suggest", "ask": "Your quest idea"}
                )
            if playerguide.is_on(ctx):
                buttons.append({"text": "How to play", "words": "howtoplay"})
            buttons.append({"text": "Leaderboards", "words": "top"})
            title = f"Quests on {ctx.name}"
        else:
            if not playerguide.is_on(ctx):
                raise playerguide.GuideError(f"There's no player guide on {ctx.name}.")
            ready = [s for s in playerguide.sections(ctx) if not s["review"]]
            part = words[1] if len(words) > 1 else ""
            if words[0].lower() == "guidepart" and part.isdigit() and 0 < int(part) <= len(ready):
                section = ready[int(part) - 1]
                title, text = section["title"], section["text"]
                buttons = [{"text": "Back", "words": "howtoplay"}]
            else:
                title, text = "How to play", f"How to play on {ctx.name}. Pick a part to read."
                buttons = [
                    {"text": s["title"], "words": f"guidepart {n}"}
                    for n, s in enumerate(ready[:MENU_PARTS], 1)
                ]
                buttons.append({"text": "Back", "words": "menu"})
        await self._form(ctx, uuid, title, text, buttons)

    async def _form(
        self, ctx: ServerContext, uuid: str, title: str, text: str, buttons: list[dict[str, str]]
    ) -> None:
        """Hands a menu to the Companion mod, cut to the sizes it takes."""
        menu: dict[str, Any] = {
            "title": _cut(title, 64),
            "text": _cut(text, 6000),
            "buttons": [
                {k: _cut(v, 100 if k == "words" else 80) for k, v in b.items()} for b in buttons
            ],
        }
        while True:
            packed = base64.b64encode(
                json.dumps(menu, ensure_ascii=False, separators=(",", ":")).encode()
            ).decode()
            if len(packed) <= FORM_MOST:
                break
            if menu["text"]:  # long guide text in a wide script: shorten it
                menu["text"] = menu["text"][: len(menu["text"]) * 3 // 4]
            else:
                menu["buttons"].pop()
        command = FORM.command.format(name=uuid, menu=packed)
        await ctx.player_actions.send_built(
            "quest_menu", uuid, command, FORM, max_length=len(command)
        )

    async def _chat_claim(
        self,
        ctx: ServerContext,
        player: dict[str, Any],
        number: str,
        say: dict[str, str] = CHAT_SAY,
    ) -> str:
        """!claim: joins the quest the first time, then counts the items or
        sends the claim for approval."""
        if not number.isdigit() or len(number) > 9:
            return (
                f"Say {say['claim']} and a quest's number, like {say['claim']} 1. "
                f"{say['list']} lists them."
            )
        quest = next((q for q in self.active(ctx.server_id) if str(q["id"]) == number), None)
        if quest is None:
            return f"There's no quest {number} going on here. {say['list']} lists them."
        note = roleplay.paused(ctx, quest)
        if note:
            return note
        uuid, name = str(player["uuid"]), player["username"]
        period = rules.period_of(quest["repeat"])
        joined = self.db.query_one(
            "SELECT 1 FROM quest_progress WHERE quest_id = ? AND uuid = ?", (quest["id"], uuid)
        )
        why = None if joined else self.locked(quest, [uuid])
        if why:
            return why
        link = self.db.query_one(
            "SELECT discord_id FROM discord_links WHERE uuid = ? ORDER BY linked_at LIMIT 1",
            (uuid,),
        )
        member = link["discord_id"] if link else None
        async with self._lock:
            row = await self._row(quest, ctx, uuid, period, member)
        if not joined:
            item = (quest["goal"] or "").removeprefix("minecraft:")
            how = {
                "items": f"Say {say['claim']} {quest['id']} again with the {quest['count']} {item} "
                "on you.",
                "approval": f"Say {say['claim']} {quest['id']} again when you've done it.",
            }.get(quest["kind"], f"It counts by itself: {say['list']} shows how far you are.")
            return f"You joined quest {quest['id']}: {quest['title']}. {how}"
        if row["finished_at"]:
            return f"You've finished quest {quest['id']} already{self._again(quest)}."
        if quest["kind"] in CHECKED:
            return (
                f"Quest {quest['id']} counts by itself when Minecraft saves your progress. "
                f"You're at {row['progress']} of {quest['count']}."
            )
        if quest["kind"] == "items":
            return await self._count_items(quest, ctx, [player], period)
        await self._send_claim(ctx, quest, member, name, uuid, period)
        return f"Sent. The owner or a moderator of {ctx.name} will look at it."

    async def _chat_suggest(
        self, ctx: ServerContext, player: dict[str, Any], title: str, say: dict[str, str]
    ) -> str:
        """!suggest: the idea goes in the same list as /quest suggest on
        Discord. A linked player counts as their Discord member."""
        if not title and self.ideas_on(ctx.server_id):
            return f"Say {say['suggest']} and your quest idea, like {say['suggest']} Build a lighthouse."
        uuid, name = str(player["uuid"]), player["username"]
        link = self.db.query_one(
            "SELECT discord_id FROM discord_links WHERE uuid = ? ORDER BY linked_at LIMIT 1",
            (uuid,),
        )
        member = link["discord_id"] if link else GAME_PLAYER + uuid
        self.suggest(ctx, member, name, title, "", None)
        await ctx.bus.publish(
            Event(
                type="quest_suggested",
                message=f"{name} suggested a quest in the game",
                data={"discord_name": name, "title": title},
            )
        )
        return f"Thanks! The owner and moderators of {ctx.name} will see your idea."

    async def whisper(self, ctx: ServerContext, name: str, words: str) -> None:
        """A message in the game's chat that only this player sees (tellraw)."""
        dialect = ctx.config.server_type.dialect
        words = NOT_SENDABLE_RE.sub("", words)
        text = {"rawtext": [{"text": words}]} if dialect == "bedrock" else {"text": words}
        action = TELL["bedrock" if dialect == "bedrock" else "java"]
        try:
            name = check_name(name, dialect)
            command = action.command.format(name=name, words=json.dumps(text))
            await ctx.player_actions.send_built("quest_message", name, command, action)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't send a quest message to %s: %s", name, exc)

    # -- rewards -------------------------------------------------------------------------
    def rewards(self, server_id: str, states=("waiting", "sending", "sent", "failed")) -> list:
        marks = ",".join("?" * len(states))
        # Event rewards (agent/game_events.py) wait here too, with an event_id,
        # and season titles (agent/quests/leaderboards.py) with neither.
        return self.db.query(
            "SELECT r.*, COALESCE(q.title, e.title, 'Leaderboard season') AS title "
            "FROM quest_rewards r "
            "LEFT JOIN quests q ON q.id = r.quest_id LEFT JOIN game_events e ON e.id = r.event_id "
            f"WHERE r.server_id = ? AND r.state IN ({marks}) ORDER BY r.created_at",
            (server_id, *states),
        )

    def rewards_everywhere(self, kind: str) -> list[dict[str, Any]]:
        """Rewards of one kind still waiting, on servers that are still there."""
        rows = self.db.query(
            "SELECT * FROM quest_rewards WHERE kind = ? AND state = 'waiting' ORDER BY id", (kind,)
        )
        return [r for r in rows if r["server_id"] in self.core.servers]

    def set_reward(self, reward_id: int, state: str, answer: str | None = None) -> None:
        self.db.execute(
            "UPDATE quest_rewards SET state = ?, answer = ?, given_at = ? WHERE id = ?",
            (state, answer, time.time() if state == "done" else None, reward_id),
        )

    async def handle(self, event: Event) -> None:
        """A player who joins gets the items, Minecraft XP and coins waiting
        for them, their race's stats and the player guide. A server that starts gets its coin
        scoreboard checked again."""
        if event.type == "server_started" and event.server_id:
            self.coins.forget(event.server_id)
            self.extras.forget(event.server_id)
            self.boards.forget(event.server_id)
        if event.type == "player_joined" and event.server_id in self.core.servers:
            ctx = self.core.servers[event.server_id]
            self.spawn(self.give_waiting(ctx))
            if event.data.get("username"):  # coins that didn't move into the economy yet
                self.spawn(economy.joined(ctx, str(event.data["username"])))
            if event.data.get("uuid"):  # their race's stats, set again
                self.spawn(self.characters.sync(ctx, str(event.data["uuid"])))
            if event.data.get("uuid") and event.data.get("username"):
                uuid, name = str(event.data["uuid"]), str(event.data["username"])
                self.spawn(playerguide.joined(ctx, uuid, name))
            if event.data.get("uuid") and event.data.get("username"):  # a mod swap's data
                self.spawn(
                    modswap.joined(ctx, str(event.data["uuid"]), str(event.data["username"]))
                )
        if event.type == "player_died" and event.server_id in self.core.servers:
            roleplay_extras.player_died(self.core.servers[event.server_id], event)
        if event.type == "backup_restored" and event.server_id in self.core.servers:
            economy.restored(self.core.servers[event.server_id], event.data.get("backup"))
            modswap.restored(
                self.core.servers[event.server_id],
                event.data.get("backup"),
                event.data.get("replaced"),
            )

    async def give_waiting(self, ctx: ServerContext, member: str | None = None) -> None:  # noqa: C901
        """Items, Minecraft XP and coins owed on this server, to whichever
        linked account of each member is online (or the player, for a reward
        with no member). A reward from a roleplay feature waits while
        the feature is off; coins also wait while their scoreboard isn't
        ready. Event entries and double-reward hours need no command, so
        they're given even with the server stopped. "waiting" -> "sending"
        happens in one UPDATE, so a reward is never sent twice."""
        waiting = [
            r
            for r in self.rewards(ctx.server_id, ("waiting",))
            if member in (None, r["discord_id"])
        ]
        for reward in waiting:
            if reward["kind"] in roleplay_extras.GRANTED:
                roleplay_extras.grant(ctx, reward)
        if ctx.server.state.value != "ONLINE":
            return
        templates = BEDROCK_REWARDS if ctx.config.server_type.dialect == "bedrock" else JAVA_REWARDS
        added = {**joblevels.rewards(ctx), **landclaims.rewards(ctx), **skillsmagic.rewards(ctx)}
        working = {k for f in roleplay.working(ctx) for k in f.rewards}
        kept_in = economy.source(ctx)  # None: money is the built-in coins
        coins_ready: bool | None = None  # asked once, at the first coin reward
        for reward in waiting:
            feature = roleplay.reward_feature(reward["kind"])
            known = reward["kind"] in templates or reward["kind"] in added
            if not known or (feature and reward["kind"] not in working):
                continue
            if reward["kind"] == "spell" and json.loads(reward["value"])[
                "item"
            ] not in skillsmagic.spell_items(ctx):
                continue  # another magic mod's item: waits for it to be back
            if reward["discord_id"] is None:
                accounts = [self.player(ctx, reward["uuid"] or "")]
            else:
                accounts = list(self.accounts(reward["discord_id"], ctx.server_id))
            online = [a for a in accounts if a and a["online"]]
            if not online:
                continue
            if reward["kind"] == "money" and kept_in is None:
                if coins_ready is None:
                    coins_ready = await self.coins.ready(ctx)
                if not coins_ready:
                    continue
            if not self.db.execute(
                "UPDATE quest_rewards SET state = 'sending' WHERE id = ? AND state = 'waiting'",
                (reward["id"],),
            ).rowcount:
                continue
            name = online[0]["username"]
            value = json.loads(reward["value"])
            if (
                reward["kind"] == "title"
                and templates is JAVA_REWARDS
                and not await self.extras.title_ready(ctx, value)
            ):
                self.set_reward(reward["id"], "waiting")
                continue
            action = added.get(reward["kind"]) or templates[reward["kind"]]
            if reward["kind"] == "money" and kept_in is not None:
                action = kept_in.pay
            command = action.command.format(name=name, **value)
            try:
                pending = await ctx.player_actions.send_built(reward["kind"], name, command, action)
            except (PlayerActionError, CommandError) as exc:
                # The server stopped (wait for the next join) or the values
                # aren't a command (never retried).
                stopped = isinstance(exc, PlayerActionError)
                self.set_reward(reward["id"], "waiting" if stopped else "failed", str(exc))
                continue
            state = await self.answer(pending, rules.WAIT)
            if state == DONE:
                self.set_reward(reward["id"], "done", pending.message)
            elif state == FAILED and any(
                gone in (pending.message or "") for gone in ("No player", economy.NOT_FOUND)
            ):
                self.set_reward(reward["id"], "waiting")  # left just then
            elif state == FAILED and "Unknown team" in (pending.message or ""):
                # The team was removed in game: made again next time.
                self.extras.forget(ctx.server_id, value.get("team"))
                self.set_reward(reward["id"], "waiting")
            elif state == FAILED and "Unknown scoreboard objective" in (pending.message or ""):
                # The scoreboard was removed in game: made again next time.
                self.coins.forget(ctx.server_id)
                self.set_reward(reward["id"], "waiting")
            elif state == FAILED:
                self.set_reward(reward["id"], "failed", pending.message)
            else:
                # No answer: maybe given, maybe not. Never sent again, and
                # never called given (house rule 1).
                self.set_reward(reward["id"], "sent", None)
