"""Player guide: a written book written from the quests and the Roleplay
features that are on, given on a player's first join and again with !guide
or /quests guide. People's edits stay by section; a section that comes after
the guide was turned on waits for review before players read it."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from agent.minecraft.commands import validate
from agent.quests import playerguide
from tests.fake_discord import wait_for
from tests.test_discord import console, core_of
from tests.test_discord_levels import ALEX, ALT, call
from tests.test_discord_quests import lines
from tests.test_helpers import add_helper
from tests.test_quests_chat import agent, joined, say, told  # noqa: F401

ROOT = Path(__file__).parent.parent
PAGE = "/api/servers/test/quests"
GUIDE = f"{PAGE}/guide"
DAILY = f"{PAGE}/features/daily_rewards"


def turn(agent, on, **kw):  # noqa: F811
    answer = agent.put(GUIDE, json={"on": on}, **kw)
    return answer


def guide(agent):  # noqa: F811
    return agent.get(PAGE).json()["player_guide"]


def section(agent, key, text=None):  # noqa: F811
    answer = agent.put(f"{GUIDE}/sections/{key}", json={"text": text})
    assert answer.status_code == 200, answer.text
    return {s["key"]: s for s in answer.json()["player_guide"]["sections"]}


def read_pages(item):
    """A written book item's pages, read back the way Minecraft reads them."""
    listed = re.search(r"pages:\[(.*)\]\}\]?$", item)[1]
    if not listed.startswith("'"):  # SNBT strings, which read the same escapes as JSON
        return json.loads(f"[{listed}]")
    # JSON inside single-quoted SNBT strings
    quoted = re.findall(r"'((?:[^'\\]|\\.)*)'", listed)
    return [json.loads(re.sub(r"\\(.)", r"\1", q)) for q in quoted]


def books(ctx, name):
    """The written books given to this player, as their pages."""
    start = f"> give {name} "
    given = [line.removeprefix(start) for line in lines(ctx) if line.startswith(start)]
    return [read_pages(g) for g in given if g.startswith("written_book")]


# ------------------------------------------------------------ turning it on
def test_nothing_is_given_until_the_owner_turns_it_on(agent):  # noqa: F811
    assert guide(agent)["on"] is False
    ctx = joined(agent, ("Alex", ALEX))
    say(agent, ctx, "Alex", "!guide")
    assert told(ctx, "Alex") == ["The owner hasn't turned on the player guide on Test Server."]
    assert books(ctx, "Alex") == []


def test_a_first_join_gets_the_book_and_a_second_join_does_not(agent):  # noqa: F811
    assert turn(agent, True).json()["player_guide"]["on"] is True
    ctx = joined(agent, ("Alex", ALEX))
    wait_for(lambda: books(ctx, "Alex"))
    [book] = books(ctx, "Alex")
    assert book[0].startswith("Quests\n\nWelcome to Test Server! Say !quests in chat")
    assert "Say !guide for a new copy." in " ".join(book)
    console(agent, "fakeleave Alex")
    wait_for(lambda: not ctx.players.online())
    console(agent, f"fakejoin Alex {ALEX}")
    wait_for(lambda: ctx.players.online())
    say(agent, ctx, "Alex", "!quests")
    assert len(books(ctx, "Alex")) == 1
    assert told(ctx, "Alex") == ["There are no quests on Test Server right now."]


def test_guide_in_chat_and_from_the_companion_mod_gives_a_new_copy(agent):  # noqa: F811
    turn(agent, True)
    ctx = joined(agent, ("Alex", ALEX))
    wait_for(lambda: books(ctx, "Alex"))
    say(agent, ctx, "Alex", "!guide")
    call(agent, core_of(agent).quests.chat.asked, ctx, ALEX, "guide")
    assert len(books(ctx, "Alex")) == 3
    assert told(ctx, "Alex") == ["Here's the player guide."] * 2
    call(agent, core_of(agent).quests.chat.asked, ctx, ALEX, "help")
    assert told(ctx, "Alex")[-2:] == [
        "/quests guide gives you the player guide.",
        "/quests top shows the leaderboards.",
    ]


def test_only_the_owner_and_manage_quests_change_it(agent):  # noqa: F811
    owner = dict(agent.headers)
    sam = add_helper(agent, owner, servers=["test"])
    assert turn(agent, True, headers=sam).status_code == 403
    assert agent.put(f"{GUIDE}/sections/quests", json={}, headers=sam).status_code == 403
    agent.put("/api/accounts/sam", json={"grants": {"test": ["quests.manage"]}}, headers=owner)
    assert turn(agent, True, headers=sam).json()["player_guide"]["on"] is True


