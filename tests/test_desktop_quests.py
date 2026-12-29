"""The Roleplay and Quests page, clicked through against the real agent with
the fake Discord and the fake Minecraft servers."""

from __future__ import annotations

import pytest

from .fake_discord import GUILD_ID, MEMBER_ID, wait_for
from .test_desktop_app import button, owner, shown_text, signed_in_on
from .test_desktop_app import wait_for as wait_for_window
from .test_desktop_discord import discord_http  # noqa: F401  (the fixture)
from .test_desktop_pages import open_page
from .test_discord import fake  # noqa: F401  (the fixture)

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 is in requirements-dev")

ALEX = "069a79f4-44e9-4726-a5be-fca90e38aaf5"


def png() -> bytes:
    """A real little picture, made by Qt."""
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QColor, QImage

    image = QImage(4, 3, QImage.Format.Format_RGB32)
    image.fill(QColor("green"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data.data())


def named(page, kind, name):
    return next(w for w in page.findChildren(kind) if w.accessibleName() == name)


@pytest.fixture
def quests_page(qapp, fake, discord_http):  # noqa: F811
    made = discord_http.post(
        f"/api/discord/guilds/{GUILD_ID}/setup",
        json={"servers": ["survival"]},
        headers=owner(discord_http),
    )
    assert made.status_code == 200, made.text
    core = discord_http.agent.app.state.core
    wait_for(lambda: core.discord.reports.get(GUILD_ID, {}).get("roles"))
    window = signed_in_on(qapp, discord_http)
    page = open_page(qapp, window, "Roleplay and Quests")
    wait_for_window(qapp, lambda: "No quests yet" in shown_text(page))
    return window, page, core


def test_a_quest_is_made_from_the_form_and_ended(qapp, quests_page):
    window, page, core = quests_page
    named(page, QtWidgets.QLineEdit, "Title").setText("Night owl")
    kind = named(page, QtWidgets.QComboBox, "What players do")
    kind.setCurrentIndex(kind.findData("joins"))
    named(page, QtWidgets.QSpinBox, "How many").setValue(3)
    repeat = named(page, QtWidgets.QComboBox, "Comes back")
    repeat.setCurrentIndex(repeat.findData("weekly"))
    named(page, QtWidgets.QSpinBox, "Level XP").setValue(50)
    role = named(page, QtWidgets.QComboBox, "Discord role")
    role.setCurrentIndex(role.findText("Friends of Sam"))
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "1. Night owl" in shown_text(page))
    text = shown_text(page)
    assert "Join 3 times" in text and "every week" in text
    assert "Discord role Friends of Sam" in text and "50 Level XP" in text
    assert named(page, QtWidgets.QLineEdit, "Title").text() == ""  # the form is empty again
    # A bad quest shows the agent's words in the form.
    kind.setCurrentIndex(kind.findData("stat"))
    named(page, QtWidgets.QLineEdit, "Title").setText("Miner")
    named(page, QtWidgets.QLineEdit, "Which one").setText("not a stat")
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "mined:diamond_ore" in shown_text(page))
    asked = []
    window.confirm = lambda title, body, yes: asked.append(title) or True
    button(page, "End quest").click()
    wait_for_window(qapp, lambda: "No quests yet" in shown_text(page))
    assert asked == ["End Night owl?"]
    assert core.quests.active("survival") == []


