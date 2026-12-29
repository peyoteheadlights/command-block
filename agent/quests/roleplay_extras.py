"""Titles, Bounties, Events and Boss events: four built-in roleplay
features (agent/quests/roleplay.py) that need nothing installed, only vanilla
commands sent through the player actions' validation.

- Titles: a quest reward. On Java a title is a team whose prefix shows
  before the player's name in chat and the player list ("[Dragon Slayer]
  Steve"). Bedrock has no team prefix, so there the title is a tag on the
  player. Either way Command Block keeps the titles each player earned.
- Bounties: a "Defeat player X" goal, counted from the death messages the
  server prints ("Alex was slain by Steve"), paid in coins. PvP has to be on.
- Events: a "Join an event" goal (events the player came to, from Community
  events), an event entry reward (into an event marked entry-only) and a
  double-reward hour (quest rewards count twice for an hour).
- Boss events: a moderator summons a named boss from a fixed list next to a
  player. Minecraft prints a line when a named mob dies, and that counts the
  "Defeat boss X" goal. The trophy reward is the boss's head.

Bedrock Dedicated Server prints no deaths to its console, so Bounties and
Boss events are Java only.

The "Talk to NPC X" and "Find dungeons" goals of NPCs and Dungeons (which
need a plugin or mod, agent/quests/roleplay_mods.py) are counted here too, from the
Companion mod's events (companion/PROTOCOL.md).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..minecraft.commands import CommandError
from ..minecraft.console import PLAYER
from ..minecraft.playeractions import (
    DONE,
    UNCHANGED,
    Action,
    PendingAction,
    PlayerActionError,
    check_name,
)
from ..servertypes.versions import version_key
from . import roleplay

if TYPE_CHECKING:
    from ..core import ServerContext
    from ..database.db import Database
    from ..events import Event
    from .book import Quests

TITLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{0,23}$")
# Rewards that only change what Command Block keeps: no command, no player online.
GRANTED = ("event_entry", "double_hour")
DOUBLE_FOR = 3600.0
SAME_KILL = 5.0  # seconds: a death line and a kill event this close are one kill
DOUBLED = {
    "item": "count",
    "xp": "levels",
    "money": "amount",
    "job_xp": "amount",
    "claim_blocks": "amount",
    "skill_xp": "amount",
}  # reward kind -> its number
# The end of a death message that names who did it: "was slain by Steve",
# "was shot by Steve using [Bow]", "burned to death whilst fighting Steve".
NPC_NAME_MAX = 64  # the Companion mod cuts names to this
NEEDS_COMPANION = "Progress waits until the Companion mod is on the server: only it can see this."
# Where the dungeons mods keep their structures: Dungeons and Taverns, YUNG's.
DUNGEON_NAMESPACES = ("nova_structures", "betterdungeons")
KILLED_BY_RE = re.compile(rf"\b(?:by|fighting) (?P<killer>{PLAYER})(?: using .+)?$")


@dataclass(frozen=True)
class Boss:
    key: str
    name: str
    entity: str
    trophy: str


BOSSES = {
    b.key: b
    for b in (
        Boss(
            "bone_king", "Bone King", "minecraft:wither_skeleton", "minecraft:wither_skeleton_skull"
        ),
        Boss("rotten_king", "Rotten King", "minecraft:zombie", "minecraft:zombie_head"),
        Boss("skull_archer", "Skull Archer", "minecraft:skeleton", "minecraft:skeleton_skull"),
        Boss("storm_creeper", "Storm Creeper", "minecraft:creeper", "minecraft:creeper_head"),
    )
}

# Java's answers, as vanilla 1.13 and newer prints them.
JAVA = {
    "team_add": Action(
        "team add {team} {words}",
        done=(r"Created team \[",),
        unchanged=(r"A team already exists by that name",),
    ),
    "team_prefix": Action("team modify {team} prefix {prefix}", done=(r"Team prefix set to",)),
    "summon": Action(
        "execute at {name} run summon {entity} ~ ~ ~ {nbt}",
        done=(r"Summoned new ",),
        failed=(r"No entity was found", r"No player was found", r"Unable to summon"),
    ),
}


class ExtrasError(ValueError):
    """Written for people: shown in the apps as it is."""


def team_of(title: str) -> str:
    """The team (Java) or tag (Bedrock) a title is kept under: short and safe
    in a command whatever the title says."""
    return "cbt_" + hashlib.sha1(title.lower().encode()).hexdigest()[:8]


def check_title(value: Any) -> dict[str, Any]:
    title = " ".join(str(value or "").split())
    if not TITLE_RE.match(title):
        raise ExtrasError("A title is up to 24 letters, numbers and spaces, like Dragon Slayer.")
    return {"kind": "title", "title": title, "team": team_of(title)}


def find_boss(value: Any) -> Boss:
    wanted = " ".join(str(value or "").split()).lower()
    for boss in BOSSES.values():
        if wanted in (boss.key, boss.name.lower()):
            return boss
    raise ExtrasError("Pick a boss from the list.")


def is_working(ctx: ServerContext, key: str) -> bool:
    return any(f.key == key for f in roleplay.working(ctx))


def entry_event(ctx: ServerContext, event_id: int) -> dict[str, Any]:
    """An entry-only event on this server that hasn't started."""
    event = ctx.db.db.query_one(
        "SELECT * FROM game_events WHERE id = ? AND server_id = ?", (event_id, ctx.server_id)
    )
    if event is None or event["cancelled_at"] or event["starts_at"] <= time.time():
        raise ExtrasError("Pick an event that is still coming up.")
    if not event["entry_only"]:
        raise ExtrasError(f"{event['title']} isn't entry-only, so anyone can come already.")
    return event


