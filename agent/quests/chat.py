"""Quests from inside the game: !quests and the other chat commands, /quests
from the Companion mod, and the menu Bedrock players get.
"""

from __future__ import annotations

import base64
import json
import time
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..minecraft.commands import CommandError
from ..minecraft.playeractions import PlayerActionError
from . import economy, playerguide, roleplay, rules
from .rules import (
    CHAT_COMMANDS,
    CHAT_SAY,
    CHECKED,
    FORM,
    FORM_MOST,
    GAME_PLAYER,
    MENU_PARTS,
    MENU_WORDS,
    ROLEPLAY_COMMANDS,
    SLASH_SAY,
    QuestError,
    _cut,
)

if TYPE_CHECKING:
    from ..core import ServerContext
    from .book import Quests


class Chat:
    """Answers what players type in the game, only to the player who typed it."""

    def __init__(self, quests: Quests) -> None:
        self.quests = quests
        # (server, uuid, menu page or "") -> when that player last asked
        self._heard: dict[tuple[str, str, str], float] = {}

    async def heard(self, ctx: ServerContext, name: str, text: str) -> None:
        """Said in the game's chat: "!quests" or "!claim <number>". Only an
        online player's own line counts (the name is the one the server
        printed), and the answer goes only to them."""
        words = text.split()
        if not words or words[0].lower() not in CHAT_COMMANDS:
            return
        player = self.quests.db.query_one(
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
        player = self.quests.db.query_one(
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
                lines = await self.quests.coins.heard(ctx, player, words)
            elif words[0].lower() in ROLEPLAY_COMMANDS:
                lines = await self.quests.characters.heard(ctx, player, words)
            elif words[0].lower() == "!quests":
                lines = self.quest_list(ctx, player["uuid"], say)
            elif words[0].lower() == "!claim":
                number = words[1] if len(words) > 1 else ""
                lines = [await self.claim(ctx, player, number, say)]
            elif words[0].lower() == "!suggest":
                lines = [await self.suggest(ctx, player, " ".join(words[1:]), say)]
            elif words[0].lower() == "!guide":
                lines = [await playerguide.give(ctx, str(player["uuid"]), player["username"])]
            elif words[0].lower() == "!top":
                lines = await self.quests.boards.heard(ctx, player, words, say["top"])
            else:
                lines = [f"{say['list']} lists the quests here. {say['claim']} 1 claims quest 1."]
                if self.quests.ideas_on(ctx.server_id):
                    lines.append(f"{say['suggest']} and your idea sends a quest idea.")
                if playerguide.is_on(ctx):
                    lines.append(f"{say['guide']} gives you the player guide.")
                lines.append(f"{say['top']} shows the leaderboards.")
        except (QuestError, playerguide.GuideError, PlayerActionError, CommandError) as exc:
            lines = [str(exc)]
        for line in lines:
            await self.quests.whisper(ctx, player["username"], line)

    def quest_list(
        self, ctx: ServerContext, uuid: str, say: dict[str, str] = CHAT_SAY
    ) -> list[str]:
        quests = self.quests.active(ctx.server_id)
        if not quests:
            return [f"There are no quests on {ctx.name} right now."]
        lines = [
            f"Quests on {ctx.name}. Say {say['claim']} and a number to join one or say it's done:"
        ]
        lines += [self._quest_line(ctx, quest, uuid) for quest in quests]
        return lines

    def _quest_line(self, ctx: ServerContext, quest: dict[str, Any], uuid: str) -> str:
        """One quest and how far this player is with it."""
        row = self.quests.db.query_one(
            "SELECT * FROM quest_progress WHERE quest_id = ? AND uuid = ? "
            "ORDER BY period = ? DESC LIMIT 1",
            (quest["id"], uuid, rules.period_of(quest["repeat"])),
        )
        current = row is not None and row["period"] == rules.period_of(quest["repeat"])
        if roleplay.paused(ctx, quest):
            where = "paused"
        elif quest["shared"]:
            total = self.quests.progress.total(quest, rules.period_of(quest["repeat"]))
            where = (
                "reached" if total >= quest["count"] else f"together {total} of {quest['count']}"
            )
        elif row is None and self.quests.locked(quest, [uuid]):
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
            quests = self.quests.active(ctx.server_id)
            text = (
                "Pick a quest to join it or say it's done."
                if quests
                else f"There are no quests on {ctx.name} right now."
            )
            buttons = [  # MAX_ACTIVE quests and three more fit in a menu
                {"text": self._quest_line(ctx, quest, uuid), "words": f"claim {quest['id']}"}
                for quest in quests
            ]
            if self.quests.ideas_on(ctx.server_id):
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

    async def claim(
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
        quest = next((q for q in self.quests.active(ctx.server_id) if str(q["id"]) == number), None)
        if quest is None:
            return f"There's no quest {number} going on here. {say['list']} lists them."
        note = roleplay.paused(ctx, quest)
        if note:
            return note
        uuid, name = str(player["uuid"]), player["username"]
        period = rules.period_of(quest["repeat"])
        joined = self.quests.db.query_one(
            "SELECT 1 FROM quest_progress WHERE quest_id = ? AND uuid = ?", (quest["id"], uuid)
        )
        why = None if joined else self.quests.locked(quest, [uuid])
        if why:
            return why
        link = self.quests.db.query_one(
            "SELECT discord_id FROM discord_links WHERE uuid = ? ORDER BY linked_at LIMIT 1",
            (uuid,),
        )
        member = link["discord_id"] if link else None
        async with self.quests.progress.lock:
            row = await self.quests.progress.row(quest, ctx, uuid, period, member)
        if not joined:
            item = (quest["goal"] or "").removeprefix("minecraft:")
            how = {
                "items": f"Say {say['claim']} {quest['id']} again with the {quest['count']} {item} "
                "on you.",
                "approval": f"Say {say['claim']} {quest['id']} again when you've done it.",
            }.get(quest["kind"], f"It counts by itself: {say['list']} shows how far you are.")
            return f"You joined quest {quest['id']}: {quest['title']}. {how}"
        if row["finished_at"]:
            return f"You've finished quest {quest['id']} already{self.quests.claims.again(quest)}."
        if quest["kind"] in CHECKED:
            return (
                f"Quest {quest['id']} counts by itself when Minecraft saves your progress. "
                f"You're at {row['progress']} of {quest['count']}."
            )
        if quest["kind"] == "items":
            return await self.quests.claims.count_items(quest, ctx, [player], period)
        await self.quests.claims.send(ctx, quest, member, name, uuid, period)
        return f"Sent. The owner or a moderator of {ctx.name} will look at it."

    async def suggest(
        self, ctx: ServerContext, player: dict[str, Any], title: str, say: dict[str, str]
    ) -> str:
        """!suggest: the idea goes in the same list as /quest suggest on
        Discord. A linked player counts as their Discord member."""
        if not title and self.quests.ideas_on(ctx.server_id):
            return f"Say {say['suggest']} and your quest idea, like {say['suggest']} Build a lighthouse."
        uuid, name = str(player["uuid"]), player["username"]
        link = self.quests.db.query_one(
            "SELECT discord_id FROM discord_links WHERE uuid = ? ORDER BY linked_at LIMIT 1",
            (uuid,),
        )
        member = link["discord_id"] if link else GAME_PLAYER + uuid
        self.quests.suggest(ctx, member, name, title, "", None)
        await ctx.bus.publish(
            Event(
                type="quest_suggested",
                message=f"{name} suggested a quest in the game",
                data={"discord_name": name, "title": title},
            )
        )
        return f"Thanks! The owner and moderators of {ctx.name} will see your idea."
