"""Where the money of Roleplay and Quests is kept: the built-in coins
(agent/coins.py), or an economy plugin that Command Block can both pay
into and read back.

Only EssentialsX is on that list. It answers ``eco give`` and ``balance``
in the console, so every payment is checked against the plugin's own
answer. Other plugins and mods (Vault and its friends) pay into it too
once VaultUnlocked is added. Lightman's Currency, the mods' economy, has
no console command that reads a balance, so Command Block couldn't check
a payment there and it isn't offered.

Picking EssentialsX moves the coins players already have:

1. a "Before moving coins" backup of the world (the coins' scoreboard)
   and EssentialsX's folder, so restoring it puts everything back;
2. from then on every money reward pays into EssentialsX;
3. for each player Command Block knows: read their coins, read their
   EssentialsX balance, ``eco give`` the coins, read the balance again and
   only when it grew by exactly that much take the coins off the
   scoreboard.

A player EssentialsX doesn't know yet (never joined since it was added) is
moved when they next join. A payment that can't be checked is never sent
again: the player is listed to check by hand.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from . import coins
from .minecraft.commands import CommandError
from .minecraft.playeractions import DONE, FAILED, Action, PlayerActionError
from .minecraft.properties import world_folders
from .safechange import SafeChange, SafeChangeError, run_safe_change

if TYPE_CHECKING:
    from .core import ServerContext
    from .jobs import JobHandle

SOURCE = "money_source"  # the economy key, or None for the built-in coins
MOVE = "money_move"  # {"moved_at", "left": {name: coins}, "check": [names]}
BACKUP_NAME = "moving-coins"
TITLE = "Moving coins"


class EconomyError(ValueError):
    """Written for people: shown in the apps as it is."""


@dataclass(frozen=True)
class Economy:
    key: str
    name: str
    sentence: str
    content: str  # what the server adds on: "plugins" or "mods"
    ids: frozenset[str]  # the id its jar gives itself
    folder: str  # its data folder, backed up before coins move in
    pay: Action
    read: Action


# EssentialsX's English answers (messages.properties): addedToOthersAccount,
# balanceOther and playerNotFound. A nickname shows with a "~" in front.
ESSENTIALSX = Economy(
    key="essentialsx",
    name="EssentialsX",
    sentence="Money rewards pay into EssentialsX, so /balance, /pay and shop plugins use them.",
    content="plugins",
    ids=frozenset({"essentials", "essentialsx"}),
    folder="plugins/Essentials",
    pay=Action(
        "eco give {name} {amount}",
        done=(r"\S+ added to ~?{name} account\. New balance: (\S+)",),
        failed=(r"Player not found",),
    ),
    read=Action(
        "balance {name}",
        done=(r"Balance of ~?{name}: (\S+)",),
        failed=(r"Player not found",),
    ),
)
ECONOMIES = {e.key: e for e in (ESSENTIALSX,)}
NOT_FOUND = "Player not found"


def source(ctx: ServerContext) -> Economy | None:
    """The economy the money is in here, or None for the built-in coins."""
    return ECONOMIES.get(ctx.db.get_setting(SOURCE) or "")


def _move(ctx: ServerContext) -> dict[str, Any]:
    return ctx.db.get_setting(MOVE) or {"moved_at": None, "left": {}, "check": []}


def _installed(ctx: ServerContext, economy: Economy) -> bool:
    return any(m.enabled and m.mod_id.lower() in economy.ids for m in ctx.mods.scan())


def why_not(ctx: ServerContext, economy: Economy) -> str | None:
    """Why the money can't go into ``economy`` here, or None."""
    if ctx.config.server_type.content != economy.content:
        return f"{economy.name} runs on servers that add plugins, like Paper."
    if not _installed(ctx, economy):
        return (
            f"Add {economy.name} in the Mods tab first (and VaultUnlocked, so other plugins can "
            "pay into it too)."
        )
    return None


def page(ctx: ServerContext) -> dict[str, Any]:
    """Where the money is kept, as the Roleplay and Quests page shows it."""
    now = source(ctx)
    move = _move(ctx)
    return {
        "source": now.key if now else "coins",
        "sources": [
            {
                "key": e.key,
                "name": e.name,
                "sentence": e.sentence,
                "reason": None if now is e else why_not(ctx, e),
            }
            for e in ECONOMIES.values()
            if ctx.config.server_type.content == e.content
        ],
        "left": sorted(move["left"]) if now else [],
        "check": list(move["check"]) if now else [],
    }


# -- the plugin's answers -----------------------------------------------------------
def amount_of(text: str) -> Decimal | None:
    """A balance as EssentialsX prints it ("$1,234.50") as a number."""
    try:
        return Decimal(re.sub(r"[^\d.\-]", "", text))
    except InvalidOperation:
        return None


async def _send(ctx: ServerContext, kind: str, action: Action, **values: Any):
    name = values.get("name", "")
    pending = await ctx.player_actions.send_built(
        f"money_{kind}", name, action.command.format(**values), action
    )
    return pending, await ctx.core.quests.answer(pending, 20.0)


async def balance(ctx: ServerContext, economy: Economy, name: str) -> Decimal | str | None:
    """The player's balance in ``economy``; NOT_FOUND when it doesn't know
    them yet; None when there was no answer it could read."""
    pending, state = await _send(ctx, "balance", economy.read, name=name)
    if state == FAILED:
        return NOT_FOUND
    found = re.search(r": (\S+)\s*$", pending.message or "") if state == DONE else None
    return amount_of(found.group(1)) if found else None


