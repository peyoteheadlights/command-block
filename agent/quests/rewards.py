"""Giving the rewards: owed when a player finishes a quest, given when they are
online. A reward whose answer never came is never sent again.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from .. import levels
from ..events import Event
from ..minecraft.commands import CommandError
from ..minecraft.playeractions import DONE, FAILED, Action, PlayerActionError
from . import (
    coins,
    economy,
    joblevels,
    landclaims,
    roleplay,
    roleplay_extras,
    rules,
    skillsmagic,
)
from .rules import (
    BEDROCK_REWARDS,
    JAVA_REWARDS,
    NO_ACCOUNT,
    PLAYER_REWARDS,
)

if TYPE_CHECKING:
    from ..core import ServerContext
    from .book import Quests


class Rewards:
    """The rewards owed to players, on every server."""

    def __init__(self, quests: Quests) -> None:
        self.quests = quests

    async def finish(
        self, quest: dict[str, Any], ctx: ServerContext, uuid: str, period: str
    ) -> bool:
        """The player finished: the rewards are owed, once a period to the
        Discord member who joined for them, or to the player when no member
        did (items, Minecraft XP and coins only: Discord roles and Level XP
        need Discord). Coins are cut to what's left of the player's daily
        cap. False when they had finished this period already."""
        done = self.quests.db.execute(
            "UPDATE quest_progress SET finished_at = ?, progress = MAX(progress, ?) "
            "WHERE quest_id = ? AND uuid = ? AND period = ? AND finished_at IS NULL",
            (time.time(), 0 if quest["shared"] else quest["count"], quest["id"], uuid, period),
        )
        if not done.rowcount:
            return False
        row = self.quests.db.query_one(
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
                levels.award(
                    self.quests.db, member, reward["amount"], "quest", f"{quest['id']}:{period}"
                )
                state = "done"
            self.quests.db.execute(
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
        player = self.quests.player(ctx, uuid)
        name = next(
            (r["name"] for r in self.quests.core.links.of_member(member or "")),
            player["username"] if player else "Someone",
        )
        if player and player["online"]:
            notes += self.quests.opened_by(quest, uuid)
            done_words = (
                f"The server reached goal {quest['id']}: {quest['title']}! You helped."
                if quest["shared"]
                else f"You finished quest {quest['id']}: {quest['title']}!"
            )
            for words in [done_words, *notes]:
                self.quests.spawn(self.quests.whisper(ctx, player["username"], words))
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
        self.quests.spawn(self.give_waiting(ctx, member))
        return True

    def of_server(
        self,
        server_id: str,
        states: tuple[str, ...] = ("waiting", "sending", "sent", "failed"),
    ) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(states))
        # Event rewards (agent/game_events.py) wait here too, with an event_id,
        # and season titles (agent/quests/leaderboards.py) with neither.
        return self.quests.db.query(
            "SELECT r.*, COALESCE(q.title, e.title, 'Leaderboard season') AS title "
            "FROM quest_rewards r "
            "LEFT JOIN quests q ON q.id = r.quest_id LEFT JOIN game_events e ON e.id = r.event_id "
            f"WHERE r.server_id = ? AND r.state IN ({marks}) ORDER BY r.created_at",
            (server_id, *states),
        )

    def waiting_everywhere(self, kind: str) -> list[dict[str, Any]]:
        """Rewards of one kind still waiting, on servers that are still there."""
        rows = self.quests.db.query(
            "SELECT * FROM quest_rewards WHERE kind = ? AND state = 'waiting' ORDER BY id", (kind,)
        )
        return [r for r in rows if r["server_id"] in self.quests.core.servers]

    def set(self, reward_id: int, state: str, answer: str | None = None) -> None:
        self.quests.db.execute(
            "UPDATE quest_rewards SET state = ?, answer = ?, given_at = ? WHERE id = ?",
            (state, answer, time.time() if state == "done" else None, reward_id),
        )

    async def give_waiting(self, ctx: ServerContext, member: str | None = None) -> None:
        """Items, Minecraft XP and coins owed on this server, to whichever
        linked account of each member is online (or the player, for a reward
        with no member). A reward from a roleplay feature waits while
        the feature is off; coins also wait while their scoreboard isn't
        ready. Event entries and double-reward hours need no command, so
        they're given even with the server stopped."""
        waiting = [
            r
            for r in self.of_server(ctx.server_id, ("waiting",))
            if member in (None, r["discord_id"])
        ]
        for reward in waiting:
            if reward["kind"] in roleplay_extras.GRANTED:
                roleplay_extras.grant(ctx, reward)
        if ctx.server.state.value != "ONLINE":
            return
        actions = self._actions(ctx)
        # None: money is the built-in coins, asked once, at the first coin reward
        coins_ready = None if economy.source(ctx) is None else True
        for reward in waiting:
            action = actions.get(reward["kind"])
            if action is None:
                continue
            value = json.loads(reward["value"])
            if reward["kind"] == "spell" and value["item"] not in skillsmagic.spell_items(ctx):
                continue  # another magic mod's item: waits for it to be back
            name = self._online_name(ctx, reward)
            if name is None:
                continue
            if reward["kind"] == "money":
                if coins_ready is None:
                    coins_ready = await self.quests.coins.ready(ctx)
                if not coins_ready:
                    continue
            await self._give(ctx, reward, name, value, action)

    @staticmethod
    def _actions(ctx: ServerContext) -> dict[str, Action]:
        """Reward kind -> the command that gives it, for what this server can
        give now."""
        actions = {
            **(BEDROCK_REWARDS if ctx.config.server_type.dialect == "bedrock" else JAVA_REWARDS),
            **joblevels.rewards(ctx),
            **landclaims.rewards(ctx),
            **skillsmagic.rewards(ctx),
        }
        economy_mod = economy.source(ctx)
        if economy_mod is not None and "money" in actions:
            actions["money"] = economy_mod.pay
        working = {k for f in roleplay.working(ctx) for k in f.rewards}
        return {
            kind: action
            for kind, action in actions.items()
            if kind in working or not roleplay.reward_feature(kind)
        }

    def _online_name(self, ctx: ServerContext, reward: dict[str, Any]) -> str | None:
        if reward["discord_id"] is None:
            accounts = [self.quests.player(ctx, reward["uuid"] or "")]
        else:
            accounts = list(self.quests.accounts(reward["discord_id"], ctx.server_id))
        return next((a["username"] for a in accounts if a and a["online"]), None)

    async def _give(
        self,
        ctx: ServerContext,
        reward: dict[str, Any],
        name: str,
        value: dict[str, Any],
        action: Action,
    ) -> None:
        """One reward to a player who is online. "waiting" -> "sending"
        happens in one UPDATE, so a reward is never sent twice."""
        if not self.quests.db.execute(
            "UPDATE quest_rewards SET state = 'sending' WHERE id = ? AND state = 'waiting'",
            (reward["id"],),
        ).rowcount:
            return
        if (
            reward["kind"] == "title"
            and ctx.config.server_type.dialect != "bedrock"
            and not await self.quests.extras.title_ready(ctx, value)
        ):
            self.set(reward["id"], "waiting")
            return
        command = action.command.format(name=name, **value)
        try:
            pending = await ctx.player_actions.send_built(reward["kind"], name, command, action)
        except PlayerActionError as exc:  # the server stopped: wait for the next join
            self.set(reward["id"], "waiting", str(exc))
            return
        except CommandError as exc:  # the values aren't a command: never retried
            self.set(reward["id"], "failed", str(exc))
            return
        state = await self.quests.answer(pending, rules.WAIT)
        said = pending.message or ""
        if state == DONE:
            self.set(reward["id"], "done", pending.message)
        elif state != FAILED:
            # No answer: maybe given, maybe not. Never sent again, and
            # never called given.
            self.set(reward["id"], "sent", None)
        elif "No player" in said or economy.NOT_FOUND in said:
            self.set(reward["id"], "waiting")  # left just then
        elif "Unknown team" in said:
            # The team was removed in game: made again next time.
            self.quests.extras.forget(ctx.server_id, value.get("team"))
            self.set(reward["id"], "waiting")
        elif "Unknown scoreboard objective" in said:
            # The scoreboard was removed in game: made again next time.
            self.quests.coins.forget(ctx.server_id)
            self.set(reward["id"], "waiting")
        else:
            self.set(reward["id"], "failed", pending.message)