# -- what the console shows ----------------------------------------------------------------
def bump(db: Database, server_id: str, uuid: str, kind: str, goal: str) -> None:
    db.execute(
        "INSERT INTO goal_counts (server_id, uuid, kind, goal, count) VALUES (?, ?, ?, ?, 1) "
        "ON CONFLICT(server_id, uuid, kind, goal) DO UPDATE SET count = count + 1",
        (server_id, uuid, kind, goal),
    )


def counted(db: Database, server_id: str, uuid: str, kind: str, goal: str) -> int:
    row = db.query_one(
        "SELECT count FROM goal_counts WHERE server_id = ? AND uuid = ? AND kind = ? AND goal = ?",
        (server_id, uuid, kind, goal),
    )
    return int(row["count"]) if row else 0


def dungeons_found(db: Database, server_id: str, uuid: str) -> int:
    """Dungeons the player has been in, each counted once."""
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM goal_counts WHERE server_id = ? AND uuid = ? AND kind = ?",
        (server_id, uuid, "dungeon_seen"),
    )
    return int(row["n"]) if row else 0


def events_joined(db: Database, server_id: str, uuid: str) -> int:
    """Events on this server the player came to (attendance is kept per
    Discord member, so it needs the player's account linked)."""
    row = db.query_one(
        "SELECT COUNT(DISTINCT a.event_id) AS n FROM event_attendance a "
        "JOIN game_events e ON e.id = a.event_id "
        "JOIN discord_links l ON l.discord_id = a.discord_id "
        "WHERE e.server_id = ? AND l.uuid = ? AND a.attended = 1",
        (server_id, uuid),
    )
    return int(row["n"]) if row else 0


def _killer(ctx: ServerContext, said: str, victim: str) -> str | None:
    """The UUID of the online player the death message names as the killer."""
    found = KILLED_BY_RE.search(said)
    if not found or found.group("killer").lower() == victim.lower():
        return None
    # shortcut: a mob named like an online player counts as that player; the
    # Companion mod's kill event can replace the console words later.
    row = ctx.db.db.query_one(
        "SELECT uuid FROM players WHERE server_id = ? AND username = ? COLLATE NOCASE "
        "AND online = 1",
        (ctx.server_id, found.group("killer")),
    )
    return str(row["uuid"]) if row else None


def player_died(ctx: ServerContext, event: Event) -> None:
    """A player was defeated by another: counts for the killer's bounties."""
    victim = str((event.data or {}).get("username") or "")
    if not victim or not is_working(ctx, "bounties"):
        return
    killer = _killer(ctx, event.message or "", victim)
    if killer:
        bump(ctx.db.db, ctx.server_id, killer, "bounty", victim.lower())


