"""Land claims, Player shops and Towns in Roleplay and Quests: each goes
through the download card, is greyed out where it can't run, and the
"Claim land" goal reads claims from GriefPrevention's or Open Parties and
Claims' own files. Shop sales and towns can't be read yet, so their quests
say so instead of guessing. Modrinth is a fake; nothing leaves the machine."""

from __future__ import annotations

import hashlib
import json

import pytest

from agent.quests import landclaims, roleplay_mods, rules
from agent.quests.rules import period_of
from tests import nbt_files
from tests.conftest import build_config
from tests.test_discord import core_of, signed_in
from tests.test_discord_levels import ALEX, call
from tests.test_hangar_and_links import plugin_jar
from tests.test_roleplay_features import player, progress
from tests.test_roleplay_jobs import MC, SidedModrinth, files

FEATURES = "/api/servers/test/quests/features"
OTHER = "0f0f0f0f-0000-4000-8000-000000000000"


# The name each plugin's jar gives itself; Open Parties and Claims is a mod.
PLUGINS = {
    "griefprevention": "GriefPrevention",
    "quickshop-hikari": "QuickShop-Hikari",
    "kingdomsx": "Kingdoms",
}


class PluginModrinth(SidedModrinth):
    """Modrinth with Paper plugins as well as Fabric mods."""

    def _version(self, slug, number, deps, filename=None):
        found = super()._version(slug, number, deps, filename)
        return {**found, "loaders": ["paper"]} if slug in PLUGINS else found

    async def download(self, version):
        slug = self.by_id[version["project_id"]]
        if slug not in PLUGINS:
            return await super().download(version)
        self.downloads.append(slug)
        data = plugin_jar(PLUGINS[slug], version["version_number"])
        return data, version["file"]["filename"], hashlib.sha256(data).hexdigest()


def modrinth(*slugs):
    projects = {
        slug: {
            "project_id": f"P{i:07d}",
            "title": slug,
            "versions": [("1.0.0", ["FAPI0001"] if slug == "open-parties-and-claims" else [])],
            "mod_id": "openpartiesandclaims",
        }
        for i, slug in enumerate(slugs)
    }
    projects["fabric-api"] = {
        "project_id": "FAPI0001",
        "title": "Fabric API",
        "versions": [("0.110.0", [])],
        "mod_id": "fabric-api",
    }
    return PluginModrinth(projects, mc=MC)


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    roleplay_mods._cards.clear()
    client = signed_in(build_config(tmp_path, **{"server.type": "paper"}), monkeypatch)
    ctx = core_of(client).servers["test"]
    ctx.server.mc_version = MC
    ctx.mods.modrinth = modrinth("griefprevention", "quickshop-hikari", "kingdomsx")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def fabric(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    roleplay_mods._cards.clear()
    config = build_config(tmp_path)
    (config.server_dir / "libraries").mkdir()
    client = signed_in(config, monkeypatch)
    ctx = core_of(client).servers["test"]
    ctx.server.mc_version = MC
    ctx.mods.modrinth = modrinth("open-parties-and-claims")
    yield client
    client.__exit__(None, None, None)


def turn_on(client, key):
    answer = client.put(f"{FEATURES}/{key}", json={"on": True})
    assert answer.status_code == 200, answer.text
    card = answer.json()["card"]
    installed = client.post(f"{FEATURES}/{key}/install", json={"card": card["id"]})
    assert installed.status_code == 200, installed.text
    return card


def feature(client, key):
    found = client.get("/api/servers/test/quests").json()
    return next(f for f in found["features"] if f["key"] == key)


def make(client, **wanted):
    return client.post("/api/servers/test/quests", json={"title": "Quest", **wanted})


def claim_file(folder, number, owner, parent=-1):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{number}.yml").write_text(
        f"Lesser Boundary Corner: world;0;64;0\nOwner: {owner}\nParent Claim ID: {parent}\n",
        encoding="utf-8",
    )


