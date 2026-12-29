"""NPCs and Dungeons in Roleplay and Quests. FancyNpcs (Paper) or Easy NPC
(mods servers) adds the NPCs, Dungeons and Taverns or YUNG's Better
Dungeons adds the dungeons. The "Talk to NPC X" and "Find dungeons" goals
count only from the Companion mod's events:

    Companion event: npc <player id> <NPC name>
    Companion event: structure <player id> <structure id> <x> <z>
"""

from __future__ import annotations

import pytest

from agent.discord.progress import task
from agent.quests import roleplay_extras
from tests import test_roleplay_skills_magic as sm
from tests.test_companion_checks import signals
from tests.test_discord import core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_roleplay_claims import turn_on
from tests.test_roleplay_extras import counting
from tests.test_roleplay_features import player, progress

PREFIX = "[12:00:00] [Server thread/INFO] (Companion) "
NPC = f"Companion event: npc {ALEX} Old Innkeeper"
TAVERN = f"Companion event: structure {ALEX} nova_structures:tavern -120 48"


@pytest.fixture(autouse=True)
def projects(monkeypatch):
    for slug, found in {
        "fancynpcs": (("paper",), (sm.OLD, sm.NEW), False),
        "easy-npc": (("fabric", "forge", "neoforge"), (sm.OLD, sm.NEW), True),
        "dungeons-and-taverns": (("fabric", "forge", "neoforge"), (sm.OLD, sm.NEW), True),
        "yungs-better-dungeons": (("fabric", "forge", "neoforge"), (sm.OLD,), True),
    }.items():
        monkeypatch.setitem(sm.PROJECTS, slug, found)
    monkeypatch.setitem(sm.PLAYER_FILES, "fancynpcs", "FancyNpcs")


@pytest.fixture
def paper(tmp_path, monkeypatch):
    client = sm.server(tmp_path, monkeypatch, "paper")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def fabric(tmp_path, monkeypatch):
    client = sm.server(tmp_path, monkeypatch, "fabric")
    yield client
    client.__exit__(None, None, None)


def quest_of(client, **wanted):
    answer = sm.make(client, **wanted)
    assert answer.status_code == 200, answer.text
    return answer.json()["quests"][-1]


def joined(client, quest, uuid=ALEX):
    """The player is on the quest: counting starts now."""
    player(core_of(client), "test", "Alex", uuid)
    counting(client, sm.ctx_of(client), quest, uuid)


def check(client):
    call(client, core_of(client).quests.progress.check)
    return client.get("/api/servers/test/quests").json()["quests"][-1]


# ------------------------------------------------------------ reading the lines
def test_the_npc_and_structure_lines_are_read():
    assert signals(PREFIX + NPC).companion_npc == (ALEX, "Old Innkeeper")
    assert signals(PREFIX + TAVERN).companion_structure == (
        ALEX,
        "nova_structures:tavern",
        -120,
        48,
    )


@pytest.mark.parametrize(
    "said",
    [
        f"<Bob> {NPC}",  # chat
        f"[Bob] {TAVERN}",  # /say
        f"* Bob {NPC}",  # /me
        "Companion event: npc Steve Old Innkeeper",  # a name, not an id
        f"Companion event: npc {ALEX} ",
        f"Companion event: npc {ALEX} " + "x" * 65,
        f"Companion event: structure {ALEX} Tavern -120 48",  # not a structure id
        f"Companion event: structure {ALEX} nova_structures:tavern here 48",
        f"Companion event: structure {ALEX} nova_structures:tavern -120 48 7",
    ],
)
def test_lines_a_player_could_type_are_not_read(said):
    found = signals(f"[12:00:00] [Server thread/INFO] (Minecraft) {said}")
    assert found.companion_npc is None
    assert found.companion_structure is None


# ------------------------------------------------------------ where they run
def test_npcs_use_fancynpcs_on_paper(paper):
    assert [m["name"] for m in turn_on(paper, "npcs")["mods"]] == ["FancyNpcs"]


def test_npcs_use_easy_npc_on_mods_servers(fabric):
    assert [m["name"] for m in turn_on(fabric, "npcs")["mods"]] == ["Easy NPC"]


def test_dungeons_is_greyed_on_paper_with_the_reason(paper):
    found = sm.feature_of(paper.get("/api/servers/test/quests").json(), "dungeons")
    assert found["reason"] == "Dungeons needs Fabric, Forge or NeoForge (Dungeons and Taverns)."
    assert paper.put(f"{sm.FEATURES}/dungeons", json={"on": True}).status_code == 400