def test_claims_are_approved_with_their_screenshot_and_ideas_answered(qapp, fake, quests_page):  # noqa: F811
    window, page, core = quests_page
    core.links.link(ALEX, "Alex", "java", "survival", MEMBER_ID, "sam", "test")
    made = window.agent.on("survival", "POST", "/quests", {"title": "Castle", "kind": "approval"})
    quest_id = made["quests"][0]["id"]
    fake.files["/a/castle.png"] = png()
    fake.command(
        "quest done",
        {"quest": quest_id, "note": "by the lake", "screenshot": "9", "server": "survival"},
        resolved={
            "attachments": {"9": {"url": "https://cdn.discordapp.com/a/castle.png", "size": 70}}
        },
    )
    # "Let players suggest quests" starts off; ticking it lets ideas in.
    page.load()
    ideas_on = next(
        b for b in page.findChildren(QtWidgets.QCheckBox) if "Let players suggest" in b.text()
    )
    wait_for_window(qapp, lambda: ideas_on.isVisibleTo(page) and not ideas_on.isChecked())
    ideas_on.click()
    wait_for(lambda: core.quests.ideas_on("survival"))
    fake.command(
        "quest suggest",
        {"title": "Race to the End", "details": "first one wins", "server": "survival"},
    )
    fake.command("quest suggest", {"title": "Dull idea", "server": "survival"})
    wait_for(
        lambda: (
            core.quests.claims.waiting("survival") and len(core.quests.suggestions("survival")) == 2
        )
    )
    page.load()
    wait_for_window(qapp, lambda: 'sam says they did "Castle"' in shown_text(page))
    assert "by the lake" in shown_text(page) and "Race to the End" in shown_text(page)
    button(page, "See the screenshot").click()
    wait_for_window(
        qapp,
        lambda: any(
            lbl.pixmap() is not None and not lbl.pixmap().isNull()
            for lbl in page.findChildren(QtWidgets.QLabel)
        ),
    )
    button(page, "Approve").click()
    wait_for_window(qapp, lambda: "Waiting for your OK" not in shown_text(page))
    assert core.quests.times_finished(quest_id, MEMBER_ID) == 1
    # An idea fills the form; making it answers the idea.
    named(page, QtWidgets.QPushButton, "Make it a quest: Race to the End").click()
    assert named(page, QtWidgets.QLineEdit, "Title").text() == "Race to the End"
    kind = named(page, QtWidgets.QComboBox, "What players do")
    kind.setCurrentIndex(kind.findData("approval"))
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "2. Race to the End" in shown_text(page))
    named(page, QtWidgets.QPushButton, "No thanks: Dull idea").click()
    wait_for_window(qapp, lambda: "Quest ideas from players" not in shown_text(page))
    assert core.quests.suggestions("survival") == []


def test_the_page_paints_small_and_large_and_moderators_get_the_level_roles(qapp, quests_page):
    window, page, core = quests_page
    window.agent.on(
        "survival", "POST", "/quests", {"title": "Hours", "kind": "playtime", "count": 5}
    )
    page.load()
    wait_for_window(qapp, lambda: "Play 5 h" in shown_text(page))
    assert "Levels in Friends" in shown_text(page)  # the Level roles box, here too
    for technical, size in ((False, (760, 520)), (True, (1600, 1000))):
        window.set_mode(technical)
        window.resize(*size)
        qapp.processEvents()
        page.grab()
    window.set_mode(False)
    page.load()

    def tick():
        return next(
            (
                b
                for b in page.findChildren(QtWidgets.QCheckBox)
                if b.isVisibleTo(page) and b.text().startswith("Post level-ups")
            ),
            None,
        )

    wait_for_window(qapp, tick)
    # A reload rebuilds the Levels box, so untick and save on the same one.
    box = tick()
    box.setChecked(False)
    button(box.parentWidget(), "Save Levels").click()
    wait_for(
        lambda: core.db.get_setting("discord_levels", {}).get(GUILD_ID, {}).get("announce") is False
    )


