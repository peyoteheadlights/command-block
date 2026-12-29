"""Coins, the Money roleplay feature: a scoreboard objective named by the
owner, money rewards built from a checked template, a daily cap on coins
from quests, and a coin shop players use with !shop and !buy. Against the
fake Minecraft servers, which answer scoreboard commands like vanilla."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.minecraft.playeractions import DONE, FAILED, Action
from agent.quests import coins, roleplay, rules
from agent.quests.rules import QuestError, check_rewards
from tests.conftest import build_bedrock_config
from tests.fake_discord import wait_for
from tests.test_discord import console, core_of, signed_in
from tests.test_discord_levels import ALEX, call
from tests.test_discord_quests import lines, make, rewards
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401
from tests.test_roleplay_features import page

MONEY = "/api/servers/{}/quests/features/money"


def money_on(agent, server="test"):  # noqa: F811
    answer = agent.put(MONEY.format(server), json={"on": True})
    assert answer.status_code == 200, answer.text
    return answer.json()


def set_money(agent, server="test", **wanted):  # noqa: F811
    return agent.put(f"/api/servers/{server}/quests/money", json=wanted)


def paid(agent, ctx, amount, title="Coins"):  # noqa: F811
    """Alex finishes an approval quest that pays ``amount`` coins."""
    core = core_of(agent)
    quest = core.quests.get(
        "test", make(agent, title=title, kind="approval", rewards=[money(amount)])["id"]
    )

    async def finish():
        await core.quests.progress.row(quest, ctx, ALEX, "once")
        await core.quests.rewards.finish(quest, ctx, ALEX, "once")

    call(agent, finish)
    return quest


def money(amount):
    return {"kind": "money", "amount": amount}


# ------------------------------------------------------------ the reward template
def test_a_coin_reward_needs_money_on_and_stays_in_range():
    with pytest.raises(QuestError, match="Turn on Money in Roleplay features first."):
        check_rewards([money(10)])
    assert check_rewards([money(10)], extra=("money",)) == [money(10)]
    for amount in (0, -5, coins.MAX_REWARD + 1, "10; op Bob"):
        with pytest.raises(QuestError, match="10,000"):
            check_rewards([money(amount)], extra=("money",))


def test_the_editor_refuses_coins_until_money_is_on(agent):  # noqa: F811
    body = {"title": "Pay", "kind": "approval", "rewards": [money(50)]}
    answer = agent.post("/api/servers/test/quests", json=body)
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Turn on Money in Roleplay features first."
    money_on(agent)
    assert agent.post("/api/servers/test/quests", json=body).status_code == 200
    body["rewards"] = [money(coins.MAX_REWARD + 1)]
    assert agent.post("/api/servers/test/quests", json=body).status_code == 422


def test_events_never_pay_coins(agent):  # noqa: F811
    money_on(agent)
    with pytest.raises(QuestError, match="Turn on Money"):
        check_rewards([money(10)])  # the event form checks with no extra kinds


def test_the_templates_only_add_to_the_coins_objective():
    for templates in (rules.JAVA_REWARDS, rules.BEDROCK_REWARDS):
        command = templates["money"].command
        assert command.split()[:2] == ["scoreboard", "players"]
        assert command.split()[2] == "add" and coins.OBJECTIVE in command


# ------------------------------------------------------------ the feature
def test_money_is_off_on_a_new_server_and_turns_on(agent):  # noqa: F811
    feature = next(f for f in page(agent)["features"] if f["key"] == "money")
    assert feature["state"] == "off" and feature["built_in"] and feature["mods"] == []
    assert page(agent)["money"]["name"] == "Coins"
    assert page(agent)["money"]["daily_cap"] == 500
    assert page(agent)["money"]["shop"] is True
    found = money_on(agent)
    assert next(f for f in found["features"] if f["key"] == "money")["state"] == "on"


def test_money_is_greyed_on_java_older_than_1_13_but_not_when_unknown(agent, monkeypatch):  # noqa: F811
    ctx = core_of(agent).servers["test"]
    monkeypatch.setattr(ctx.server, "mc_version", "1.12.2")
    feature = next(f for f in page(agent)["features"] if f["key"] == "money")
    assert feature["state"] == "greyed"
    assert feature["reason"] == "Coins need Minecraft 1.13 or newer on Java servers."
    assert agent.put(MONEY.format("test"), json={"on": True}).status_code == 400
    monkeypatch.setattr(ctx.server, "mc_version", None)
    feature = next(f for f in page(agent)["features"] if f["key"] == "money")
    assert feature["reason"] is None
    monkeypatch.setattr(ctx.server, "mc_version", "1.13")
    assert next(f for f in page(agent)["features"] if f["key"] == "money")["state"] == "off"


def test_the_route_is_in_the_phones_route_list():
    routes = Path(__file__).parent.parent / "mobile" / "api-routes.txt"
    assert "PUT /api/servers/{server_id}/quests/money" in routes.read_text().splitlines()


# ------------------------------------------------------------ the settings
def test_money_settings_are_checked_saved_and_logged(agent):  # noqa: F811
    for wanted, words in (
        ({"name": "Gold!"}, "letters and spaces only"),
        ({"name": "A name far too long"}, "letters and spaces only"),
        ({"name": "9 Gold"}, "letters and spaces only"),
        ({"daily_cap": 0}, "1 to 100,000"),
        ({"daily_cap": coins.MAX_DAILY_CAP + 1}, "1 to 100,000"),
    ):
        answer = set_money(agent, **wanted)
        assert answer.status_code == 400, wanted
        assert words in answer.json()["detail"]
    answer = set_money(agent, name="  Gold  ", daily_cap=200, shop=False)
    assert answer.status_code == 200, answer.text
    assert answer.json()["money"] | {"shop_items": None} == {
        "name": "Gold",
        "daily_cap": 200,
        "shop": False,
        "shop_items": None,
        "max_reward": coins.MAX_REWARD,
        "max_cap": coins.MAX_DAILY_CAP,
        "rename_locked": None,
        "shop_reason": None,
    }
    audit = core_of(agent).db.query("SELECT action, target FROM audit_log ORDER BY id")
    assert (audit[-1]["action"], audit[-1]["target"]) == ("money_settings", "Gold")


# ------------------------------------------------------------ paying coins
def test_a_coin_reward_makes_the_objective_and_pays(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    set_money(agent, name="Gold")
    paid(agent, ctx, 120)
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    said = lines(ctx)
    assert any('scoreboard objectives add cb_coins dummy "Gold"' in line for line in said)
    assert any("scoreboard objectives setdisplay list cb_coins" in line for line in said)
    assert any("Added 120 to [Gold] for Alex (now 120)" in line for line in said)
    assert core.db.query_one("SELECT shown FROM money_settings")["shown"] == "Gold"
    # A new name later renames the same objective; the score stays.
    set_money(agent, name="Silver")
    paid(agent, ctx, 5, title="More")
    wait_for(lambda: len(rewards(core, "done")) == 2)
    assert any("Added 5 to [Silver] for Alex (now 125)" in line for line in lines(ctx))


def test_the_reward_words_use_the_owners_coin_name(agent):  # noqa: F811
    from agent.discord import progress

    money_on(agent)
    set_money(agent, name="Gold")
    core = core_of(agent)
    quest = core.quests.view(
        core.quests.get("test", make(agent, kind="approval", rewards=[money(1200)])["id"])
    )
    assert quest["money_name"] == "Gold"
    assert "reward: 1,200 Gold" in progress.quest_line(quest)
    assert progress.rewards([money(5)]) == "5 Coins"


def test_coins_wait_while_money_is_off(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    paid(agent, ctx, 50)
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    agent.put(MONEY.format("test"), json={"on": False})
    core.db.execute("UPDATE quest_rewards SET state = 'waiting'")
    call(agent, core.quests.rewards.give_waiting, ctx)
    assert [r["state"] for r in rewards(core)] == ["waiting"]


def test_the_daily_cap_cuts_coins_and_tells_the_player(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    set_money(agent, daily_cap=100)
    paid(agent, ctx, 80, title="One")
    paid(agent, ctx, 80, title="Two")
    paid(agent, ctx, 80, title="Three")
    core = core_of(agent)
    wait_for(lambda: len(rewards(core, "done")) == 2)
    assert [json.loads(r["value"])["amount"] for r in rewards(core)] == [80, 20]
    wait_for(lambda: len(told(ctx, "Alex")) >= 5)
    assert "You got 20 Coins: that's the most one player can get in a day." in told(ctx, "Alex")
    assert (
        "You've had the most Coins one player can get in a day (100). Come back tomorrow."
        in told(ctx, "Alex")
    )


def test_a_removed_objective_is_made_again_and_the_reward_waits(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    paid(agent, ctx, 10)
    core = core_of(agent)
    wait_for(lambda: rewards(core, "done"))
    console(agent, "scoreboard objectives remove cb_coins")
    paid(agent, ctx, 10, title="Again")
    # The server answers "Unknown scoreboard objective": the reward waits
    # and the objective is checked again before the next payment.
    wait_for(lambda: any("Unknown scoreboard objective" in line for line in lines(ctx)))
    wait_for(lambda: [r["state"] for r in rewards(core)] == ["done", "waiting"])
    assert "test" not in core.quests.coins._ready
    call(agent, core.quests.rewards.give_waiting, ctx)
    assert [r["state"] for r in rewards(core)] == ["done", "done"]


# ------------------------------------------------------------ the coin shop
def test_the_shop_lists_items_and_a_buy_spends_coins(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    say(agent, ctx, "Alex", "!shop")
    assert told(ctx, "Alex")[0] == "You have no Coins yet. Say !buy and a number to buy:"
    assert told(ctx, "Alex")[1] == "1. 8 bread: 10 Coins"
    say(agent, ctx, "Alex", "!buy 6")
    assert told(ctx, "Alex")[-1] == "That costs 100 Coins and you have 0."
    paid(agent, ctx, 25)
    wait_for(lambda: rewards(core_of(agent), "done"))
    say(agent, ctx, "Alex", "!buy 1")
    assert told(ctx, "Alex")[-1] == "You bought 8 bread for 10 Coins."
    assert any("give Alex minecraft:bread 8" in line for line in lines(ctx))
    say(agent, ctx, "Alex", "!shop")
    assert told(ctx, "Alex")[-7] == "You have 15 Coins. Say !buy and a number to buy:"
    for words in ("!buy", "!buy 0", "!buy 99", "!buy one"):
        say(agent, ctx, "Alex", words)
        assert told(ctx, "Alex")[-1].startswith("Say !buy and a number from the list")


def test_no_shop_when_money_is_off_or_the_shop_is(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    say(agent, ctx, "Alex", "!shop")
    assert told(ctx, "Alex") == ["There's no coin shop on this server."]
    money_on(agent)
    set_money(agent, shop=False)
    say(agent, ctx, "Alex", "!buy 1")
    assert told(ctx, "Alex")[-1] == "There's no coin shop on this server."


def test_a_failed_give_refunds_and_a_silent_one_doesnt():
    sent: list[str] = []

    class Shop(coins.Coins):
        def __init__(self, gave):
            self.db = SimpleNamespace(
                query_one=lambda *a: {
                    "name": "Gold",
                    "daily_cap": 500,
                    "shop": 1,
                    "shown": "Gold",
                }
            )
            self.gave = gave

        async def balance(self, ctx, player):
            return 100

        async def _send(self, ctx, kind, action: Action, **values):
            sent.append(kind)
            return None, self.gave if kind == "give" else DONE

    ctx = SimpleNamespace(server_id="test")
    words = asyncio.run(Shop(FAILED)._buy(ctx, "Alex", "minecraft:bread", 8, 10))
    assert words == "The item couldn't be given, so your 10 Gold went back."
    assert sent == ["take", "give", "refund"]
    sent.clear()
    words = asyncio.run(Shop("no_answer")._buy(ctx, "Alex", "minecraft:bread", 8, 10))
    assert words == "The server didn't answer. Check your inventory before buying again."
    assert sent == ["take", "give"]


def test_one_buy_at_a_time_per_player(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    money_on(agent)
    shop = core_of(agent).quests.coins
    shop._buying.add(("test", "Alex"))
    say(agent, ctx, "Alex", "!buy 1")
    assert told(ctx, "Alex")[-1] == "Your last buy isn't finished yet. Try again in a moment."


# ------------------------------------------------------------ Bedrock
def test_bedrock_pays_coins_locks_the_name_and_has_no_shop(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    client = signed_in(build_bedrock_config(tmp_path), monkeypatch)
    try:
        core = core_of(client)
        money_on(client, "bedrock")
        shown = page(client, "bedrock")["money"]
        assert shown["shop_reason"].endswith("so the coin shop is Java only.")
        assert shown["rename_locked"] is None
        ctx = core.servers["bedrock"]
        client.post("/api/servers/bedrock/server/start")
        wait_for(lambda: ctx.server.state.value == "ONLINE", 20)
        assert call(client, core.quests.coins.ready, ctx) is True
        said = [line.raw for line in ctx.server.console.tail(500)]
        assert any('scoreboard objectives add cb_coins dummy "Coins"' in line for line in said)
        assert any("scoreboard objectives setdisplay list cb_coins" in line for line in said)
        locked = page(client, "bedrock")["money"]["rename_locked"]
        assert locked.startswith("Bedrock can't rename a scoreboard once it's made")
        assert locked.endswith("they stay Coins.")
        answer = set_money(client, "bedrock", name="Gold")
        assert answer.status_code == 400
        assert set_money(client, "bedrock", daily_cap=50).status_code == 200
    finally:
        client.__exit__(None, None, None)


def test_money_has_its_feature_entry():
    feature = roleplay.FEATURES["money"]
    assert feature.rewards == ("money",) and feature.oldest_java == "1.13"
