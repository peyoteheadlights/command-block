"""Mod used for Magic: swapping between Spell Engine with Wizards, Iron's
Spells 'n Spellbooks and Ars Nouveau. Nothing per player carries (each mod
keeps its own spells), so the preview says so, and a quest whose wand or
spell book reward is an item of the old mod pauses until it's back; its
rewards not given yet wait instead of failing."""

from __future__ import annotations

import hashlib
import json

import pytest

from agent.quests import modswap, roleplay_mods
from tests.fake_discord import wait_for
from tests.test_dependency_resolution import jar_with
from tests.test_discord import core_of, online
from tests.test_discord_levels import ALEX, call
from tests.test_discord_quests import lines
from tests.test_roleplay_claims import turn_on
from tests.test_roleplay_features import player
from tests.test_roleplay_skills_magic import (
    FEATURES,
    VersionedModrinth,
    feature_of,
    make,
    server,
)

SWAP = f"{FEATURES}/magic/swap"
WAND = "wizards:wand_fire"


class NeoForgeModrinth(VersionedModrinth):
    """Downloads NeoForge jars, so mods for both loaders fit a NeoForge server."""

    async def download(self, version):
        _, name, _ = await super().download(version)
        slug = self.by_id[version["project_id"]]
        toml = f'[[mods]]\nmodId="{slug}"\nversion="{version["version_number"]}"\n'
        data = jar_with({"META-INF/neoforge.mods.toml": toml})
        return data, name, hashlib.sha256(data).hexdigest()


@pytest.fixture
def neoforge(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "neoforge")
    ctx = core_of(client).servers["test"]
    ctx.mods.modrinth = NeoForgeModrinth(ctx.mods.modrinth.server_loaders)
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def fabric(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "fabric")
    yield client
    client.__exit__(None, None, None)


def magic(client):
    return feature_of(client.get("/api/servers/test/quests").json(), "magic")


def preview(client, mod):
    answer = client.post(SWAP, json={"mod": mod})
    assert answer.status_code == 200, answer.text
    return answer.json()


def swap(client, mod):
    card = preview(client, mod)["card"]
    answer = client.post(
        SWAP, json={"mod": mod, "card": card["id"] if card else None, "confirm": True}
    )
    assert answer.status_code == 200, answer.text
    return answer.json()["swapped"]


def with_wand_quest(client):
    """Magic on with Spell Engine and Wizards, and a quest giving a wand."""
    turn_on(client, "magic")
    made = make(client, kind="spells", count=5, rewards=[{"kind": "spell", "item": WAND}])
    assert made.status_code == 200, made.text
    return next(q for q in made.json()["quests"] if q["title"] == "Quest")


def enabled(ctx, mod_id):
    return any(m.enabled for m in ctx.mods.scan() if m.mod_id == mod_id)


def test_the_picker_lists_the_other_magic_mods(neoforge):
    turn_on(neoforge, "magic")
    swap_row = magic(neoforge)["swap"]
    assert swap_row["uses"] == "Spell Engine with Wizards"
    assert swap_row["to"] == [
        {"key": "irons_spells", "name": "Iron's Spells 'n Spellbooks"},
        {"key": "ars_nouveau", "name": "Ars Nouveau"},
    ]


def test_mods_for_another_loader_arent_offered(fabric):
    turn_on(fabric, "magic")  # Iron's Spells and Ars Nouveau need Forge or NeoForge
    assert magic(fabric)["swap"]["to"] == []
    answer = fabric.post(SWAP, json={"mod": "irons_spells"})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Command Block can't carry Magic over to that mod here."


def test_the_preview_says_nothing_carries_and_which_quests_pause(neoforge):
    with_wand_quest(neoforge)
    shown = preview(neoforge, "irons_spells")
    assert shown["card"]["option"] == "irons_spells"
    found = shown["preview"]
    assert (found["from"], found["to"], found["players"]) == (
        "Spell Engine with Wizards",
        "Iron's Spells 'n Spellbooks",
        [],
    )
    assert found["notes"] == [
        "Spells, mana and spell books don't carry over: each magic mod keeps its own. "
        "Players start fresh with Iron's Spells 'n Spellbooks.",
        "Wands and spell books from Spell Engine with Wizards go from inventories and chests. "
        "Restoring the backup brings them back.",
    ]
    assert found["paused"] == ["Quest"]
    assert found["backup"] == "Before swapping Magic mod"


def test_a_swap_turns_the_old_mods_off_and_pauses_the_wand_quest(neoforge):
    quest = with_wand_quest(neoforge)
    ctx = online(neoforge)
    player(core_of(neoforge), "test", "Alex", ALEX)
    swapped = swap(neoforge, "irons_spells")
    wait_for(lambda: ctx.server.state.value == "ONLINE", 20)
    assert (swapped["to"], swapped["moved"], swapped["again"]) == (
        "Iron's Spells 'n Spellbooks",
        0,
        0,
    )
    assert roleplay_mods.chosen(ctx, "magic") == "irons_spells"
    assert enabled(ctx, "irons-spells-n-spellbooks")
    assert not enabled(ctx, "spell-engine") and not enabled(ctx, "wizards")
    page = neoforge.get("/api/servers/test/quests").json()
    assert page["spells"] == list(modswap.skillsmagic.SPELL_ITEMS["irons_spells"])
    shown = next(q for q in page["quests"] if q["id"] == quest["id"])
    assert shown["paused"].startswith(f"Paused: its {WAND} reward isn't in the magic mod")
    # A wand owed from before waits for Wizards to be back instead of failing.
    core = core_of(neoforge)
    core.db.execute(
        "INSERT INTO quest_rewards (quest_id, discord_id, uuid, period, server_id, kind, "
        "value, state, created_at) VALUES (?, NULL, ?, '', 'test', 'spell', ?, 'waiting', 1)",
        (quest["id"], ALEX, json.dumps({"kind": "spell", "item": WAND})),
    )
    core.db.execute("UPDATE players SET online = 1 WHERE uuid = ?", (ALEX,))
    call(neoforge, core.quests.rewards.give_waiting, ctx)
    row = core.db.query_one("SELECT state FROM quest_rewards WHERE kind = 'spell'")
    assert row["state"] == "waiting"
    assert not any(f"give Alex {WAND}" in line for line in lines(ctx))


def test_swapping_back_turns_the_old_mods_on_and_the_quest_goes_on(neoforge):
    quest = with_wand_quest(neoforge)
    ctx = core_of(neoforge).servers["test"]
    swap(neoforge, "irons_spells")
    swap(neoforge, None)
    assert roleplay_mods.chosen(ctx, "magic") is None
    assert enabled(ctx, "spell-engine") and enabled(ctx, "wizards")
    assert not enabled(ctx, "irons-spells-n-spellbooks")
    page = neoforge.get("/api/servers/test/quests").json()
    assert next(q for q in page["quests"] if q["id"] == quest["id"])["paused"] is None
    assert len(ctx.db.get_setting(modswap.SETTING)["magic"]) == 2
