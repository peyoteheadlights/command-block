"""Quest progress belongs to the Minecraft player (uuid) on a server; a
linked Discord member sees the same progress. The move of old Discord rows,
/quest join and /quest progress on the new key, and the key in "export
everything"."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from agent import transfer
from agent.database import db as dbmodule
from agent.database.db import Database
from agent.quests.rules import period_of
from tests.fake_discord import MEMBER_ID
from tests.test_discord import (  # noqa: F401  (agent and fake are fixtures)
    agent,
    core_of,
    fake,
    run,
    set_up,
    signed_in,
)
from tests.test_discord_levels import ALEX, ALT, OTHER, linked, played
from tests.test_discord_quests import check, make

LONE = "3000000000000000077"  # a member whose accounts were all unlinked


def old_database(path, monkeypatch):
    monkeypatch.setattr(dbmodule, "MIGRATIONS", [m for m in dbmodule.MIGRATIONS if m[0] < 28])
    old = Database(path)
    links = [(ALEX, "Alex", MEMBER_ID, 1.0), (ALT, "Alt", MEMBER_ID, 2.0)]
    for uuid, name, member, at in links:
        old.execute(
            "INSERT INTO discord_links (uuid, name, edition, server_id, discord_id, "
            "discord_name, linked_at) VALUES (?, ?, 'java', 'test', ?, 'sam', ?)",
            (uuid, name, member, at),
        )
    rows = [
        # Sam: two linked accounts, finished last week, half way this week.
        (1, MEMBER_ID, "2026-W48", {ALEX: 5, ALT: 2}, 10, 100.0),
        (1, MEMBER_ID, "2026-W49", {ALEX: 9}, 4, None),
        # A member who unlinked: one account in the baseline, one finish.
        (1, OTHER, "2026-W48", {"cccccccc-0000-0000-0000-000000000000": 3}, 10, 50.0),
        # A member with no account left at all: the finish stays.
        (2, LONE, "once", {}, 1, 70.0),
        (3, LONE, "once", {}, 0, None),
    ]
    for quest_id, member, period, baseline, progress, finished in rows:
        old.execute(
            "INSERT INTO quest_progress (quest_id, discord_id, period, baseline, progress, "
            "finished_at) VALUES (?, ?, ?, ?, ?, ?)",
            (quest_id, member, period, json.dumps(baseline), progress, finished),
        )
    old.execute(
        "INSERT INTO quest_claims (quest_id, discord_id, discord_name, period, created_at) "
        "VALUES (2, ?, 'sam', 'once', 1)",
        (MEMBER_ID,),
    )
    old.close()
    monkeypatch.undo()


def test_old_discord_progress_moves_to_each_linked_player(tmp_path, monkeypatch):
    old_database(tmp_path / "data.db", monkeypatch)
    moved = Database(tmp_path / "data.db")
    rows = {
        (r["quest_id"], r["uuid"], r["period"]): r
        for r in moved.query("SELECT * FROM quest_progress")
    }
    sam_last = rows[(1, ALEX, "2026-W48")], rows[(1, ALT, "2026-W48")]
    assert [json.loads(r["baseline"]) for r in sam_last] == [{ALEX: 5}, {ALT: 2}]
    assert all(r["finished_at"] == 100.0 and r["discord_id"] == MEMBER_ID for r in sam_last)
    # An account linked after joining counts from its first check.
    assert json.loads(rows[(1, ALT, "2026-W49")]["baseline"]) == {}
    assert rows[(1, ALEX, "2026-W49")]["progress"] == 4
    unlinked = rows[(1, "cccccccc-0000-0000-0000-000000000000", "2026-W48")]
    assert unlinked["finished_at"] == 50.0 and unlinked["discord_id"] == OTHER
    assert rows[(2, f"discord:{LONE}", "once")]["finished_at"] == 70.0
    assert len(rows) == 6  # LONE's unfinished row had nothing to keep
    # Finishes still count once a period for stacked Discord roles.
    times = "SELECT COUNT(DISTINCT period) AS n FROM quest_progress WHERE discord_id = ? AND finished_at IS NOT NULL"
    assert moved.query_one(times, (MEMBER_ID,))["n"] == 1
    assert moved.query_one(times, (LONE,))["n"] == 1
    claim = moved.query_one("SELECT * FROM quest_claims")
    assert claim["uuid"] == ALEX


def test_discord_join_and_progress_use_the_player(agent, fake):  # noqa: F811
    set_up(agent)
    core = core_of(agent)
    played(core, "Alex", ALEX, 1)
    played(core, "Alt", ALT, 5)
    quest = make(agent, title="Play", kind="playtime", count=3)
    # Only Discord asks for a linked account.
    assert "Link your Minecraft account" in run(fake, "quest join", {"quest": quest["id"]})[0]
    linked(core, "Alex", ALEX)
    linked(core, "Alt", ALT)
    run(fake, "quest join", {"quest": quest["id"]})
    rows = core.db.query("SELECT * FROM quest_progress ORDER BY uuid")
    assert [(r["uuid"], r["discord_id"]) for r in rows] == [(ALEX, MEMBER_ID), (ALT, MEMBER_ID)]
    core.db.execute(
        "UPDATE players SET total_seconds = total_seconds + 7200 WHERE uuid = ?", (ALT,)
    )
    check(agent)
    period = period_of("once")
    alt = core.db.query_one(
        "SELECT progress FROM quest_progress WHERE uuid = ? AND period = ?", (ALT, period)
    )
    assert alt["progress"] == 2
    # Discord shows the progress of the account that's furthest on.
    assert "2/3" in run(fake, "quest progress")[0]
    board = agent.get("/api/servers/test/quests").json()["quests"][0]
    assert board["joined"] == 2
    assert [(m["name"], m["progress"]) for m in board["members"]] == [("Alt", 2), ("Alex", 0)]


def test_the_player_key_is_in_export_everything(agent, tmp_path):  # noqa: F811
    core = core_of(agent)
    core.db.execute(
        "INSERT INTO quest_progress (quest_id, uuid, period, discord_id) VALUES (1, ?, 'once', ?)",
        (ALEX, MEMBER_ID),
    )
    path = tmp_path / "export.zip"
    transfer.export(core, path, transfer.Options())
    with zipfile.ZipFile(path) as zf:
        data = json.loads(zf.read("data.json"))
    assert [(r["uuid"], r["discord_id"]) for r in data["quest_progress"]] == [(ALEX, MEMBER_ID)]


def test_the_page_is_there_on_every_server_type_with_its_own_guide(agent):  # noqa: F811
    ctx = core_of(agent).servers["test"]
    expected = {
        "vanilla": ("vanilla", False),
        "paper": ("plugins", False),
        "fabric": ("mods", False),
        "bedrock": ("bedrock", False),
    }
    for kind, (guide, crossplay) in expected.items():
        ctx.config.set("server.type", kind)
        page = agent.get("/api/servers/test/quests")
        assert page.status_code == 200, (kind, page.text)
        assert (page.json()["guide"], page.json()["crossplay"]) == (guide, crossplay), kind
    # Geyser on a Paper server: the same plugin guide, plus the Bedrock players.
    ctx.config.set("server.type", "paper")
    ctx.config.set("server.crossplay", True)
    page = agent.get("/api/servers/test/quests").json()
    assert (page["guide"], page["crossplay"]) == ("plugins", True)


def test_the_permission_is_called_manage_quests_and_keeps_its_key(agent):  # noqa: F811
    from agent.security.permissions import QUESTS_MANAGE
    from tests.test_helpers import add_helper

    strings = json.loads(
        (Path(__file__).resolve().parent.parent / "shared" / "strings.json").read_text("utf-8")
    )
    assert QUESTS_MANAGE == "quests.manage"
    assert strings["mobile.mod.switch_quests_manage"][0] == "Manage quests"
    assert strings["page.quests"][0] == "Roleplay and Quests"
    # A moderator given it before keeps it; the owner always has it.
    owner = dict(agent.headers)
    sam = add_helper(agent, owner, servers=["test"])
    agent.put("/api/accounts/sam", json={"grants": {"test": ["quests.manage"]}}, headers=owner)
    assert agent.get("/api/servers/test/quests", headers=sam).status_code == 200
    assert agent.get("/api/servers/test/quests", headers=owner).status_code == 200
