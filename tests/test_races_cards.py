"""Races, character cards, dice and !me: the roleplay features players use
from the game's chat. Against the fake Minecraft server, which answers
/attribute like vanilla 1.21.1 (the "generic." names)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from agent import transfer
from agent.quests import characters
from agent.quests.characters import CharactersError, check_races, roll
from agent.quests.rules import QuestError, check_quest
from tests.fake_discord import wait_for
from tests.test_discord import core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines, make, rewards
from tests.test_quests_chat import agent, joined, say  # noqa: F401
from tests.test_roleplay_extras import turn
from tests.test_roleplay_features import page

RACES = "/api/servers/test/quests/races"


def everyone(ctx):
    """Lines the agent sent to every player, in order."""
    start = "> tellraw @a "
    said = [line.removeprefix(start) for line in lines(ctx) if line.startswith(start)]
    return [json.loads(words)["text"] for words in said]


def told(ctx, name):
    start = f"> tellraw {name} "
    said = [line.removeprefix(start) for line in lines(ctx) if line.startswith(start)]
    return [json.loads(words)["text"] for words in said]


def attributes(ctx):
    return [line for line in lines(ctx) if line.startswith("> attribute ")]


# ------------------------------------------------------------ races: the owner's list
def test_the_starter_races_are_on_the_page(agent):  # noqa: F811
    races = page(agent)["races"]
    assert [r["name"] for r in races["races"]] == ["Human", "Elf", "Dwarf", "Orc"]
    assert races["most"] == 20 and races["name_tag_only"] is False
    assert races["picks"] == [] and page(agent)["cards"] == []


def test_races_can_be_renamed_and_added_within_20_percent(agent):  # noqa: F811
    races = page(agent)["races"]["races"]
    races[1]["name"] = "Wood Elf"
    body = {"races": [*races, {"name": "Giant", "stats": {"size": 20, "speed": -20}}]}
    answer = agent.put(RACES, json=body)
    assert answer.status_code == 200, answer.text
    now = answer.json()["races"]["races"]
    assert [(r["key"], r["name"]) for r in now][1] == ("elf", "Wood Elf")
    assert now[-1] == {"key": "giant", "name": "Giant", "stats": {"size": 20, "speed": -20}}
    for wrong in (21, -21):
        bad = {"races": [*now[:-1], {"name": "Titan", "stats": {"size": wrong}}]}
        answer = agent.put(RACES, json=bad)
        assert answer.status_code == 400
        assert "at most 20% up or down" in answer.json()["detail"]
    answer = agent.put(RACES, json={"races": now[1:]})
    assert answer.json()["detail"] == (
        "A race can be renamed but not removed: players may have picked it."
    )
    actions = [a["action"] for a in core_of(agent).db.query("SELECT action FROM audit_log")]
    assert actions.count("race_settings") == 1


def test_race_names_and_stats_are_checked():
    before = [{"key": "human", "name": "Human", "stats": {}}]
    for wrong in ('Elf"}\nop me', "", "x" * 21, "Elf1"):
        with pytest.raises(CharactersError):
            check_races([*before, {"name": wrong}], before)
    for stats in ({"flight": 10}, {"speed": 1.5}, {"speed": True}, [10]):
        with pytest.raises(CharactersError):
            check_races([*before, {"name": "Elf", "stats": stats}], before)
    with pytest.raises(CharactersError, match="same name"):
        check_races([*before, {"name": "human"}], before)
    with pytest.raises(CharactersError, match="1 to 12"):
        check_races([{"name": f"Race {chr(65 + i)}"} for i in range(13)], [])
    found = check_races(
        [*before, {"name": "Human Two"}, {"name": "Elf", "stats": {"speed": 0}}], before
    )
    assert [r["key"] for r in found] == ["human", "human_two", "elf"]
    assert found[2]["stats"] == {}  # a 0 changes nothing, so it isn't kept


# ------------------------------------------------------------ races: picking in chat
def test_a_player_picks_a_race_once_and_their_stats_change(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    say(agent, ctx, "Alex", "!race")
    assert told(ctx, "Alex") == ["Races isn't turned on on Test Server."]
    turn(agent, "races")
    say(agent, ctx, "Alex", "!race")
    assert told(ctx, "Alex")[-2].startswith("Races on Test Server: Human / Elf (Speed +10%")
    say(agent, ctx, "Alex", "!race elf")
    assert told(ctx, "Alex")[-1].startswith("You are now Elf")
    wait_for(lambda: len(attributes(ctx)) == 2)
    assert attributes(ctx) == [
        "> attribute Alex minecraft:generic.max_health base set 18",
        "> attribute Alex minecraft:generic.movement_speed base set 0.11",
    ]
    assert any(
        "Base value for attribute minecraft:generic.max_health" in line for line in lines(ctx)
    )
    say(agent, ctx, "Alex", "!race orc")
    assert told(ctx, "Alex")[-1] == (
        "You picked your race already. Ask a moderator to reset your pick."
    )
    say(agent, ctx, "Alex", "!race Dragon")
    assert told(ctx, "Alex")[-1] == "There's no race called Dragon here. !race lists them."
    [picked] = page(agent)["races"]["picks"]
    assert (picked["player"], picked["race"]) == ("Alex", "elf")


def test_a_moderator_resets_a_pick_and_stats_go_back(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "races")
    say(agent, ctx, "Alex", "!race dwarf")
    wait_for(lambda: len(attributes(ctx)) == 2)
    answer = agent.delete(f"{RACES}/picks/{ALEX}")
    assert answer.status_code == 200, answer.text
    assert answer.json()["races"]["picks"] == []
    wait_for(lambda: len(attributes(ctx)) == 4)
    assert attributes(ctx)[2:] == [
        "> attribute Alex minecraft:generic.scale base set 1",
        "> attribute Alex minecraft:player.block_break_speed base set 1",
    ]
    assert agent.delete(f"{RACES}/picks/{ALEX}").status_code == 404
    say(agent, ctx, "Alex", "!race orc")
    assert told(ctx, "Alex")[-1].startswith("You are now Orc")


def test_name_tag_only_sends_no_attribute(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "races")
    races = page(agent)["races"]["races"]
    agent.put(RACES, json={"races": races, "name_tag_only": True})
    say(agent, ctx, "Alex", "!race orc")
    assert told(ctx, "Alex")[-1] == "You are now Orc."
    call(agent, core_of(agent).quests.characters.sync, ctx, ALEX)
    assert attributes(ctx) == []


def test_stats_change_only_from_1_20_5(agent, monkeypatch):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "races")
    monkeypatch.setattr(ctx.server, "mc_version", "1.20.1")
    assert "1.20.5" in page(agent)["races"]["note"]
    say(agent, ctx, "Alex", "!race elf")
    call(agent, core_of(agent).quests.characters.sync, ctx, ALEX)
    assert attributes(ctx) == []


def test_from_1_21_2_the_attributes_have_no_generic_part(agent, monkeypatch):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "races")
    monkeypatch.setattr(ctx.server, "mc_version", "1.21.4")
    say(agent, ctx, "Alex", "!race orc")
    wait_for(lambda: len(attributes(ctx)) == 3)
    assert "> attribute Alex minecraft:max_health base set 24" in attributes(ctx)


def test_races_and_cards_are_java_only():
    from agent.quests import roleplay

    for key in ("races", "character_cards"):
        assert roleplay.FEATURES[key].dialects == ("java",)


# ------------------------------------------------------------ character cards
def test_a_card_is_filled_in_from_chat_and_others_can_read_it(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    turn(agent, "character_cards")
    say(agent, ctx, "Alex", "!card")
    assert told(ctx, "Alex")[-1].startswith("Your card is empty.")
    say(agent, ctx, "Alex", "!card name Elara")
    assert told(ctx, "Alex")[-1] == "Saved your card's name."
    say(agent, ctx, "Alex", "!card class Ranger")
    say(agent, ctx, "Alex", "!card story Grew up in the north woods.")
    assert told(ctx, "Alex")[-1] == "Saved. Your card is filled in."
    say(agent, ctx, "Bob", "!card alex")
    assert "Elara" in told(ctx, "Bob")[-1] and "Ranger" in told(ctx, "Bob")[-1]
    [card] = page(agent)["cards"]
    assert (card["player"], card["name"], card["class"]) == ("Alex", "Elara", "Ranger")


def test_the_fill_in_your_card_goal_finishes_when_the_card_is_filled(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    answer = agent.post("/api/servers/test/quests", json={"title": "x", "kind": "card"})
    assert answer.status_code == 400  # needs Character cards on
    turn(agent, "character_cards")
    quest = make(
        agent,
        title="Who are you?",
        kind="card",
        rewards=[{"kind": "item", "item": "cake", "count": 1}],
    )
    assert quest["count"] == 1
    core = core_of(agent)
    say(agent, ctx, "Alex", f"!claim {quest['id']}")
    call(agent, core.quests.progress.check)
    assert rewards(core) == []
    for part, words in (("name", "Elara"), ("class", "Ranger"), ("story", "From the woods.")):
        say(agent, ctx, "Alex", f"!card {part} {words}")
    call(agent, core.quests.progress.check)
    wait_for(lambda: rewards(core, "done"))
    assert any("give Alex minecraft:cake 1" in line for line in lines(ctx))


def test_a_card_quest_comes_once(agent):  # noqa: F811
    ctx = core_of(agent).servers["test"]
    turn(agent, "character_cards")
    with pytest.raises(QuestError, match="filled in once"):
        check_quest(ctx, {"title": "x", "kind": "card", "repeat": "daily"})


# ------------------------------------------------------------ dice and !me
def test_dice_and_me_lines_go_to_everyone(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    turn(agent, "character_cards")
    say(agent, ctx, "Alex", "!roll")
    wait_for(lambda: everyone(ctx))
    assert everyone(ctx)[-1].startswith("Alex rolled d20: ")
    say(agent, ctx, "Alex", "!card name Elara")
    say(agent, ctx, "Alex", "!me waves hello")
    wait_for(lambda: len(everyone(ctx)) == 2)
    assert everyone(ctx)[-1] == "* Elara (Alex) waves hello"
    say(agent, ctx, "Alex", "!me")
    assert told(ctx, "Alex")[-1].startswith("Say !me and what your character does")
    say(agent, ctx, "Alex", "!roll 50d6")
    assert "10" in told(ctx, "Alex")[-1]
    assert len(everyone(ctx)) == 2


def test_rolls_are_checked_and_in_range():
    for _ in range(50):
        shown = roll("3d6")
        thrown = [int(n) for n in shown.split(": ")[1].split(" = ")[0].split(" + ")]
        assert len(thrown) == 3 and all(1 <= n <= 6 for n in thrown)
    assert 1 <= int(roll("").split(": ")[1]) <= 20
    for wrong in ("d0", "d101", "11d6", "1d6;op", "dd"):
        with pytest.raises(CharactersError):
            roll(wrong)


# ------------------------------------------------------------ kept and listed
def test_picks_and_cards_are_in_export_everything(agent, tmp_path):  # noqa: F811
    core = core_of(agent)
    characters.pick(core.db, "test", ALEX, {"key": "elf", "name": "Elf", "stats": {}})
    characters.set_card(core.db, "test", ALEX, "name", "Elara")
    path = tmp_path / "export.zip"
    transfer.export(core, path, transfer.Options())
    with zipfile.ZipFile(path) as zf:
        data = json.loads(zf.read("data.json"))
    assert [(r["uuid"], r["race"]) for r in data["race_picks"]] == [(ALEX, "elf")]
    assert [r["name"] for r in data["character_cards"]] == ["Elara"]
    assert "race_settings" in data and "roleplay_features" in data


def test_the_routes_are_in_the_phones_route_list():
    routes = (Path(__file__).parent.parent / "mobile" / "api-routes.txt").read_text().splitlines()
    assert "PUT /api/servers/{server_id}/quests/races" in routes
    assert "DELETE /api/servers/{server_id}/quests/races/picks/{uuid}" in routes
