"""Keeping the money in EssentialsX: the list only offers it on plugin
servers once it's added, moving the coins needs a yes and makes a "Before
moving coins" backup, every payment is read back before the coins leave the
scoreboard, money rewards pay into it afterwards, and restoring the backup
brings the built-in coins back. The fake server answers eco give and
balance like EssentialsX."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from agent.quests import economy, roleplay_mods
from tests.conftest import build_config
from tests.fake_discord import wait_for
from tests.test_coins import money_on, paid
from tests.test_discord import console, core_of, online, signed_in
from tests.test_discord_levels import ALEX
from tests.test_discord_quests import lines, rewards
from tests.test_hangar_and_links import plugin_jar
from tests.test_quests_chat import agent, say, told  # noqa: F401
from tests.test_roleplay_features import page, player

SOURCE = "/api/servers/test/quests/money/source"
BOB = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    roleplay_mods._cards.clear()
    client = signed_in(build_config(tmp_path, **{"server.type": "paper"}), monkeypatch)
    yield client
    client.__exit__(None, None, None)


def add_essentials(client) -> Path:
    plugins = core_of(client).servers["test"].mods.mods_dir
    plugins.mkdir(exist_ok=True)
    (plugins / "EssentialsX-2.21.2.jar").write_bytes(plugin_jar("Essentials", "2.21.2"))
    data = plugins / "Essentials" / "userdata"
    data.mkdir(parents=True)
    (data / "alex.yml").write_text("money: '0'\n")
    return data / "alex.yml"


def with_coins(client, *players):
    """Online with Money on and these (name, uuid, coins) players."""
    ctx = online(client)
    money_on(client)
    for name, uuid, _ in players:
        console(client, f"fakejoin {name} {uuid}")
    wait_for(lambda: len(ctx.players.online()) == len(players))
    for name, _, coins in players:
        if coins:
            paid_to(client, ctx, name, coins)
    return ctx


def paid_to(client, ctx, name, coins):
    """``coins`` on the scoreboard, made the way a reward makes them."""
    if name == "Alex":
        paid(client, ctx, coins, title=f"Coins {coins}")
        wait_for(lambda: not rewards(core_of(client), "waiting"))
        wait_for(lambda: not rewards(core_of(client), "sending"))
    else:
        console(client, f"scoreboard players add {name} cb_coins {coins}")


def said(ctx, words):
    return any(words in line for line in lines(ctx))


def move(client, key="essentialsx"):
    return client.post(SOURCE, json={"source": key, "confirm": True})


# ------------------------------------------------------------ the list
def test_a_modded_server_has_no_economy_to_offer(agent):  # noqa: F811
    assert page(agent)["economy"] == {"source": "coins", "sources": [], "left": [], "check": []}


def test_the_list_only_offers_essentialsx_on_plugin_servers(paper):
    found = page(paper)["economy"]["sources"]
    assert [e["key"] for e in found] == ["essentialsx"]
    assert found[0]["reason"].startswith("Add EssentialsX in the Mods tab first")
    add_essentials(paper)
    assert page(paper)["economy"]["sources"][0]["reason"] is None


def test_moving_needs_a_yes_the_plugin_and_a_running_server(paper):
    answer = paper.post(SOURCE, json={"source": "essentialsx"})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Moving the coins needs a yes first."
    assert move(paper).json()["detail"].startswith("Add EssentialsX in the Mods tab first")
    assert move(paper, "lightmanscurrency").status_code == 400
    add_essentials(paper)
    assert move(paper).json()["detail"].startswith("Start Test Server first")
    assert page(paper)["economy"]["source"] == "coins"


# ------------------------------------------------------------ moving the coins
def test_coins_move_behind_a_backup_and_are_checked_first(paper):
    add_essentials(paper)
    ctx = with_coins(paper, ("Alex", ALEX, 120), ("Bob", BOB, 0))
    answer = move(paper)
    assert answer.status_code == 200, answer.text
    moved = answer.json()["moved"]
    assert moved["moved"] == 2 and moved["left"] == [] and moved["check"] == []
    assert said(ctx, "Balance of Alex: $0.00")
    assert said(ctx, "added to Alex account. New balance: $120.00")
    assert said(ctx, "Removed 120 from [Coins] for Alex (now 0)")
    assert not said(ctx, "eco give Bob")  # nothing to move
    backups = paper.get("/api/servers/test/backups").json()["backups"]
    assert backups[0]["name"] == moved["backup"]
    assert backups[0]["note"] == "Before moving coins"
    assert page(paper)["economy"]["source"] == "essentialsx"
    assert move(paper).json()["detail"].startswith("The money is in EssentialsX already")
    audit = core_of(paper).db.query_one(
        "SELECT * FROM audit_log WHERE action = 'money_source' AND result = 'ok'"
    )
    assert audit["target"] == "essentialsx" and audit["detail"].startswith("moved=2")


def test_a_payment_that_cant_be_read_back_keeps_the_coins_and_is_listed(paper):
    add_essentials(paper)
    ctx = with_coins(paper, ("Alex", ALEX, 50))
    console(paper, "fakeeco loses")
    assert move(paper).json()["moved"]["check"] == ["Alex"]
    assert not said(ctx, "scoreboard players remove Alex")  # never taken unchecked
    assert page(paper)["economy"]["check"] == ["Alex"]


def test_a_player_essentialsx_doesnt_know_moves_when_they_join(paper):
    add_essentials(paper)
    ctx = with_coins(paper, ("Alex", ALEX, 10))
    player(core_of(paper), "test", "Steve", BOB)
    paid_to(paper, ctx, "Steve", 40)
    assert move(paper).json()["moved"]["left"] == ["Steve"]
    assert page(paper)["economy"]["left"] == ["Steve"]
    console(paper, f"fakejoin Steve {BOB}")
    wait_for(lambda: page(paper)["economy"]["left"] == [])
    assert said(ctx, "added to Steve account. New balance: $40.00")
    assert said(ctx, "Removed 40 from [Coins] for Steve (now 0)")


# ------------------------------------------------------------ afterwards
def test_rewards_pay_into_essentialsx_and_the_coin_shop_is_gone(paper):
    add_essentials(paper)
    ctx = with_coins(paper, ("Alex", ALEX, 5))
    move(paper)
    paid(paper, ctx, 30, title="After")
    wait_for(lambda: len(rewards(core_of(paper), "done")) == 2)
    assert said(ctx, "eco give Alex 30")
    assert said(ctx, "New balance: $35.00")
    say(paper, ctx, "Alex", "!shop")
    assert told(ctx, "Alex")[-1] == "Money is kept in EssentialsX here: /balance shows yours."


def test_restoring_the_backup_brings_the_built_in_coins_back(paper):
    userdata = add_essentials(paper)
    with_coins(paper, ("Alex", ALEX, 20))
    backup = move(paper).json()["moved"]["backup"]
    userdata.write_text("money: '20'\n")
    found = paper.get("/api/servers/test/backups").json()["backups"]
    backup_id = next(b["id"] for b in found if b["name"] == backup)
    answer = paper.post(f"/api/servers/test/backups/{backup_id}/restore", json={"confirm": True})
    assert answer.status_code == 200, answer.text
    wait_for(lambda: page(paper)["economy"]["source"] == "coins")
    assert userdata.read_text() == "money: '0'\n"  # EssentialsX's balances as they were
    assert core_of(paper).db.get_setting(economy.MOVE) is None


# ------------------------------------------------------------ the parts
def test_balances_are_read_the_way_essentialsx_prints_them():
    assert economy.amount_of("$1,234.50") == Decimal("1234.50")
    assert economy.amount_of("€0") == Decimal(0)
    assert economy.amount_of("none") is None


def test_the_route_is_in_the_phones_route_list():
    routes = (Path(__file__).parents[1] / "mobile" / "api-routes.txt").read_text()
    assert "POST /api/servers/{server_id}/quests/money/source" in routes
