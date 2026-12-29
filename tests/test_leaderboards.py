"""Leaderboards and seasons: top 10 lists from numbers Command Block
already keeps, shown with !top, on the sidebar, in the apps and on Discord.
A season ends monthly or when the owner ends it; the top players get a
title and the boards start again. Against the fake Minecraft servers, no
Discord bot."""

from __future__ import annotations

import time

import pytest

from agent.discord import progress
from agent.quests import leaderboards, roleplay
from tests.fake_discord import wait_for
from tests.test_coins import money_on, paid
from tests.test_discord import core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines, make
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401  (agent is a fixture)
from tests.test_roleplay_starter_sets import vanilla  # noqa: F401  (a fixture)

QUESTS = "/api/servers/test/quests"
BOARDS = f"{QUESTS}/boards"


def finish(agent, ctx, uuid, title="Help out"):  # noqa: F811
    """The player finishes a new approval quest."""
    core = core_of(agent)
    quest = core.quests.get("test", make(agent, title=title, kind="approval")["id"])

    async def done():
        await core.quests.progress.row(quest, ctx, uuid, "once")
        await core.quests.rewards.finish(quest, ctx, uuid, "once")

    call(agent, done)


def boards(agent):  # noqa: F811
    return agent.get(QUESTS).json()["boards"]


def board(agent, key):  # noqa: F811
    return next(b for b in boards(agent)["boards"] if b["key"] == key)


# ------------------------------------------------------------ ranking
def test_a_board_counts_since_the_season_started_and_ties_share_a_place():
    totals = {"a": 9, "b": 5, "c": 5, "d": 2, "e": 1}
    start = {"a": 2, "d": 2, "e": 0}
    known = {"a": "Alex", "b": "Bob", "c": "Carl"}
    rows = leaderboards.ranked(totals, start, known)
    assert [(r["place"], r["player"], r["value"]) for r in rows] == [
        (1, "Alex", 7),
        (2, "Bob", 5),
        (2, "Carl", 5),
        (4, "e", 1),  # no name known: the uuid, never a guess
    ]  # d did nothing this season: not on the board


