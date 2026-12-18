"""Roleplay features: the one list of what Command Block can add to a server
on top of quests, where each one can run, and which are turned on.

Every feature is off on a new server. A feature that can't run here is
shown greyed with the true reason, and when Command Block can't read a fact
it needs (like the Minecraft version before the first start), that is the
reason: it never guesses.

A feature adds goal kinds and reward kinds to the quest editor. While it is
off (or can't run), those kinds are hidden and the quests that use them are
paused: nothing is counted or ended, and what players earned stays.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .servertypes.versions import version_key

if TYPE_CHECKING:
    from .core import ServerContext

# What a server adds on, as the quests guide box names it.
SERVER_TYPES = ("vanilla", "plugins", "mods", "bedrock")
RULES = ("server_types", "loaders", "dialects", "versions", "oldest_java", "pvp")
CHAT_ONLY_JAVA = (
    "Bedrock servers don't show chat in the console, so players can't use ! commands there."
)


class RoleplayError(ValueError):
    """A feature that doesn't exist or can't be turned on here."""


@dataclass(frozen=True)
class Feature:
    key: str
    name: str
    sentence: str  # what it does, in one plain sentence
    goals: tuple[str, ...] = ()  # goal kinds it adds to the quest editor
    rewards: tuple[str, ...] = ()  # reward kinds it adds
    mods: tuple[str, ...] = ()  # empty: built in, vanilla commands only (agent/roleplay_mods.py)
    # Where it can run; None is anywhere.
    server_types: tuple[str, ...] | None = None
    loaders: tuple[str, ...] | None = None  # the server must accept one of these
    dialects: tuple[str, ...] | None = None
    versions: tuple[str, ...] | None = None
    oldest_java: str | None = None  # Java older than this can't run it (Bedrock can)
    pvp: bool | None = None  # True: needs PvP on, False: needs it off
    # The reason shown when a rule above isn't met, by the rule's name.
    reasons: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for rule in RULES:
            if getattr(self, rule) is not None and not self.reasons.get(rule):
                raise ValueError(f"{self.key}: say why it can't run when {rule} isn't met")


FEATURES: dict[str, Feature] = {
    f.key: f
    for f in (
        Feature(
            key="daily_rewards",
            name="Daily rewards",
            sentence="Quests that reward players for logging in a number of days in a row.",
            goals=("streak",),
        ),
        Feature(
            key="money",
            name="Money",
            sentence=(
                "Coins players earn from quests and spend in a small coin shop, "
                "kept on a scoreboard in the world."
            ),
            rewards=("money",),
            oldest_java="1.13",
            reasons={
                "oldest_java": "Coins need Minecraft 1.13 or newer on Java servers.",
            },
        ),
        Feature(
            key="titles",
            name="Titles",
            sentence=(
                "Titles players earn from quests, shown before their name in chat and the "
                "player list on Java (kept as a tag on Bedrock)."
            ),
            rewards=("title",),
            oldest_java="1.13",
            reasons={
                "oldest_java": "Titles need Minecraft 1.13 or newer on Java servers.",
            },
        ),
        Feature(
            key="bounties",
            name="Bounties",
            sentence="Quests to defeat a named player, paid in coins.",
            goals=("bounty",),
            dialects=("java",),
            pvp=True,
            reasons={
                "dialects": "Bedrock servers don't show who defeated whom, so a bounty can't be counted.",
                "pvp": "Bounties need PvP turned on in server.properties.",
            },
        ),
        Feature(
            key="events",
            name="Events",
            sentence=(
                "Quests tied to Community events: a goal to join events, and rewards that "
                "let players into an event or double their quest rewards for an hour."
            ),
            goals=("event",),
            rewards=("event_entry", "double_hour"),
        ),
        Feature(
            key="boss_events",
            name="Boss events",
            sentence=(
                "Summon a named boss next to a player, a goal to defeat it and a boss "
                "trophy reward."
            ),
            goals=("boss",),
            rewards=("trophy",),
            dialects=("java",),
            oldest_java="1.13",
            reasons={
                "dialects": "Bedrock servers don't show when a boss is defeated, so it can't be counted.",
                "oldest_java": "Boss events need Minecraft 1.13 or newer on Java servers.",
            },
        ),
        Feature(
            key="races",
            name="Races",
            sentence=(
                "Players pick a race once (Human, Elf, Dwarf, Orc or the owner's own), "
                "with small stat changes or as a name only."
            ),
            dialects=("java",),
            reasons={"dialects": CHAT_ONLY_JAVA},
        ),
        Feature(
            key="character_cards",
            name="Character cards and dice",
            sentence=(
                "Players fill in a character card, roll dice and act out lines in chat, "
                "with a goal to fill in the card."
            ),
            goals=("card",),
            dialects=("java",),
            reasons={"dialects": CHAT_ONLY_JAVA},
        ),
        Feature(
            key="jobs",
            name="Jobs",
            sentence=(
                "Players take jobs like Miner or Farmer and level them up by playing, with a "
                "goal to reach a job level and rewards of job XP or a pay boost."
            ),
            goals=("job",),
            rewards=("job_xp", "job_pay_boost"),
            mods=("Jobs Reborn", "JobsAddon"),
            loaders=("paper", "bukkit", "fabric", "neoforge"),
            reasons={
                "loaders": "Jobs needs a Paper server (Jobs Reborn), or Fabric or NeoForge "
                "(JobsAddon)."
            },
        ),
        Feature(
            key="land_claims",
            name="Land claims",
            sentence=(
                "Players claim land so nobody else can break or take things there, with a "
                "goal to claim land and rewards of claim blocks."
            ),
            goals=("claims",),
            rewards=("claim_blocks",),
            mods=("GriefPrevention", "Open Parties and Claims"),
            loaders=("paper", "bukkit", "fabric", "neoforge", "forge"),
            reasons={
                "loaders": "Land claims needs a Paper server (GriefPrevention), or Fabric, "
                "NeoForge or Forge (Open Parties and Claims)."
            },
        ),
        Feature(
            key="player_shops",
            name="Player shops",
            sentence="Players sell items from chests to each other, with a goal to sell items.",
            goals=("sales",),
            mods=("QuickShop-Hikari",),
            loaders=("paper", "bukkit"),
            reasons={"loaders": "Player shops needs a Paper server (QuickShop-Hikari)."},
        ),
        Feature(
            key="towns",
            name="Towns",
            sentence="Players found towns or join one, with a goal to be in a town.",
            goals=("town",),
            mods=("KingdomsX",),
            loaders=("paper", "bukkit"),
            reasons={"loaders": "Towns needs a Paper server (KingdomsX)."},
        ),
        Feature(
            key="skills",
            name="Skills",
            sentence=(
                "Players level up skills like Mining or Farming as they play, with a goal to "
                "reach a skill level and a skill XP reward."
            ),
            goals=("skill",),
            rewards=("skill_xp",),
            mods=("AuraSkills", "LevelZ"),
            loaders=("paper", "bukkit", "fabric", "neoforge"),
            reasons={
                "loaders": "Skills needs a Paper server (AuraSkills), or Fabric or NeoForge "
                "(LevelZ)."
            },
        ),
        Feature(
            key="magic",
            name="Magic",
            sentence=(
                "Players cast spells with wands and spell books, with a goal to cast spells "
                "and a wand or spell book reward."
            ),
            goals=("spells",),
            rewards=("spell",),
            mods=("MagicSpells", "Spell Engine", "Iron's Spells 'n Spellbooks", "Ars Nouveau"),
            loaders=("paper", "fabric", "forge", "neoforge"),
            reasons={
                "loaders": "Magic needs a Paper server (MagicSpells), or Fabric, Forge or "
                "NeoForge (Spell Engine and others)."
            },
        ),
        Feature(
            key="npcs",
            name="NPCs",
            sentence=(
                "Characters that stand in the world and talk to players, with a goal to "
                "talk to an NPC."
            ),
            goals=("npc",),
            mods=("FancyNpcs", "Easy NPC"),
            loaders=("paper", "fabric", "forge", "neoforge"),
            reasons={
                "loaders": "NPCs needs a Paper server (FancyNpcs), or Fabric, Forge or NeoForge "
                "(Easy NPC)."
            },
        ),
        Feature(
            key="dungeons",
            name="Dungeons",
            sentence=(
                "New dungeons, taverns and towers to find in new parts of the world, with a "
                "goal to find them."
            ),
            goals=("dungeon",),
            mods=("Dungeons and Taverns", "YUNG's Better Dungeons"),
            loaders=("fabric", "forge", "neoforge"),
            reasons={"loaders": "Dungeons needs Fabric, Forge or NeoForge (Dungeons and Taverns)."},
        ),
    )
}


@dataclass(frozen=True)
class StarterSet:
    """A one-click group of features. Applying it only ticks them and goes
    through the normal turn-on path, so the owner can untick any afterwards."""

    key: str
    name: str
    sentence: str
    features: tuple[str, ...]
    # A quest chain added with the set: each step is a new quest, "after"
    # is the place in this list of the step it starts after.
    chain: tuple[dict[str, Any], ...] = ()
    # "Show names on boards" (agent/leaderboards.py): None leaves it as it is.
    names: bool | None = None


def _step(title: str, details: str, kind: str, count: int = 1, **chain: Any) -> dict[str, Any]:
    """A starter chain step: kinds every server type can check, a small
    Minecraft XP reward."""
    return {
        "title": title,
        "details": details,
        "kind": kind,
        "count": count,
        "rewards": [{"kind": "xp", "levels": 5}],
        **chain,
    }


KIDS = ("money", "daily_rewards", "titles", "events", "land_claims")
FRIENDS = (*KIDS, "jobs", "player_shops")
STARTER_SETS: dict[str, StarterSet] = {
    s.key: s
    for s in (
        StarterSet(
            "kids",
            "Kids",
            "Safe features for a kids' server: coins, daily rewards, titles, events and land "
            "claims. No bounties and no PvP.",
            KIDS,
            (
                _step("Welcome tour: settle in", "Play on the server for 1 hour.", "playtime"),
                _step(
                    "Welcome tour: build a home",
                    "Build a small home, then say it's done so a moderator can look.",
                    "approval",
                    after=0,
                    story="Every explorer needs a safe place to sleep. Time to build a home!",
                ),
                _step(
                    "Welcome tour: explorer path",
                    "Play 3 more hours and explore the world.",
                    "playtime",
                    3,
                    after=1,
                    choice=True,
                    story="Pick your path: explore the world, or build a farm.",
                ),
                _step(
                    "Welcome tour: builder path",
                    "Build a farm, then say it's done so a moderator can look.",
                    "approval",
                    after=1,
                    choice=True,
                    story="Pick your path: explore the world, or build a farm.",
                ),
            ),
            names=False,
        ),
        StarterSet(
            "friends",
            "Friends",
            "The Kids set plus jobs and player shops, for playing with friends.",
            FRIENDS,
            (
                _step("Settling in: come back", "Join the server 3 times.", "joins", 3),
                _step(
                    "Settling in: a shared base",
                    "Build a base with a friend, then say it's done.",
                    "approval",
                    after=0,
                    story="You keep coming back! Now build a base with a friend.",
                ),
            ),
            names=True,
        ),
        StarterSet(
            "community",
            "Community",
            "The Friends set plus bounties and towns, for a public community server.",
            (*FRIENDS, "bounties", "towns"),
            (
                _step("New in town: first hours", "Play on the server for 2 hours.", "playtime", 2),
                _step(
                    "New in town: lend a hand",
                    "Help another player with their build, then say it's done.",
                    "approval",
                    after=0,
                    story="You know your way around now. Go and help someone else.",
                ),
            ),
            names=True,
        ),
        StarterSet(
            "fantasy",
            "Fantasy",
            "Skills, magic, races, NPCs and dungeons. It can go on top of any other set.",
            ("skills", "magic", "races", "npcs", "dungeons"),
            (
                _step("The call: answer it", "Play on the server for 1 hour.", "playtime"),
                _step(
                    "The call: path of the sword",
                    "Show a moderator a full set of iron armour.",
                    "approval",
                    after=0,
                    choice=True,
                    story="Two paths lie ahead: the sword or magic. You can walk only one.",
                ),
                _step(
                    "The call: path of magic",
                    "Show a moderator an enchanting table you built.",
                    "approval",
                    after=0,
                    choice=True,
                    story="Two paths lie ahead: the sword or magic. You can walk only one.",
                ),
            ),
        ),
    )
}


def server_type_of(ctx: ServerContext) -> str:
    server_type = ctx.config.server_type
    if server_type.edition == "bedrock":
        return "bedrock"
    return server_type.content or "vanilla"


def pvp_of(ctx: ServerContext) -> bool | None:
    """PvP from server.properties, or None when the file doesn't say."""
    value = ctx.server._read_properties().get("pvp")
    return {"true": True, "false": False}.get(str(value).strip().lower())


