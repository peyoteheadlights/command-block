"""Races and Character cards and dice: two built-in roleplay features
(agent/quests/roleplay.py) that need nothing installed. Players use them from the
game's chat, read from the console like the quests' "!quests" (Java only:
Bedrock prints no chat to its console).

- Races: each player picks a race once with "!race <name>"; a moderator can
  reset the pick so they can pick again. A race changes a few stats by at
  most 20% (more health, faster, bigger...) with /attribute, which Minecraft
  1.20.5 and newer have. The base value is set, so it stays after death.
  With "Name tag only" a race is just its name and no stat is changed. The
  owner can rename races and add new ones, but not remove one (players may
  have picked it).
- Character cards: "!card name|class|story <words>" fills in the player's
  card and "!card <player>" shows someone's. "!roll 2d6" rolls dice and
  "!me <words>" acts a line out, both for everyone in chat. The "Fill in
  your card" goal finishes once name, class and story are all filled in.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..minecraft.commands import CommandError
from ..minecraft.playeractions import DONE, Action, PlayerActionError, check_name
from ..servertypes.versions import version_key
from . import roleplay

if TYPE_CHECKING:
    from ..core import ServerContext
    from ..database.db import Database
    from .book import Quests

log = logging.getLogger(__name__)

RACE_MOST = 20  # a stat changes by at most this many percent, up or down
MOST_RACES = 12
RACE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z ]{0,19}$")
STATS_FROM = "1.20.5"  # the first version with scale and block break speed
NEW_NAMES_FROM = "1.21.2"  # attributes lost their "generic." part here
CARD_MOST = {"name": 32, "class": 24, "story": 200}
SAID_MOST = 200
DICE_RE = re.compile(r"^(\d{0,2})d(\d{1,3})$", re.IGNORECASE)
MOST_DICE, MOST_SIDES = 10, 100
# Characters a console command can't carry; chat lines drop them.
NOT_SENDABLE_RE = re.compile(r"[`;&|<>$\r\n\0]")


@dataclass(frozen=True)
class Stat:
    name: str
    normal: float  # the player's value with no race
    attribute: str  # its name from 1.21.2
    old: str  # its name in 1.20.5 to 1.21.1


STATS = {
    "health": Stat("Health", 20.0, "max_health", "generic.max_health"),
    "speed": Stat("Speed", 0.1, "movement_speed", "generic.movement_speed"),
    "strength": Stat("Strength", 1.0, "attack_damage", "generic.attack_damage"),
    "size": Stat("Size", 1.0, "scale", "generic.scale"),
    "mining": Stat("Mining speed", 1.0, "block_break_speed", "player.block_break_speed"),
}
STARTERS: list[dict[str, Any]] = [
    {"key": "human", "name": "Human", "stats": {}},
    {"key": "elf", "name": "Elf", "stats": {"speed": 10, "health": -10}},
    {"key": "dwarf", "name": "Dwarf", "stats": {"size": -20, "mining": 20}},
    {"key": "orc", "name": "Orc", "stats": {"health": 20, "strength": 10, "speed": -10}},
]

# Java's answers, as vanilla 1.20.5 and newer print them.
JAVA = {
    "attribute": Action(
        "attribute {name} minecraft:{attribute} base set {value}",
        done=(r"Base value for attribute .+ for entity {name} (?:is )?set to",),
        failed=(r"No entity was found", r"has no attribute", r"Can't find element"),
    ),
    # Seen by everyone: dice rolls and !me lines.
    "say": Action("tellraw @a {words}", done=()),
}


class CharactersError(ValueError):
    """Written for people: shown in the apps and in chat as it is."""


def is_working(ctx: ServerContext, key: str) -> bool:
    return any(f.key == key for f in roleplay.working(ctx))


def one_line(value: Any) -> str:
    return NOT_SENDABLE_RE.sub("", " ".join(str(value or "").split()))


# -- races -----------------------------------------------------------------------------
def settings(db: Database, server_id: str) -> dict[str, Any]:
    row = db.query_one("SELECT * FROM race_settings WHERE server_id = ?", (server_id,))
    if row is None:
        return {
            "races": [dict(r, stats=dict(r["stats"])) for r in STARTERS],
            "name_tag_only": False,
        }
    return {"races": json.loads(row["races"]), "name_tag_only": bool(row["name_tag_only"])}


def check_stats(stats: Any) -> dict[str, int]:
    if not isinstance(stats, dict):
        raise CharactersError("A race's stats are a list of numbers.")
    out: dict[str, int] = {}
    for key, value in stats.items():
        if key not in STATS:
            raise CharactersError(
                "A race can change health, speed, strength, size and mining speed."
            )
        if isinstance(value, bool) or not isinstance(value, int):
            raise CharactersError("A race's numbers are whole percents, like 10 or -10.")
        if not -RACE_MOST <= value <= RACE_MOST:
            raise CharactersError(
                f"A race changes a stat by at most {RACE_MOST}% up or down, so the "
                f"numbers go from -{RACE_MOST} to {RACE_MOST}."
            )
        if value:
            out[key] = value
    return out


def check_races(given: Any, before: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The owner's races, every value checked. A race keeps its key when it's
    renamed; a new one gets a key from its name."""
    if not isinstance(given, list) or not 1 <= len(given) <= MOST_RACES:
        raise CharactersError(f"Keep 1 to {MOST_RACES} races.")
    known = {r["key"] for r in before}
    out: list[dict[str, Any]] = []
    for race in given:
        if not isinstance(race, dict):
            raise CharactersError("Each race needs a name.")
        name = " ".join(str(race.get("name") or "").split())
        if not RACE_NAME_RE.match(name):
            raise CharactersError("A race's name is up to 20 letters and spaces, like Wood Elf.")
        key = race.get("key")
        if key is not None and key not in known:
            raise CharactersError("That race isn't on this server any more. Load the page again.")
        if key is None:
            key = base = name.lower().replace(" ", "_")
            n = 1
            while key in known or any(r["key"] == key for r in out):
                n += 1
                key = f"{base}_{n}"
        out.append({"key": key, "name": name, "stats": check_stats(race.get("stats") or {})})
    names = [r["name"].lower() for r in out]
    if len(set(names)) != len(names):
        raise CharactersError("Two races have the same name.")
    keys = [r["key"] for r in out]
    if len(set(keys)) != len(keys):
        raise CharactersError("A race is in the list twice.")
    if known - set(keys):
        raise CharactersError("A race can be renamed but not removed: players may have picked it.")
    return out