# ------------------------------------------------------------ !top and the apps
def test_top_in_chat_shows_the_board_and_the_players_place(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    finish(agent, ctx, ALEX, "One")
    finish(agent, ctx, ALEX, "Two")
    finish(agent, ctx, ALT, "Three")
    say(agent, ctx, "Bob", "!top")
    assert told(ctx, "Bob")[-4:] == [
        "Season 1, Quests done:",
        "1. Alex: 2",
        "2. Bob: 1",
        "You're number 2 with 1.",
    ]
    say(agent, ctx, "Alex", "!top coins")  # Money is off: no coins board
    assert told(ctx, "Alex")[-1] == "Say !top and one of: quests."
    top = board(agent, "quests")["top"]
    assert top == [
        {"place": 1, "player": "Alex", "value": 2},
        {"place": 2, "player": "Bob", "value": 1},
    ]
    coins = board(agent, "coins")
    assert coins["top"] == [] and coins["reason"] == (
        "Turn on Money in Roleplay features to fill this board."
    )


def test_coins_earned_counts_money_rewards(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    paid(agent, ctx, 40)
    paid(agent, ctx, 2, title="More coins")
    assert board(agent, "coins")["top"] == [{"place": 1, "player": "Alex", "value": 42}]
    say(agent, ctx, "Alex", "!top")
    assert told(ctx, "Alex")[-1] == "More boards: !top coins"


def test_with_names_off_chat_shows_only_the_numbers(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    finish(agent, ctx, ALEX)
    assert agent.put(BOARDS, json={"names": False}).status_code == 200
    say(agent, ctx, "Alex", "!top")
    assert "1. A player: 1" in told(ctx, "Alex")
    assert not any("Alex" in line for line in told(ctx, "Alex"))
    assert call(agent, core_of(agent).quests.boards.tops, ctx) == []  # nothing on Discord


# ------------------------------------------------------------ seasons
def test_ending_a_season_crowns_the_top_players_and_starts_again(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    finish(agent, ctx, ALEX, "One")
    finish(agent, ctx, ALEX, "Two")
    finish(agent, ctx, ALT, "Three")
    answer = agent.post(f"{BOARDS}/season", json={})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Ending the season needs a yes first."
    answer = agent.post(f"{BOARDS}/season", json={"confirm": True})
    assert answer.status_code == 200, answer.text
    now = answer.json()["boards"]
    assert now["season"] == 2 and board(agent, "quests")["top"] == []
    [ended] = now["past"]
    assert ended["number"] == 1 and ended["ended_at"]
    assert ended["winners"] == [
        {"board": "Quests done", "title": "Quest Champion", "player": "Alex", "value": 2}
    ]
    core = core_of(agent)
    held = core.db.query("SELECT uuid, title FROM titles_held WHERE title = 'Quest Champion'")
    assert [(r["uuid"], r["title"]) for r in held] == [(ALEX, "Quest Champion")]
    [title] = [
        r for r in core.quests.rewards.of_server("test", ("waiting",)) if r["kind"] == "title"
    ]
    assert (title["uuid"], title["title"]) == (ALEX, "Leaderboard season")  # waits for Titles
    words = "Season 1 ended. The boards start again now! Top players: Alex (Quest Champion)"
    wait_for(lambda: words in told(ctx, "Bob"))
    # Nothing is taken away: the new season counts only what's done next.
    finish(agent, ctx, ALT, "Four")
    assert board(agent, "quests")["top"] == [{"place": 1, "player": "Bob", "value": 1}]


def test_monthly_seasons_end_when_the_month_changes(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    core = core_of(agent)
    assert agent.put(BOARDS, json={"seasons": "weekly"}).status_code == 400
    assert agent.put(BOARDS, json={"seasons": "monthly"}).status_code == 200
    call(agent, core.quests.boards.tick)
    assert boards(agent)["season"] == 1  # started this month
    core.db.execute("UPDATE board_seasons SET started_at = ?", (time.time() - 40 * 86400,))
    finish(agent, ctx, ALEX)
    call(agent, core.quests.boards.tick)
    now = boards(agent)
    assert now["season"] == 2 and now["past"][0]["winners"][0]["player"] == "Alex"
    call(agent, core.quests.boards.tick)
    assert boards(agent)["season"] == 2  # once a month only


def test_starter_sets_set_show_names(vanilla):  # noqa: F811
    assert [s.names for s in roleplay.STARTER_SETS.values()] == [False, True, True, None]
    assert vanilla.post(f"{QUESTS}/sets/kids").status_code == 200
    assert boards(vanilla)["names"] is False
    assert vanilla.post(f"{QUESTS}/sets/friends").status_code == 200
    assert boards(vanilla)["names"] is True


# ------------------------------------------------------------ the sidebar
def sent(ctx):
    return [line for line in lines(ctx) if line.startswith("> ") and "cb_top" in line]


def test_the_sidebar_shows_a_board_and_sends_only_changes(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    ctx.server.mc_version = "1.21.1"
    finish(agent, ctx, ALEX)
    answer = agent.put(BOARDS, json={"sidebar": "quests"})
    assert answer.status_code == 200, answer.text
    wait_for(lambda: "> scoreboard players set Alex cb_top 1" in sent(ctx))
    assert sent(ctx) == [
        '> scoreboard objectives add cb_top dummy "Quests done"',
        "> scoreboard objectives setdisplay sidebar cb_top",
        "> scoreboard players set Alex cb_top 1",
    ]
    call(agent, core_of(agent).quests.boards.tick)  # nothing changed: nothing sent
    assert len(sent(ctx)) == 3
    agent.put(BOARDS, json={"sidebar": ""})
    wait_for(lambda: sent(ctx)[-1] == "> scoreboard objectives remove cb_top")


@pytest.mark.parametrize(
    "version, wanted, error",
    [
        ("1.12.2", {"sidebar": "quests"}, "The sidebar needs Minecraft 1.13 or newer"),
        (None, {"sidebar": "quests"}, "Start Test Server once"),
        ("1.21.1", {"sidebar": "coins"}, "Turn on Money in Roleplay features"),
        ("1.21.1", {"sidebar": "nope"}, "There's no board with that name."),
        ("1.21.1", {"names": False, "sidebar": "quests"}, "turn on Show names on boards first"),
    ],
)
def test_the_sidebar_says_why_it_cant_be_used(agent, version, wanted, error):  # noqa: F811
    core_of(agent).servers["test"].server.mc_version = version
    answer = agent.put(BOARDS, json=wanted)
    assert answer.status_code == 400 and error in answer.json()["detail"]


def test_turning_names_off_turns_the_sidebar_off(agent):  # noqa: F811
    core_of(agent).servers["test"].server.mc_version = "1.21.1"
    assert agent.put(BOARDS, json={"sidebar": "quests"}).status_code == 200
    assert agent.put(BOARDS, json={"names": False}).json()["boards"]["sidebar"] == ""


# ------------------------------------------------------------ Discord
def test_the_discord_board_shows_the_top_three_of_each_board():
    tops = [("Test", [("Quests done", ["Alex 3", "Bob_* 1"])]), ("Other", [])]
    words = progress.board([("Test", [])], tops=tops)
    assert "**Leaderboards** (this season, !top in the game)" in words
    assert "Test, Quests done: Alex 3, Bob\\_\\* 1" in words
    assert "Leaderboards" not in progress.board([("Test", [])], tops=[("Test", [])])


def test_season_titles_fit_the_title_rules():
    for b in leaderboards.BOARDS.values():
        assert roleplay.FEATURES.get(b.feature or "money")
        assert leaderboards.roleplay_extras.check_title(b.title)["title"] == b.title