def why_not(ctx: ServerContext, feature: Feature) -> str | None:
    """Why the feature can't run on this server, or None when it can."""
    if feature.server_types is not None and server_type_of(ctx) not in feature.server_types:
        return feature.reasons["server_types"]
    if feature.loaders is not None and not ctx.config.server_type.accepts_any(feature.loaders):
        return feature.reasons["loaders"]
    if feature.dialects is not None and ctx.config.server_type.dialect not in feature.dialects:
        return feature.reasons["dialects"]
    if feature.versions is not None:
        version = ctx.server.mc_version
        if not version:
            return f"Start {ctx.name} once so Command Block can read its Minecraft version."
        if version not in feature.versions:
            return feature.reasons["versions"]
    if feature.oldest_java is not None and ctx.config.server_type.dialect != "bedrock":
        version = ctx.server.mc_version
        # Unknown before the first start: shown as it is, never guessed old.
        if version and version_key(version) < version_key(feature.oldest_java):
            return feature.reasons["oldest_java"]
    if feature.pvp is not None:
        pvp = pvp_of(ctx)
        if pvp is None:
            return f"Command Block can't read whether PvP is on for {ctx.name}."
        if pvp != feature.pvp:
            return feature.reasons["pvp"]
    return None


def turned_on(ctx: ServerContext) -> set[str]:
    rows = ctx.db.db.query(
        "SELECT feature FROM roleplay_features WHERE server_id = ? AND turned_on = 1",
        (ctx.server_id,),
    )
    return {r["feature"] for r in rows if r["feature"] in FEATURES}