def test_the_page_has_three_parts_and_a_guide_box_by_server_type(qapp, quests_page):
    window, page, core = quests_page
    shown = shown_text(page)
    for part in ("Quests", "Community events", "Roleplay features"):
        assert any(
            w.text() == part and w.isVisibleTo(page) for w in page.findChildren(QtWidgets.QLabel)
        ), part
    # Every roleplay feature is listed, off on a new server, with a Turn on button.
    assert "Every roleplay feature is off until you turn it on" in shown
    assert "Daily rewards  ·  Off" in shown
    assert "logging in a number of days in a row" in shown
    assert button(page, "Turn on").isEnabled()
    assert "How quests work on this server" in shown
    assert "quests need no mod" in shown  # the fake server runs mods
    # Learn more shows the longer help in place.
    assert "gets a quest's rewards once" not in shown
    button(page, "Learn more").click()
    wait_for_window(qapp, lambda: "gets a quest's rewards once" in shown_text(page))
    # A Paper server with Geyser gets its own words.
    ctx = core.servers["survival"]
    ctx.config.set("server.type", "paper")
    ctx.config.set("server.crossplay", True)
    page.load()
    wait_for_window(qapp, lambda: "quests need no plugin" in shown_text(page))
    assert "join through Geyser" in shown_text(page)
    # Don't show again hides it, and the agent keeps that for this account.
    box = next(
        w
        for w in page.findChildren(QtWidgets.QWidget)
        if w.property("key") == "quests.guide.title" and w.isVisibleTo(page)
    )
    box.findChild(QtWidgets.QPushButton, "dontShowAgain").click()
    wait_for(lambda: "quests.guide.title" in core.auth.preferences.hidden("admin"))
    page.load()
    wait_for_window(qapp, lambda: "How quests work" not in shown_text(page))
    assert "Make quest" in [b.text() for b in page.findChildren(QtWidgets.QPushButton)]


def test_the_tab_is_there_on_every_server_type(qapp, quests_page):
    window, page, core = quests_page
    screen = window.server_screen
    row = dict(screen.row)
    kinds = {
        "Vanilla": {"edition": "java", "content": None, "capabilities": {}},
        "Paper": {"edition": "java", "content": "plugins", "capabilities": {"mods": True}},
        "Fabric": {"edition": "java", "content": "mods", "capabilities": {"mods": True}},
        "Bedrock": {"edition": "bedrock", "content": None, "capabilities": {"addons": True}},
        "Paper with Geyser": {"edition": "java", "content": "plugins", "crossplay": True},
    }
    for kind, changes in kinds.items():
        screen.row = {**row, **changes}
        screen.build_tabs()
        tabs = [b.property("page") for b in screen.tabs.buttons()]
        assert "Roleplay and Quests" in tabs, kind
    screen.row = row
    screen.build_tabs()


def test_without_quests_and_events_there_is_no_tab(qapp, fake, discord_http):  # noqa: F811
    from .test_desktop_app import open_server, open_window, sign_in

    made = discord_http.post(
        "/api/accounts",
        json={
            "username": "sam",
            "password": "moderator password",
            "servers": ["survival"],
            "permissions": ["server.view"],
        },
        headers=owner(discord_http),
    )
    assert made.status_code == 200, made.text
    window = open_window(qapp, discord_http)
    sign_in(qapp, window, "sam", "moderator password")
    wait_for_window(qapp, lambda: window.role == "helper" and "Survival" in shown_text(window))
    open_server(qapp, window, "Survival")
    tabs = [b.property("page") for b in window.server_screen.tabs.buttons()]
    assert "Players and chat" in tabs and "Roleplay and Quests" not in tabs


