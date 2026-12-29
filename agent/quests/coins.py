"""Coins: the built-in money of the Money roleplay feature. They live on a
scoreboard objective in the world (``cb_coins``), so Vanilla and Bedrock
servers get money with no install. Players see them under the owner's word
for them ("Coins", "Gold") in the player list.

Quests pay coins through the money reward template (agent/quests/rules.py). Two
defaults keep coins worth something from the first day:

- the daily cap: a player gets at most this many coins a day from rewards,
  however many quests they finish;
- the coin shop: on Java servers "!shop" tells a player their coins and a
  short list of items, and "!buy <number>" spends coins on one. Bedrock
  servers print no chat to their console, so there the shop can't hear
  anyone.

Every command here is a fixed template filled with checked values and sent
through the player actions' validation, the same as quest rewards.
"""

from __future__ import annotations

import datetime
import json
import re
import time
from typing import TYPE_CHECKING, Any

from ..minecraft.commands import CommandError
from ..minecraft.playeractions import (
    DONE,
    FAILED,
    UNCHANGED,
    Action,
    PendingAction,
    PlayerActionError,
)
from . import roleplay

if TYPE_CHECKING:
    from ..core import ServerContext
    from ..database.db import Database
    from .book import Quests

OBJECTIVE = "cb_coins"
MAX_REWARD = 10_000  # coins one reward can pay
MAX_DAILY_CAP = 100_000
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z ]{0,15}$")
DEFAULTS = {"name": "Coins", "daily_cap": 500, "shop": True, "shown": None}
# The coin shop: (item, how many, price in coins). Useful, but nothing that
# makes a player rich or strong in one go.
SHOP = (
    ("minecraft:bread", 8, 10),
    ("minecraft:torch", 16, 10),
    ("minecraft:experience_bottle", 8, 40),
    ("minecraft:saddle", 1, 60),
    ("minecraft:name_tag", 1, 80),
    ("minecraft:golden_apple", 1, 100),
)

# Java's answers, as vanilla 1.13 and newer (and Paper, Fabric, Forge) print them.
JAVA = {
    "make": Action(
        f"scoreboard objectives add {OBJECTIVE} dummy {{words}}",
        done=(r"Created new objective \[",),
        unchanged=(r"An objective already exists by that name",),
    ),
    "rename": Action(
        f"scoreboard objectives modify {OBJECTIVE} displayname {{words}}",
        done=(r"Changed the display name of \[",),
    ),
    "show": Action(
        f"scoreboard objectives setdisplay list {OBJECTIVE}",
        done=(r"Set display slot list to show objective \[",),
        unchanged=(r"Nothing changed\. That display slot is already showing",),
    ),
    "balance": Action(
        f"scoreboard players get {{name}} {OBJECTIVE}",
        done=(r"{name} has (-?\d+) \[",),
        unchanged=(r"Can't get value of .+ for {name}\b",),
        failed=(r"Unknown scoreboard objective",),
    ),
    "take": Action(
        f"scoreboard players remove {{name}} {OBJECTIVE} {{price}}",
        done=(r"Removed \d+ from \[.+\] for {name}\b",),
        failed=(r"Unknown scoreboard objective",),
    ),
    "refund": Action(
        f"scoreboard players add {{name}} {OBJECTIVE} {{price}}",
        done=(r"Added \d+ to \[.+\] for {name}\b",),
    ),
}
# Bedrock Dedicated Server: no answers checked, so nothing here waits on one.
# Bedrock has no "modify displayname": the name is set once, when made.
BEDROCK = {
    "make": Action(f"scoreboard objectives add {OBJECTIVE} dummy {{words}}", done=()),
    "show": Action(f"scoreboard objectives setdisplay list {OBJECTIVE}", done=()),
}


class CoinsError(ValueError):
    """Written for people: shown in the apps as it is."""


# -- settings ------------------------------------------------------------------------
def settings(db: Database, server_id: str) -> dict[str, Any]:
    row = db.query_one("SELECT * FROM money_settings WHERE server_id = ?", (server_id,))
    if row is None:
        return dict(DEFAULTS)
    return {
        "name": row["name"],
        "daily_cap": row["daily_cap"],
        "shop": bool(row["shop"]),
        "shown": row["shown"],
    }


def is_bedrock(ctx: ServerContext) -> bool:
    return ctx.config.server_type.dialect == "bedrock"


def rename_locked(ctx: ServerContext, now: dict[str, Any]) -> str | None:
    """Why the coins can't get a new name here, or None."""
    if is_bedrock(ctx) and now["shown"]:
        return (
            f"Bedrock can't rename a scoreboard once it's made, so on {ctx.name} they stay "
            f"{now['shown']}."
        )
    return None


