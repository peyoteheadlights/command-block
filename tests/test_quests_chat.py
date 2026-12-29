"""Quests from the game's chat, for players with no Discord: "!quests" and
"!claim <number>" read from the console, answered with a private tellraw
to that player only. Against the fake Minecraft servers, no Discord bot."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.database import db as dbmodule
from agent.database.db import Database
from agent.minecraft.playeractions import PlayerActions
from agent.quests import rules
from tests.conftest import build_bedrock_config, build_config
from tests.fake_discord import wait_for
from tests.test_discord import console, core_of, online, signed_in
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines, make, rewards


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.setattr(rules, "CHAT_EVERY", 0)
    client = signed_in(build_config(tmp_path), monkeypatch)
    yield client
    client.__exit__(None, None, None)


def joined(agent, *players):
    """The server online with these (name, uuid) players on it."""
    ctx = online(agent)
    for name, uuid in players:
        console(agent, f"fakejoin {name} {uuid}")
    wait_for(lambda: len(ctx.players.online()) == len(players))
    return ctx


def say(agent, ctx, name, words):
    call(agent, core_of(agent).quests.chat.heard, ctx, name, words)


def told(ctx, name):
    """What the agent told this player privately, in order."""
    start = f"> tellraw {name} "
    said = [line.removeprefix(start) for line in lines(ctx) if line.startswith(start)]
    return [json.loads(words)["text"] for words in said]


# ------------------------------------------------------------ !quests
def test_quests_in_chat_answers_that_player_only(agent):
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    quest = make(agent, title="Bring diamonds", kind="items", goal="diamond", count=10)
    console(agent, "fakechat Alex !quests")  # read from the console like a real chat line
    wait_for(lambda: told(ctx, "Alex"))
    assert told(ctx, "Alex") == [
        "Quests on Test Server. Say !claim and a number to join one or say it's done:",
        f"{quest['id']}. Bring diamonds (not joined)",
    ]
    assert told(ctx, "Bob") == []


def test_no_quests_says_so(agent):
    ctx = joined(agent, ("Alex", ALEX))
    say(agent, ctx, "Alex", "!quests")
    assert told(ctx, "Alex") == ["There are no quests on Test Server right now."]


# ------------------------------------------------------------ !claim
def test_a_player_joins_finishes_and_claims_only_from_chat(agent):
    ctx = joined(agent, ("Alex", ALEX))
    quest = make(
        agent,
        title="Bring diamonds",
        kind="items",
        goal="diamond",
        count=10,
        rewards=[{"kind": "item", "item": "cake", "count": 1}, {"kind": "level_xp", "amount": 50}],
    )
    n = quest["id"]
    say(agent, ctx, "Alex", f"!claim {n}")
    assert told(ctx, "Alex")[-1] == (
        f"You joined quest {n}: Bring diamonds. Say !claim {n} again with the 10 diamond on you."
    )
    console(agent, "fakeitem Alex minecraft:diamond 4")
    say(agent, ctx, "Alex", f"!claim {n}")
    assert told(ctx, "Alex")[-1].startswith("You have 4 of the 10 diamond")
    console(agent, "fakeitem Alex minecraft:diamond 12")
    console(agent, f"fakechat Alex !claim {n}")  # from the console, like a real chat line
    wait_for(lambda: f"You finished quest {n}: Bring diamonds!" in told(ctx, "Alex"))
    assert "done! Your items stay with you" in " ".join(told(ctx, "Alex"))
    core = core_of(agent)
    # Level XP needs Discord: only the item is owed, to the player.
    wait_for(lambda: rewards(core, "done"))
    [reward] = rewards(core)
    assert (reward["kind"], reward["discord_id"], reward["uuid"]) == ("item", None, ALEX)
    assert any("give Alex minecraft:cake 1" in line for line in lines(ctx))
    say(agent, ctx, "Alex", "!quests")
    assert told(ctx, "Alex")[-1] == f"{n}. Bring diamonds (done)"
    say(agent, ctx, "Alex", f"!claim {n}")
    assert told(ctx, "Alex")[-1].startswith(f"You've finished quest {n} already")
    assert len(rewards(core)) == 1


def test_an_approved_chat_claim_waits_for_the_player_to_come_back(agent):
    ctx = joined(agent, ("Alex", ALEX))
    quest = make(agent, kind="approval", rewards=[{"kind": "item", "item": "cake", "count": 1}])
    n = quest["id"]
    say(agent, ctx, "Alex", f"!claim {n}")
    say(agent, ctx, "Alex", f"!claim {n}")
    assert told(ctx, "Alex")[-1] == "Sent. The owner or a moderator of Test Server will look at it."
    say(agent, ctx, "Alex", f"!claim {n}")
    assert "already" in told(ctx, "Alex")[-1]
    [claim] = agent.get("/api/servers/test/quests").json()["claims"]
    assert claim["discord_name"] == "Alex"
    console(agent, "fakeleave Alex")
    wait_for(lambda: not ctx.players.online())
    answer = agent.post(
        f"/api/servers/test/quests/claims/{claim['id']}", json={"answer": "approve"}
    )
    assert answer.status_code == 200, answer.text
    core = core_of(agent)
    assert [r["state"] for r in rewards(core)] == ["waiting"]
    console(agent, "fakejoin Alex")
    wait_for(lambda: rewards(core, "done"))
    assert any("give Alex minecraft:cake 1" in line for line in lines(ctx))
    assert f"You finished quest {n}: Diamonds!" not in told(ctx, "Alex")  # was offline then


def test_a_refused_chat_claim_is_told_to_the_player(agent):
    ctx = joined(agent, ("Alex", ALEX))
    n = make(agent, kind="approval")["id"]
    say(agent, ctx, "Alex", f"!claim {n}")
    say(agent, ctx, "Alex", f"!claim {n}")
    [claim] = agent.get("/api/servers/test/quests").json()["claims"]
    agent.post(f"/api/servers/test/quests/claims/{claim['id']}", json={"answer": "refuse"})
    wait_for(lambda: f"Your claim for quest {n} wasn't approved this time." in told(ctx, "Alex"))
    assert rewards(core_of(agent)) == []


# ------------------------------------------------------------ nobody acts for someone else
def test_only_the_speakers_own_known_commands_do_anything(agent):
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    n = make(agent, kind="approval")["id"]
    for words in ("!op Bob", "!quest", "!claimAlex 1", "hello !quests", f"!Claim{n}"):
        say(agent, ctx, "Alex", words)
    say(agent, ctx, "Bob", f"!claim {n} Alex")  # Bob joins, never Alex
    say(agent, ctx, "Steve", f"!claim {n}")  # not on the server
    say(agent, ctx, "Alex", "!claim x")
    say(agent, ctx, "Alex", "!claim 99999")
    progress = core_of(agent).db.query("SELECT uuid FROM quest_progress")
    assert [r["uuid"] for r in progress] == [ALT]
    assert told(ctx, "Alex") == [
        "Say !claim and a quest's number, like !claim 1. !quests lists them.",
        "There's no quest 99999 going on here. !quests lists them.",
    ]
    assert told(ctx, "Steve") == []


def test_chat_commands_are_rate_limited_per_player(agent, monkeypatch):
    monkeypatch.setattr(rules, "CHAT_EVERY", 60)
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    for _ in range(3):
        say(agent, ctx, "Alex", "!quests")
    say(agent, ctx, "Bob", "!quests")
    assert len(told(ctx, "Alex")) == len(told(ctx, "Bob")) == 1


def test_a_whisper_never_carries_a_second_command(agent):
    ctx = joined(agent, ("Alex", ALEX))
    call(agent, core_of(agent).quests.whisper, ctx, "Alex", 'hi"}\nop Bob; $x')
    assert told(ctx, "Alex") == ['hi"}op Bob x']
    call(agent, core_of(agent).quests.whisper, ctx, "Al ex", "hi")  # not a player name
    assert not any("Al ex" in line for line in lines(ctx))


# ------------------------------------------------------------ Bedrock
def test_bedrock_whispers_use_bedrock_tellraw(agent):
    sent = []

    async def send_command(command):
        sent.append(command)

    server = SimpleNamespace(
        running=True, state=SimpleNamespace(value="ONLINE"), send_command=send_command
    )
    ctx = SimpleNamespace(
        server=server,
        player_actions=PlayerActions(server, bus=None),
        config=SimpleNamespace(server_type=SimpleNamespace(dialect="bedrock")),
    )
    call(agent, core_of(agent).quests.whisper, ctx, "Steve Two", "hi")
    assert sent == ['tellraw "Steve Two" {"rawtext": [{"text": "hi"}]}']


def test_a_bedrock_reward_the_server_doesnt_confirm_stays_sent(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.setattr(rules, "WAIT", 0)
    client = signed_in(build_bedrock_config(tmp_path), monkeypatch)
    try:
        core = core_of(client)
        client.post("/api/servers/bedrock/server/start")
        ctx = core.servers["bedrock"]
        wait_for(lambda: ctx.server.state.value == "ONLINE", 20)
        client.post(
            "/api/servers/bedrock/server/command",
            json={"command": "fakejoin Steve 2535400000000001", "confirm": True},
        )
        wait_for(lambda: ctx.players.online())
        uuid = core.db.query_one("SELECT uuid FROM players WHERE username = 'Steve'")["uuid"]
        answer = client.post(
            "/api/servers/bedrock/quests",
            json={
                "title": "Build",
                "kind": "approval",
                "rewards": [{"kind": "item", "item": "cake", "count": 1}],
            },
        )
        quest = core.quests.get("bedrock", answer.json()["quests"][-1]["id"])

        async def finish():
            await core.quests.progress.row(quest, ctx, uuid, "once")
            await core.quests.rewards.finish(quest, ctx, uuid, "once")

        call(client, finish)
        wait_for(lambda: rewards(core, "sent"))
        assert [r["state"] for r in rewards(core)] == ["sent"]
        assert any(line.raw.startswith('> give "Steve" ') for line in ctx.server.console.tail(500))
    finally:
        client.__exit__(None, None, None)
    words = json.loads((Path(__file__).parents[1] / "shared/strings.json").read_text("utf-8"))
    assert all("confirm" in said for said in words["quests.reward_state.sent"])


# ------------------------------------------------------------ the saved data
def test_rewards_and_claims_are_kept_and_can_belong_to_a_player(tmp_path, monkeypatch):
    path = tmp_path / "data.db"
    monkeypatch.setattr(dbmodule, "MIGRATIONS", [m for m in dbmodule.MIGRATIONS if m[0] < 29])
    old = Database(path)
    old.execute(
        "INSERT INTO quest_rewards (quest_id, discord_id, period, server_id, kind, value, "
        "created_at, event_id) VALUES (1, 'sam', 'once', 'test', 'item', '{}', 5.0, 7)"
    )
    old.execute(
        "INSERT INTO quest_claims (quest_id, discord_id, discord_name, period, created_at, uuid) "
        f"VALUES (1, 'sam', 'Sam', 'once', 6.0, '{ALEX}')"
    )
    old.close()
    monkeypatch.undo()
    moved = Database(path)
    reward = moved.query_one("SELECT * FROM quest_rewards")
    assert (reward["id"], reward["discord_id"], reward["event_id"]) == (1, "sam", 7)
    claim = moved.query_one("SELECT * FROM quest_claims")
    assert (claim["id"], claim["discord_name"], claim["uuid"]) == (1, "Sam", ALEX)
    for _ in range(2):  # one per player, as there is one per member
        moved.execute(
            "INSERT OR IGNORE INTO quest_rewards (quest_id, uuid, period, server_id, kind, value, "
            f"created_at) VALUES (1, '{ALEX}', 'once', 'test', 'item', '{{}}', 8.0)"
        )
        moved.execute(
            "INSERT OR IGNORE INTO quest_claims (quest_id, discord_name, period, created_at, "
            f"uuid) VALUES (1, 'Alex', 'once', 9.0, '{ALEX}')"
        )
    assert len(moved.query("SELECT 1 FROM quest_rewards")) == 2
    assert len(moved.query("SELECT 1 FROM quest_claims")) == 2