def test_roleplay_rewards_and_the_boss_box_follow_their_features(
    qapp,
    quests_page,
    discord_http,  # noqa: F811
):
    window, page, core = quests_page
    title = named(page, QtWidgets.QLineEdit, "Title to give")
    assert not title.isEnabled()  # Titles is off
    assert not page.boss_card.isVisibleTo(page)
    for key in ("titles", "boss_events"):
        turned = discord_http.put(
            f"/api/servers/survival/quests/features/{key}",
            json={"on": True},
            headers=owner(discord_http),
        )
        assert turned.status_code == 200, turned.text
    page.load()
    wait_for_window(qapp, lambda: title.isEnabled())
    assert page.boss_card.isVisibleTo(page)
    assert named(page, QtWidgets.QComboBox, "Boss").findData("bone_king") >= 0
    named(page, QtWidgets.QLineEdit, "Title").setText("Hero hunt")
    kind = named(page, QtWidgets.QComboBox, "What players do")
    kind.setCurrentIndex(kind.findData("joins"))
    title.setText("Hero")
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "The title Hero" in shown_text(page))
    # A summon the agent refuses shows its words in the box.
    named(page, QtWidgets.QLineEdit, "Next to player").setText("Nobody")
    button(page, "Summon").click()
    wait_for_window(qapp, lambda: page.boss_said.text())
    assert page.boss_said.text() in shown_text(page)


def test_races_are_renamed_and_a_pick_is_reset_from_the_page(
    qapp,
    quests_page,
    discord_http,  # noqa: F811
):
    from agent.quests import characters

    window, page, core = quests_page
    assert not page.race_card.isVisibleTo(page)
    turned = discord_http.put(
        "/api/servers/survival/quests/features/races",
        json={"on": True},
        headers=owner(discord_http),
    )
    assert turned.status_code == 200, turned.text
    ctx = core.servers["survival"]
    race = characters.settings(ctx.db.db, ctx.server_id)["races"][0]
    characters.pick(ctx.db.db, ctx.server_id, ALEX, race)
    page.load()
    wait_for_window(qapp, lambda: page.race_card.isVisibleTo(page))
    wait_for_window(qapp, lambda: f"{ALEX}: {race['name']}" in shown_text(page))
    # The first race gets a new name, then Add race gives an empty line
    # that Save leaves out.
    page.race_inputs[0][1].setText("Sky elf")
    button(page, "Add race").click()
    button(page, "Save races").click()
    wait_for_window(
        qapp, lambda: characters.settings(ctx.db.db, ctx.server_id)["races"][0]["name"] == "Sky elf"
    )
    assert len(characters.settings(ctx.db.db, ctx.server_id)["races"]) == len(characters.STARTERS)
    named(page, QtWidgets.QPushButton, f"Reset: {ALEX}").click()
    wait_for_window(qapp, lambda: characters.picked(ctx.db.db, ctx.server_id, ALEX)["race"] is None)
    wait_for_window(qapp, lambda: "No one has picked a race yet." in shown_text(page))


def test_the_download_card_lists_each_mod_and_who_must_install_it(qapp):
    from desktop.quests import card_html

    words = card_html(
        {
            "name": "Jobs",
            "mods": [
                {
                    "name": "JobsAddon",
                    "sentence": "Gives players jobs.",
                    "state": "download",
                    "version": "1.4.0",
                    "size": "1.2 MB",
                    "license": "GPL-3.0",
                    "source": "Modrinth",
                    "page": "https://modrinth.com/mod/jobsaddon",
                    "players_need": True,
                },
                {"name": "Old <b>", "sentence": "", "state": "turn_on", "players_need": False},
            ],
            "already_here": ["Fabric API"],
        }
    )
    assert "<b>JobsAddon</b>" in words and "GPL-3.0" in words and "Modrinth" in words
    assert "1.2 MB" in words
    assert words.count("<b>Players must install this too</b>") == 1
    assert "Old &lt;b&gt;" in words  # names are shown as text, never as markup
    assert "Fabric API" in words


