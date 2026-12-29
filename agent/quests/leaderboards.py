"""Leaderboards and seasons: top 10 lists made from numbers Command Block
already keeps (quests done, coins earned, job and skill levels, bounties).
Players see them with "!top" in chat, on the sidebar, in the apps and on
Discord.

A season ends at the start of each month, or when the owner ends it. The
players at the top of each board get a season title (a normal title reward)
and the boards start again. Nothing a player owns is taken: a board counts
only what was done since its season started, by keeping each player's
numbers from the start of the season and taking them away.

"Show names on boards" is off on a Kids server: chat and Discord show the
numbers without names then, and there's no sidebar (it can only show names).
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..levels import TOP
from ..minecraft.commands import CommandError
from ..minecraft.playeractions import Action, PlayerActionError, check_name
from ..servertypes.versions import version_key
from . import joblevels, roleplay, roleplay_extras, skillsmagic

if TYPE_CHECKING:
    from ..core import ServerContext
    from ..database.db import Database
    from .book import Quests

log = logging.getLogger(__name__)

SEASONS = ("monthly", "manual")
DEFAULTS = {"names": True, "sidebar": "", "seasons": "manual"}
PAST = 5  # ended seasons the apps show
NO_ACCOUNT = "discord:"  # quest progress of a Discord member with no Minecraft account
# The sidebar: a scoreboard objective Command Block owns. Java and Bedrock
# use the same commands; Bedrock needs quotes around a gamertag.
OBJECTIVE = "cb_top"
SIDEBAR_FROM = "1.13"
SIDEBAR = {
    "make": Action(f"scoreboard objectives add {OBJECTIVE} dummy {{words}}", done=()),
    "show": Action(f"scoreboard objectives setdisplay sidebar {OBJECTIVE}", done=()),
    "remove": Action(f"scoreboard objectives remove {OBJECTIVE}", done=()),
}
SCORE = {
    "java": {
        "set": Action(f"scoreboard players set {{name}} {OBJECTIVE} {{value}}", done=()),
        "reset": Action(f"scoreboard players reset {{name}} {OBJECTIVE}", done=()),
    },
    "bedrock": {
        "set": Action(f'scoreboard players set "{{name}}" {OBJECTIVE} {{value}}', done=()),
        "reset": Action(f'scoreboard players reset "{{name}}" {OBJECTIVE}', done=()),
    },
}


class BoardError(ValueError):
    """Written for people: shown in the apps as it is."""


@dataclass(frozen=True)
class Board:
    key: str
    name: str
    title: str  # what the top players get when a season ends
    feature: str | None  # the roleplay feature it needs, None: always there


BOARDS: dict[str, Board] = {
    b.key: b
    for b in (
        Board("quests", "Quests done", "Quest Champion", None),
        Board("coins", "Coins earned", "Coin Champion", "money"),
        Board("jobs", "Job level", "Job Champion", "jobs"),
        Board("skills", "Skill level", "Skill Champion", "skills"),
        Board("bounties", "Bounties", "Bounty Champion", "bounties"),
    )
}


# -- settings ------------------------------------------------------------------------
def settings(db: Database, server_id: str) -> dict[str, Any]:
    row = db.query_one("SELECT * FROM board_settings WHERE server_id = ?", (server_id,))
    if row is None:
        return dict(DEFAULTS)
    return {"names": bool(row["names"]), "sidebar": row["sidebar"], "seasons": row["seasons"]}


def reason(ctx: ServerContext, board: Board) -> str | None:
    """Why the board is empty here, or None when it counts."""
    if board.feature is None:
        return None
    feature = roleplay.FEATURES[board.feature]
    if feature.key not in {f.key for f in roleplay.working(ctx)}:
        return f"Turn on {feature.name} in Roleplay features to fill this board."
    return None


def sidebar_reason(ctx: ServerContext) -> str | None:
    version = ctx.server.mc_version
    if ctx.config.server_type.dialect == "bedrock":
        return None
    if not version:
        return f"Start {ctx.name} once so Command Block can read its Minecraft version."
    if version_key(str(version)) < version_key(SIDEBAR_FROM):
        return "The sidebar needs Minecraft 1.13 or newer on Java servers."
    return None


def change(ctx: ServerContext, wanted: dict[str, Any], by: str) -> dict[str, Any]:
    """New board settings; a value left out (None) stays as it is. The
    sidebar shows names, so turning names off turns the sidebar off."""
    now = settings(ctx.db.db, ctx.server_id)
    if wanted.get("names") is not None:
        now["names"] = bool(wanted["names"])
    if wanted.get("seasons") is not None:
        if wanted["seasons"] not in SEASONS:
            raise BoardError("Seasons end monthly, or when you end them.")
        now["seasons"] = wanted["seasons"]
    sidebar = wanted.get("sidebar")
    if sidebar:
        board = BOARDS.get(sidebar)
        if board is None:
            raise BoardError("There's no board with that name.")
        if not now["names"]:
            raise BoardError("The sidebar shows names, so turn on Show names on boards first.")
        why = sidebar_reason(ctx) or reason(ctx, board)
        if why:
            raise BoardError(why)
    if sidebar is not None:
        now["sidebar"] = sidebar
    if not now["names"]:
        now["sidebar"] = ""
    ctx.db.db.execute(
        "INSERT INTO board_settings (server_id, names, sidebar, seasons, changed_at, changed_by) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(server_id) DO UPDATE SET names = excluded.names, "
        "sidebar = excluded.sidebar, seasons = excluded.seasons, "
        "changed_at = excluded.changed_at, changed_by = excluded.changed_by",
        (ctx.server_id, int(now["names"]), now["sidebar"], now["seasons"], time.time(), by),
    )
    return now


def season(db: Database, server_id: str) -> dict[str, Any]:
    """The season going on now. The first one starts with nothing kept, so it
    counts everything done before boards came."""
    row = db.query_one(
        "SELECT * FROM board_seasons WHERE server_id = ? AND ended_at IS NULL "
        "ORDER BY number DESC LIMIT 1",
        (server_id,),
    )
    if row is None:
        db.execute(
            "INSERT INTO board_seasons (server_id, number, started_at) VALUES (?, 1, ?)",
            (server_id, time.time()),
        )
        return season(db, server_id)
    return row


# -- reading the numbers -----------------------------------------------------------------
def _top_level(levels: dict[str, int] | None) -> int | None:
    return None if levels is None else max(levels.values(), default=0)


def read(ctx: ServerContext, board: Board) -> dict[str, int]:
    """Each player's number for the board since they started, by uuid. Job
    and skill levels come from files, so call it off the event loop."""
    db, sid = ctx.db.db, ctx.server_id
    if board.key == "quests":
        rows = db.query(
            "SELECT p.uuid, COUNT(*) AS n FROM quest_progress p JOIN quests q ON q.id = p.quest_id "
            "WHERE q.server_id = ? AND p.finished_at IS NOT NULL GROUP BY p.uuid",
            (sid,),
        )
    elif board.key == "coins":
        # Earned from quests: a payment that failed doesn't count, one that
        # waits for the player does (it's theirs either way).
        rows = db.query(
            "SELECT uuid, SUM(json_extract(value, '$.amount')) AS n FROM quest_rewards "
            "WHERE server_id = ? AND kind = 'money' AND state != 'failed' AND uuid IS NOT NULL "
            "GROUP BY uuid",
            (sid,),
        )
    elif board.key == "bounties":
        rows = db.query(
            "SELECT uuid, SUM(count) AS n FROM goal_counts WHERE server_id = ? AND kind = 'bounty' "
            "GROUP BY uuid",
            (sid,),
        )
    else:
        levels = joblevels.levels if board.key == "jobs" else skillsmagic.levels
        players = db.query(
            "SELECT DISTINCT uuid FROM players WHERE server_id = ? AND uuid IS NOT NULL", (sid,)
        )
        rows = []
        for player in players:
            level = _top_level(levels(ctx, player["uuid"]))
            if level is not None:  # can't be read now: left off, never guessed
                rows.append({"uuid": player["uuid"], "n": level})
    return {
        str(r["uuid"]): int(r["n"] or 0) for r in rows if not str(r["uuid"]).startswith(NO_ACCOUNT)
    }


def names(db: Database, server_id: str) -> dict[str, str]:
    """uuid -> the name the player last played with here."""
    rows = db.query(
        "SELECT uuid, username FROM players WHERE server_id = ? AND uuid IS NOT NULL "
        "ORDER BY last_seen",
        (server_id,),
    )
    return {r["uuid"]: r["username"] for r in rows}


def ranked(totals: dict[str, int], start: dict[str, int], known: dict[str, str]) -> list[dict]:
    """The season so far, best first: what each player did since the start.
    Players on the same number share a place."""
    gained = {u: n - int(start.get(u, 0)) for u, n in totals.items()}
    rows = sorted(
        ((n, u) for u, n in gained.items() if n > 0),
        key=lambda r: (-r[0], known.get(r[1], r[1]).lower()),
    )
    out: list[dict[str, Any]] = []
    for n, uuid in rows:
        place = out[-1]["place"] if out and out[-1]["value"] == n else len(out) + 1
        out.append({"place": place, "uuid": uuid, "player": known.get(uuid, uuid), "value": n})
    return out


class Boards:
    def __init__(self, quests: Quests):
        self.quests = quests
        self.db = quests.db
        # server -> (board, {name: value}) the sidebar shows since the agent started
        self._shown: dict[str, tuple[str, dict[str, int]]] = {}
        self._ending = asyncio.Lock()

    def forget(self, server_id: str) -> None:
        """Sent again in full at the next minute (the server started again)."""
        self._shown.pop(server_id, None)

    def here(self, ctx: ServerContext) -> list[Board]:
        return [b for b in BOARDS.values() if reason(ctx, b) is None]

    def standings(self, ctx: ServerContext, board: Board) -> list[dict[str, Any]]:
        start = json.loads(season(self.db, ctx.server_id)["start"]).get(board.key, {})
        return ranked(read(ctx, board), start, names(self.db, ctx.server_id))

    def page(self, ctx: ServerContext) -> dict[str, Any]:
        """The boards as the Roleplay and Quests page shows them. The apps
        are for the owner and moderators, so names are always shown there."""
        now = season(self.db, ctx.server_id)
        past = self.db.query(
            "SELECT number, started_at, ended_at, winners FROM board_seasons WHERE server_id = ? "
            "AND ended_at IS NOT NULL ORDER BY number DESC LIMIT ?",
            (ctx.server_id, PAST),
        )
        boards = []
        for board in BOARDS.values():
            why = reason(ctx, board)
            top = [] if why else self.standings(ctx, board)[:TOP]
            boards.append(
                {"key": board.key, "name": board.name, "title": board.title, "reason": why}
                | {"top": [{k: r[k] for k in ("place", "player", "value")} for r in top]}
            )
        return {
            **settings(self.db, ctx.server_id),
            "season": now["number"],
            "started_at": now["started_at"],
            "boards": boards,
            "sidebar_reason": sidebar_reason(ctx),
            "past": [{**p, "winners": json.loads(p["winners"])} for p in past],
        }

    async def tops(self, ctx: ServerContext, most: int = 3) -> list[tuple[str, list[str]]]:
        """The top few of each board for Discord, or nothing when names are
        off (a list of numbers alone says nothing there)."""
        if not settings(self.db, ctx.server_id)["names"]:
            return []
        out = []
        for board in self.here(ctx):
            rows = await asyncio.to_thread(self.standings, ctx, board)
            if rows:
                out.append((board.name, [f"{r['player']} {r['value']:,}" for r in rows[:most]]))
        return out

    # -- chat -----------------------------------------------------------------------------
    async def heard(
        self, ctx: ServerContext, player: dict[str, Any], words: list[str], top: str
    ) -> list[str]:
        """!top, or !top and a board's name. ``top`` is how the answer names
        the command (chat, or the Companion mod's /quests)."""
        here = self.here(ctx)
        wanted = words[1].lower() if len(words) > 1 else here[0].key
        board = next((b for b in here if b.key == wanted), None)
        if board is None:
            return [f"Say {top} and one of: {', '.join(b.key for b in here)}."]
        rows = await asyncio.to_thread(self.standings, ctx, board)
        number = season(self.db, ctx.server_id)["number"]
        shown = settings(self.db, ctx.server_id)["names"]
        lines = [f"Season {number}, {board.name}:"]
        lines += [
            f"{r['place']}. {r['player'] if shown else 'A player'}: {r['value']:,}"
            for r in rows[:TOP]
        ]
        if not rows:
            lines.append("Nobody is on this board yet. You could be first!")
        mine = next((r for r in rows if r["uuid"] == str(player["uuid"])), None)
        if mine:
            lines.append(f"You're number {mine['place']} with {mine['value']:,}.")
        others = [f"{top} {b.key}" for b in here if b is not board]
        if others:
            lines.append("More boards: " + ", ".join(others))
        return lines

    # -- seasons ----------------------------------------------------------------------------
    async def end_season(self, ctx: ServerContext, by: str) -> dict[str, Any]:
        """The top players of each board get its season title, then a new
        season starts from everyone's numbers now."""
        async with self._ending:
            now = season(self.db, ctx.server_id)
            known = names(self.db, ctx.server_id)
            start = json.loads(now["start"])
            kept: dict[str, dict[str, int]] = {}
            winners = []
            for board in self.here(ctx):
                totals = await asyncio.to_thread(read, ctx, board)
                kept[board.key] = totals
                rows = ranked(totals, start.get(board.key, {}), known)
                for row in (r for r in rows if r["place"] == 1):
                    self._crown(ctx, now, board, row["uuid"])
                    winners.append(
                        {
                            "board": board.name,
                            "title": board.title,
                            "player": row["player"],
                            "value": row["value"],
                        }
                    )
            ended = time.time()
            self.db.execute(
                "UPDATE board_seasons SET ended_at = ?, winners = ? WHERE id = ?",
                (ended, json.dumps(winners), now["id"]),
            )
            self.db.execute(
                "INSERT INTO board_seasons (server_id, number, started_at, start) "
                "VALUES (?, ?, ?, ?)",
                (ctx.server_id, now["number"] + 1, ended, json.dumps(kept)),
            )
        self.quests.spawn(self.quests.rewards.give_waiting(ctx))
        words = f"Season {now['number']} ended. The boards start again now!"
        if winners:
            words += " Top players: " + ", ".join(f"{w['player']} ({w['title']})" for w in winners)
        if settings(self.db, ctx.server_id)["names"] or not winners:
            for player in self.db.query(
                "SELECT username FROM players WHERE server_id = ? AND online = 1", (ctx.server_id,)
            ):
                self.quests.spawn(self.quests.whisper(ctx, player["username"], words))
        await ctx.bus.publish(
            Event(
                type="season_ended",
                level="success",
                message=f"Season {now['number']} ended on {ctx.name}",
                data={"season": now["number"], "winners": winners, "by": by},
            )
        )
        return {"season": now["number"], "winners": winners}

    def _crown(self, ctx: ServerContext, now: dict[str, Any], board: Board, uuid: str) -> None:
        """The season title, as a title reward: given when the player is
        online, and waits while Titles is off."""
        value = roleplay_extras.check_title(board.title)
        roleplay_extras.keep_title(ctx, uuid, board.title, 0)
        self.db.execute(
            "INSERT OR IGNORE INTO quest_rewards (quest_id, discord_id, uuid, period, server_id, "
            "kind, value, state, created_at) VALUES (0, NULL, ?, ?, ?, 'title', ?, 'waiting', ?)",
            (
                uuid,
                f"season:{now['id']}:{board.key}",
                ctx.server_id,
                json.dumps(value),
                time.time(),
            ),
        )

    async def tick(self) -> None:
        """Each minute: monthly seasons end when the month changes (PC
        clock), and each sidebar shows the newest numbers."""
        for ctx in list(self.quests.core.servers.values()):
            try:
                now = settings(self.db, ctx.server_id)
                started = season(self.db, ctx.server_id)["started_at"]
                month = datetime.date.fromtimestamp(started).strftime("%Y-%m")
                if now["seasons"] == "monthly" and month != datetime.date.today().strftime("%Y-%m"):
                    await self.end_season(ctx, "Command Block")
                await self.show(ctx)
            except Exception:
                log.exception("couldn't update the leaderboards on %s", ctx.name)

    async def show(self, ctx: ServerContext) -> None:
        """The sidebar as the settings want it, sending only what changed."""
        now = settings(self.db, ctx.server_id)
        board = BOARDS.get(now["sidebar"])
        if board and (sidebar_reason(ctx) or reason(ctx, board)):
            board = None
        shown = self._shown.get(ctx.server_id)
        if ctx.server.state.value != "ONLINE":
            return
        dialect = "bedrock" if ctx.config.server_type.dialect == "bedrock" else "java"
        commands: list[tuple[Action, dict[str, Any]]] = []
        if shown and (board is None or shown[0] != board.key):
            commands.append((SIDEBAR["remove"], {}))
            shown = None
        wanted: dict[str, int] = {}
        if board is not None:
            rows = await asyncio.to_thread(self.standings, ctx, board)
            wanted = {r["player"]: r["value"] for r in rows[:TOP]}
            before = shown[1] if shown else {}
            if shown is None:
                commands += [
                    (SIDEBAR["make"], {"words": json.dumps(board.name)}),
                    (SIDEBAR["show"], {}),
                ]
            commands += [
                (SCORE[dialect]["reset"], {"name": name}) for name in before if name not in wanted
            ]
            commands += [
                (SCORE[dialect]["set"], {"name": name, "value": value})
                for name, value in wanted.items()
                if before.get(name) != value
            ]
        try:
            for action, values in commands:
                if "name" in values:
                    values["name"] = check_name(values["name"], dialect)
                command = action.command.format(**values)
                await ctx.player_actions.send_built("leaderboard", "", command, action)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't update the sidebar on %s: %s", ctx.name, exc)
            self._shown.pop(ctx.server_id, None)
            return
        if board is None:
            self._shown.pop(ctx.server_id, None)
        else:
            self._shown[ctx.server_id] = (board.key, wanted)