def boss_died(ctx: ServerContext, said: str) -> None:
    """A named mob died ("Bone King was slain by Steve"): counts for the
    killer's boss quests when the name is one of the bosses. With the
    Companion mod's kill events on, those count instead."""
    if ctx.companion_kills:
        return
    # shortcut: without the Companion mod, any mob given a boss's name counts.
    boss = next((b for b in BOSSES.values() if said.startswith(b.name + " ")), None)
    if boss is None or not is_working(ctx, "boss_events"):
        return
    killer = _killer(ctx, said, boss.name)
    if killer:
        bump(ctx.db.db, ctx.server_id, killer, "boss", boss.key)
        ctx.boss_counted[(killer, boss.key)] = time.monotonic()


def boss_killed(ctx: ServerContext, uuid: str, entity: str, name: str) -> None:
    """The Companion mod's kill event: a player killed a named mob. Counts
    for their boss quests when both the name and the mob type are a boss's."""
    ctx.companion_kills = True  # also when its "on" line came before the agent started
    boss = next((b for b in BOSSES.values() if (b.name, b.entity) == (name, entity)), None)
    if boss is None or not is_working(ctx, "boss_events"):
        return
    counted_at = ctx.boss_counted.pop((uuid, boss.key), None)
    if counted_at is not None and time.monotonic() - counted_at < SAME_KILL:
        return  # its death line, read just before, counted this kill
    bump(ctx.db.db, ctx.server_id, uuid, "boss", boss.key)


def npc_talked(ctx: ServerContext, uuid: str, name: str) -> None:
    """The Companion mod's NPC event: a player talked to (right-clicked) an
    NPC. Counts for their "Talk to NPC X" quests."""
    ctx.companion_kills = True
    if is_working(ctx, "npcs"):
        bump(ctx.db.db, ctx.server_id, uuid, "npc", " ".join(name.split()).lower())


def structure_entered(ctx: ServerContext, uuid: str, structure: str, x: int, z: int) -> None:
    """The Companion mod's structure event: a player walked into a structure
    (the mod tells once per structure). A dungeons mod's structure counts for
    their "Find dungeons" quests; one place is kept once, by where it starts."""
    ctx.companion_kills = True
    if structure.partition(":")[0] in DUNGEON_NAMESPACES and is_working(ctx, "dungeons"):
        ctx.db.db.execute(
            "INSERT OR IGNORE INTO goal_counts (server_id, uuid, kind, goal, count) "
            "VALUES (?, ?, ?, ?, 1)",
            (ctx.server_id, uuid, "dungeon_seen", f"{structure} {x} {z}"),
        )


# -- double-reward hour ----------------------------------------------------------------------
def boosted(ctx: ServerContext, uuid: str) -> bool:
    row = ctx.db.db.query_one(
        "SELECT until FROM boosts WHERE server_id = ? AND uuid = ?", (ctx.server_id, uuid)
    )
    return bool(row and row["until"] > time.time()) and is_working(ctx, "events")


def doubled(reward: dict[str, Any]) -> dict[str, Any]:
    key = DOUBLED.get(reward["kind"])
    return {**reward, key: reward[key] * 2} if key else reward


def grant(ctx: ServerContext, reward: dict[str, Any]) -> bool:
    """Gives a waiting event entry or double-reward hour. False while Events
    is off (it keeps waiting)."""
    if not is_working(ctx, "events"):
        return False
    db = ctx.db.db
    if not db.execute(
        "UPDATE quest_rewards SET state = 'sending' WHERE id = ? AND state = 'waiting'",
        (reward["id"],),
    ).rowcount:
        return False
    value = json.loads(reward["value"])
    if reward["kind"] == "event_entry":
        db.execute(
            "INSERT OR IGNORE INTO event_entries (event_id, discord_id, quest_id, given_at) "
            "VALUES (?, ?, ?, ?)",
            (value["event_id"], reward["discord_id"], reward["quest_id"], time.time()),
        )
    else:
        now = time.time()
        db.execute(
            "INSERT INTO boosts (server_id, uuid, until) VALUES (?, ?, ?) "
            "ON CONFLICT(server_id, uuid) DO UPDATE SET until = MAX(until, ?) + ?",
            (ctx.server_id, reward["uuid"], now + DOUBLE_FOR, now, DOUBLE_FOR),
        )
    db.execute(
        "UPDATE quest_rewards SET state = 'done', given_at = ? WHERE id = ?",
        (time.time(), reward["id"]),
    )
    return True


