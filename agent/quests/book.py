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
commands are built in agent/quests/rewards.py from validated values and pass the console's own
validation. A player who is offline gets them on their next join.

Nothing here knows about Discord: Discord roles and the board are the bot's
(agent/discord/roles.py and posts.py), which reads ``quest_rewards`` and ``board``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Coroutine
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..minecraft.commands import CommandError
from ..minecraft.playeractions import SENT, PendingAction, PlayerActionError, check_name
from . import (
    characters,
    coins,
    economy,
    leaderboards,
    modswap,
    playerguide,
    roleplay,
    roleplay_extras,
    rules,
)
from .chat import Chat
from .claims import Claims
from .progress import Progress
from .rewards import Rewards
from .rules import (
    DETAILS_MAX,
    FROM_FILES,
    MAX_ACTIVE,
    MAX_SHOWN,
    NOT_SENDABLE_RE,
    SUGGESTIONS_PER_MEMBER,
    SUGGESTIONS_PER_SERVER,
    TELL,
    TITLE_MAX,
    QuestError,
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
        self._jobs: set[asyncio.Task] = set()
        self.progress = Progress(self)
        self.claims = Claims(self)
        self.rewards = Rewards(self)
        self.chat = Chat(self)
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
                await self.progress.check()
            except Exception:
                log.exception("couldn't check quest progress")
            await self.boards.tick()

    def stop(self) -> None:
        self.core.bus.unsubscribe(self.handle)
        for task in list(self._jobs):
            task.cancel()

    def spawn(self, work: Coroutine[Any, Any, Any]) -> None:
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
            or self.progress.cant_check.get(quest["id"]),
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
        if ctx is not None and quest["id"] in self.progress.bars:
            self.spawn(self.progress.remove_bar(ctx, quest["id"]))
        for claim in self.db.query("SELECT * FROM quest_claims WHERE quest_id = ?", (quest["id"],)):
            self.claims.drop(claim)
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
        async with self.progress.lock:
            for uuid in uuids:
                await self.progress.row(quest, ctx, uuid, rules.period_of(quest["repeat"]), member)
        return quest

    @staticmethod
    async def answer(pending: PendingAction, wait: float) -> str:
        """The console's answer to a command we sent, waiting up to ``wait``."""
        for _ in range(int(wait * 10)):
            if pending.state != SENT:
                break
            await asyncio.sleep(0.1)
        return pending.state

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
            self.spawn(self.rewards.give_waiting(ctx))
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
