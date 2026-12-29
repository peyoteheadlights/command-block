"""What a quest and its rewards may hold, checked before one is made."""

from __future__ import annotations

import datetime
import re
import time
from collections.abc import Collection
from typing import TYPE_CHECKING, Any, Literal, get_args

from ..minecraft.playeractions import (
    Action,
    PlayerActionError,
    check_name,
)
from . import (
    coins,
    joblevels,
    landclaims,
    roleplay,
    roleplay_extras,
    skillsmagic,
)

if TYPE_CHECKING:
    from ..core import ServerContext


Kind = Literal[
    "stat",
    "advancement",
    "playtime",
    "joins",
    "items",
    "approval",
    "streak",
    "bounty",
    "boss",
    "event",
    "card",
    "job",
    "claims",
    "sales",
    "town",
    "skill",
    "spells",
    "npc",
    "dungeon",
]
KINDS = ("stat", "advancement", "playtime", "joins", "items", "approval")
FROM_FILES = ("stat", "advancement")  # need the world's stats files
CHECKED = tuple(k for k in get_args(Kind) if k not in ("items", "approval"))  # every minute
REPEATS = ("once", "daily", "weekly", "monthly", "yearly")
# What a server goal can count: numbers that add up across players.
SHARED_KINDS = ("stat", "playtime", "joins", "bounty", "boss", "npc", "dungeon", "event")
BOSSBAR_FROM = "1.13"  # Java's /bossbar
# Days in a row a login streak can ask for: no more than its period holds.
STREAK_MOST = {"once": 365, "yearly": 365, "monthly": 28, "weekly": 7}
TITLE_MAX = 80
DETAILS_MAX = 300
MAX_COUNT = 100_000
MAX_ITEMS_HELD = 36 * 64  # a full inventory
MAX_ACTIVE = 25  # per server: what one board message can show
MAX_SHOWN = 50  # members listed per quest in the apps
# Reward templates: the only things a quest can give, with their caps.
MAX_ITEM_COUNT = 64
MAX_XP_LEVELS = 30
MAX_LEVEL_XP = 500
MAX_STACK = 10  # "Dragon Slayer ×10" at most (Discord allows 250 roles)
SUGGESTIONS_PER_MEMBER = 3
SUGGESTIONS_PER_SERVER = 50
SCREENSHOTS = "quest-screenshots"
# Progress kept from before quests belonged to players, for a Discord member
# with no linked account: "discord:<member id>". Never a player's UUID.
NO_ACCOUNT = "discord:"
# Who sent a quest idea from the game with no linked Discord: "player:<uuid>".
GAME_PLAYER = "player:"
# An item, stat or advancement id: "minecraft:diamond", "create:zinc_ore",
# "minecraft:end/kill_dragon".
ID_RE = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")
ROLE_ID_RE = re.compile(r"^\d{5,25}$")
WAIT = 20.0  # seconds a command waits for the console's answer
CHECK_EVERY = 60.0  # seconds between progress checks, with or without the bot

# Said in the game's chat by a player with no Discord: "!quests" lists the
# quests, "!claim <number>" joins one or says it's done, and "!shop" and
# "!buy <number>" are the coin shop (agent/quests/coins.py), "!suggest <idea>"
# sends a quest idea, "!guide" gives the player guide (agent/quests/playerguide.py),
# "!top" shows the leaderboards (agent/quests/leaderboards.py), and "!race", "!card",
# "!roll" and "!me" are for roleplay (agent/quests/characters.py). Anything else starting with "!" is left
# alone (other add-ons use "!" too).
ROLEPLAY_COMMANDS = ("!race", "!card", "!roll", "!me")
CHAT_COMMANDS = (
    "!quests",
    "!claim",
    "!suggest",
    "!guide",
    "!top",
    "!shop",
    "!buy",
    *ROLEPLAY_COMMANDS,
)
CHAT_EVERY = 2.0  # seconds between one player's chat commands
# Bedrock players on a Geyser server get a Floodgate menu instead of typing:
# /quests with no words asks for it, and each button sends the same words
# as the chat command (companion/PROTOCOL.md, "Bedrock menu").
MENU_WORDS = ("menu", "howtoplay", "guidepart")
FORM = Action("quests form {name} {menu}", done=())
FORM_MOST = 16_000  # characters of the encoded menu the Companion mod takes
MENU_PARTS = 39  # guide parts, with a Back button: the menu holds 40
# How the answers name the commands: chat, or the Companion mod's /quests.
CHAT_SAY = {
    "list": "!quests",
    "claim": "!claim",
    "suggest": "!suggest",
    "guide": "!guide",
    "top": "!top",
}
SLASH_SAY = {
    "list": "/quests",
    "claim": "/quests claim",
    "suggest": "/quests suggest",
    "guide": "/quests guide",
    "top": "/quests top",
}
# Characters a console command can't carry; a private message drops them.
NOT_SENDABLE_RE = re.compile(r"[`;&|<>$\r\n\0]")