def change(ctx: ServerContext, wanted: dict[str, Any], by: str) -> dict[str, Any]:
    races = check_races(wanted.get("races"), settings(ctx.db.db, ctx.server_id)["races"])
    tag_only = bool(wanted.get("name_tag_only"))
    ctx.db.db.execute(
        "INSERT INTO race_settings (server_id, races, name_tag_only, changed_at, changed_by) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id) DO UPDATE SET races = excluded.races, "
        "name_tag_only = excluded.name_tag_only, changed_at = excluded.changed_at, "
        "changed_by = excluded.changed_by",
        (ctx.server_id, json.dumps(races), int(tag_only), time.time(), by),
    )
    return {"races": races, "name_tag_only": tag_only}


def stats_note(ctx: ServerContext) -> str | None:
    """Why races can't change stats on this server, or None when they can."""
    version = ctx.server.mc_version
    if not version:
        return f"Start {ctx.name} once so Command Block can read its Minecraft version."
    if version_key(version) < version_key(STATS_FROM):
        return f"Race stats need Minecraft {STATS_FROM} or newer, so here a race is its name only."
    return None


def find_race(races: list[dict[str, Any]], value: str) -> dict[str, Any] | None:
    wanted = " ".join(value.split()).lower()
    return next((r for r in races if wanted in (r["key"], r["name"].lower())), None)


def race_words(race: dict[str, Any], tag_only: bool) -> str:
    if tag_only or not race["stats"]:
        return race["name"]
    changes = ", ".join(f"{STATS[k].name} {v:+d}%" for k, v in race["stats"].items())
    return f"{race['name']} ({changes})"


def picked(db: Database, server_id: str, uuid: str) -> dict[str, Any] | None:
    return db.query_one(
        "SELECT * FROM race_picks WHERE server_id = ? AND uuid = ?", (server_id, uuid)
    )


