"""The Companion mod's quest events, read from the server's console:

    Companion events: on
    Companion event: kill <player id> <mob type> <mob name>
    Companion quests: <player id> [words]

The first says the mod reports kills; the second counts named-boss kills by
mob type, not only by name; the third is a player's /quests command."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from agent.quests import roleplay_extras
from tests.fake_discord import wait_for
from tests.test_companion_checks import signals
from tests.test_discord import console, core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines, make
from tests.test_quests_chat import agent, joined, told  # noqa: F401
from tests.test_roleplay_extras import counting, turn

KILL = f"Companion event: kill {ALT} minecraft:wither_skeleton Bone King"
PREFIXES = (
    "[12:00:00] [Server thread/INFO] (Companion) ",
    "[12:00:00] [Server thread/INFO] [Companion/]: ",
    "[12:00:00 INFO]: [CommandBlockCompanion] ",
)
NAMED = "Named entity WitherSkeleton['Bone King'/12, l='ServerLevel[world]', x=1.0] died: "


# ------------------------------------------------------------ reading the lines
@pytest.mark.parametrize("prefix", PREFIXES)
def test_each_loader_s_lines_are_read(prefix):
    assert signals(prefix + "Companion events: on").companion_events
    assert signals(prefix + KILL).companion_kill == (ALT, "minecraft:wither_skeleton", "Bone King")
    assert signals(prefix + f"Companion quests: {ALEX} claim 2").companion_quests == (
        ALEX,
        "claim 2",
    )
    assert signals(prefix + f"Companion quests: {ALEX}").companion_quests == (ALEX, "")


@pytest.mark.parametrize(
    "said",
    [
        f"<Bob> {KILL}",  # chat
        f"[Not Secure] <Bob> {KILL}",
        f"[Bob] {KILL}",  # /say
        f"* Bob {KILL}",  # /me
        "Companion event: kill Steve minecraft:wither_skeleton Bone King",  # a name, not an id
        f"Companion event: kill {ALT} Wither Bone King",  # not a mob type
        f"Companion event: kill {ALT} minecraft:wither_skeleton ",
        f"Companion event: kill {ALT} minecraft:wither_skeleton " + "x" * 65,
        f"<Bob> Companion quests: {ALEX} claim 1",
        f"Companion quests: {ALEX} " + "x" * 101,
        "<Bob> Companion events: on",
        "Companion events: on please",
    ],
)
def test_lines_a_player_could_type_are_not_read(said):
    found = signals(f"[12:00:00] [Server thread/INFO] (Minecraft) {said}")
    assert not found.companion_events
    assert found.companion_kill is None
    assert found.companion_quests is None


def test_the_protocol_s_example_lines_are_read():
    text = (Path(__file__).parents[1] / "companion" / "PROTOCOL.md").read_text(encoding="utf-8")
    examples = re.findall(r"^Companion (?:events?|quests): .*$", text, re.MULTILINE)
    assert len(examples) >= 5
    for line in examples:
        found = signals(f"[12:00:00] [Server thread/INFO] (Companion) {line}")
        assert (
            found.companion_events
            or found.companion_kill
            or found.companion_npc
            or found.companion_structure
            or found.companion_quests
        ), line


# ------------------------------------------------------------ boss kills
def boss_quest(agent, ctx):  # noqa: F811
    turn(agent, "boss_events")
    quest = make(agent, title="King", kind="boss", goal="Bone King", count=5)
    counting(agent, ctx, quest, ALT)
    return core_of(agent)


def kills(core):
    return roleplay_extras.counted(core.db, "test", ALT, "boss", "bone_king")


def test_a_kill_event_counts_for_boss_quests_only_with_the_boss_s_mob_type(agent):  # noqa: F811
    ctx = joined(agent, ("Steve", ALT))
    core = boss_quest(agent, ctx)
    console(agent, f"fakeline Companion event: kill {ALT} minecraft:zombie Bone King")
    console(agent, f"fakeline {KILL}")
    wait_for(lambda: kills(core) == 1)
    assert ctx.companion_kills


def test_with_kill_events_on_a_name_tagged_mob_does_not_count(agent):  # noqa: F811
    ctx = joined(agent, ("Steve", ALT))
    core = boss_quest(agent, ctx)
    console(agent, "fakeline Companion events: on")
    wait_for(lambda: ctx.companion_kills)
    console(agent, f"fakeline {NAMED}Bone King was slain by Steve")  # a zombie named so
    console(agent, f"fakeline {NAMED}Bone King was slain by Steve")
    console(agent, f"fakeline {KILL}")  # the real boss
    wait_for(lambda: kills(core) == 1)


def test_a_death_line_and_its_kill_event_count_once(agent):  # noqa: F811
    ctx = joined(agent, ("Steve", ALT))
    core = boss_quest(agent, ctx)
    # the agent started after the server, so it missed "Companion events: on"
    console(agent, f"fakeline {NAMED}Bone King was slain by Steve")
    console(agent, f"fakeline {KILL}")
    wait_for(lambda: ctx.companion_kills)
    console(agent, f"fakeline {KILL}")  # the next kill
    wait_for(lambda: kills(core) == 2)


def test_a_new_start_forgets_kill_events_until_they_say_on(agent):  # noqa: F811
    ctx = joined(agent, ("Steve", ALT))
    ctx.companion_kills = True
    call(agent, ctx._before_launch)
    assert not ctx.companion_kills


def test_a_player_saying_stopping_server_keeps_kill_events_on(agent):  # noqa: F811
    ctx = joined(agent, ("Steve", ALT))
    ctx.companion_kills = True
    console(agent, "fakechat Steve Stopping server")
    # Lines are handled in order, so once the next one shows the chat line is done.
    console(agent, "fakeline Steve has made the advancement [Stone Age]")
    wait_for(lambda: any("Stone Age" in line for line in lines(ctx)))
    assert ctx.companion_kills


# ------------------------------------------------------------ /quests
def test_slash_quests_lists_and_claims_for_that_player(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    quest = make(agent, title="Bring diamonds", kind="items", goal="diamond", count=10)
    console(agent, f"fakeline Companion quests: {ALEX}")
    wait_for(lambda: told(ctx, "Alex"))
    assert told(ctx, "Alex") == [
        "Quests on Test Server. Say /quests claim and a number to join one or say it's done:",
        f"{quest['id']}. Bring diamonds (not joined)",
    ]
    core = core_of(agent)
    call(agent, core.quests.chat.asked, ctx, ALEX, f"claim {quest['id']}")
    assert told(ctx, "Alex")[-1] == (
        f"You joined quest {quest['id']}: Bring diamonds. "
        f"Say /quests claim {quest['id']} again with the 10 diamond on you."
    )
    call(agent, core.quests.chat.asked, ctx, ALEX, "claim")
    assert told(ctx, "Alex")[-1] == (
        "Say /quests claim and a quest's number, like /quests claim 1. /quests lists them."
    )
    assert told(ctx, "Bob") == []


def test_other_words_get_a_short_help(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    call(agent, core_of(agent).quests.chat.asked, ctx, ALEX, "dance")
    assert told(ctx, "Alex") == [
        "/quests lists the quests here. /quests claim 1 claims quest 1.",
        "/quests top shows the leaderboards.",
    ]


def test_a_player_who_is_not_online_gets_nothing(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    call(agent, core_of(agent).quests.chat.asked, ctx, ALT, "list")
    assert told(ctx, "Alex") == []