def gp_folder(client):
    return core_of(client).servers["test"].mods.mods_dir / "GriefPreventionData" / "ClaimData"


# ------------------------------------------------------------ cards and reasons
def test_each_feature_goes_through_the_card_on_paper(paper):
    for key, name in (
        ("land_claims", "griefprevention"),
        ("player_shops", "quickshop-hikari"),
        ("towns", "kingdomsx"),
    ):
        card = turn_on(paper, key)
        assert [m["name"] for m in card["mods"]] == [
            roleplay_mods.needed(core_of(paper).servers["test"], key)[0].name
        ]
        assert card["mods"][0]["source"] == "Modrinth"
        assert feature(paper, key)["on"] is True, name
    assert len(files(paper)) == 3


def test_open_parties_and_claims_is_the_card_on_fabric_and_shops_and_towns_are_greyed(fabric):
    card = turn_on(fabric, "land_claims")
    assert [m["name"] for m in card["mods"]] == ["Open Parties and Claims", "Fabric API"]
    assert feature(fabric, "land_claims")["on"] is True
    for key, reason in (
        ("player_shops", "Player shops needs a Paper server (QuickShop-Hikari)."),
        ("towns", "Towns needs a Paper server (KingdomsX)."),
    ):
        listed = feature(fabric, key)
        assert listed["state"] != "on" and listed["reason"] == reason
        assert fabric.put(f"{FEATURES}/{key}", json={"on": True}).status_code == 400


# ------------------------------------------------------------ reading claims
def test_griefprevention_counts_only_top_level_claims_of_the_player(paper):
    ctx = core_of(paper).servers["test"]
    assert landclaims.count(ctx, ALEX) is None  # GriefPrevention hasn't started
    folder = gp_folder(paper)
    claim_file(folder, 1, ALEX)
    claim_file(folder, 2, ALEX.upper())
    claim_file(folder, 3, ALEX, parent=1)  # a subdivision is not more land
    claim_file(folder, 4, OTHER)
    assert landclaims.count(ctx, ALEX) == 2
    (folder / "5.yml").write_bytes(b"\xff\xfe broken")
    assert landclaims.count(ctx, ALEX) is None  # never a guess


def test_open_parties_and_claims_counts_claimed_chunks(fabric):
    from agent.addons import world_path

    ctx = core_of(fabric).servers["test"]
    assert landclaims.count(ctx, ALEX) is None  # the mod hasn't started
    folder = world_path(ctx) / "data" / "openpartiesandclaims" / "player-claims"
    folder.mkdir(parents=True)
    assert landclaims.count(ctx, ALEX) == 0  # no claims yet
    data = {
        "username": "Alex",
        "dimensions": {
            "minecraft:overworld": {
                "claims": [
                    {"state": {}, "positions": [{"x": 0, "z": 0}, {"x": 0, "z": 1}]},
                    {"state": {}, "positions": [{"x": 5, "z": 5}]},
                ]
            },
            "minecraft:the_nether": {"claims": []},
        },
    }
    (folder / f"{ALEX}.nbt").write_bytes(nbt_files.java_level(data, wrap=False))
    assert landclaims.count(ctx, ALEX) == 3
    (folder / f"{ALEX}.nbt").write_bytes(b"not nbt")
    assert landclaims.count(ctx, ALEX) is None