def test_job_rewards_follow_the_jobs_feature_and_the_server_type(qapp):
    from desktop.quests import RewardFields

    fields = RewardFields(money=True)
    data = {"features": [{"key": "jobs", "state": "on"}], "jobs": ["miner", "farmer"]}
    fields.fill_extras({**data, "guide": "mods"})
    assert fields.job_xp.isEnabled() and not fields.boost.isEnabled()  # JobsAddon: no boost
    fields.fill_extras({**data, "guide": "plugins"})
    fields.job.setCurrentIndex(1)
    fields.job_xp.setValue(250)
    fields.boost.setValue(20)
    fields.boost_minutes.setValue(15)
    assert fields.values() == [
        {"kind": "job_xp", "job": "farmer", "amount": 250},
        {"kind": "job_pay_boost", "job": "farmer", "percent": 20, "minutes": 15},
    ]
    fields.fill_extras({"features": [], "jobs": ["miner"], "guide": "plugins"})
    assert fields.values() == []


def test_claim_blocks_follow_land_claims_and_griefprevention(qapp):
    from desktop.quests import RewardFields

    fields = RewardFields(money=True)
    on = {"features": [{"key": "land_claims", "state": "on"}]}
    fields.fill_extras({**on, "guide": "mods"})
    assert not fields.claim_blocks.isEnabled()  # Open Parties and Claims takes none
    fields.fill_extras({**on, "guide": "plugins"})
    fields.claim_blocks.setValue(300)
    assert fields.values() == [{"kind": "claim_blocks", "amount": 300}]
    fields.clear()
    assert fields.values() == []


def test_a_starter_set_button_turns_its_features_on(qapp, quests_page):
    window, page, core = quests_page
    from agent.quests import roleplay

    named(page, QtWidgets.QPushButton, "Turn on the Kids starter set").click()
    ctx = core.servers["survival"]
    # the agent turns the set's features on one at a time
    wait_for_window(
        qapp, lambda: {"money", "daily_rewards", "titles", "events"} <= roleplay.turned_on(ctx)
    )
    assert "bounties" not in roleplay.turned_on(ctx)


def test_a_starter_set_card_says_what_it_turns_on_and_installs_the_set(qapp, quests_page):
    from desktop.quests import card_html

    words = card_html(
        {
            "name": "Kids starter set",
            "mods": [],
            "turns_on": ["Money", "Land claims"],
            "skipped": [{"name": "Player <shops>", "reason": "It needs Paper."}],
        }
    )
    assert "Install turns on: Money, Land claims" in words
    assert "Player &lt;shops&gt; stays off: It needs Paper." in words
    window, page, core = quests_page
    asked = []
    page.ask = lambda method, path, *a, **k: asked.append((method, path, k.get("body")))
    page.show_quests = lambda data: None
    window.confirm = lambda title, body, yes: True
    page.turned({"card": {"id": "abc", "feature": "set:kids", "set": "kids", "name": "Kids"}})
    assert asked == [("POST", "/quests/sets/kids/install", {"card": "abc"})]


def test_suggested_quests_fill_the_form_or_are_dismissed(qapp, quests_page):
    from pathlib import Path

    from .test_quest_suggested import gems_jar

    window, page, core = quests_page
    ctx = core.servers["survival"]
    gems_jar(Path(ctx.mods.mods_dir))
    page.load()
    wait_for_window(qapp, lambda: "Earn Gem King" in shown_text(page))
    assert "From Gems. Do the king thing" in shown_text(page)
    named(page, QtWidgets.QPushButton, "Add: Earn Gem King").click()
    assert named(page, QtWidgets.QLineEdit, "Title").text() == "Earn Gem King"
    assert named(page, QtWidgets.QComboBox, "What players do").currentData() == "advancement"
    assert named(page, QtWidgets.QLineEdit, "Which one").text() == "gems:king"
    assert core.quests.active("survival") == []  # nothing made until Make quest
    named(page, QtWidgets.QPushButton, "Dismiss: Get a Ruby").click()
    wait_for_window(qapp, lambda: "Get a Ruby" not in shown_text(page))
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "1. Earn Gem King" in shown_text(page))
    assert "Add: Earn Gem King" not in [
        b.accessibleName() for b in page.findChildren(QtWidgets.QPushButton)
    ]


