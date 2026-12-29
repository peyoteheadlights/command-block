"""Saying "I'm done": counting the items a player holds, or sending a claim the
owner or a moderator approves or refuses.
"""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..minecraft.playeractions import DONE, UNCHANGED
from . import rules
from .rules import (
    CHECKED,
    DETAILS_MAX,
    ITEM_CHECK,
    NO_ACCOUNT,
    SCREENSHOTS,
    QuestError,
    one_line,
)

if TYPE_CHECKING:
    from ..core import ServerContext
    from .book import Quests


class Claims:
    """The claims waiting for an answer, with their screenshots."""

    def __init__(self, quests: Quests) -> None:
        self.quests = quests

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
        quest = self.quests.get(ctx.server_id, quest_id)
        if quest["kind"] in CHECKED:
            raise QuestError(
                "This quest checks itself when Minecraft saves your progress (every few "
                "minutes, and when you leave). /quest progress shows how far you are."
            )
        uuids = self.quests.linked(member)
        why = self.quests.locked(quest, uuids)
        if why:
            raise QuestError(why)
        period = rules.period_of(quest["repeat"])
        async with self.quests.progress.lock:
            rows = [
                await self.quests.progress.row(quest, ctx, uuid, period, member) for uuid in uuids
            ]
        if any(row["finished_at"] for row in rows):
            raise QuestError(f"You've finished quest {quest['id']} already{self.again(quest)}.")
        if quest["kind"] == "items":
            online = [a for a in self.quests.accounts(member, ctx.server_id) if a["online"]]
            if not online or ctx.server.state.value != "ONLINE":
                raise QuestError(
                    f"Join {ctx.name} as one of your linked accounts, with the items on you, "
                    "then try again."
                )
            return await self.count_items(quest, ctx, online, period)
        note = one_line(note, DETAILS_MAX, "note")
        claim_id = await self.send(
            ctx, quest, member, member_name, uuids[0], period, note, channel_id
        )
        if screenshot:
            data, ext = screenshot
            folder = Path(self.quests.core.config.data_dir) / SCREENSHOTS
            name = f"{claim_id}.{ext}"  # our own number: never a name from Discord
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread((folder / name).write_bytes, data)
            self.quests.db.execute(
                "UPDATE quest_claims SET screenshot = ? WHERE id = ?", (name, claim_id)
            )
        return (
            f"Sent. The owner or a moderator of {ctx.name} will look at it; "
            "you'll hear here when they do."
        )

    async def send(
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
        made = self.quests.db.execute(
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
    def again(quest: dict[str, Any]) -> str:
        return {
            "once": "",
            "daily": "; it comes back tomorrow",
            "weekly": "; it comes back on Monday",
            "monthly": "; it comes back next month",
            "yearly": "; it comes back next year",
        }[quest["repeat"]]

    async def count_items(
        self, quest: dict[str, Any], ctx: ServerContext, online: list[dict], period: str
    ) -> str:
        """Ask the server how many of the item each of these online
        accounts holds (clear with a count of 0 takes nothing)."""
        best, holder = None, ""
        for account in online:
            name = account["username"]
            command = ITEM_CHECK.command.format(name=name, item=quest["goal"])
            pending = await ctx.player_actions.send_built("item_check", name, command, ITEM_CHECK)
            state = await self.quests.answer(pending, 5.0)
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
        self.quests.db.execute(
            "UPDATE quest_progress SET progress = ?, saved_at = ? WHERE quest_id = ? AND "
            "uuid = ? AND period = ? AND finished_at IS NULL",
            (min(best, quest["count"]), time.time(), quest["id"], holder, period),
        )
        item = quest["goal"].removeprefix("minecraft:")
        if best < quest["count"]:
            return f"You have {best} of the {quest['count']} {item} the quest asks for. Keep going!"
        await self.quests.rewards.finish(quest, ctx, holder, period)
        return f"You have {best} {item}: quest {quest['id']} done! Your items stay with you."

    def waiting(self, server_id: str) -> list[dict[str, Any]]:
        return self.quests.db.query(
            "SELECT c.*, q.title, q.details FROM quest_claims c JOIN quests q ON q.id = c.quest_id "
            "WHERE q.server_id = ? ORDER BY c.created_at",
            (server_id,),
        )

    def get(self, server_id: str, claim_id: Any) -> dict[str, Any]:
        found = next((c for c in self.waiting(server_id) if str(c["id"]) == str(claim_id)), None)
        if found is None:
            raise QuestError("That claim isn't there any more.")
        return found

    def screenshot(self, server_id: str, claim_id: Any) -> Path | None:
        claim = self.get(server_id, claim_id)
        if not claim["screenshot"]:
            return None
        path = Path(self.quests.core.config.data_dir) / SCREENSHOTS / claim["screenshot"]
        return path if path.is_file() else None

    async def answer(
        self, ctx: ServerContext, claim_id: Any, approve: bool, by: str
    ) -> dict[str, Any]:
        """Approve or Refuse. The claim is taken away first, so the app and
        a Discord button pressed at once can't both answer it."""
        claim = self.get(ctx.server_id, claim_id)
        if not self.drop(claim):
            raise QuestError("That claim isn't there any more.")
        quest = self.quests.db.query_one("SELECT * FROM quests WHERE id = ?", (claim["quest_id"],))
        if approve and quest is not None:
            uuid = claim["uuid"] or NO_ACCOUNT + claim["discord_id"]
            async with self.quests.progress.lock:
                await self.quests.progress.row(
                    quest, ctx, uuid, claim["period"], claim["discord_id"]
                )
            await self.quests.rewards.finish(quest, ctx, uuid, claim["period"])
        self.quests.tell(
            claim,
            f'well done: "{claim["title"]}" is approved!'
            if approve
            else f'your claim for "{claim["title"]}" wasn\'t approved this time.',
        )
        player = self.quests.player(ctx, claim["uuid"] or "")
        if not approve and player and player["online"]:
            self.quests.spawn(
                self.quests.whisper(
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

    def drop(self, claim: dict[str, Any]) -> bool:
        gone = self.quests.db.execute(
            "DELETE FROM quest_claims WHERE id = ?", (claim["id"],)
        ).rowcount
        if claim.get("screenshot"):
            path = Path(self.quests.core.config.data_dir) / SCREENSHOTS / claim["screenshot"]
            path.unlink(missing_ok=True)
        return bool(gone)