# ------------------------------------------------------------ quests
def test_a_claim_quest_counts_new_claims_and_owes_claim_blocks(paper):
    turn_on(paper, "land_claims")
    core = core_of(paper)
    ctx = core.servers["test"]
    answer = make(paper, kind="claims", count=1, rewards=[{"kind": "claim_blocks", "amount": 200}])
    assert answer.status_code == 200, answer.text
    quest = answer.json()["quests"][-1]
    player(core, "test", "Alex", ALEX)
    found = core.quests.get("test", quest["id"])
    call(paper, core.quests.progress.row, found, ctx, ALEX, period_of(found["repeat"]))
    call(paper, core.quests.progress.check)
    board = paper.get("/api/servers/test/quests").json()["quests"]
    assert board[-1]["paused"] == landclaims.CANT_CHECK  # no claims folder yet
    folder = gp_folder(paper)
    claim_file(folder, 1, OTHER)
    call(paper, core.quests.progress.check)
    assert progress(core, quest, ALEX) == (0, None)  # counted from now
    claim_file(folder, 2, ALEX)
    call(paper, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 1
    assert progress(core, quest, ALEX)[1] is not None
    owed = core.db.query("SELECT kind, value FROM quest_rewards")
    assert [(r["kind"], json.loads(r["value"])["amount"]) for r in owed] == [("claim_blocks", 200)]
    assert (
        landclaims.PLUGIN_REWARDS["claim_blocks"].command.format(name="Alex", amount=200)
        == "adjustbonusclaimblocks Alex 200"
    )


def test_one_unreadable_player_does_not_hold_back_the_others(fabric):
    from agent.addons import world_path

    turn_on(fabric, "land_claims")
    core = core_of(fabric)
    ctx = core.servers["test"]
    quest = make(fabric, kind="claims", count=5).json()["quests"][-1]
    folder = world_path(ctx) / "data" / "openpartiesandclaims" / "player-claims"
    folder.mkdir(parents=True)
    found = core.quests.get("test", quest["id"])
    for name, uuid in (("Alex", ALEX), ("Sam", OTHER)):
        player(core, "test", name, uuid)
        call(fabric, core.quests.progress.row, found, ctx, uuid, period_of(found["repeat"]))
    call(fabric, core.quests.progress.check)  # both start from 0 claims
    claims = {"claims": [{"state": {}, "positions": [{"x": 0, "z": 0}, {"x": 0, "z": 1}]}]}
    data = {"dimensions": {"minecraft:overworld": claims}}
    (folder / f"{ALEX}.nbt").write_bytes(nbt_files.java_level(data, wrap=False))
    (folder / f"{OTHER}.nbt").write_bytes(b"not nbt")
    call(fabric, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 2
    assert progress(core, quest, OTHER)[0] == 0  # kept as it was, never a guess


def test_claim_blocks_are_refused_on_a_mods_server(fabric):
    turn_on(fabric, "land_claims")
    answer = make(fabric, kind="claims", count=1, rewards=[{"kind": "claim_blocks", "amount": 5}])
    assert answer.status_code == 400
    assert "GriefPrevention" in answer.json()["detail"]


def test_claim_blocks_out_of_range_are_refused(paper):
    turn_on(paper, "land_claims")
    for amount in (0, 10_001, "1; op Alex"):
        bad = make(
            paper, kind="claims", count=1, rewards=[{"kind": "claim_blocks", "amount": amount}]
        )
        assert bad.status_code in (400, 422), amount


@pytest.mark.parametrize(
    ("key", "kind", "words"),
    [("player_shops", "sales", "shop sales"), ("towns", "town", "towns")],
)
def test_shop_and_town_quests_say_they_cant_check(paper, key, kind, words):
    turn_on(paper, key)
    core = core_of(paper)
    ctx = core.servers["test"]
    answer = make(paper, kind=kind, count=5)
    assert answer.status_code == 200, answer.text
    quest = answer.json()["quests"][-1]
    assert quest["count"] == (1 if kind == "town" else 5)
    player(core, "test", "Alex", ALEX)
    found = core.quests.get("test", quest["id"])
    call(paper, core.quests.progress.row, found, ctx, ALEX, period_of(found["repeat"]))
    call(paper, core.quests.progress.check)
    board = paper.get("/api/servers/test/quests").json()["quests"]
    assert board[-1]["paused"] == rules.CANT_CHECK[kind]
    assert words in board[-1]["paused"]
    assert progress(core, quest, ALEX) == (0, None)