def test_the_player_guide_is_turned_on_edited_and_reviewed(qapp, quests_page):
    window, page, core = quests_page
    ctx = core.servers["survival"]
    ctx.server.mc_version = None
    page.load()
    reason = f"Start {ctx.name} once so Command Block can read its Minecraft version."
    wait_for_window(qapp, lambda: reason in shown_text(page))
    ticks = page.findChildren(QtWidgets.QCheckBox)
    tick = next(b for b in ticks if b.text() == "Give players a guide")
    assert not tick.isEnabled()

    ctx.server.mc_version = "1.21.1"
    page.load()
    wait_for_window(qapp, tick.isEnabled)
    tick.click()

    def words():
        boxes = page.findChildren(QtWidgets.QPlainTextEdit)
        return next((b for b in boxes if b.accessibleName() == "Words for Quests"), None)

    wait_for_window(qapp, words)
    assert words().toPlainText().startswith("Welcome to ")
    words().setPlainText("Be kind, and say !quests.")
    named(page, QtWidgets.QPushButton, "Save: Quests").click()
    wait_for_window(
        qapp,
        lambda: any(
            b.accessibleName() == "Use Command Block's text: Quests"
            for b in page.findChildren(QtWidgets.QPushButton)
        ),
    )
    from agent.quests import playerguide

    assert playerguide.sections(ctx)[0]["text"] == "Be kind, and say !quests."
    named(page, QtWidgets.QPushButton, "Use Command Block's text: Quests").click()
    wait_for_window(qapp, lambda: words().toPlainText().startswith("Welcome to "))


def test_a_job_hint_lists_the_jobs_only_when_there_are_some(qapp, quests_page):
    _, page, _ = quests_page
    page.kind.addItem("Job", "job")
    page.kind.setCurrentIndex(page.kind.findData("job"))
    page.data = {**page.data, "jobs": []}
    page.kind_changed()
    assert "jobs here" not in page.goal_hint.text()
    assert page.goal_hint.text().startswith("The job, like Miner.")
    page.data = {**page.data, "jobs": ["miner", "farmer"]}
    page.kind_changed()
    assert "The jobs here: miner, farmer" in page.goal_hint.text()


def test_mod_used_shows_the_preview_then_moves_after_move_is_pressed(
    qapp, quests_page, monkeypatch
):
    window, page, core = quests_page
    feature = {
        "key": "races",
        "name": "Races",
        "state": "on",
        "on": True,
        "sentence": "Players pick a race.",
        "built_in": True,
        "mods": [],
        "swap": {
            "uses": "Built in",
            "to": [{"key": "origins", "name": "Origins"}],
            "not_moved": [],
        },
    }
    calls = []
    monkeypatch.setattr(
        page, "ask", lambda method, path, done, *a, **k: calls.append((path, done, k))
    )
    monkeypatch.setattr(page, "show_quests", lambda data: None)
    asked = []
    monkeypatch.setattr(
        window, "confirm", lambda title, body, yes: asked.append((title, body)) or True
    )
    said = []
    monkeypatch.setattr(page, "say", said.append)
    row = page.feature_row(feature)
    move = next(b for b in row.findChildren(QtWidgets.QPushButton) if b.text() == "Move to Origins")
    move.click()
    path, shown, kwargs = calls[-1]
    assert path == "/quests/features/races/swap"
    assert kwargs["body"] == {"mod": "origins", "confirm": False}  # only the preview
    preview = {
        "feature": "Races",
        "from": "Built in",
        "to": "Origins",
        "players": [{"player": "Alex <3", "before": "Elf", "after": "Elytrian", "note": None}],
        "notes": [],
        "paused": [],
        "backup": "Before swapping Races mod",
    }
    shown({"preview": preview, "card": {"id": "c1", "name": "Races", "mods": [], "problem": None}})
    title, body = asked[-1]
    assert title == "Races: Built in to Origins?" or "Origins" in title
    assert "Alex &lt;3: Elf becomes Elytrian" in body  # shown as text, never markup
    path, swapped, kwargs = calls[-1]
    assert kwargs["body"] == {"mod": "origins", "card": "c1", "confirm": True}
    swapped({"swapped": {"to": "Origins", "moved": 1, "again": 0, "left": []}})
    assert said == ["Now uses Origins. Data moved for 1 players, 0 players pick again."]