async def move_one(ctx: ServerContext, economy: Economy, name: str, amount: int) -> str:
    """Move ``amount`` coins of ``name`` into ``economy``: "moved", "left"
    (nothing changed, try again later) or "check" (paid, but not checked)."""
    before = await balance(ctx, economy, name)
    if not isinstance(before, Decimal):
        return "left"
    _, gave = await _send(ctx, "pay", economy.pay, name=name, amount=amount)
    if gave == FAILED:
        return "left"
    if gave != DONE:
        return "check"
    after = await balance(ctx, economy, name)
    if after != before + amount:
        return "check"
    _, took = await _send(ctx, "take", coins.JAVA["take"], name=name, price=amount)
    return "moved" if took == DONE else "check"


async def _move_players(ctx: ServerContext, economy: Economy, names: list[str]) -> dict[str, Any]:
    """Each player's coins, moved one by one. Saved after every player so
    nothing is moved twice if the agent stops part way."""
    move = _move(ctx)
    for name in names:
        held = await ctx.core.quests.coins.balance(ctx, name)
        if held is None:
            move["left"][name] = None
        elif held <= 0:
            move["left"].pop(name, None)
        else:
            outcome = await move_one(ctx, economy, name, held)
            if outcome == "left":
                move["left"][name] = held
            else:
                move["left"].pop(name, None)
            if outcome == "check" and name not in move["check"]:
                move["check"].append(name)
        ctx.db.set_setting(MOVE, move)
    return move


# -- picking where the money is kept --------------------------------------------------
async def pick(ctx: ServerContext, key: str, user: str) -> dict[str, Any]:
    """Keep the money in ``key`` from now on, moving every player's coins
    into it behind a "Before moving coins" backup. The apps always ask
    first, in every mode."""
    economy = ECONOMIES.get(key)
    if economy is None:
        raise EconomyError("Command Block can't keep the money in that.")
    if (now := source(ctx)) is not None:
        raise EconomyError(
            f"The money is in {now.name} already. Restore the "
            "Before moving coins backup to have built-in coins again."
        )
    if (reason := why_not(ctx, economy)) is not None:
        raise EconomyError(reason)
    if ctx.server.state.value != "ONLINE":
        raise EconomyError(f"Start {ctx.name} first: the coins are moved with its console.")
    names = [
        str(row["username"])
        for row in ctx.db.db.query(
            "SELECT DISTINCT username FROM players WHERE server_id = ? ORDER BY username",
            (ctx.server_id,),
        )
        if row["username"]
    ]
    directory = ctx.config.server_dir
    folders = sorted(world_folders(directory, ctx.config.server_type))

    async def change(job: JobHandle | None) -> dict[str, Any]:
        # The money is in the plugin from the first moment, so no reward
        # lands on the scoreboard while the coins move.
        ctx.db.set_setting(SOURCE, economy.key)
        ctx.db.set_setting(MOVE, {"moved_at": time.time(), "left": {}, "check": []})
        try:
            return {"move": await _move_players(ctx, economy, names)}
        except (PlayerActionError, CommandError) as exc:
            # The server stopped part way: whoever is left moves on joining.
            move = _move(ctx)
            for name in names:
                if name not in move["check"]:
                    move["left"].setdefault(name, None)
            ctx.db.set_setting(MOVE, move)
            raise EconomyError(f"{exc} The rest move when each player joins.") from exc

    plan = SafeChange(
        title=TITLE,
        change=change,
        stop_server=False,
        backup_name=BACKUP_NAME,
        backup_includes=[*folders, economy.folder],
        # Nothing is taken off the scoreboard before the plugin has it, so
        # a failure part way loses nothing: the backup stays for Restore.
        undo_on_change_error=False,
    )

    async def run(job: JobHandle | None) -> dict[str, Any]:
        return await run_safe_change(ctx.server, ctx.backups, plan, job=job, user=user)

    try:
        _, outcome = await ctx.core.jobs.run(
            "money_move",
            f"{TITLE} on {ctx.name}",
            run,
            server_id=ctx.server_id,
            risky=True,
            user=user,
        )
    except SafeChangeError as exc:
        raise EconomyError(str(exc)) from exc
    move = outcome["move"]
    return {
        "moved": len(names) - len(move["left"]) - len(move["check"]),
        "left": sorted(move["left"]),
        "check": list(move["check"]),
        "backup": outcome["safety_backup"]["name"] if outcome.get("safety_backup") else None,
    }


async def joined(ctx: ServerContext, name: str) -> None:
    """A player whose coins didn't move yet: moved now they're here."""
    economy = source(ctx)
    if economy is None or name not in _move(ctx)["left"]:
        return
    try:
        await _move_players(ctx, economy, [name])
    except (PlayerActionError, CommandError):
        return  # the server stopped: next time they join


def restored(ctx: ServerContext, backup: str | None) -> None:
    """A backup from before the coins moved is back: the coins are on the
    scoreboard again, so the money is the built-in coins again."""
    moved_at = _move(ctx)["moved_at"]
    if source(ctx) is None or moved_at is None or not backup:
        return
    row = ctx.db.db.query_one(
        "SELECT created_at FROM backups WHERE server_id = ? AND name = ?",
        (ctx.server_id, backup),
    )
    if row is not None and row["created_at"] <= moved_at:
        ctx.db.set_setting(SOURCE, None)
        ctx.db.set_setting(MOVE, None)
        ctx.core.quests.coins.forget(ctx.server_id)