# ------------------------------------------------------------ edits and review
def test_edits_stay_when_a_feature_turns_off_and_on(agent):  # noqa: F811
    turn(agent, True)
    agent.put(DAILY, json={"on": True})
    found = {s["key"]: s for s in guide(agent)["sections"]}
    assert found["daily_rewards"]["review"] is True  # came after the guide was turned on
    found = section(agent, "daily_rewards", "Log in  every day\r\n\n\n\nfor a prize!")
    assert found["daily_rewards"]["text"] == "Log in every day\n\nfor a prize!"
    assert (found["daily_rewards"]["edited"], found["daily_rewards"]["review"]) == (True, False)
    agent.put(DAILY, json={"on": False})
    assert "daily_rewards" not in {s["key"] for s in guide(agent)["sections"]}
    agent.put(DAILY, json={"on": True})
    found = {s["key"]: s for s in guide(agent)["sections"]}
    assert found["daily_rewards"]["text"] == "Log in every day\n\nfor a prize!"
    assert found["daily_rewards"]["review"] is False
    found = section(agent, "daily_rewards", "")  # back to Command Block's text
    assert found["daily_rewards"]["text"] == found["daily_rewards"]["generated"]
    assert found["daily_rewards"]["edited"] is False


def test_a_section_waiting_for_review_stays_out_of_the_book(agent):  # noqa: F811
    turn(agent, True)
    agent.put(DAILY, json={"on": True})
    ctx = joined(agent, ("Alex", ALEX))
    wait_for(lambda: books(ctx, "Alex"))
    assert not any("Daily rewards" in page for page in books(ctx, "Alex")[0])
    section(agent, "daily_rewards")  # "Looks good"
    say(agent, ctx, "Alex", "!guide")
    assert any(page.startswith("Daily rewards\n\n") for page in books(ctx, "Alex")[-1])


def test_a_section_that_isnt_in_the_guide_cant_be_edited(agent):  # noqa: F811
    turn(agent, True)
    answer = agent.put(f"{GUIDE}/sections/daily_rewards", json={"text": "hi"})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "That section isn't in the guide now."
    answer = agent.put(f"{GUIDE}/sections/quests", json={"text": "x" * 1001})
    assert answer.status_code == 400


# ------------------------------------------------------------ telling players
def test_players_with_an_old_copy_are_told_once(agent):  # noqa: F811
    turn(agent, True)
    ctx = joined(agent, ("Alex", ALEX), ("Bob", ALT))
    wait_for(lambda: books(ctx, "Alex") and books(ctx, "Bob"))
    console(agent, "fakeleave Bob")
    wait_for(lambda: len(ctx.players.online()) == 1)
    section(agent, "quests", "Be nice to each other.")
    updated = "The player guide was updated. Say !guide for the new copy."
    assert told(ctx, "Alex") == [updated]
    section(agent, "quests", "Be nice to each other.")  # the same book: not told again
    assert told(ctx, "Alex") == [updated]
    console(agent, f"fakejoin Bob {ALT}")
    wait_for(lambda: told(ctx, "Bob"))
    assert told(ctx, "Bob") == [updated]
    say(agent, ctx, "Alex", "!guide")
    assert books(ctx, "Alex")[-1] == ["Quests\n\nBe nice to each other."]


# ------------------------------------------------------------ the book itself
def test_pages_split_at_words_and_each_section_starts_a_page():
    ctx = SimpleNamespace()
    long = " ".join(["word"] * 100)
    found = [
        {"key": "quests", "title": "Quests", "text": long, "review": False},
        {"key": "x", "title": "Later", "text": "Wait", "review": True},
        {"key": "y", "title": "Towns", "text": "Line one\nLine two", "review": False},
    ]
    original = playerguide.sections
    playerguide.sections = lambda _ctx: found
    try:
        book = playerguide.pages(ctx)
    finally:
        playerguide.sections = original
    assert all(len(page) <= playerguide.PAGE_CHARS for page in book)
    assert " ".join(book[:-1]).split() == ["Quests", *["word"] * 100]
    assert book[-1] == "Towns\n\nLine one\nLine two"


def test_the_book_command_passes_the_console_check_on_every_version():
    book = ['Quests\n\nIt\'s "fun"; a<b & $x | `y` \\ é']
    for version, start in (
        ("1.20.1", "written_book{"),
        ("1.21.1", "written_book[written_book_content={"),
        ("26.3", "written_book[written_book_content={"),
    ):
        item = playerguide.book_item(book, version)
        assert item.startswith(start), version
        command = f"give Alex {item}"
        assert validate(command, confirm=True, max_length=playerguide.COMMAND_MAX).raw == command
        assert read_pages(item) == book


def test_servers_that_cant_get_a_book_say_why():
    def ctx(dialect, version):
        return SimpleNamespace(
            name="Test Server",
            config=SimpleNamespace(server_type=SimpleNamespace(dialect=dialect)),
            server=SimpleNamespace(mc_version=version),
        )

    assert "Bedrock" in playerguide.why_not(ctx("bedrock", "1.21.50"))
    assert playerguide.why_not(ctx("java", None)) == (
        "Start Test Server once so Command Block can read its Minecraft version."
    )
    assert playerguide.why_not(ctx("java", "1.13.2")) == (
        "The player guide needs Minecraft 1.14 or newer."
    )
    assert playerguide.why_not(ctx("java", "26.3")) is None


def test_the_routes_are_in_both_route_lists():
    for app in ("desktop", "mobile"):
        routes = (ROOT / app / "api-routes.txt").read_text().splitlines()
        assert "PUT /api/servers/{server_id}/quests/guide" in routes, app
        assert "PUT /api/servers/{server_id}/quests/guide/sections/{key}" in routes, app