def shop_reason(ctx: ServerContext) -> str | None:
    if is_bedrock(ctx):
        return (
            "Bedrock servers don't show their chat to Command Block, so the coin shop is Java only."
        )
    return None


def page(ctx: ServerContext) -> dict[str, Any]:
    """The Money settings as the Roleplay and Quests page shows them."""
    now = settings(ctx.db.db, ctx.server_id)
    return {
        "name": now["name"],
        "daily_cap": now["daily_cap"],
        "shop": now["shop"],
        "shop_items": [{"item": i, "count": c, "price": p} for i, c, p in SHOP],
        "max_reward": MAX_REWARD,
        "max_cap": MAX_DAILY_CAP,
        "rename_locked": rename_locked(ctx, now),
        "shop_reason": shop_reason(ctx),
    }


def change(ctx: ServerContext, wanted: dict[str, Any], by: str) -> dict[str, Any]:
    """New Money settings; a value left out (None) stays as it is."""
    now = settings(ctx.db.db, ctx.server_id)
    if wanted.get("name") is not None:
        name = " ".join(str(wanted["name"]).split())
        if not NAME_RE.match(name):
            raise CoinsError("Name the coins with letters and spaces only, up to 16, like Gold.")
        if name != now["name"] and rename_locked(ctx, now):
            raise CoinsError(rename_locked(ctx, now))
        now["name"] = name
    if wanted.get("daily_cap") is not None:
        cap = wanted["daily_cap"]
        if not isinstance(cap, int) or not 1 <= cap <= MAX_DAILY_CAP:
            raise CoinsError(f"The daily cap goes from 1 to {MAX_DAILY_CAP:,}.")
        now["daily_cap"] = cap
    if wanted.get("shop") is not None:
        now["shop"] = bool(wanted["shop"])
    ctx.db.db.execute(
        "INSERT INTO money_settings (server_id, name, daily_cap, shop, shown, changed_at, "
        "changed_by) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(server_id) DO UPDATE SET "
        "name = excluded.name, daily_cap = excluded.daily_cap, shop = excluded.shop, "
        "changed_at = excluded.changed_at, changed_by = excluded.changed_by",
        (
            ctx.server_id,
            now["name"],
            now["daily_cap"],
            int(now["shop"]),
            now["shown"],
            time.time(),
            by,
        ),
    )
    return now


def working(ctx: ServerContext) -> bool:
    return any(f.key == "money" for f in roleplay.working(ctx))


# -- the daily cap ----------------------------------------------------------------------
def left_today(db: Database, server_id: str, uuid: str, cap: int) -> int:
    """Coins this player can still get from rewards today (PC clock)."""
    midnight = datetime.datetime.combine(datetime.date.today(), datetime.time()).timestamp()
    row = db.query_one(
        "SELECT COALESCE(SUM(json_extract(value, '$.amount')), 0) AS got FROM quest_rewards "
        "WHERE server_id = ? AND uuid = ? AND kind = 'money' AND created_at >= ?",
        (server_id, uuid, midnight),
    )
    assert row is not None  # COALESCE always answers
    return max(0, cap - int(row["got"]))