# Java's answers, as vanilla (and Paper, Fabric, Forge) print them.
JAVA_REWARDS = {
    "item": Action(
        "give {name} {item} {count}",
        done=(r"Gave \d+ \[.+\] to {name}\b",),
        failed=(r"No player was found", r"Unknown item"),
    ),
    "xp": Action(
        "xp add {name} {levels} levels",
        done=(r"Gave \d+ experience levels to {name}\b",),
        failed=(r"No player was found",),
    ),
    "money": Action(
        f"scoreboard players add {{name}} {coins.OBJECTIVE} {{amount}}",
        done=(r"Added \d+ to \[.+\] for {name}\b",),
        failed=(r"Unknown scoreboard objective",),
    ),
    "title": Action(
        "team join {team} {name}",
        done=(r"Added {name} to team\b",),
        failed=(r"Unknown team",),
    ),
    "trophy": Action(
        "give {name} {item} 1",
        done=(r"Gave 1 \[.+\] to {name}\b",),
        failed=(r"No player was found",),
    ),
}
# Bedrock Dedicated Server: its own syntax, and answers nobody has checked
# yet, so these stay "sent" rather than claiming they worked.
BEDROCK_REWARDS = {
    "item": Action('give "{name}" {item} {count}', done=()),
    "xp": Action('xp {levels}L "{name}"', done=()),
    "money": Action(f'scoreboard players add "{{name}}" {coins.OBJECTIVE} {{amount}}', done=()),
    "title": Action('tag "{name}" add {team}', done=()),
}
# Rewards a player with no Discord member can be owed.
PLAYER_REWARDS = (
    *JAVA_REWARDS,
    "double_hour",
    *joblevels.PLUGIN_REWARDS,
    *landclaims.PLUGIN_REWARDS,
    *skillsmagic.PLUGIN_REWARDS,
    "spell",
)
# Why a quest's progress waits, for the kinds whose numbers come from a plugin
# or mod. Shop sales and towns are kept in the plugin's own database, which
# Command Block can't read, so those always wait.
CANT_CHECK = {
    "job": joblevels.CANT_CHECK,
    "claims": landclaims.CANT_CHECK,
    "sales": "Command Block can't count shop sales yet, so progress waits.",
    "town": "Command Block can't see towns yet, so progress waits.",
    "skill": skillsmagic.CANT_CHECK,
    "spells": skillsmagic.CANT_COUNT_SPELLS,
    "npc": roleplay_extras.NEEDS_COMPANION,
    "dungeon": roleplay_extras.NEEDS_COMPANION,
}
# Count only: with a count of 0, clear takes nothing.
ITEM_CHECK = Action(
    "clear {name} {item} 0",
    done=(r"Found (\d+) matching items?(?:\(s\))? on player {name}\b",),
    unchanged=(r"No items were found on player {name}\b",),
    failed=(r"No player was found",),
)
# A message only one player sees; {words} is the JSON text.
TELL = {
    "java": Action("tellraw {name} {words}", done=()),
    "bedrock": Action('tellraw "{name}" {words}', done=()),
}
# A server goal's progress bar on Java; {bar} is commandblock:goal_<id>.
BAR_ADD = Action("bossbar add {bar} {words}", done=())
BAR_SET = Action("bossbar set {bar} {what}", done=())
BAR_REMOVE = Action("bossbar remove {bar}", done=())


class QuestError(ValueError):
    """Written for people: shown in Discord and the apps as it is."""


def _cut(text: str, most: int) -> str:
    """At most ``most`` characters as Java counts them (UTF-16 units)."""
    units = 0
    for i, char in enumerate(text):
        units += 2 if ord(char) > 0xFFFF else 1
        if units > most:
            return text[:i]
    return text