def test_a_quest_starts_after_another_and_the_chain_is_shown(qapp, quests_page):
    window, page, core = quests_page
    title = named(page, QtWidgets.QLineEdit, "Title")
    kind = named(page, QtWidgets.QComboBox, "What players do")
    story = named(page, QtWidgets.QLineEdit, "Story told when it opens (optional)")
    assert not story.isEnabled()  # only for a quest that starts after another
    title.setText("Settle in")
    kind.setCurrentIndex(kind.findData("joins"))
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "1. Settle in" in shown_text(page))
    after = named(page, QtWidgets.QComboBox, "Starts after")
    after.setCurrentIndex(after.findData(1))
    assert story.isEnabled()
    title.setText("Build a home")
    kind.setCurrentIndex(kind.findData("approval"))
    story.setText("Now make it yours.")
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "2. Build a home" in shown_text(page))
    text = shown_text(page)
    assert "Quest chains" in text and "opens after quest 1" in text
    assert "Told when it opens: Now make it yours." in text
    assert story.text() == ""  # the form is empty again


def test_a_server_goal_is_made_and_shows_its_shared_bar(qapp, quests_page):
    window, page, core = quests_page
    title = named(page, QtWidgets.QLineEdit, "Title")
    kind = named(page, QtWidgets.QComboBox, "What players do")
    shared = named(page, QtWidgets.QCheckBox, "Server goal: everyone online works on it together")
    after = named(page, QtWidgets.QComboBox, "Starts after")
    title.setText("Mine iron together")
    kind.setCurrentIndex(kind.findData("joins"))
    shared.setChecked(True)
    assert not after.isEnabled()  # a server goal can't wait for another quest
    button(page, "Make quest").click()
    wait_for_window(qapp, lambda: "1. Mine iron together" in shown_text(page))
    assert "server goal" in shown_text(page)
    bar = next(
        b
        for b in page.findChildren(QtWidgets.QProgressBar)
        if b.accessibleName().startswith("Together")
    )
    assert bar.value() == 0 and bar.text() == "Together: 0 of 1 (0 helping)"
    assert not shared.isChecked() and after.isEnabled()  # the form is empty again


def test_leaderboards_are_saved_and_a_season_ended_after_a_yes(qapp, quests_page):
    window, page, core = quests_page
    wait_for_window(qapp, lambda: "Season 1, started" in shown_text(page))
    assert "Quests done: Nobody yet this season." in shown_text(page)
    assert "Turn on Money in Roleplay features" in shown_text(page)  # Coins earned
    names = page.boards_names
    seasons = named(page, QtWidgets.QComboBox, "When a season ends")
    names.setChecked(False)
    seasons.setCurrentIndex(seasons.findData("monthly"))
    button(page, "Save leaderboard settings").click()
    wait_for_window(qapp, lambda: core.db.query_one("SELECT * FROM board_settings"))
    saved = core.db.query_one("SELECT names, seasons FROM board_settings")
    assert dict(saved) == {"names": 0, "seasons": "monthly"}
    asked = []
    window.confirm = lambda title, body, yes: asked.append(title) and False
    button(page, "End season").click()
    assert asked == ["End this season now?"]
    assert "Season 1, started" in shown_text(page)  # no yes, nothing ended
    window.confirm = lambda title, body, yes: True
    button(page, "End season").click()
    wait_for_window(qapp, lambda: "Season 2, started" in shown_text(page))
    assert "Season 1: no winners" in shown_text(page)
