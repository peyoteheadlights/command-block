"""Server goals: one quest that everyone online works on together. Each
player's gain adds to one total; when it gets there, everyone who helped
gets the rewards. Java shows a bossbar, Bedrock the chat and menu line.
Against the fake Minecraft servers, no Discord bot."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent.discord import progress
from agent.quests.progress import Progress
from tests.fake_discord import wait_for
from tests.test_discord import core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines, make, rewards
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401  (agent is a fixture)

QUESTS = "/api/servers/test/quests"
CARL = "00000000-0000-0000-0000-0000000000c3"
CAKE = [{"kind": "item", "item": "cake", "count": 1}]


def joins(core, uuid, more):
    core.db.execute("UPDATE players SET sessions = sessions + ? WHERE uuid = ?", (more, uuid))


def check(agent):  # noqa: F811
    return call(agent, core_of(agent).quests.progress.check)


# ------------------------------------------------------------ making one
def test_a_server_goal_is_a_quest_marked_shared(agent):  # noqa: F811
    goal = make(agent, title="Join together", kind="joins", count=50, shared=True)
    assert (goal["shared"], goal["total"], goal["helpers"]) == (1, 0, 0)
    plain = make(agent, title="Alone", kind="joins")
    assert (plain["shared"], plain["total"]) == (0, None)


@pytest.mark.parametrize(
    "wanted, error",
    [
        ({"kind": "approval"}, "adds up everyone's numbers"),
        ({"kind": "advancement", "goal": "minecraft:story/mine_stone"}, "adds up everyone's"),
        ({"kind": "joins", "after": 1}, "can't start after a quest"),
    ],
)
def test_a_server_goal_counts_numbers_that_add_up(agent, wanted, error):  # noqa: F811
    make(agent, title="First", kind="approval")
    answer = agent.post(QUESTS, json={"title": "Goal", "shared": True, **wanted})
    assert answer.status_code == 400
    assert error in answer.json()["detail"]


# ------------------------------------------------------------ playing one
def test_everyone_online_adds_to_one_total_and_the_helpers_are_rewarded(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT), ("Carl", CARL))
    core = core_of(agent)
    n = make(agent, title="Join together", kind="joins", count=3, shared=True, rewards=CAKE)["id"]
    check(agent)  # everyone online is on it, counting from now
    joins(core, ALEX, 1)
    check(agent)
    say(agent, ctx, "Bob", "!quests")
    assert told(ctx, "Bob")[-1] == f"{n}. Join together (together 1 of 3)"
    joins(core, ALEX, 1)
    joins(core, ALT, 1)
    assert check(agent)
    for name in ("Alex", "Bob"):
        words = f"The server reached goal {n}: Join together! You helped."
        wait_for(lambda name=name, words=words: words in told(ctx, name))
    assert not any("reached goal" in words for words in told(ctx, "Carl"))  # added nothing
    wait_for(lambda: len(rewards(core, "done")) == 2)
    assert sorted(r["uuid"] for r in rewards(core)) == sorted([ALEX, ALT])
    [goal] = agent.get(QUESTS).json()["quests"]
    assert (goal["total"], goal["helpers"]) == (3, 2)
    # Each helper's own part is kept, not raised to the goal.
    assert {m["name"]: m["progress"] for m in goal["members"]} == {"Alex": 2, "Bob": 1, "Carl": 0}
    say(agent, ctx, "Carl", "!quests")
    assert told(ctx, "Carl")[-1] == f"{n}. Join together (reached)"
    # Reached once a period: more play adds nothing, nobody is rewarded again.
    joins(core, CARL, 5)
    check(agent)
    assert len(rewards(core)) == 2


def test_java_shows_a_bossbar_until_the_goal_is_reached(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    ctx.server.mc_version = "1.21.1"
    core = core_of(agent)
    n = make(agent, title="Join together", kind="joins", count=2, shared=True)["id"]
    bar = f"commandblock:goal_{n}"
    check(agent)
    sent = [line for line in lines(ctx) if line.startswith("> bossbar")]
    assert f'> bossbar add {bar} {{"text": "Together: Join together"}}' in sent
    assert f"> bossbar set {bar} max 2" in sent
    assert f"> bossbar set {bar} value 0" in sent
    assert f"> bossbar set {bar} players @a" in sent
    check(agent)  # nothing changed: nothing sent again
    assert len([line for line in lines(ctx) if line.startswith("> bossbar")]) == len(sent)
    joins(core, ALEX, 1)
    check(agent)
    sent = [line for line in lines(ctx) if line.startswith("> bossbar")]
    assert sent[-2:] == [f"> bossbar set {bar} value 1", f"> bossbar set {bar} players @a"]
    joins(core, ALEX, 1)
    check(agent)
    wait_for(lambda: f"> bossbar remove {bar}" in lines(ctx))


def test_ending_a_server_goal_removes_its_bar(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    ctx.server.mc_version = "1.21.1"
    n = make(agent, title="Join together", kind="joins", count=5, shared=True)["id"]
    check(agent)
    agent.delete(f"{QUESTS}/{n}")
    wait_for(lambda: f"> bossbar remove commandblock:goal_{n}" in lines(ctx))


@pytest.mark.parametrize(
    "dialect, version, shown",
    [("java", "1.21.1", True), ("java", "1.8.8", False), ("java", None, False)]
    + [("bedrock", "1.21.1", False)],
)
def test_the_bar_needs_java_with_bossbar(dialect, version, shown):
    ctx = SimpleNamespace(
        server=SimpleNamespace(mc_version=version),
        config=SimpleNamespace(server_type=SimpleNamespace(dialect=dialect)),
    )
    assert Progress._has_bar(ctx) is shown


# ------------------------------------------------------------ Discord
def goal_view(total, members):
    return {
        "id": 4,
        "title": "Mine iron",
        "details": "",
        "kind": "stat",
        "goal": "minecraft:mined minecraft:iron_ore",
        "count": 5000,
        "repeat": "weekly",
        "rewards": [],
        "shared": 1,
        "total": total,
        "helpers": len(members),
        "joined": len(members),
        "members": members,
    }


def test_the_board_shows_the_total_and_top_helpers():
    members = [
        {"discord_id": "123456789012345678", "name": "Alex", "progress": 3000, "finished_at": None},
        {"discord_id": "", "name": "Bob_*", "progress": 1000, "finished_at": None},
    ]
    words = progress.board([("Test", [goal_view(4000, members)])])
    assert "**4. Mine iron**: everyone together: mined iron ore ×5,000 · every week" in words
    assert "Together: ▰▰▰▰▰▰▰▰▱▱ 4,000/5,000" in words
    assert "Top helpers: <@123456789012345678>, Bob\\_\\*" in words
    assert "-# 2 helping, everyone online counts" in words
    reached = progress.board([("Test", [goal_view(5000, members)])])
    assert "▰▰▰▰▰▰▰▰▰▰ 5,000/5,000 · reached!" in reached


def test_quest_progress_says_what_the_member_added():
    goal = {**goal_view(0, []), "progress": 120, "finished_at": None, "times": 0}
    assert "you added 120 to the server goal" in progress.my_quests([goal], "Test")
