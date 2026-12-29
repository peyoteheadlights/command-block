"""Titles, Bounties, Events and Boss events: the built-in roleplay features
that use vanilla commands only. Against the fake Minecraft server, which
answers team, tag and summon commands like vanilla."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from agent.quests import roleplay_extras, rules
from agent.quests.roleplay_extras import BOSSES, ExtrasError, team_of
from agent.quests.rules import QuestError, check_rewards
from tests.fake_discord import MEMBER_ID, wait_for
from tests.test_discord import console, core_of
from tests.test_discord_levels import ALEX, ALT, call, linked
from tests.test_discord_quests import lines, make, rewards
from tests.test_quests_chat import agent, joined  # noqa: F401
from tests.test_roleplay_features import page

FEATURE = "/api/servers/test/quests/features/{}"
HOUR = 3600.0


def turn(agent, key, on=True):  # noqa: F811
    answer = agent.put(FEATURE.format(key), json={"on": on})
    return answer


def pvp(ctx, on=True):
    path = Path(ctx.config.server_dir) / "server.properties"
    path.write_text(path.read_text() + f"pvp={'true' if on else 'false'}\n", encoding="utf-8")


def state(agent, key):  # noqa: F811
    return next(f for f in page(agent)["features"] if f["key"] == key)


def finished(agent, ctx, reward_list, uuid=ALEX, title="Prize", member=None):  # noqa: F811
    """The player (joined for ``member`` when given) finishes an approval
    quest with these rewards."""
    core = core_of(agent)
    quest = core.quests.get(
        "test", make(agent, title=title, kind="approval", rewards=reward_list)["id"]
    )

    async def finish():
        await core.quests.progress.row(quest, ctx, uuid, "once")
        core.db.execute(
            "UPDATE quest_progress SET discord_id = ? WHERE quest_id = ?", (member, quest["id"])
        )
        await core.quests.rewards.finish(quest, ctx, uuid, "once")

    call(agent, finish)
    return quest


def counting(agent, ctx, quest, uuid=ALEX):  # noqa: F811
    """The player is on the quest: counting starts now."""
    core = core_of(agent)
    found = core.quests.get("test", quest["id"])
    call(agent, core.quests.progress.row, found, ctx, uuid, rules.period_of(found["repeat"]))


def progress(core, quest):
    row = core.db.query_one(
        "SELECT progress FROM quest_progress WHERE quest_id = ?", (quest["id"],)
    )
    return row["progress"]


# ------------------------------------------------------------ titles
def test_a_title_is_checked_and_needs_titles_on():
    with pytest.raises(QuestError, match="Turn on Titles in Roleplay features first."):
        check_rewards([{"kind": "title", "title": "Dragon Slayer"}])
    found = check_rewards([{"kind": "title", "title": "  Dragon   Slayer "}], extra=("title",))
    assert found == [{"kind": "title", "title": "Dragon Slayer", "team": team_of("Dragon Slayer")}]
    for bad in ("", "Slayer!", "x" * 25, "a_b", '"; op Bob'):
        with pytest.raises(QuestError, match="up to 24 letters"):
            check_rewards([{"kind": "title", "title": bad}], extra=("title",))


def test_a_java_title_makes_its_team_once_and_joins_the_player(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    assert turn(agent, "titles").status_code == 200
    finished(agent, ctx, [{"kind": "title", "title": "Dragon Slayer"}])
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    team = team_of("Dragon Slayer")
    said = lines(ctx)
    assert any(f'team add {team} "Dragon Slayer"' in line for line in said)
    assert any(
        f'team modify {team} prefix {{"text": "[Dragon Slayer] ", "color": "gold"}}' in line
        for line in said
    )
    assert any(f"Added Alex to team [{team}]" in line for line in said)
    held = page(agent)["titles"]
    assert [(t["title"], t["player"]) for t in held] == [("Dragon Slayer", "Alex")]
    finished(agent, ctx, [{"kind": "title", "title": "Dragon Slayer"}], title="Again")
    wait_for(lambda: len(rewards(core, "done")) == 2)
    assert sum(f"team add {team}" in line for line in lines(ctx)) == 1


def test_a_removed_team_is_made_again_and_the_title_waits(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "titles")
    finished(agent, ctx, [{"kind": "title", "title": "Hero"}])
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    team = team_of("Hero")
    console(agent, f"team remove {team}")
    finished(agent, ctx, [{"kind": "title", "title": "Hero"}], title="Again")
    # The server answers "Unknown team": the title waits and the team is
    # made again before the next try.
    wait_for(
        lambda: (
            any("Unknown team" in line for line in lines(ctx))
            and [r["state"] for r in rewards(core)] == ["done", "waiting"]
        )
    )
    call(agent, core.quests.rewards.give_waiting, ctx)
    wait_for(lambda: [r["state"] for r in rewards(core)] == ["done", "done"])
    assert sum(f"team add {team}" in line for line in lines(ctx)) == 2


def test_bedrock_titles_are_a_tag():
    template = rules.BEDROCK_REWARDS["title"]
    assert template.command.format(name="Alex", team="cbt_1") == 'tag "Alex" add cbt_1'


def test_titles_are_kept_while_titles_is_off(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "titles")
    finished(agent, ctx, [{"kind": "title", "title": "Hero"}])
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    turn(agent, "titles", on=False)
    assert [t["title"] for t in page(agent)["titles"]] == ["Hero"]
    core.db.execute("UPDATE quest_rewards SET state = 'waiting'")
    call(agent, core.quests.rewards.give_waiting, ctx)
    assert [r["state"] for r in rewards(core)] == ["waiting"]


# ------------------------------------------------------------ bounties
def test_bounties_are_greyed_until_pvp_is_on(agent):  # noqa: F811
    ctx = core_of(agent).servers["test"]
    assert state(agent, "bounties")["state"] == "greyed"
    pvp(ctx, on=False)
    found = state(agent, "bounties")
    assert found["reason"] == "Bounties need PvP turned on in server.properties."
    assert turn(agent, "bounties").status_code == 400
    pvp(ctx)
    assert state(agent, "bounties")["state"] == "off"
    assert turn(agent, "bounties").status_code == 200


def test_a_bounty_names_a_player_and_pays_coins(agent):  # noqa: F811
    pvp(core_of(agent).servers["test"])
    turn(agent, "bounties")
    body = {"title": "Get Alex", "kind": "bounty", "goal": "Alex", "count": 1}
    answer = agent.post("/api/servers/test/quests", json=body)
    assert answer.status_code == 400
    assert answer.json()["detail"] == "A bounty is paid in coins: add a coin reward."
    turn(agent, "money")
    body["rewards"] = [{"kind": "money", "amount": 50}]
    for goal in ("", "not a name!"):
        answer = agent.post("/api/servers/test/quests", json={**body, "goal": goal})
        assert answer.status_code == 400, goal
    answer = agent.post("/api/servers/test/quests", json=body)
    assert answer.status_code == 200, answer.text
    assert answer.json()["quests"][-1]["goal"] == "alex"


def test_a_bounty_counts_the_killers_defeats_of_that_player(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Steve", ALT))
    pvp(ctx)
    turn(agent, "bounties")
    turn(agent, "money")
    quest = make(
        agent,
        title="Get Alex",
        kind="bounty",
        goal="Alex",
        count=2,
        rewards=[{"kind": "money", "amount": 50}],
    )
    core = core_of(agent)
    counting(agent, ctx, quest, ALT)
    console(agent, "fakeline Alex was slain by Steve")
    console(agent, "fakeline Steve was slain by Alex")  # not Alex's own bounty
    console(agent, "fakeline Alex fell from a high place")  # nobody did it
    wait_for(lambda: roleplay_extras.counted(core.db, "test", ALT, "bounty", "alex") == 1)
    call(agent, core.quests.progress.check)
    assert progress(core, quest) == 1
    # Off: deaths aren't counted and the quest is paused.
    turn(agent, "bounties", on=False)
    console(agent, "fakeline Alex was shot by Steve using [Bow]")
    console(agent, "fakeline Alex was slain by Bob")
    wait_for(lambda: any("slain by Bob" in line for line in lines(ctx)))
    assert roleplay_extras.counted(core.db, "test", ALT, "bounty", "alex") == 1
    turn(agent, "bounties")
    console(agent, "fakeline Alex was shot by Steve using [Bow]")
    wait_for(lambda: roleplay_extras.counted(core.db, "test", ALT, "bounty", "alex") == 2)
    call(agent, core.quests.progress.check)
    wait_for(lambda: rewards(core, "done"))
    assert any("Added 50 to" in line and "for Steve" in line for line in lines(ctx))


# ------------------------------------------------------------ events
def test_the_event_goal_counts_events_the_player_came_to(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    core = core_of(agent)
    linked(core, "Alex", ALEX)
    body = {"title": "Party", "kind": "event", "count": 1}
    assert agent.post("/api/servers/test/quests", json=body).status_code == 400
    turn(agent, "events")
    quest = make(agent, **body)
    counting(agent, ctx, quest)
    soon = time.time() + 2 * HOUR
    agent.post(
        "/api/servers/test/quests/events",
        json={"title": "Night", "starts_at": soon, "ends_at": soon + HOUR},
    )
    event = core.db.query_one("SELECT id FROM game_events")
    core.db.execute(
        "INSERT INTO event_attendance (event_id, discord_id, discord_name, attended, how) "
        "VALUES (?, ?, 'sam', 1, 'online')",
        (event["id"], MEMBER_ID),
    )
    call(agent, core.quests.progress.check)
    assert progress(core, quest) == 1


def test_an_entry_reward_opens_an_entry_only_event(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    core = core_of(agent)
    linked(core, "Alex", ALEX)
    soon = time.time() + 2 * HOUR
    night = {"title": "Night", "starts_at": soon, "ends_at": soon + HOUR, "entry_only": True}
    answer = agent.post("/api/servers/test/quests/events", json=night)
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Turn on Events in Roleplay features first."
    turn(agent, "events")
    answer = agent.post("/api/servers/test/quests/events", json=night)
    assert answer.status_code == 200, answer.text
    event = answer.json()["events"][-1]
    assert event["entry_only"] is True
    assert [e["id"] for e in page(agent)["entry_events"]] == [event["id"]]
    open_one = agent.post(
        "/api/servers/test/quests/events", json={**night, "title": "Open", "entry_only": False}
    ).json()["events"][-1]
    with pytest.raises(QuestError, match="entry-only: finish the quest"):
        core.game_events.rsvp("test", event["id"], MEMBER_ID, "sam", "going")
    entry = {"kind": "event_entry", "event_id": open_one["id"]}
    answer = agent.post(
        "/api/servers/test/quests", json={"title": "Key", "kind": "approval", "rewards": [entry]}
    )
    assert answer.json()["detail"] == "Open isn't entry-only, so anyone can come already."
    finished(agent, ctx, [{"kind": "event_entry", "event_id": event["id"]}])
    assert rewards(core) == []  # an entry needs a Discord member
    finished(agent, ctx, [entry | {"event_id": event["id"]}], title="Key", member=MEMBER_ID)
    wait_for(lambda: core.db.query("SELECT 1 FROM event_entries"))
    assert core.game_events.rsvp("test", event["id"], MEMBER_ID, "sam", "going")
    # Off, every event is open again.
    turn(agent, "events", on=False)
    assert core.game_events.rsvp("test", event["id"], "4000000000000000000", "bo", "going")


def test_a_double_reward_hour_doubles_items_and_coins(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "events")
    turn(agent, "money")
    finished(agent, ctx, [{"kind": "double_hour"}], title="Boost")
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    assert roleplay_extras.boosted(ctx, ALEX)
    finished(
        agent,
        ctx,
        [{"kind": "item", "item": "diamond", "count": 3}, {"kind": "money", "amount": 10}],
        title="Loot",
    )
    wait_for(lambda: len(rewards(core, "done")) == 3)
    said = lines(ctx)
    assert any("give Alex minecraft:diamond 6" in line for line in said)
    assert any("Added 20 to" in line for line in said)
    # A second hour adds on to the first.
    until = core.db.query_one("SELECT until FROM boosts")["until"]
    finished(agent, ctx, [{"kind": "double_hour"}], title="Boost 2")
    wait_for(lambda: len(rewards(core, "done")) == 4)
    assert core.db.query_one("SELECT until FROM boosts")["until"] == pytest.approx(until + HOUR)
    turn(agent, "events", on=False)
    assert not roleplay_extras.boosted(ctx, ALEX)


def test_events_rewards_wait_while_events_is_off(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "events")
    finished(agent, ctx, [{"kind": "double_hour"}])
    core = core_of(agent)
    wait_for(lambda: rewards(core))
    turn(agent, "events", on=False)
    core.db.execute("UPDATE quest_rewards SET state = 'waiting'")
    core.db.execute("DELETE FROM boosts")
    call(agent, core.quests.rewards.give_waiting, ctx)
    assert [r["state"] for r in rewards(core)] == ["waiting"]
    turn(agent, "events")
    wait_for(lambda: rewards(core, "done"))
    assert roleplay_extras.boosted(ctx, ALEX)


# ------------------------------------------------------------ boss events
def summon(agent, boss="bone_king", player="Alex"):  # noqa: F811
    return agent.post("/api/servers/test/quests/bosses", json={"boss": boss, "player": player})


def test_a_boss_is_summoned_next_to_a_player(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    answer = summon(agent)
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Turn on Boss events in Roleplay features first."
    turn(agent, "boss_events")
    answer = summon(agent)
    assert answer.status_code == 200, answer.text
    assert answer.json()["said"] == "Bone King is next to Alex."
    assert [b["name"] for b in answer.json()["bosses"]] == [b.name for b in BOSSES.values()]
    assert any(
        "execute at Alex run summon minecraft:wither_skeleton ~ ~ ~ "
        "{CustomName:'\"Bone King\"',CustomNameVisible:1b,Glowing:1b,PersistenceRequired:1b}"
        in line
        for line in lines(ctx)
    )
    assert summon(agent, player="Bob").json()["detail"] == "Bob isn't online."
    assert summon(agent, boss="Dragon").json()["detail"] == "Pick a boss from the list."
    assert summon(agent, player="a b").status_code == 400
    audit = core_of(agent).db.query("SELECT action, target FROM audit_log ORDER BY id")
    assert audit[-1]["action"] == "boss_summoned" or any(
        a["action"] == "boss_summoned" for a in audit
    )


def test_from_1_21_5_the_boss_name_is_a_text_component(agent, monkeypatch):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "boss_events")
    monkeypatch.setattr(ctx.server, "mc_version", "1.21.5")
    assert summon(agent, boss="Storm Creeper").status_code == 200
    assert any('{CustomName:"Storm Creeper",' in line for line in lines(ctx))


def test_defeating_a_boss_counts_and_gives_its_trophy(agent):  # noqa: F811
    ctx = joined(agent, ("Steve", ALT))
    turn(agent, "boss_events")
    assert (
        agent.post(
            "/api/servers/test/quests", json={"title": "x", "kind": "boss", "goal": "Dragon"}
        ).json()["detail"]
        == "Pick a boss from the list."
    )
    quest = make(
        agent,
        title="King",
        kind="boss",
        goal="Bone King",
        count=1,
        rewards=[{"kind": "trophy", "boss": "bone_king"}],
    )
    assert quest["goal"] == "bone_king"
    core = core_of(agent)
    counting(agent, ctx, quest, ALT)
    named = "Named entity WitherSkeleton['Bone King'/12, l='ServerLevel[world]', x=1.0] died: "
    console(agent, f"fakeline {named}Rotten King was slain by Steve")  # not this boss
    console(agent, f"fakeline {named}Bone King was slain by Steve")
    wait_for(lambda: roleplay_extras.counted(core.db, "test", ALT, "boss", "bone_king") == 1)
    call(agent, core.quests.progress.check)
    wait_for(lambda: rewards(core, "done"))
    assert any("give Steve minecraft:wither_skeleton_skull 1" in line for line in lines(ctx))
    assert roleplay_extras.counted(core.db, "test", ALT, "boss", "rotten_king") == 1


def test_boss_events_and_bounties_are_java_only():
    from agent.quests import roleplay

    for key in ("bounties", "boss_events"):
        assert roleplay.FEATURES[key].dialects == ("java",)


def test_the_boss_list_is_checked_and_bad_input_refused():
    with pytest.raises(ExtrasError):
        roleplay_extras.find_boss("wither")
    assert roleplay_extras.find_boss("bone king").key == "bone_king"


def test_the_route_is_in_the_phones_route_list():
    routes = Path(__file__).parent.parent / "mobile" / "api-routes.txt"
    assert "POST /api/servers/{server_id}/quests/bosses" in routes.read_text().splitlines()


def test_discord_words_for_the_new_kinds():
    from agent.discord import progress as words

    for kind, goal in (("bounty", "steve"), ("boss", "bone_king"), ("event", "")):
        assert words.task({"kind": kind, "count": 2, "goal": goal})
    given = [
        {"kind": "title", "title": "Hero"},
        {"kind": "trophy", "item": "minecraft:wither_skeleton_skull"},
        {"kind": "event_entry", "event_id": 1},
        {"kind": "double_hour"},
    ]
    assert words.rewards(given) == (
        "the title Hero, a wither skeleton skull trophy, entry to an event, "
        "an hour of double rewards"
    )
