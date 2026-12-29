"""Mod used: swapping what Races uses between its own built-in races and the
Origins mod, with each player's pick carried over. The preview shows every
player before and after, the swap makes a "Before swapping Races mod" backup
first, Origins picks are set when the player joins and read back (a pick
that doesn't read back is tried again next join), origins are read from the
players' files going the other way, and restoring the backup puts it all
back. The fake server answers origin set and origin get like Origins."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.addons import world_path
from agent.quests import characters, modswap, roleplay_mods
from tests import nbt_files
from tests.fake_discord import wait_for
from tests.test_discord import console, core_of, online
from tests.test_discord_levels import ALEX
from tests.test_discord_quests import lines
from tests.test_helpers import add_helper
from tests.test_roleplay_features import player
from tests.test_roleplay_skills_magic import FEATURES, feature_of, server

SWAP = f"{FEATURES}/races/swap"
BOB = "11111111-2222-3333-4444-555555555555"
CARL = "22222222-3333-4444-5555-666666666666"


@pytest.fixture
def fabric(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "fabric")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def paper(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "paper")
    yield client
    client.__exit__(None, None, None)


def ctx_of(client):
    return core_of(client).servers["test"]


def races(client):
    return feature_of(client.get("/api/servers/test/quests").json(), "races")


def picks(client, *wanted):
    """Built-in Races on, with Alex and Bob known and these (uuid, race) picks."""
    assert client.put(f"{FEATURES}/races", json={"on": True}).status_code == 200
    core = core_of(client)
    player(core, "test", "Alex", ALEX)
    player(core, "test", "Bob", BOB)
    for uuid, race in wanted:
        core.db.execute(
            "INSERT INTO race_picks (server_id, uuid, race, picked_at) VALUES ('test', ?, ?, 1)",
            (uuid, race),
        )


def preview(client, mod="origins"):
    answer = client.post(SWAP, json={"mod": mod})
    assert answer.status_code == 200, answer.text
    return answer.json()


def swap(client, mod="origins", card=None):
    answer = client.post(SWAP, json={"mod": mod, "card": card, "confirm": True})
    assert answer.status_code == 200, answer.text
    return answer.json()["swapped"]


def to_origins(client):
    """Online, Alex a Human and Bob an Elf, swapped over to Origins."""
    ctx = online(client)
    picks(client, (ALEX, "human"), (BOB, "elf"))
    card = preview(client)["card"]
    swapped = swap(client, card=card["id"])
    wait_for(lambda: ctx.server.state.value == "ONLINE", 20)
    return ctx, swapped


def said(ctx, words):
    return any(words in line for line in lines(ctx))


def origin_file(ctx, uuid, origin):
    folder = world_path(ctx) / "playerdata"
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "cardinal_components": {
            "origins:origin": {"OriginLayers": [{"Layer": "origins:origin", "Origin": origin}]}
        }
    }
    (folder / f"{uuid}.dat").write_bytes(nbt_files.java_level(data, wrap=False))


def on_origins(client):
    """Races on with Origins (installed from its card), server stopped."""
    card = client.put(f"{FEATURES}/races", json={"on": True, "mod": "origins"}).json()["card"]
    installed = client.post(f"{FEATURES}/races/install", json={"card": card["id"]})
    assert installed.status_code == 200, installed.text
    core = core_of(client)
    player(core, "test", "Alex", ALEX)
    player(core, "test", "Bob", BOB)
    player(core, "test", "Carl", CARL)
    ctx = ctx_of(client)
    origin_file(ctx, ALEX, "origins:human")
    origin_file(ctx, BOB, "origins:elytrian")
    (world_path(ctx) / "playerdata" / f"{CARL}.dat").write_bytes(b"not a player file")
    return ctx


# ------------------------------------------------------------ the picker
def test_the_picker_lists_origins_on_a_mods_server(fabric):
    assert races(fabric)["swap"] == {"uses": None, "to": [], "not_moved": []}  # off
    picks(fabric)
    assert races(fabric)["swap"]["to"] == [{"key": "origins", "name": "Origins"}]
    assert races(fabric)["swap"]["uses"] == modswap.BUILT_IN


def test_the_picker_lists_nothing_a_plugin_server_cant_run(paper):
    picks(paper)  # Origins doesn't run on plugin servers
    assert races(paper)["swap"]["to"] == []
    answer = paper.post(SWAP, json={"mod": "origins"})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Command Block can't carry Races over to that mod here."


def test_swapping_needs_the_feature_on_and_another_mod(fabric):
    answer = fabric.post(SWAP, json={"mod": "origins"})
    assert answer.json()["detail"] == "Turn Races on first."
    picks(fabric)
    answer = fabric.post(SWAP, json={"mod": None})
    assert answer.json()["detail"] == "Races uses Built in already."


def test_swapping_needs_manage_mods_too(fabric):
    owner = dict(fabric.headers)
    sam = add_helper(fabric, owner, servers=["test"])
    fabric.put("/api/accounts/sam", json={"grants": {"test": ["quests.manage"]}}, headers=owner)
    picks(fabric)
    assert fabric.post(SWAP, json={"mod": "origins"}, headers=sam).status_code == 403


# ------------------------------------------------------------ built in to Origins
def test_the_preview_shows_each_player_and_who_picks_again(fabric):
    picks(fabric, (ALEX, "human"), (BOB, "elf"))
    shown = preview(fabric)
    assert shown["card"]["option"] == "origins"  # it isn't here yet
    found = shown["preview"]
    assert (found["from"], found["to"], found["backup"]) == (
        "Built in",
        "Origins",
        "Before swapping Races mod",
    )
    assert found["players"] == [
        {"uuid": ALEX, "player": "Alex", "before": "Human", "after": "Human", "note": None},
        {
            "uuid": BOB,
            "player": "Bob",
            "before": "Elf",
            "after": None,
            "note": "Picks an origin on Origins' screen when they join.",
        },
    ]
    assert found["notes"]


def test_a_swap_without_the_download_is_refused(fabric):
    picks(fabric, (ALEX, "human"))
    answer = fabric.post(SWAP, json={"mod": "origins", "confirm": True})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Look at the swap again: Origins needs downloading."
    assert roleplay_mods.chosen(ctx_of(fabric), "races") is None


def test_origins_picks_are_set_when_each_player_joins_and_read_back(fabric):
    ctx, swapped = to_origins(fabric)
    assert swapped["moved"] == 0 and swapped["again"] == 1 and swapped["left"] == ["Alex"]
    assert roleplay_mods.chosen(ctx, "races") == "origins"
    assert races(fabric)["swap"]["uses"] == "Origins"
    assert races(fabric)["swap"]["not_moved"] == ["Alex"]
    backups = fabric.get("/api/servers/test/backups").json()["backups"]
    assert backups[0]["name"] == swapped["backup"]
    assert backups[0]["note"] == "Before swapping Races mod"
    console(fabric, f"fakejoin Alex {ALEX}")
    wait_for(lambda: races(fabric)["swap"]["not_moved"] == [])
    assert said(ctx, "Set origin of Alex in layer Origin to Human.")
    assert said(ctx, "Alex has the following Origin: Human (origins:human)")
    audit = core_of(fabric).db.query_one(
        "SELECT * FROM audit_log WHERE action = 'roleplay_mod_swap' AND result = 'ok'"
    )
    assert audit["target"] == "Races" and audit["detail"].startswith("to=origins")


def test_a_pick_that_doesnt_read_back_is_tried_again_next_join(fabric):
    ctx, _ = to_origins(fabric)
    console(fabric, "fakeorigins loses")
    console(fabric, f"fakejoin Alex {ALEX}")
    wait_for(lambda: said(ctx, "Alex has the following Origin: Empty (origins:empty)"))
    assert races(fabric)["swap"]["not_moved"] == ["Alex"]
    console(fabric, "fakeorigins works")
    console(fabric, "fakeleave Alex")
    console(fabric, f"fakejoin Alex {ALEX}")
    wait_for(lambda: races(fabric)["swap"]["not_moved"] == [])
    assert said(ctx, "Alex has the following Origin: Human (origins:human)")


# ------------------------------------------------------------ Origins to built in
def test_origins_are_read_from_the_player_files_and_written_as_races(fabric):
    ctx = on_origins(fabric)
    found = preview(fabric, mod=None)["preview"]
    assert [(p["player"], p["before"], p["after"], p["note"]) for p in found["players"]] == [
        ("Alex", "Human", "Human", None),
        ("Bob", "Elytrian", None, "Picks a race again with !race."),
        ("Carl", None, None, "Couldn't read their Origins data. Picks a race again with !race."),
    ]
    swapped = swap(fabric, mod=None)
    assert swapped["moved"] == 1 and swapped["again"] == 2 and swapped["left"] == []
    assert roleplay_mods.chosen(ctx, "races") is None
    assert characters.picked(ctx.db.db, "test", ALEX)["race"] == "human"
    assert characters.picked(ctx.db.db, "test", BOB)["race"] is None
    assert not any(m.enabled for m in ctx.mods.scan() if m.mod_id == "origins")
    assert races(fabric)["on"] is True


def test_restoring_the_backup_puts_origins_back(fabric):
    ctx = on_origins(fabric)
    backup = swap(fabric, mod=None)["backup"]
    found = fabric.get("/api/servers/test/backups").json()["backups"]
    backup_id = next(b["id"] for b in found if b["name"] == backup)
    answer = fabric.post(f"/api/servers/test/backups/{backup_id}/restore", json={"confirm": True})
    assert answer.status_code == 200, answer.text
    wait_for(lambda: roleplay_mods.chosen(ctx, "races") == "origins")
    assert characters.picked(ctx.db.db, "test", ALEX)["race"] is None  # none before it
    assert any(m.enabled for m in ctx.mods.scan() if m.mod_id == "origins")
    (record,) = ctx.db.get_setting(modswap.SETTING)["races"]
    assert record["undone"] is True
    assert races(fabric)["swap"]["not_moved"] == []


def test_restoring_the_backup_from_after_the_swap_puts_it_forward_again(fabric):
    ctx = on_origins(fabric)
    backup = swap(fabric, mod=None)["backup"]
    found = fabric.get("/api/servers/test/backups").json()["backups"]
    backup_id = next(b["id"] for b in found if b["name"] == backup)
    undone = fabric.post(f"/api/servers/test/backups/{backup_id}/restore", json={"confirm": True})
    safety = undone.json()["safety_backup"]["name"]  # made after the swap
    wait_for(lambda: roleplay_mods.chosen(ctx, "races") == "origins")
    found = fabric.get("/api/servers/test/backups").json()["backups"]
    safety_id = next(b["id"] for b in found if b["name"] == safety)
    again = fabric.post(f"/api/servers/test/backups/{safety_id}/restore", json={"confirm": True})
    assert again.status_code == 200, again.text
    wait_for(lambda: roleplay_mods.chosen(ctx, "races") is None)
    assert characters.picked(ctx.db.db, "test", ALEX)["race"] == "human"
    assert not any(m.enabled for m in ctx.mods.scan() if m.mod_id == "origins")


def test_a_restore_without_the_mods_folder_leaves_the_mod_in_use(fabric):
    ctx = on_origins(fabric)
    backup = swap(fabric, mod=None)["backup"]
    world = str(ctx.config.server_dir / "world.replaced-20261211-120000")
    modswap.restored(ctx, backup, [world])  # Restore world: only the world came back
    assert roleplay_mods.chosen(ctx, "races") is None
    assert characters.picked(ctx.db.db, "test", ALEX)["race"] == "human"


def test_a_player_with_no_origin_data_keeps_their_race(fabric):
    ctx = on_origins(fabric)
    core_of(fabric).db.execute(
        "INSERT INTO race_picks (server_id, uuid, race, picked_at) VALUES ('test', ?, 'elf', 1)",
        (CARL,),
    )
    carl = next(p for p in preview(fabric, mod=None)["preview"]["players"] if p["player"] == "Carl")
    assert (carl["after"], carl["note"]) == ("Elf", None)
    swap(fabric, mod=None)
    assert characters.picked(ctx.db.db, "test", CARL)["race"] == "elf"


def test_a_download_card_for_another_mod_is_refused(fabric):
    picks(fabric, (ALEX, "human"))
    card = preview(fabric)["card"]
    roleplay_mods._cards[card["id"]]["option"] = None  # as if made for built in
    answer = fabric.post(SWAP, json={"mod": "origins", "card": card["id"], "confirm": True})
    assert answer.status_code == 400
    assert (
        answer.json()["detail"] == "That download card is for another mod. Look at the swap again."
    )
    assert roleplay_mods.chosen(ctx_of(fabric), "races") is None


def test_the_route_is_in_the_phones_route_list():
    routes = (Path(__file__).parents[1] / "mobile" / "api-routes.txt").read_text()
    assert "POST /api/servers/{server_id}/quests/features/{key}/swap" in routes