def capped(
    ctx: ServerContext, uuid: str, reward: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    """The money reward cut down to what's left of today's cap, with what to
    tell the player when it was cut (None: paid in full)."""
    now = settings(ctx.db.db, ctx.server_id)
    left = left_today(ctx.db.db, ctx.server_id, uuid, now["daily_cap"])
    if reward["amount"] <= left:
        return reward, None
    if not left:
        return None, (
            f"You've had the most {now['name']} one player can get in a day "
            f"({now['daily_cap']:,}). Come back tomorrow."
        )
    return {**reward, "amount": left}, (
        f"You got {left:,} {now['name']}: that's the most one player can get in a day."
    )


# -- the objective and the shop ---------------------------------------------------------
class Coins:
    def __init__(self, quests: Quests):
        self.quests = quests
        self.db = quests.db
        # server_id -> the name the objective was checked with since it started
        self._ready: dict[str, str] = {}
        # (server_id, player) buying now: a second !buy waits for the first,
        # so the balance can't be spent twice
        self._buying: set[tuple[str, str]] = set()

    def forget(self, server_id: str) -> None:
        """Check the objective again before the next payment (a new start,
        or the server said it isn't there)."""
        self._ready.pop(server_id, None)

    async def _send(
        self, ctx: ServerContext, kind: str, action: Action, **values: Any
    ) -> tuple[PendingAction, str]:
        name = values.get("name", "")
        command = action.command.format(**values)
        pending = await ctx.player_actions.send_built(f"coins_{kind}", name, command, action)
        return pending, await self.quests.answer(pending, 20.0)

    async def ready(self, ctx: ServerContext) -> bool:
        """Money is on here and the objective is made, under today's name.
        False: payments wait (Money is off, or the server didn't answer)."""
        if not working(ctx):
            return False
        now = settings(self.db, ctx.server_id)
        if self._ready.get(ctx.server_id) == now["name"]:
            return True
        # A JSON string: a text component on Java, a quoted name on Bedrock.
        words = json.dumps(now["name"])
        try:
            if is_bedrock(ctx):
                # Making it again does nothing on Bedrock; only the first
                # time shows it in the player list.
                await self._send(ctx, "make", BEDROCK["make"], words=words)
                if not now["shown"]:
                    await self._send(ctx, "show", BEDROCK["show"])
            else:
                _, made = await self._send(ctx, "make", JAVA["make"], words=words)
                if made == DONE:
                    await self._send(ctx, "show", JAVA["show"])
                elif made == UNCHANGED and now["shown"] != now["name"]:
                    _, renamed = await self._send(ctx, "rename", JAVA["rename"], words=words)
                    if renamed != DONE:
                        return False
                elif made != UNCHANGED:
                    return False
        except (PlayerActionError, CommandError):
            return False
        self.db.execute(
            "INSERT INTO money_settings (server_id, name, daily_cap, shop, shown) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id) DO UPDATE SET shown = excluded.shown",
            (ctx.server_id, now["name"], now["daily_cap"], int(now["shop"]), now["name"]),
        )
        self._ready[ctx.server_id] = now["name"]
        return True

    def shop_lines(self, ctx: ServerContext, balance: int | None) -> list[str]:
        name = settings(self.db, ctx.server_id)["name"]
        have = f"You have {balance:,} {name}." if balance else f"You have no {name} yet."
        lines = [f"{have} Say !buy and a number to buy:"]
        for number, (item, count, price) in enumerate(SHOP, 1):
            lines.append(f"{number}. {count} {item.removeprefix('minecraft:')}: {price} {name}")
        return lines

    async def balance(self, ctx: ServerContext, player: str) -> int | None:
        """The player's coins as the server says, 0 for none yet, None when
        the server didn't answer."""
        pending, state = await self._send(ctx, "balance", JAVA["balance"], name=player)
        if state == UNCHANGED:
            return 0
        found = re.search(r"has (-?\d+) \[", pending.message or "") if state == DONE else None
        return int(found.group(1)) if found else None

    async def heard(
        self, ctx: ServerContext, player: dict[str, Any], words: list[str]
    ) -> list[str]:
        """!shop and !buy <number>, from a player's own chat line (Java).
        The quests' chat handling already allows one command per player
        every two seconds."""
        if not working(ctx) or not settings(self.db, ctx.server_id)["shop"]:
            return ["There's no coin shop on this server."]
        if not await self.ready(ctx):
            return ["The coin shop isn't ready yet. Try again in a moment."]
        name = player["username"]
        if words[0].lower() == "!shop":
            balance = await self.balance(ctx, name)
            if balance is None:
                return ["The server didn't answer. Try again in a moment."]
            return self.shop_lines(ctx, balance)
        number = words[1] if len(words) > 1 else ""
        if not number.isdigit() or not 1 <= int(number) <= len(SHOP):
            return ["Say !buy and a number from the list, like !buy 1. !shop shows the list."]
        key = (ctx.server_id, name)
        if key in self._buying:
            return ["Your last buy isn't finished yet. Try again in a moment."]
        self._buying.add(key)
        try:
            return [await self._buy(ctx, name, *SHOP[int(number) - 1])]
        finally:
            self._buying.discard(key)

    async def _buy(self, ctx: ServerContext, name: str, item: str, count: int, price: int) -> str:
        from .rules import JAVA_REWARDS

        coins = settings(self.db, ctx.server_id)["name"]
        balance = await self.balance(ctx, name)
        if balance is None:
            return "The server didn't answer. Try again in a moment."
        if balance < price:
            return f"That costs {price} {coins} and you have {balance:,}."
        _, took = await self._send(ctx, "take", JAVA["take"], name=name, price=price)
        if took != DONE:
            if took == FAILED:
                self.forget(ctx.server_id)
            return "The server didn't take the coins, so nothing was bought."
        give = JAVA_REWARDS["item"]
        _, gave = await self._send(ctx, "give", give, name=name, item=item, count=count)
        if gave == DONE:
            return f"You bought {count} {item.removeprefix('minecraft:')} for {price} {coins}."
        if gave == FAILED:
            await self._send(ctx, "refund", JAVA["refund"], name=name, price=price)
            return f"The item couldn't be given, so your {price} {coins} went back."
        # No answer: maybe given, maybe not. Never given twice or refunded.
        return "The server didn't answer. Check your inventory before buying again."
