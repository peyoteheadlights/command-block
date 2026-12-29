"""The Bedrock menu: on a Geyser server, /quests with no words from a Bedrock
player asks for a Floodgate menu. The agent sends it to the Companion mod as
"quests form <player id> <menu>", and each button sends the same words a
player could type after /quests."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from agent.quests import rules
from tests.test_discord import core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines, make
from tests.test_player_guide import section
from tests.test_player_guide import turn as guide_on
from tests.test_quest_ideas import turn as ideas_on
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401

ROOT = Path(__file__).parent.parent


def menus(ctx, uuid=ALEX):
    """The menus sent for this player, decoded."""
    start = f"> quests form {uuid} "
    sent = [line.removeprefix(start) for line in lines(ctx) if line.startswith(start)]
    return [json.loads(base64.b64decode(menu)) for menu in sent]


def ask(agent, ctx, words, uuid=ALEX):  # noqa: F811
    call(agent, core_of(agent).quests.chat.asked, ctx, uuid, words)


def test_the_menu_lists_the_quests_with_claim_buttons(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    quest = make(agent, title="Bring diamonds", kind="items", goal="diamond", count=10)
    ask(agent, ctx, "menu")
    assert menus(ctx) == [
        {
            "title": "Quests on Test Server",
            "text": "Pick a quest to join it or say it's done.",
            "buttons": [
                {
                    "text": f"{quest['id']}. Bring diamonds (not joined)",
                    "words": f"claim {quest['id']}",
                },
                {"text": "Leaderboards", "words": "top"},
            ],
        }
    ]
    assert told(ctx, "Alex") == []


def test_a_button_does_the_same_as_the_chat_command(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    make(agent, title="Bring diamonds", kind="items", goal="diamond", count=10)
    ask(agent, ctx, "menu")
    ask(agent, ctx, menus(ctx)[0]["buttons"][0]["words"])  # what the Companion mod logs
    say(agent, ctx, "Alex", "!quests")
    clicked, typed = told(ctx, "Alex")[0], told(ctx, "Alex")[-1]
    assert clicked.startswith("You joined quest")
    assert typed.endswith("Bring diamonds (0 of 10)")
    ask(agent, ctx, "menu")
    assert menus(ctx)[-1]["buttons"][0]["text"].endswith("Bring diamonds (0 of 10)")


def test_no_quests_says_so_and_suggest_and_how_to_play_show_when_on(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    ask(agent, ctx, "menu")
    assert menus(ctx)[-1]["text"] == "There are no quests on Test Server right now."
    assert menus(ctx)[-1]["buttons"] == [{"text": "Leaderboards", "words": "top"}]
    ideas_on(agent, True)
    guide_on(agent, True)
    ask(agent, ctx, "menu")
    assert menus(ctx)[-1]["buttons"] == [
        {"text": "Suggest a quest", "words": "suggest", "ask": "Your quest idea"},
        {"text": "How to play", "words": "howtoplay"},
        {"text": "Leaderboards", "words": "top"},
    ]
    ask(agent, ctx, "suggest Build a lighthouse")  # the button's words and what was typed
    assert told(ctx, "Alex")[-1] == (
        "Thanks! The owner and moderators of Test Server will see your idea."
    )


def test_how_to_play_shows_the_current_guide(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    guide_on(agent, True)
    ask(agent, ctx, "howtoplay")
    parts = menus(ctx)[-1]
    assert parts["title"] == "How to play"
    assert parts["buttons"] == [
        {"text": "Quests", "words": "guidepart 1"},
        {"text": "Back", "words": "menu"},
    ]
    section(agent, "quests", "Say !quests to see what's going on.")
    ask(agent, ctx, "guidepart 1")
    assert menus(ctx)[-1] == {
        "title": "Quests",
        "text": "Say !quests to see what's going on.",
        "buttons": [{"text": "Back", "words": "howtoplay"}],
    }
    ask(agent, ctx, "guidepart 9")  # not a part: the list again
    assert menus(ctx)[-1]["title"] == "How to play"


def test_how_to_play_with_the_guide_off_says_so(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    ask(agent, ctx, "howtoplay")
    assert menus(ctx) == []
    assert told(ctx, "Alex") == ["There's no player guide on Test Server."]


def test_only_an_online_player_gets_a_menu(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    ask(agent, ctx, "menu", uuid=ALT)
    assert menus(ctx, ALT) == []


def test_menu_pages_wait_apart_from_chat_commands(agent, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rules, "CHAT_EVERY", 60)
    ctx = joined(agent, ("Alex", ALEX))
    guide_on(agent, True)
    for _ in range(3):
        ask(agent, ctx, "menu")
    ask(agent, ctx, "howtoplay")
    assert [m["title"] for m in menus(ctx)] == ["Quests on Test Server", "How to play"]
    ask(agent, ctx, "list")  # the mod's answer when the menu couldn't be shown
    say(agent, ctx, "Alex", "!guide")  # chat commands still share one wait
    assert told(ctx, "Alex") == ["There are no quests on Test Server right now."]


def test_long_menus_are_cut_to_what_the_companion_mod_takes(agent):  # noqa: F811
    ctx = joined(agent, ("Alex", ALEX))
    for n in range(rules.MAX_ACTIVE):
        make(agent, title=f"Quest {n} " + "🐉" * 40)
    ask(agent, ctx, "menu")
    menu = menus(ctx)[-1]
    assert len(menu["buttons"]) == rules.MAX_ACTIVE + 1  # and Leaderboards
    # Java counts a dragon as 2 characters: 80 in all
    assert all(len(b["text"].encode("utf-16-le")) // 2 <= 80 for b in menu["buttons"])
    big = "🐉" * 6000  # 24,000 bytes once written as UTF-8
    call(agent, core_of(agent).quests.chat._form, ctx, ALEX, "Guide", big, [])
    sent = [line for line in lines(ctx) if line.startswith("> quests form ")][-1]
    assert len(sent.split()[-1]) <= rules.FORM_MOST
    assert menus(ctx)[-1]["text"] and big.startswith(menus(ctx)[-1]["text"])


def test_cut_counts_like_java():
    assert rules._cut("abc", 2) == "ab"
    assert rules._cut("a🐉b", 2) == "a"
    assert rules._cut("a🐉b", 3) == "a🐉"
    assert rules._cut("short", 80) == "short"


def test_the_protocol_s_menu_is_what_the_agent_sends():
    text = (ROOT / "companion" / "PROTOCOL.md").read_text(encoding="utf-8")
    line = next(t for t in text.splitlines() if t.startswith("quests form "))
    menu = json.loads(base64.b64decode(line.split()[-1]))
    assert set(menu) == {"title", "text", "buttons"}
    assert {"text", "words", "ask"} >= {k for b in menu["buttons"] for k in b}
