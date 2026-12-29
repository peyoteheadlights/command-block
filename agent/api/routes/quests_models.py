"""What the routes in quests.py accept and answer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ...quests import Kind
from ..models import Open, QuestReward


class NewQuest(BaseModel):
    title: str = Field(max_length=200)
    details: str = Field("", max_length=600)
    kind: Kind
    goal: str = Field("", max_length=100)
    count: int = Field(1, ge=1, le=100_000)
    repeat: Literal["once", "daily", "weekly", "monthly", "yearly"] = "once"
    ends: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    rewards: list[QuestReward] = Field(default_factory=list, max_length=5)
    # A chain: opens for a player once they finished this quest.
    after: int | None = Field(None, ge=1)
    story: str = Field("", max_length=600)
    choice: bool = False
    # A server goal: everyone online adds to one total.
    shared: bool = False
    # Made from a member's /quest suggest: that idea is answered and removed.
    suggestion_id: int | None = None


class PlayerIdeas(BaseModel):
    # "Let players suggest quests".
    on: bool


class GuideTurn(BaseModel):
    on: bool


class GuideSection(BaseModel):
    # None: mark the section read as it is. Empty: Command Block's text again.
    # Checked again in agent/quests/playerguide.py (SECTION_MAX).
    text: str | None = Field(None, max_length=2000)


class SuggestedDismiss(BaseModel):
    # A suggested quest's key ("kind|goal") from the quests page.
    key: str = Field(max_length=300)


class FeatureTurn(BaseModel):
    on: bool
    # Which option to use, for a feature that has more than one (like
    # Origins for Races); left out keeps the feature's own.
    mod: str | None = Field(None, max_length=40)


class FeatureInstall(BaseModel):
    card: str = Field(max_length=40)


class FeatureSwap(BaseModel):
    # mod: the option key to swap to, or null for the feature's own. Without
    # confirm only the preview comes back; card: the download card's id when
    # the preview had one.
    mod: str | None = Field(None, max_length=40)
    card: str | None = Field(None, max_length=40)
    confirm: bool = False


class MoneySettings(BaseModel):
    # Left out: stays as it is. agent/quests/coins.py checks each value.
    name: str | None = Field(None, max_length=40)
    daily_cap: int | None = None
    shop: bool | None = None


class BoardSettings(BaseModel):
    # Left out: stays as it is. agent/quests/leaderboards.py checks each value.
    names: bool | None = None
    sidebar: str | None = Field(None, max_length=20)
    seasons: str | None = Field(None, max_length=20)


class SeasonEnd(BaseModel):
    # The apps ask first in every mode; without confirm nothing ends.
    confirm: bool = False


class MoneySource(BaseModel):
    # The apps ask first in every mode; without confirm nothing moves.
    source: str = Field(max_length=40)
    confirm: bool = False


class RaceIn(BaseModel):
    # No key: a new race. agent/quests/characters.py checks each value.
    key: str | None = Field(None, max_length=40)
    name: str = Field(max_length=40)
    stats: dict[str, int] = Field(default_factory=dict)


class RaceSettings(BaseModel):
    races: list[RaceIn] = Field(max_length=12)
    name_tag_only: bool = False


class BossSummon(BaseModel):
    boss: str = Field(max_length=40)
    player: str = Field(max_length=17)


class QuestAnswer(BaseModel):
    answer: Literal["approve", "refuse"]


class QuestsPage(Open):
    """Everything the Roleplay and Quests page shows for one server."""

    quests: list[dict[str, Any]] = Field(
        description="Quests going on: id, title, details, kind, goal, count, repeat, ends_at, "
        "paused (why nothing is counted now, or null), rewards, period, joined (players), "
        "saved_at (null unless from the stats files) and "
        "members (uuid, discord_id of the member who joined for them, name, progress, "
        "finished_at), after_id (the quest it starts after, or null), story (told to a player "
        "when it opens), choice (one path of a branch), shared (a server goal: everyone "
        "online adds to one total) and total (a server goal's total this period, else null)"
    )
    chains: list[dict[str, Any]] = Field(
        default_factory=list,
        description="The quests in a chain, in chain order: id, title, depth (0 for the "
        "first step) and choice",
    )
    claims: list[dict[str, Any]] = Field(
        description="/quest done and !claim claims waiting: id, quest_id, title, discord_name, note, "
        "screenshot (null for none), created_at"
    )
    suggestions: list[dict[str, Any]] = Field(
        description="Quest ideas from players, from Discord (/quest suggest) and the game "
        "(!suggest, /quests suggest): id, discord_name (the Minecraft name for an idea from the "
        "game), title, details, created_at"
    )
    player_ideas: bool = Field(
        False, description='"Let players suggest quests": players can send quest ideas'
    )
    suggested: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Suggested quests from installed mods' advancements and items and from "
        "Roleplay features that are on, only with goals this server can count: key (send it "
        "to dismiss), title, details, kind, goal, count, repeat, from (the mod or feature)",
    )
    player_guide: dict[str, Any] = Field(
        default_factory=dict,
        description='"Give players a guide": on, why_not (why this server can\'t get the '
        "written book, or null) and sections: key, title, text (what players read), generated "
        "(Command Block's text), edited, review (new since the guide was turned on: kept out "
        "of the book until someone saves it or marks it read)",
    )
    rewards: list[dict[str, Any]] = Field(
        description="Rewards not given yet, or sent without the server confirming: id, title, "
        "kind, value, state (waiting, sending, sent, failed), answer"
    )
    kinds: list[str] = Field(description="The quest kinds this server can check")
    features: list[dict[str, Any]] = Field(
        description="Every roleplay feature: key, name, sentence, built_in, mods, goals, "
        "rewards, on, state (off, on or greyed), reason (why it's greyed, or null), locked "
        "(why this account can't turn it on or off, or null) and options (other mods it can "
        "use on a mods server, checked on Modrinth: key, name, sentence, reason, and state: "
        "offered, greyed, unknown or in_use) and swap (the Mod used picker: uses (what it uses "
        "now, or null while off), to (what it can be swapped to here with each player's data "
        "carried over: key, or null for its own, and name) and not_moved (players whose data "
        "moves when they next join))"
    )
    sets: list[dict[str, Any]] = Field(
        description="The starter sets: key, name, sentence and features (names). Applying "
        "one only ticks its features; each can be unticked afterwards"
    )
    skipped: list[dict[str, str]] | None = Field(
        None,
        description="After POST /quests/sets/{key} turned a set on without a card only: the "
        "set's features that stay off here, name and reason",
    )
    money: dict[str, Any] = Field(
        description="The Money settings: name (the owner's word for the coins), daily_cap (the "
        "most coins one player gets from rewards in a day), shop (the coin shop is open), "
        "shop_items (item, count, price), max_reward (the most coins one reward pays), "
        "max_cap (the highest daily_cap allowed), rename_locked (why the name can't change, "
        "or null) and shop_reason (why there's no coin shop on this server, or null)"
    )
    boards: dict[str, Any] = Field(
        description="Leaderboards and seasons: names (Show names on boards), sidebar (the "
        "board on the in-game sidebar, or empty), seasons (monthly or manual), season (its "
        "number), started_at, boards (key, name, title the top players get, reason it's "
        "empty here or null, top: place, player, value), sidebar_reason (why the sidebar "
        "can't be used here, or null) and past (number, started_at, ended_at, winners: "
        "board, title, player, value)"
    )
    economy: dict[str, Any] = Field(
        description="Where the money is kept: source (coins, or the economy plugin's key), "
        "sources (the economy plugins Command Block can pay into and read back on this "
        "server: key, name, sentence, reason why it can't be picked now or null), left "
        "(players whose coins move when they next join) and check (players paid but not "
        "checked, to look at by hand)"
    )
    moved: dict[str, Any] | None = Field(
        None,
        description="After POST /quests/money/source only: moved (how many players), left, "
        "check and backup (the Before moving coins backup's name, or null)",
    )
    preview: dict[str, Any] | None = Field(
        None,
        description="After POST /quests/features/{key}/swap without confirm only: feature, "
        "from, to, players (uuid, player, before, after, note: why it isn't carried "
        "one-to-one, or null), notes, paused (titles of quests whose reward pauses after the "
        "swap) and backup (the backup made first). card is set too when the new mod needs "
        "downloading",
    )
    swapped: dict[str, Any] | None = Field(
        None,
        description="After POST /quests/features/{key}/swap with confirm only: to (the mod "
        "used now), moved (how "
        "many players), again (how many pick again), left (players moved when they next "
        "join) and backup (its name, or null)",
    )
    titles: list[dict[str, Any]] = Field(
        description="Titles players earned on this server: title, player, given_at"
    )
    bosses: list[dict[str, Any]] = Field(
        description="The bosses Boss events can summon: key, name, trophy (the item id)"
    )
    entry_events: list[dict[str, Any]] = Field(
        description="Entry-only events still coming up, for an event entry reward: id, title, "
        "starts_at"
    )
    races: dict[str, Any] = Field(
        description="Races: races (key, name, stats as percents), name_tag_only, note (why "
        "stats can't change here, or null), origins (true when the Origins mod gives the races, "
        "so these races aren't used), most (the biggest percent), stats (key, name) and "
        "picks (uuid, player, race, picked_at)"
    )
    cards: list[dict[str, Any]] = Field(
        description="Character cards: uuid, player, name, class, story"
    )
    said: str | None = Field(
        None, description="After summoning a boss: what happened (POST /quests/bosses only)"
    )
    jobs: list[str] = Field(
        [], description="The jobs a Jobs quest or reward can name here, lowercase"
    )
    skills: list[str] = Field(
        [], description="The skills a Skills quest or skill XP reward can name here, lowercase"
    )
    spells: list[str] = Field(
        [], description="The wands and spell books a spell reward can give here (item ids)"
    )
    card: dict[str, Any] | None = Field(
        None,
        description="After turning on a feature that needs a plugin or mod not here yet "
        "(PUT /quests/features/{key} only): the download card, and the feature stays off "
        "until POST /quests/features/{key}/install. id, feature, option (the option picked, or "
        "null), name, problem (why it can't be installed, or null), already_here (names) and "
        "mods (name, sentence, feature, license, loaders, source, page, players_need, "
        "java_only (Bedrock players through Geyser can't join with it), size, version, "
        "state: download or turn_on). After POST /quests/sets/{key} the card covers the "
        "whole starter set, installed with POST /quests/sets/{key}/install, and also has set "
        "(the set's key), turns_on (names of the features Install turns on) and skipped "
        "(name, reason: features in the set that can't run here and stay off)",
    )
    bot: bool = Field(description="The Discord bot is connected (needed for Discord roles)")
    guilds: list[dict[str, Any]] = Field(
        description="The Discord servers set up for this server: id, name, roles (id, name) "
        "and levels (as GET /discord/guilds/{id}/levels)"
    )
    guide: str = Field(
        description='What the "How quests work on this server" box explains: vanilla, '
        "plugins, mods or bedrock"
    )
    crossplay: bool = Field(description="Bedrock players join this Java server through Geyser")


class QuestScreenshot(Open):
    type: str = Field(description="png or jpg")
    image: str = Field(description="The picture, base64")
