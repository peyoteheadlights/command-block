"""Quest chains: a quest that starts after another opens for a player once
they finished that one, with its story told then. Quests marked as a choice
that start after the same quest are paths: a player takes only one. Starter
sets add their own chain. Against the fake Minecraft servers, no Discord bot."""

from __future__ import annotations

import pytest

from agent.quests import roleplay, rules
from tests.fake_discord import wait_for
from tests.test_discord_levels import ALEX, ALT
from tests.test_discord_quests import make
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401  (agent is a fixture)
from tests.test_roleplay_starter_sets import apply, vanilla  # noqa: F401  (vanilla is a fixture)

QUESTS = "/api/servers/test/quests"


def approve(agent, ctx, name, n):  # noqa: F811
    """The player sends a claim for approval quest n and it's approved."""
    say(agent, ctx, name, f"!claim {n}")
    say(agent, ctx, name, f"!claim {n}")
    claim = next(c for c in agent.get(QUESTS).json()["claims"] if c["quest_id"] == n)
    answer = agent.post(f"{QUESTS}/claims/{claim['id']}", json={"answer": "approve"})
    assert answer.status_code == 200, answer.text


# ------------------------------------------------------------ making a chain
def test_a_quest_can_start_after_another_with_story_and_a_choice(agent):  # noqa: F811
    first = make(agent, title="Find the village", kind="approval")
    second = make(
        agent, title="Meet the smith", after=first["id"], story="The smith waits.", choice=True
    )
    assert (second["after_id"], second["story"], second["choice"]) == (
        first["id"],
        "The smith waits.",
        1,
    )
    assert agent.get(QUESTS).json()["chains"] == [
        {"id": first["id"], "title": "Find the village", "depth": 0, "choice": False},
        {"id": second["id"], "title": "Meet the smith", "depth": 1, "choice": True},
    ]


def test_a_quest_that_isnt_in_a_chain_is_not_in_the_chain_view(agent):  # noqa: F811
    make(agent, title="Alone")
    assert agent.get(QUESTS).json()["chains"] == []


@pytest.mark.parametrize(
    "wanted, error",
    [
        ({"after": 999}, "There's no quest 999 going on here"),
        ({"story": "Once upon a time"}, "Story text and choices are for a quest that starts"),
        ({"choice": True}, "Story text and choices are for a quest that starts"),
    ],
)
def test_a_chain_needs_a_quest_going_on_here(agent, wanted, error):  # noqa: F811
    answer = agent.post(QUESTS, json={"title": "Next", "kind": "playtime", **wanted})
    assert answer.status_code == 400
    assert error in answer.json()["detail"]


def test_an_ended_quest_cant_be_started_after(agent):  # noqa: F811
    first = make(agent, title="Old")
    agent.delete(f"{QUESTS}/{first['id']}")
    answer = agent.post(QUESTS, json={"title": "Next", "kind": "playtime", "after": first["id"]})
    assert answer.status_code == 400


# ------------------------------------------------------------ playing a chain
def test_a_locked_quest_opens_when_the_one_before_is_finished(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    first = make(agent, title="Find the village", kind="approval")["id"]
    second = make(agent, title="Meet the smith", after=first, story="The smith waits.")["id"]
    say(agent, ctx, "Alex", "!quests")
    assert told(ctx, "Alex")[-1] == f"{second}. Meet the smith (locked)"
    say(agent, ctx, "Alex", f"!claim {second}")
    assert told(ctx, "Alex")[-1] == (
        f"Quest {second} opens after you finish quest {first}: Find the village."
    )
    approve(agent, ctx, "Alex", first)
    wait_for(lambda: "The smith waits." in told(ctx, "Alex"))
    said = told(ctx, "Alex")
    assert said[-2:] == [f"Quest {second} is open now: Meet the smith.", "The smith waits."]
    say(agent, ctx, "Alex", f"!claim {second}")
    assert told(ctx, "Alex")[-1].startswith(f"You joined quest {second}: Meet the smith.")


def test_taking_one_path_closes_the_other(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    first = make(agent, title="The crossroads", kind="approval")["id"]
    sword = make(agent, title="Sword", after=first, choice=True)["id"]
    magic = make(agent, title="Magic", after=first, choice=True)["id"]
    approve(agent, ctx, "Alex", first)
    wait_for(lambda: f"Quest {magic} is open now: Magic (pick one path)." in told(ctx, "Alex"))
    say(agent, ctx, "Alex", f"!claim {sword}")
    say(agent, ctx, "Alex", f"!claim {magic}")
    assert told(ctx, "Alex")[-1] == f"You took quest {sword}: Sword, so this path is closed."
    say(agent, ctx, "Alex", "!quests")
    assert told(ctx, "Alex")[-1] == f"{magic}. Magic (locked)"
    # Bob hasn't finished the first quest: both paths stay locked for him.
    say(agent, ctx, "Bob", "!quests")
    assert told(ctx, "Bob")[-2:] == [f"{sword}. Sword (locked)", f"{magic}. Magic (locked)"]


# ------------------------------------------------------------ starter chains
def test_each_starter_set_has_a_chain_every_server_can_check():
    for starter in roleplay.STARTER_SETS.values():
        assert starter.chain, starter.key
        for step in starter.chain:
            assert step["kind"] in ("playtime", "joins", "approval")
            assert len(step["title"]) <= rules.TITLE_MAX
    assert roleplay.STARTER_SETS["kids"].chain[0]["title"].startswith("Welcome tour")


def test_the_kids_set_adds_the_welcome_tour_once(vanilla):  # noqa: F811
    page = apply(vanilla, "kids")
    tour = [(c["title"], c["depth"], c["choice"]) for c in page["chains"]]
    assert tour == [
        ("Welcome tour: settle in", 0, False),
        ("Welcome tour: build a home", 1, False),
        ("Welcome tour: explorer path", 2, True),
        ("Welcome tour: builder path", 2, True),
    ]
    assert apply(vanilla, "kids")["chains"] == page["chains"]