def from_origins(ctx: ServerContext) -> bool:
    """True when Races uses the Origins mod: the mod sets the stats then."""
    from . import roleplay_mods

    return is_working(ctx, "races") and roleplay_mods.chosen(ctx, "races") == "origins"


def wanted_stats(ctx: ServerContext, uuid: str) -> dict[str, float]:
    """The stats the player should have now, by stat key; a stat not listed
    is at its normal value."""
    if not is_working(ctx, "races") or from_origins(ctx):
        return {}
    found = settings(ctx.db.db, ctx.server_id)
    row = picked(ctx.db.db, ctx.server_id, uuid)
    race = find_race(found["races"], row["race"]) if row and row["race"] else None
    if race is None or found["name_tag_only"]:
        return {}
    return {k: round(STATS[k].normal * (1 + v / 100), 4) for k, v in race["stats"].items()}


def pick(db: Database, server_id: str, uuid: str, race: dict[str, Any]) -> None:
    """Once: False-y rowcount means they have a race already."""
    done = db.execute(
        "INSERT INTO race_picks (server_id, uuid, race, picked_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(server_id, uuid) DO UPDATE SET race = excluded.race, "
        "picked_at = excluded.picked_at WHERE race_picks.race IS NULL",
        (server_id, uuid, race["key"], time.time()),
    )
    if not done.rowcount:
        raise CharactersError("You picked your race already. Ask a moderator to reset your pick.")


def reset(ctx: ServerContext, uuid: str) -> str:
    """A moderator resets a player's pick: they can pick again, and their
    stats go back to normal until they do. Returns the player's name."""
    db = ctx.db.db
    done = db.execute(
        "UPDATE race_picks SET race = NULL, picked_at = NULL WHERE server_id = ? AND uuid = ? "
        "AND race IS NOT NULL",
        (ctx.server_id, uuid),
    )
    if not done.rowcount:
        raise CharactersError("That player hasn't picked a race.")
    player = db.query_one(
        "SELECT username FROM players WHERE server_id = ? AND uuid = ?", (ctx.server_id, uuid)
    )
    return player["username"] if player else uuid


# -- character cards ---------------------------------------------------------------------
def card(db: Database, server_id: str, uuid: str) -> dict[str, str]:
    row = db.query_one(
        "SELECT name, class, story FROM character_cards WHERE server_id = ? AND uuid = ?",
        (server_id, uuid),
    )
    return dict(row) if row else {"name": "", "class": "", "story": ""}


def filled(db: Database, server_id: str, uuid: str) -> int:
    """1 when the player's card has a name, class and story, else 0."""
    return int(all(card(db, server_id, uuid).values()))


def set_card(db: Database, server_id: str, uuid: str, part: str, value: Any) -> None:
    words = one_line(value)
    if len(words) > CARD_MOST[part]:
        raise CharactersError(f"A card's {part} is up to {CARD_MOST[part]} characters.")
    db.execute(
        f"INSERT INTO character_cards (server_id, uuid, {part}, updated_at) VALUES (?, ?, ?, ?) "
        f"ON CONFLICT(server_id, uuid) DO UPDATE SET {part} = excluded.{part}, "
        "updated_at = excluded.updated_at",
        (server_id, uuid, words, time.time()),
    )


def card_words(db: Database, server_id: str, uuid: str, username: str) -> str:
    found = card(db, server_id, uuid)
    row = picked(db, server_id, uuid)
    race = find_race(settings(db, server_id)["races"], row["race"]) if row and row["race"] else None
    what = ", ".join(x for x in (race["name"] if race else "", found["class"]) if x)
    words = f"{username}'s card: {found['name'] or 'no name yet'}"
    if what:
        words += f" ({what})"
    return words + (f". {found['story']}" if found["story"] else ".")


def roll(dice: str) -> str:
    """ "2d6" -> "2d6: 3 + 5 = 8". A plain "d20" is one die."""
    found = DICE_RE.match(dice or "d20")
    count, sides = (int(found.group(1) or 1), int(found.group(2))) if found else (0, 0)
    if not (1 <= count <= MOST_DICE and 2 <= sides <= MOST_SIDES):
        raise CharactersError(
            f"Say !roll and dice like 2d6: up to {MOST_DICE} dice of 2 to {MOST_SIDES} sides."
        )
    # Dice for a game, not a secret.
    thrown = [random.randint(1, sides) for _ in range(count)]
    if count == 1:
        return f"d{sides}: {thrown[0]}"
    return f"{count}d{sides}: {' + '.join(map(str, thrown))} = {sum(thrown)}"