def keep_title(ctx: ServerContext, uuid: str, title: str, quest_id: int) -> None:
    ctx.db.db.execute(
        "INSERT OR IGNORE INTO titles_held (server_id, uuid, title, quest_id, given_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (ctx.server_id, uuid, title, quest_id, time.time()),
    )


def page(ctx: ServerContext) -> dict[str, Any]:
    """Titles held, the boss list and the entry-only events, as the Roleplay
    and Quests page shows them."""
    db = ctx.db.db
    titles = db.query(
        "SELECT t.title, t.given_at, COALESCE(p.username, t.uuid) AS player FROM titles_held t "
        "LEFT JOIN players p ON p.server_id = t.server_id AND p.uuid = t.uuid "
        "WHERE t.server_id = ? ORDER BY t.given_at DESC LIMIT 200",
        (ctx.server_id,),
    )
    events = db.query(
        "SELECT id, title, starts_at FROM game_events WHERE server_id = ? AND entry_only = 1 "
        "AND cancelled_at IS NULL AND starts_at > ? ORDER BY starts_at",
        (ctx.server_id, time.time()),
    )
    return {
        "titles": titles,
        "bosses": [{"key": b.key, "name": b.name, "trophy": b.trophy} for b in BOSSES.values()],
        "entry_events": events,
    }


class Extras:
    def __init__(self, quests: Quests):
        self.quests = quests
        self._teams: set[tuple[str, str]] = set()  # (server_id, team) made since it started

    def forget(self, server_id: str, team: str | None = None) -> None:
        self._teams = {k for k in self._teams if k[0] != server_id or team not in (None, k[1])}

    async def _send(
        self, ctx: ServerContext, kind: str, action: Action, name: str = "", **values: Any
    ) -> tuple[PendingAction, str]:
        command = action.command.format(name=name, **values)
        pending = await ctx.player_actions.send_built(kind, name, command, action)
        return pending, await self.quests.answer(pending, 20.0)

    async def title_ready(self, ctx: ServerContext, value: dict[str, Any]) -> bool:
        """The title's team is made with its prefix (Java). False: the
        reward waits (the server didn't answer)."""
        key = (ctx.server_id, value["team"])
        if key in self._teams:
            return True
        prefix = json.dumps({"text": f"[{value['title']}] ", "color": "gold"})
        try:
            words = json.dumps(value["title"])
            _, made = await self._send(
                ctx, "title_team", JAVA["team_add"], team=key[1], words=words
            )
            if made not in (DONE, UNCHANGED):
                return False
            _, set_ = await self._send(
                ctx, "title_prefix", JAVA["team_prefix"], team=key[1], prefix=prefix
            )
            if set_ != DONE:
                return False
        except (PlayerActionError, CommandError):
            return False
        self._teams.add(key)
        return True

    async def summon(self, ctx: ServerContext, boss_key: Any, player: Any) -> str:
        """Summons a boss next to an online player. Returns what happened."""
        if not is_working(ctx, "boss_events"):
            raise ExtrasError(
                roleplay.unmeasurable(ctx, "boss")
                or "Turn on Boss events in Roleplay features first."
            )
        boss = find_boss(boss_key)
        try:
            name = check_name(str(player or ""), "java")
        except PlayerActionError as exc:
            raise ExtrasError(str(exc)) from None
        version = ctx.server.mc_version
        if not version:
            raise ExtrasError(
                f"Start {ctx.name} once so Command Block can read its Minecraft version."
            )
        # 1.21.5 reads a mob's name as a text component; older ones as JSON in a string.
        named = (
            json.dumps(boss.name)
            if version_key(version) >= version_key("1.21.5")
            else "'" + json.dumps(boss.name) + "'"
        )
        nbt = "{CustomName:" + named + ",CustomNameVisible:1b,Glowing:1b,PersistenceRequired:1b}"
        try:
            pending, state = await self._send(
                ctx, "boss_summon", JAVA["summon"], name=name, entity=boss.entity, nbt=nbt
            )
        except (PlayerActionError, CommandError) as exc:
            raise ExtrasError(str(exc)) from None
        if state == DONE:
            return f"{boss.name} is next to {name}."
        if "No entity" in (pending.message or "") or "No player" in (pending.message or ""):
            raise ExtrasError(f"{name} isn't online.")
        if pending.message:
            raise ExtrasError(f"The server said: {pending.message}")
        return f"Sent. The server didn't say whether {boss.name} came."