def test_dungeons_uses_dungeons_and_taverns_with_yungs_as_an_option(fabric):
    card = turn_on(fabric, "dungeons")
    assert [m["name"] for m in card["mods"]] == ["Dungeons and Taverns"]
    assert sm.options(fabric, "dungeons") == {"yungs_better_dungeons": ("offered", None)}


# ------------------------------------------------------------ Talk to NPC X
def test_talking_to_the_npc_finishes_the_quest(fabric):
    turn_on(fabric, "npcs")
    ctx = sm.ctx_of(fabric)
    quest = quest_of(fabric, kind="npc", goal="  old   INNKEEPER ", count=9)
    assert (quest["goal"], quest["count"]) == ("old innkeeper", 1)
    joined(fabric, quest)
    roleplay_extras.npc_talked(ctx, ALEX, "Blacksmith")  # another NPC
    check(fabric)
    assert progress(core_of(fabric), quest, ALEX) == (0, None)
    roleplay_extras.npc_talked(ctx, ALEX, "Old  Innkeeper")
    check(fabric)
    done, finished = progress(core_of(fabric), quest, ALEX)
    assert done == 1 and finished


def test_talks_before_joining_the_quest_do_not_count(fabric):
    turn_on(fabric, "npcs")
    ctx = sm.ctx_of(fabric)
    roleplay_extras.npc_talked(ctx, ALEX, "Old Innkeeper")
    quest = quest_of(fabric, kind="npc", goal="Old Innkeeper")
    joined(fabric, quest)
    check(fabric)
    assert progress(core_of(fabric), quest, ALEX) == (0, None)


def test_an_npc_quest_needs_a_name_and_npcs_on(fabric):
    assert "Turn on NPCs" in sm.make(fabric, kind="npc", goal="Bob").json()["detail"]
    turn_on(fabric, "npcs")
    assert sm.make(fabric, kind="npc", goal="  ").json()["detail"] == (
        "Write the name of the NPC to talk to."
    )
    assert "64 characters" in sm.make(fabric, kind="npc", goal="x" * 65).json()["detail"]


def test_npc_talks_are_not_counted_while_npcs_is_off(fabric):
    ctx = sm.ctx_of(fabric)
    roleplay_extras.npc_talked(ctx, ALEX, "Old Innkeeper")
    assert roleplay_extras.counted(core_of(fabric).db, "test", ALEX, "npc", "old innkeeper") == 0


def test_without_companion_events_the_quest_says_it_waits(fabric):
    turn_on(fabric, "npcs")
    quest = quest_of(fabric, kind="npc", goal="Old Innkeeper")
    joined(fabric, quest)
    assert check(fabric)["paused"] == roleplay_extras.NEEDS_COMPANION
    sm.ctx_of(fabric).companion_kills = True  # "Companion events: on" was read
    assert check(fabric)["paused"] is None


# ------------------------------------------------------------ Find dungeons
def test_each_dungeon_counts_once_and_other_structures_never(fabric):
    turn_on(fabric, "dungeons")
    ctx = sm.ctx_of(fabric)
    quest = quest_of(fabric, kind="dungeon", count=2)
    joined(fabric, quest)
    roleplay_extras.structure_entered(ctx, ALEX, "nova_structures:tavern", -120, 48)
    roleplay_extras.structure_entered(ctx, ALEX, "nova_structures:tavern", -120, 48)  # again
    roleplay_extras.structure_entered(ctx, ALEX, "minecraft:village_plains", 0, 0)
    roleplay_extras.structure_entered(ctx, ALT, "nova_structures:bunker", 5, 5)  # someone else
    check(fabric)
    assert progress(core_of(fabric), quest, ALEX) == (1, None)
    roleplay_extras.structure_entered(ctx, ALEX, "betterdungeons:small_dungeon", 300, -16)
    check(fabric)
    done, finished = progress(core_of(fabric), quest, ALEX)
    assert done == 2 and finished


def test_dungeons_found_while_dungeons_is_off_do_not_count(fabric):
    ctx = sm.ctx_of(fabric)
    roleplay_extras.structure_entered(ctx, ALEX, "nova_structures:tavern", -120, 48)
    assert roleplay_extras.dungeons_found(core_of(fabric).db, "test", ALEX) == 0


def test_the_discord_board_words():
    assert task({"kind": "npc", "goal": "old innkeeper", "count": 1}) == "talk to old innkeeper"
    assert task({"kind": "dungeon", "goal": "", "count": 3}) == "find 3 dungeons"