# -- checking what's typed -------------------------------------------------------
def one_line(value: Any, most: int, what: str) -> str:
    words = " ".join(str(value or "").split())
    if len(words) > most:
        raise QuestError(f"Keep the {what} to {most} characters.")
    return words


def parse_id(value: Any, what: str) -> str:
    """An id as Minecraft writes it; "diamond" means "minecraft:diamond"."""
    found = str(value or "").strip().lower()
    if found and ":" not in found:
        found = f"minecraft:{found}"
    if not ID_RE.match(found):
        raise QuestError(f'That isn\'t {what} id. Ids look like "minecraft:diamond".')
    return found


def parse_stat(value: Any) -> str:
    """A stat as "<type> <name>": "mined:diamond_ore" or the scoreboard's
    "minecraft.mined:minecraft.diamond_ore" both mean "minecraft:mined
    minecraft:diamond_ore" (how the stats file keeps it)."""
    kind, _, name = str(value or "").strip().lower().partition(":")
    if not kind or not name:
        raise QuestError('Write the stat as "mined:diamond_ore" or "killed:zombie".')
    parts = [parse_id(p.replace(".", ":", 1), "a stat") for p in (kind, name)]
    return " ".join(parts)


def allowed_kinds(ctx: ServerContext) -> list[str]:
    """Bedrock has no stats files and no clear command that counts, so its
    quests are the ones from our own player sessions, and approval. Roleplay
    features that are on add their own kinds."""
    server_type = ctx.config.server_type
    return [
        k
        for k in KINDS
        if (k not in FROM_FILES or server_type.stats_files)
        and (k != "items" or server_type.dialect == "java")
    ] + roleplay.goal_kinds(ctx)


