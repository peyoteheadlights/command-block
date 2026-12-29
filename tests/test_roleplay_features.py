"""Roleplay features on the Roleplay and Quests page: the one list of
features, all off on a new server, greyed with the true reason where one
can't run, and turned on or off with Manage quests plus Manage mods. Daily
rewards adds the "Log in N days in a row" goal; turning it off pauses its
quests and keeps what players earned."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

import pytest

from agent.quests import roleplay
from agent.quests.rules import period_of
from tests.conftest import build_bedrock_config, build_config
from tests.test_discord import core_of, signed_in
from tests.test_discord_levels import ALEX, call
from tests.test_discord_quests import make
from tests.test_helpers import add_helper

FEATURES = "/api/servers/{}/quests/features/daily_rewards"


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    client = signed_in(build_config(tmp_path), monkeypatch)
    yield client
    client.__exit__(None, None, None)


def turn(agent, on, server="test", **kwargs):
    return agent.put(FEATURES.format(server), json={"on": on}, **kwargs)


def page(agent, server="test"):
    answer = agent.get(f"/api/servers/{server}/quests")
    assert answer.status_code == 200, answer.text
    return answer.json()


def daily(found):
    return next(f for f in found["features"] if f["key"] == "daily_rewards")


def days_ago(n, hour=12):
    day = datetime.date.today() - datetime.timedelta(days=n)
    return datetime.datetime.combine(day, datetime.time(hour)).timestamp()


def logged_in(core, server_id, name, uuid, *days):
    """The player was on the server on each of these days ago."""
    for n in days:
        core.db.execute(
            "INSERT INTO player_sessions (server_id, username, uuid, joined_at, left_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (server_id, name, uuid, days_ago(n), days_ago(n) + 600),
        )


def player(core, server_id, name, uuid):
    core.db.execute(
        "INSERT INTO players (server_id, username, uuid, first_seen, last_seen, total_seconds, "
        "sessions) VALUES (?, ?, ?, 1, 1, 0, 0)",
        (server_id, name, uuid),
    )


def on_quest(agent, ctx, quest, uuid, since_days=0):
    """The player joins the quest; counting starts ``since_days`` ago."""
    core = core_of(agent)
    found = core.quests.get(ctx.server_id, quest["id"])
    period = period_of(found["repeat"])
    call(agent, core.quests.progress.row, found, ctx, uuid, period)
    start = (datetime.date.today() - datetime.timedelta(days=since_days)).toordinal()
    core.db.execute(
        "UPDATE quest_progress SET baseline = ? WHERE quest_id = ? AND uuid = ?",
        (json.dumps({uuid: start}), quest["id"], uuid),
    )
    return period


def progress(core, quest, uuid):
    row = core.db.query_one(
        "SELECT progress, finished_at FROM quest_progress WHERE quest_id = ? AND uuid = ?",
        (quest["id"], uuid),
    )
    return row["progress"], row["finished_at"]


# ------------------------------------------------------------ the list
def test_every_feature_is_off_on_a_new_server_and_listed(agent):
    found = page(agent)
    assert [f["key"] for f in found["features"]] == list(roleplay.FEATURES)
    assert not any(f["on"] for f in found["features"])
    # The test server has no server.properties, so whether PvP is on is unknown,
    # and it isn't a Paper server, which Player shops and Towns need.
    states = {f["key"]: f["state"] for f in found["features"]}
    greyed = dict.fromkeys(("bounties", "player_shops", "towns"), "greyed")
    assert states == {**dict.fromkeys(roleplay.FEATURES, "off"), **greyed}
    feature = daily(found)
    assert feature["name"] == "Daily rewards"
    assert feature["sentence"]
    assert feature["built_in"] and feature["mods"] == []
    assert feature["goals"] == ["streak"]
    assert feature["reason"] is None and feature["locked"] is None
    assert "streak" not in found["kinds"]


def test_turning_daily_rewards_on_adds_its_goal_and_off_hides_it(agent):
    answer = turn(agent, True)
    assert answer.status_code == 200, answer.text
    assert daily(answer.json())["state"] == "on"
    assert "streak" in answer.json()["kinds"]
    answer = turn(agent, False)
    assert daily(answer.json())["state"] == "off"
    assert "streak" not in answer.json()["kinds"]
    audit = core_of(agent).db.query("SELECT action FROM audit_log ORDER BY id")
    assert [r["action"] for r in audit][-2:] == ["roleplay_feature_on", "roleplay_feature_off"]


def test_the_editor_refuses_a_streak_quest_while_its_feature_is_off(agent):
    answer = agent.post(
        "/api/servers/test/quests", json={"title": "Week", "kind": "streak", "count": 3}
    )
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Turn on Daily rewards in Roleplay features first."


def test_a_streak_counts_no_more_days_than_its_period_holds(agent):
    turn(agent, True)
    for repeat, most in (("weekly", 7), ("monthly", 28), ("once", 365)):
        body = {"title": "Streak", "kind": "streak", "count": most + 1, "repeat": repeat}
        answer = agent.post("/api/servers/test/quests", json=body)
        assert answer.status_code == 400, repeat
        assert f"1 to {most}" in answer.json()["detail"]
    answer = agent.post(
        "/api/servers/test/quests",
        json={"title": "Streak", "kind": "streak", "count": 1, "repeat": "daily"},
    )
    assert answer.status_code == 400
    assert "daily" in answer.json()["detail"]


def test_an_unknown_feature_is_not_found(agent):
    answer = agent.put("/api/servers/test/quests/features/nope", json={"on": True})
    assert answer.status_code == 404


# ------------------------------------------------------------ greyed
def test_a_feature_that_cant_run_is_greyed_with_its_reason(agent, monkeypatch):
    ctx = core_of(agent).servers["test"]
    picky = roleplay.Feature(
        key="picky",
        name="Picky",
        sentence="Only on 26.3 with PvP on.",
        goals=("picky_goal",),
        versions=("26.3",),
        pvp=True,
        reasons={"versions": "It needs Minecraft 26.3.", "pvp": "It needs PvP on."},
    )
    monkeypatch.setitem(roleplay.FEATURES, "picky", picky)
    monkeypatch.setattr(ctx.server, "mc_version", None)
    # No version read yet: that is the reason, never a guess.
    found = next(f for f in page(agent)["features"] if f["key"] == "picky")
    assert found["state"] == "greyed"
    assert (
        found["reason"] == "Start Test Server once so Command Block can read its Minecraft version."
    )
    monkeypatch.setattr(ctx.server, "mc_version", "1.21.1")
    found = next(f for f in page(agent)["features"] if f["key"] == "picky")
    assert found["reason"] == "It needs Minecraft 26.3."
    monkeypatch.setattr(ctx.server, "mc_version", "26.3")
    monkeypatch.setattr(ctx.server, "_read_properties", lambda: {})
    found = next(f for f in page(agent)["features"] if f["key"] == "picky")
    assert found["reason"] == "Command Block can't read whether PvP is on for Test Server."
    monkeypatch.setattr(ctx.server, "_read_properties", lambda: {"pvp": "false"})
    answer = agent.put("/api/servers/test/quests/features/picky", json={"on": True})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Picky can't run on Test Server: It needs PvP on."
    # Its goal stays out of the editor, refused with the same reason.
    assert "picky_goal" not in page(agent)["kinds"]
    monkeypatch.setattr(ctx.server, "_read_properties", lambda: {"pvp": "true"})
    assert turn(agent, True).status_code == 200
    answer = agent.put("/api/servers/test/quests/features/picky", json={"on": True})
    assert answer.status_code == 200
    assert "picky_goal" in answer.json()["kinds"]


def test_a_rule_without_its_reason_is_refused():
    with pytest.raises(ValueError, match="say why"):
        roleplay.Feature(key="x", name="X", sentence="X.", server_types=("mods",))


# ------------------------------------------------------------ who may turn them
def test_turning_features_needs_manage_mods_too(agent):
    owner = dict(agent.headers)
    sam = add_helper(agent, owner, servers=["test"])
    agent.put("/api/accounts/sam", json={"grants": {"test": ["quests.manage"]}}, headers=owner)
    feature = daily(agent.get("/api/servers/test/quests", headers=sam).json())
    assert feature["locked"] == "Turning roleplay features on or off needs Manage mods too."
    assert turn(agent, True, headers=sam).status_code == 403
    grants = {"test": ["quests.manage", "mods.manage"]}
    agent.put("/api/accounts/sam", json={"grants": grants}, headers=owner)
    answer = turn(agent, True, headers=sam)
    assert answer.status_code == 200, answer.text
    assert daily(answer.json())["locked"] is None


# ------------------------------------------------------------ counting and pausing
def test_a_login_streak_finishes_and_gives_its_reward(agent):
    core = core_of(agent)
    ctx = core.servers["test"]
    turn(agent, True)
    quest = make(
        agent,
        title="Three days",
        kind="streak",
        count=3,
        rewards=[{"kind": "item", "item": "diamond", "count": 2}],
    )
    player(core, "test", "Alex", ALEX)
    on_quest(agent, ctx, quest, ALEX, since_days=5)
    logged_in(core, "test", "Alex", ALEX, 4, 2, 1)  # a gap on day 3: the streak is 2
    call(agent, core.quests.progress.check)
    assert progress(core, quest, ALEX) == (2, None)
    logged_in(core, "test", "Alex", ALEX, 3)
    call(agent, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 4
    assert progress(core, quest, ALEX)[1] is not None
    owed = core.db.query("SELECT kind, value, state FROM quest_rewards")
    assert [(r["kind"], json.loads(r["value"])["item"]) for r in owed] == [
        ("item", "minecraft:diamond")
    ]


def test_days_before_joining_the_quest_dont_count(agent):
    core = core_of(agent)
    ctx = core.servers["test"]
    turn(agent, True)
    quest = make(agent, title="Two days", kind="streak", count=2)
    player(core, "test", "Alex", ALEX)
    on_quest(agent, ctx, quest, ALEX, since_days=0)
    logged_in(core, "test", "Alex", ALEX, 2, 1, 0)
    call(agent, core.quests.progress.check)
    assert progress(core, quest, ALEX) == (1, None)


def test_off_pauses_its_quests_and_on_resumes_them_with_progress_kept(agent):
    core = core_of(agent)
    ctx = core.servers["test"]
    turn(agent, True)
    quest = make(agent, title="Five days", kind="streak", count=5, repeat="weekly")
    player(core, "test", "Alex", ALEX)
    on_quest(agent, ctx, quest, ALEX, since_days=3)
    logged_in(core, "test", "Alex", ALEX, 1, 0)
    call(agent, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 2
    core.db.execute(
        "INSERT INTO quest_rewards (quest_id, discord_id, uuid, period, server_id, kind, value, "
        "state, created_at) VALUES (?, NULL, ?, 'old', 'test', 'item', '{}', 'waiting', 1)",
        (quest["id"], ALEX),
    )
    turn(agent, False)
    note = "Paused while Daily rewards is off. Progress is kept."
    shown = page(agent)["quests"][0]
    assert shown["paused"] == note
    core.db.execute("UPDATE quest_progress SET period = 'last' WHERE quest_id = ?", (quest["id"],))
    call(agent, core.quests.progress.check)
    # Nothing counted or dropped while paused; owed rewards stay.
    assert core.db.query_one("SELECT period FROM quest_progress")["period"] == "last"
    assert core.db.query_one("SELECT state FROM quest_rewards")["state"] == "waiting"
    assert call(agent, core.quests.chat.claim, ctx, {"uuid": ALEX, "username": "Alex"}, "1") == note
    assert f"{quest['id']}. Five days (paused)" in call(
        agent, core.quests.chat.quest_list, ctx, ALEX
    )
    core.db.execute(
        "UPDATE quest_progress SET period = ? WHERE quest_id = ?",
        (period_of("weekly"), quest["id"]),
    )
    turn(agent, True)
    assert page(agent)["quests"][0]["paused"] is None
    call(agent, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 2


def test_daily_rewards_works_on_bedrock(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    client = signed_in(build_bedrock_config(tmp_path), monkeypatch)
    try:
        core = core_of(client)
        ctx = core.servers["bedrock"]
        assert daily(page(client, "bedrock"))["state"] == "off"
        assert turn(client, True, server="bedrock").status_code == 200
        answer = client.post(
            "/api/servers/bedrock/quests",
            json={
                "title": "Two days",
                "kind": "streak",
                "count": 2,
                "rewards": [{"kind": "xp", "levels": 3}],
            },
        )
        assert answer.status_code == 200, answer.text
        quest = answer.json()["quests"][-1]
        player(core, "bedrock", "Steve", ALEX)
        on_quest(client, ctx, quest, ALEX, since_days=2)
        logged_in(core, "bedrock", "Steve", ALEX, 1, 0)
        call(client, core.quests.progress.check)
        assert progress(core, quest, ALEX)[1] is not None
        owed = core.db.query_one("SELECT kind, state FROM quest_rewards")
        assert (owed["kind"], owed["state"]) == ("xp", "waiting")  # given on the next join
    finally:
        client.__exit__(None, None, None)


def test_the_route_is_in_the_phones_route_list():
    routes = Path(__file__).parent.parent / "mobile" / "api-routes.txt"
    assert "PUT /api/servers/{server_id}/quests/features/{key}" in routes.read_text().splitlines()
