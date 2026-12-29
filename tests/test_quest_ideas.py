"""Quest ideas from players: "Let players suggest quests" is off until the
owner turns it on, then ideas from Discord (/quest suggest), the game's chat
(!suggest) and the Companion mod (/quests suggest) land in one list that
the owner and moderators with Manage quests answer."""

from __future__ import annotations

from pathlib import Path

from agent.quests import rules
from tests.test_discord import core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_helpers import add_helper
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401

ROOT = Path(__file__).parent.parent


def ideas(agent):  # noqa: F811
    return agent.get("/api/servers/test/quests").json()["suggestions"]


def turn(agent, on, **kw):  # noqa: F811
    return agent.put("/api/servers/test/quests/ideas", json={"on": on}, **kw)


def test_ideas_are_refused_until_the_owner_turns_them_on(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    core = core_of(agent)
    assert agent.get("/api/servers/test/quests").json()["player_ideas"] is False
    say(agent, ctx, "Alex", "!suggest Build a lighthouse")
    call(agent, core.quests.chat.asked, ctx, ALEX, "suggest Build a lighthouse")
    off = "The owner hasn't turned on quest ideas from players on Test Server."
    assert told(ctx, "Alex") == [off, off]
    try:
        core.quests.suggest(ctx, "123", "sam", "Idea", "", None)
    except rules.QuestError as exc:
        assert str(exc) == off
    else:
        raise AssertionError("a Discord idea got in while ideas are off")
    assert ideas(agent) == []


def test_ideas_from_every_place_land_in_one_list(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    core = core_of(agent)
    assert turn(agent, True).json()["player_ideas"] is True
    core.links.link(ALT, "Bob", "java", "test", "555", "bobby", "test")
    say(agent, ctx, "Alex", "!suggest Build a lighthouse")
    call(agent, core.quests.chat.asked, ctx, ALT, "suggest Race to the End")
    core.quests.suggest(ctx, "123", "sam", "Fish 50 cod", "by the lake", "9")
    assert told(ctx, "Alex") == [
        "Thanks! The owner and moderators of Test Server will see your idea."
    ]
    listed = ideas(agent)
    assert [(i["title"], i["discord_name"]) for i in listed] == [
        ("Build a lighthouse", "Alex"),
        ("Race to the End", "Bob"),
        ("Fish 50 cod", "sam"),
    ]
    # Bob is linked, so his idea counts as his Discord member's.
    assert [i["discord_id"] for i in listed] == [rules.GAME_PLAYER + ALEX, "555", "123"]
    # Answered the same way as a Discord idea.
    made = agent.post(
        "/api/servers/test/quests",
        json={"title": "Lighthouse", "kind": "approval", "suggestion_id": listed[0]["id"]},
    )
    assert [i["title"] for i in made.json()["suggestions"]] == ["Race to the End", "Fish 50 cod"]
    assert (
        agent.delete(f"/api/servers/test/quests/suggestions/{listed[1]['id']}").status_code == 200
    )


def test_a_player_has_the_same_cap_in_the_game(agent, monkeypatch):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, True)
    for n in range(rules.SUGGESTIONS_PER_MEMBER + 1):
        say(agent, ctx, "Alex", f"!suggest Idea {n}")
    assert len(ideas(agent)) == rules.SUGGESTIONS_PER_MEMBER
    assert told(ctx, "Alex")[-1].startswith(f"You have {rules.SUGGESTIONS_PER_MEMBER} ideas")


def test_suggest_with_no_idea_says_how(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, True)
    say(agent, ctx, "Alex", "!suggest")
    call(agent, core_of(agent).quests.chat.asked, ctx, ALEX, "suggest")
    call(agent, core_of(agent).quests.chat.asked, ctx, ALEX, "dance")
    assert told(ctx, "Alex") == [
        "Say !suggest and your quest idea, like !suggest Build a lighthouse.",
        "Say /quests suggest and your quest idea, like /quests suggest Build a lighthouse.",
        "/quests lists the quests here. /quests claim 1 claims quest 1.",
        "/quests suggest and your idea sends a quest idea.",
        "/quests top shows the leaderboards.",
    ]
    assert ideas(agent) == []


def test_turning_it_off_keeps_the_ideas_already_sent(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, True)
    say(agent, ctx, "Alex", "!suggest Build a lighthouse")
    page = turn(agent, False).json()
    assert page["player_ideas"] is False
    assert [i["title"] for i in page["suggestions"]] == ["Build a lighthouse"]


def test_only_the_owner_and_manage_quests_change_the_setting(agent):  # noqa: F811
    owner = dict(agent.headers)
    sam = add_helper(agent, owner, servers=["test"])
    assert turn(agent, True, headers=sam).status_code == 403
    agent.put("/api/accounts/sam", json={"grants": {"test": ["quests.manage"]}}, headers=owner)
    assert turn(agent, True, headers=sam).json()["player_ideas"] is True


def test_the_route_is_in_both_route_lists():
    for app in ("desktop", "mobile"):
        routes = (ROOT / app / "api-routes.txt").read_text().splitlines()
        assert "PUT /api/servers/{server_id}/quests/ideas" in routes, app