def check_rewards(rewards: Any, extra: Collection[str] = ()) -> list[dict[str, Any]]:  # noqa: C901
    """Each reward is one of the templates, with its values in range. A
    reward can't hold anything else (no command, no text). ``extra`` are the
    reward kinds the working roleplay features add (like "money")."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for given in rewards or []:
        if not isinstance(given, dict) or given.get("kind") in seen:
            raise QuestError("Each kind of reward can only be given once.")
        kind = given.get("kind")
        seen.add(str(kind))
        feature = roleplay.reward_feature(str(kind))
        if feature and kind not in extra:
            raise QuestError(f"Turn on {feature.name} in Roleplay features first.")

        def number(key: str, top: int, what: str, given: dict = given) -> int:
            try:
                value = int(given.get(key) or 0)
            except (TypeError, ValueError):
                value = 0
            if not 1 <= value <= top:
                raise QuestError(f"{what} goes from 1 to {top:,}.")
            return value

        if kind == "role":
            role = str(given.get("role_id") or "")
            if not ROLE_ID_RE.match(role):
                raise QuestError("Pick a Discord role.")
            out.append({"kind": "role", "role_id": role})
        elif kind == "item":
            out.append(
                {
                    "kind": "item",
                    "item": parse_id(given.get("item"), "an item"),
                    "count": number("count", MAX_ITEM_COUNT, "The number of items"),
                }
            )
        elif kind == "xp":
            out.append({"kind": "xp", "levels": number("levels", MAX_XP_LEVELS, "Minecraft XP")})
        elif kind == "level_xp":
            out.append({"kind": "level_xp", "amount": number("amount", MAX_LEVEL_XP, "Level XP")})
        elif kind == "money":
            out.append(
                {"kind": "money", "amount": number("amount", coins.MAX_REWARD, "A coin reward")}
            )
        elif kind == "title":
            try:
                out.append(roleplay_extras.check_title(given.get("title")))
            except roleplay_extras.ExtrasError as exc:
                raise QuestError(str(exc)) from None
        elif kind == "trophy":
            try:
                boss = roleplay_extras.find_boss(given.get("boss"))
            except roleplay_extras.ExtrasError as exc:
                raise QuestError(str(exc)) from None
            out.append({"kind": "trophy", "boss": boss.key, "item": boss.trophy})
        elif kind == "event_entry":
            out.append({"kind": "event_entry", "event_id": number("event_id", 2**62, "The event")})
        elif kind == "double_hour":
            out.append({"kind": "double_hour"})
        elif kind == "job_xp":
            out.append(
                {
                    "kind": "job_xp",
                    "job": job_of(given.get("job")),
                    "amount": number("amount", joblevels.MAX_JOB_XP, "Job XP"),
                }
            )
        elif kind == "claim_blocks":
            out.append({"kind": "claim_blocks", "amount": number("amount", 10_000, "Claim blocks")})
        elif kind == "skill_xp":
            out.append(
                {
                    "kind": "skill_xp",
                    "skill": skill_of(given.get("skill")),
                    "amount": number("amount", skillsmagic.MAX_SKILL_XP, "Skill XP"),
                }
            )
        elif kind == "spell":
            out.append(
                {"kind": "spell", "item": parse_id(given.get("item"), "a wand or spell book")}
            )
        elif kind == "job_pay_boost":
            percent = number("percent", 100, "The pay boost in percent")
            if percent < 10:
                raise QuestError("The pay boost goes from 10% to 100%.")
            minutes = number("minutes", 120, "The pay boost's minutes")
            if minutes < 5:
                raise QuestError("The pay boost lasts from 5 to 120 minutes.")
            out.append(
                {
                    "kind": "job_pay_boost",
                    "job": job_of(given.get("job")),
                    "percent": percent,
                    "minutes": minutes,
                    "rate": f"{percent / 100:g}",
                }
            )
        else:
            raise QuestError(
                "A reward is a Discord role, an item, Minecraft XP, Level XP or one a "
                "Roleplay feature adds."
            )
    return out


def skill_of(value: Any) -> str:
    skill = joblevels.plain(str(value or ""))
    if not joblevels.JOB_RE.match(skill):
        raise QuestError("Pick a skill.")
    return skill


def job_of(value: Any) -> str:
    job = joblevels.plain(str(value or ""))
    if not joblevels.JOB_RE.match(job):
        raise QuestError("Pick a job.")
    return job


def period_of(repeat: str, now: datetime.datetime | None = None) -> str:
    """The period a quest's progress counts in, on the PC's clock."""
    day = (now or datetime.datetime.now()).date()
    return {
        "once": "once",
        "daily": day.isoformat(),
        "weekly": (day - datetime.timedelta(days=day.weekday())).isoformat(),
        "monthly": day.strftime("%Y-%m"),
        "yearly": str(day.year),
    }[repeat]


def end_of(day: str | None) -> float | None:
    """The end of a "last day" (00:00 after it, PC clock), or None."""
    if not day:
        return None
    try:
        last = datetime.date.fromisoformat(str(day))
    except ValueError:
        raise QuestError("Write the last day as 2026-12-31.") from None
    ends = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time())
    if ends.timestamp() <= time.time():
        raise QuestError("The last day has already gone.")
    return ends.timestamp()


def check_quest(ctx: ServerContext, wanted: dict[str, Any]) -> dict[str, Any]:  # noqa: C901
    """A new quest, every value checked. Discord roles are checked against
    Discord by the caller (they need the bot)."""
    title = one_line(wanted.get("title"), TITLE_MAX, "title")
    if not title:
        raise QuestError("Give the quest a title.")
    kind = wanted.get("kind")
    if kind not in KINDS and roleplay.feature_of(str(kind)) is None:
        raise QuestError("Pick what the quest asks for.")
    if kind not in allowed_kinds(ctx):
        raise QuestError(
            roleplay.unmeasurable(ctx, str(kind))
            or f"{ctx.name} doesn't keep stats files or count items, so its quests are about "
            "playtime, joins or a moderator's approval."
        )
    repeat = wanted.get("repeat") or "once"
    if repeat not in REPEATS:
        raise QuestError("Pick how often the quest comes back.")
    if kind == "advancement" and repeat != "once":
        raise QuestError("An advancement is earned once, so that quest can't come back.")
    if kind == "card" and repeat != "once":
        raise QuestError("A card is filled in once, so that quest can't come back.")
    if kind == "streak" and repeat == "daily":
        raise QuestError("A day holds only one login day, so a streak quest can't come back daily.")
    goal = ""
    if kind == "stat":
        goal = parse_stat(wanted.get("goal"))
    elif kind in ("advancement", "items"):
        goal = parse_id(
            wanted.get("goal"), "an advancement" if kind == "advancement" else "an item"
        )
    elif kind == "bounty":
        try:
            goal = check_name(str(wanted.get("goal") or ""), "java").lower()
        except PlayerActionError:
            raise QuestError("Write the Minecraft name of the player to defeat.") from None
    elif kind == "boss":
        try:
            goal = roleplay_extras.find_boss(wanted.get("goal")).key
        except roleplay_extras.ExtrasError as exc:
            raise QuestError(str(exc)) from None
    elif kind == "npc":
        goal = one_line(wanted.get("goal"), roleplay_extras.NPC_NAME_MAX, "NPC name").lower()
        if not goal:
            raise QuestError("Write the name of the NPC to talk to.")
    elif kind == "job":
        goal = job_of(wanted.get("goal"))
    elif kind == "skill":
        goal = skill_of(wanted.get("goal"))
    try:
        count = int(wanted["count"]) if wanted.get("count") is not None else 1
    except (TypeError, ValueError):
        count = 0
    top = {
        "items": MAX_ITEMS_HELD,
        "streak": STREAK_MOST.get(repeat),
        "job": joblevels.MAX_LEVEL,
        "skill": skillsmagic.MAX_LEVEL,
    }.get(kind) or MAX_COUNT
    if kind in ("advancement", "approval", "card", "town", "npc"):
        count = 1
    elif not 1 <= count <= top:
        raise QuestError(f"The number to reach goes from 1 to {top:,}.")
    rewards = check_rewards(wanted.get("rewards"), roleplay.reward_kinds(ctx))
    if kind == "bounty" and not any(r["kind"] == "money" for r in rewards):
        raise QuestError("A bounty is paid in coins: add a coin reward.")
    jobs = joblevels.job_names(ctx)
    named = [goal] if kind == "job" else []
    for job in named + [r["job"] for r in rewards if "job" in r]:
        if job not in jobs:
            raise QuestError(f"There's no {job} job here. The jobs are: {', '.join(jobs)}.")
    skills = skillsmagic.skill_names(ctx)
    for skill in ([goal] if kind == "skill" else []) + [
        r["skill"] for r in rewards if "skill" in r
    ]:
        if skill not in skills:
            raise QuestError(f"There's no {skill} skill here. The skills are: {', '.join(skills)}.")
    for reward in rewards:
        if reward["kind"] == "spell" and reward["item"] not in skillsmagic.spell_items(ctx):
            items = skillsmagic.spell_items(ctx)
            raise QuestError(
                f"Pick one of these: {', '.join(items)}."
                if items
                else "MagicSpells uses normal items to cast, so give another reward."
            )
        if reward["kind"] == "job_pay_boost" and reward["kind"] not in joblevels.rewards(ctx):
            raise QuestError("JobsAddon has no pay boost, so give job XP instead.")
        if reward["kind"] == "claim_blocks" and reward["kind"] not in landclaims.rewards(ctx):
            raise QuestError("Bonus claim blocks need GriefPrevention on a Paper server.")
        if reward["kind"] == "event_entry":
            try:
                roleplay_extras.entry_event(ctx, reward["event_id"])
            except roleplay_extras.ExtrasError as exc:
                raise QuestError(str(exc)) from None
    after = wanted.get("after")
    if after is not None and (not str(after).isdigit() or len(str(after)) > 9):
        raise QuestError("Pick the quest this one starts after.")
    story = one_line(wanted.get("story"), DETAILS_MAX, "story")
    if (story or wanted.get("choice")) and after is None:
        raise QuestError("Story text and choices are for a quest that starts after another one.")
    shared = bool(wanted.get("shared"))
    if shared and kind not in SHARED_KINDS:
        raise QuestError(
            "A server goal adds up everyone's numbers, so it counts a stat, playtime, joins, "
            "bounties, bosses, NPC talks, dungeons or events."
        )
    if shared and after is not None:
        raise QuestError(
            "Everyone works on a server goal at once, so it can't start after a quest."
        )
    return {
        "title": title,
        "details": one_line(wanted.get("details"), DETAILS_MAX, "details"),
        "kind": kind,
        "goal": goal,
        "count": count,
        "repeat": repeat,
        "ends_at": end_of(wanted.get("ends")),
        "rewards": rewards,
        "after_id": int(after) if after is not None else None,
        "story": story,
        "choice": int(bool(wanted.get("choice"))),
        "shared": int(shared),
    }