def working(ctx: ServerContext) -> list[Feature]:
    """The features that are on and can run here."""
    on = turned_on(ctx)
    return [f for f in FEATURES.values() if f.key in on and why_not(ctx, f) is None]


def goal_kinds(ctx: ServerContext) -> list[str]:
    return [kind for f in working(ctx) for kind in f.goals]


def reward_kinds(ctx: ServerContext) -> list[str]:
    return [kind for f in working(ctx) for kind in f.rewards]


def feature_of(kind: str) -> Feature | None:
    """The feature that adds this goal kind, or None for the quests' own kinds."""
    return next((f for f in FEATURES.values() if kind in f.goals), None)


def reward_feature(kind: str) -> Feature | None:
    """The feature that adds this reward kind, or None for the quests' own kinds."""
    return next((f for f in FEATURES.values() if kind in f.rewards), None)


def unmeasurable(ctx: ServerContext, kind: str) -> str | None:
    """Why a quest of this goal kind can't be counted here, or None: its
    feature is off, or can't run on this server."""
    feature = feature_of(kind)
    if feature is None:
        return None
    reason = why_not(ctx, feature)
    if reason is not None:
        return f"{feature.name} can't run on {ctx.name}: {reason}"
    if feature.key not in turned_on(ctx):
        return f"Turn on {feature.name} in Roleplay features first."
    return None