def page(ctx: ServerContext) -> dict[str, Any]:
    """The races, their picks and the character cards, as the Roleplay and
    Quests page shows them."""
    db = ctx.db.db
    # The player's latest name: one UUID can have had more than one.
    player = (
        "COALESCE((SELECT p.username FROM players p WHERE p.server_id = t.server_id "
        "AND p.uuid = t.uuid ORDER BY p.last_seen DESC LIMIT 1), t.uuid) AS player"
    )
    picks = db.query(
        f"SELECT t.uuid, t.race, t.picked_at, {player} FROM race_picks t "
        "WHERE t.server_id = ? AND t.race IS NOT NULL ORDER BY t.picked_at DESC LIMIT 200",
        (ctx.server_id,),
    )
    cards = db.query(
        f"SELECT t.uuid, t.name, t.class, t.story, {player} FROM character_cards t "
        "WHERE t.server_id = ? ORDER BY t.updated_at DESC LIMIT 200",
        (ctx.server_id,),
    )
    return {
        "races": {
            **settings(db, ctx.server_id),
            "note": stats_note(ctx),
            "origins": from_origins(ctx),
            "most": RACE_MOST,
            "stats": [{"key": k, "name": s.name} for k, s in STATS.items()],
            "picks": picks,
        },
        "cards": cards,
    }