def paused(ctx: ServerContext, quest: dict[str, Any]) -> str | None:
    """The note on a quest whose feature is off, or whose wand or spell book
    reward belongs to a magic mod not used here now; None when it's going."""
    feature = feature_of(quest["kind"])
    if feature is not None and unmeasurable(ctx, quest["kind"]) is not None:
        return f"Paused while {feature.name} is off. Progress is kept."
    from .skillsmagic import spell_items

    rewards = quest["rewards"]
    for reward in json.loads(rewards) if isinstance(rewards, str) else rewards:
        if reward["kind"] == "spell" and reward["item"] not in spell_items(ctx):
            return (
                f"Paused: its {reward['item']} reward isn't in the magic mod used now. "
                "Swap back, or end it and make it again with another reward. "
                "Progress is kept."
            )
    return None


def listed(ctx: ServerContext, locked: str | None) -> list[dict[str, Any]]:
    """Every feature as the Roleplay features part shows it. ``locked`` is
    why this account can't turn features on or off, or None."""
    on = turned_on(ctx)
    out = []
    for f in FEATURES.values():
        reason = why_not(ctx, f)
        out.append(
            {
                "key": f.key,
                "name": f.name,
                "sentence": f.sentence,
                "built_in": not f.mods,
                "mods": list(f.mods),
                "goals": list(f.goals),
                "rewards": list(f.rewards),
                "on": f.key in on,
                "state": "greyed" if reason else "on" if f.key in on else "off",
                "reason": reason,
                "locked": locked,
            }
        )
    return out


def turn(ctx: ServerContext, key: str, on: bool, by: str) -> Feature:
    """Turns a feature on or off. Off always works; on only where it can run."""
    feature = FEATURES.get(key)
    if feature is None:
        raise RoleplayError("There's no roleplay feature with that name.")
    if on:
        reason = why_not(ctx, feature)
        if reason is not None:
            raise RoleplayError(f"{feature.name} can't run on {ctx.name}: {reason}")
    ctx.db.db.execute(
        "INSERT INTO roleplay_features (server_id, feature, turned_on, changed_at, changed_by) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id, feature) DO UPDATE SET "
        "turned_on = excluded.turned_on, changed_at = excluded.changed_at, "
        "changed_by = excluded.changed_by",
        (ctx.server_id, key, int(on), time.time(), by),
    )
    return feature