class Characters:
    def __init__(self, quests: Quests):
        self.quests = quests
        self._lock = asyncio.Lock()  # one stats change at a time

    async def _send(self, ctx: ServerContext, kind: str, name: str, **values: Any) -> str:
        action = JAVA[kind]
        command = action.command.format(name=name, **values)
        pending = await ctx.player_actions.send_built(f"roleplay_{kind}", name, command, action)
        return await self.quests.answer(pending, 20.0) if action.done else DONE

    async def sync(self, ctx: ServerContext, uuid: str) -> None:
        """Sets the online player's stats to their race's (or back to normal),
        sending only what changed since last time. Nothing is sent where the
        stats can't change (older Minecraft, or the version isn't known yet)."""
        async with self._lock:
            db = ctx.db.db
            player = db.query_one(
                "SELECT username FROM players WHERE server_id = ? AND uuid = ? AND online = 1",
                (ctx.server_id, uuid),
            )
            if player is None or stats_note(ctx) or ctx.server.state.value != "ONLINE":
                return
            row = picked(db, ctx.server_id, uuid)
            applied: dict[str, float] = json.loads(row["applied"]) if row else {}
            wanted = wanted_stats(ctx, uuid)
            new = version_key(ctx.server.mc_version or "") >= version_key(NEW_NAMES_FROM)
            for key, stat in STATS.items():
                value = wanted.get(key, stat.normal)
                if applied.get(key, stat.normal) == value:
                    continue
                try:
                    name = check_name(player["username"], "java")
                    state = await self._send(
                        ctx,
                        "attribute",
                        name,
                        attribute=stat.attribute if new else stat.old,
                        value=f"{value:g}",
                    )
                except (PlayerActionError, CommandError) as exc:
                    log.warning("couldn't set %s's %s: %s", player["username"], key, exc)
                    return
                if state != DONE:
                    return  # tried again when they join next
                if value == stat.normal:
                    applied.pop(key, None)
                else:
                    applied[key] = value
                db.execute(
                    "INSERT INTO race_picks (server_id, uuid, applied) VALUES (?, ?, ?) "
                    "ON CONFLICT(server_id, uuid) DO UPDATE SET applied = excluded.applied",
                    (ctx.server_id, uuid, json.dumps(applied)),
                )

    def sync_everyone(self, ctx: ServerContext) -> None:
        """After the races or the feature change: every online player."""
        for row in ctx.db.db.query(
            "SELECT uuid FROM players WHERE server_id = ? AND online = 1", (ctx.server_id,)
        ):
            self.quests.spawn(self.sync(ctx, str(row["uuid"])))

    async def say(self, ctx: ServerContext, words: str) -> None:
        """A line everyone on the server sees."""
        text = json.dumps({"text": NOT_SENDABLE_RE.sub("", words)})
        try:
            await self._send(ctx, "say", "@a", words=text)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't send a roleplay line: %s", exc)

    # -- chat ----------------------------------------------------------------------------
    async def heard(
        self, ctx: ServerContext, player: dict[str, Any], words: list[str]
    ) -> list[str]:
        """!race, !card, !roll and !me from a player's own chat line. The
        answer is only for them; dice and !me lines go to everyone."""
        command, rest = words[0].lower(), " ".join(words[1:])
        feature = "races" if command == "!race" else "character_cards"
        if not is_working(ctx, feature):
            return [f"{roleplay.FEATURES[feature].name} isn't turned on on {ctx.name}."]
        uuid, name = str(player["uuid"]), player["username"]
        db = ctx.db.db
        try:
            if command == "!race":
                return await self._race(ctx, uuid, rest)
            if command == "!card":
                return [self._card(ctx, uuid, name, words[1:])]
            if command == "!roll":
                await self.say(
                    ctx, f"{self.shown_as(db, ctx.server_id, uuid, name)} rolled {roll(rest)}"
                )
                return []
            said = one_line(rest)
            if not said:
                return ["Say !me and what your character does, like !me waves hello."]
            if len(said) > SAID_MOST:
                return [f"A !me line is up to {SAID_MOST} characters."]
            await self.say(ctx, f"* {self.shown_as(db, ctx.server_id, uuid, name)} {said}")
            return []
        except CharactersError as exc:
            return [str(exc)]

    @staticmethod
    def shown_as(db: Database, server_id: str, uuid: str, username: str) -> str:
        """ "Elara (Alex)" once the card has a name, else just "Alex"."""
        name = card(db, server_id, uuid)["name"]
        return f"{name} ({username})" if name else username

    async def _race(self, ctx: ServerContext, uuid: str, wanted: str) -> list[str]:
        db = ctx.db.db
        found = settings(db, ctx.server_id)
        row = picked(db, ctx.server_id, uuid)
        mine = find_race(found["races"], row["race"]) if row and row["race"] else None
        if from_origins(ctx):
            return [
                f"Races on {ctx.name} come from Origins: pick yours on its screen when you join."
            ]
        if not wanted:
            if mine:
                return [f"You are {race_words(mine, found['name_tag_only'])}."]
            listed = " / ".join(race_words(r, found["name_tag_only"]) for r in found["races"])
            return [
                f"Races on {ctx.name}: {listed}.",
                "Say !race and a name to pick one, like !race Elf. You can pick only once.",
            ]
        race = find_race(found["races"], wanted)
        if race is None:
            return [f"There's no race called {one_line(wanted)[:20]} here. !race lists them."]
        pick(db, ctx.server_id, uuid, race)
        self.quests.spawn(self.sync(ctx, uuid))
        return [f"You are now {race_words(race, found['name_tag_only'])}."]

    def _card(self, ctx: ServerContext, uuid: str, username: str, words: list[str]) -> str:
        db = ctx.db.db
        if not words:
            if not any(card(db, ctx.server_id, uuid).values()):
                return (
                    "Your card is empty. Say !card name, !card class and !card story with a "
                    "few words, like !card class Ranger."
                )
            return card_words(db, ctx.server_id, uuid, username)
        part = words[0].lower()
        if part in CARD_MOST:
            value = " ".join(words[1:])
            if not value.strip():
                return f"Say !card {part} and the words for it, like !card {part} Elara."
            set_card(db, ctx.server_id, uuid, part, value)
            if filled(db, ctx.server_id, uuid):
                return "Saved. Your card is filled in."
            return f"Saved your card's {part}."
        other = db.query_one(
            "SELECT uuid, username FROM players WHERE server_id = ? AND username = ? "
            "COLLATE NOCASE",
            (ctx.server_id, words[0]),
        )
        if other is None:
            return "Say !card name, class or story with words, or !card and a player's name."
        if not any(card(db, ctx.server_id, other["uuid"]).values()):
            return f"{other['username']} hasn't filled in a card yet."
        return card_words(db, ctx.server_id, other["uuid"], other["username"])
