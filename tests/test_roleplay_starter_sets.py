"""Starter sets in Roleplay and Quests: one click ticks a group of
features and goes through the same turn-on path as one feature. Nothing is
downloaded until Install on the set's download card, features that can't
run here stay off with their reason, and each feature can be turned off
afterwards. Modrinth is a fake; nothing leaves the machine."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.quests import roleplay, roleplay_mods
from tests.conftest import build_config
from tests.test_discord import core_of, signed_in
from tests.test_helpers import add_helper
from tests.test_roleplay_jobs import MC, SidedModrinth, files

SETS = "/api/servers/test/quests/sets"
KIDS = ("Money", "Daily rewards", "Titles", "Events", "Land claims")


@pytest.fixture
def vanilla(tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    roleplay_mods._cards.clear()
    client = signed_in(build_config(tmp_path, **{"server.type": "vanilla"}), monkeypatch)
    core_of(client).servers["test"].server.mc_version = MC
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
    ctx.mods.modrinth = SidedModrinth(
        {
            "open-parties-and-claims": {
                "project_id": "OPAC0001",
                "title": "Open Parties and Claims",
                "versions": [("1.0.0", ["FAPI0001"])],
                "mod_id": "openpartiesandclaims",
            },
            "jobsaddon": {
                "project_id": "JOBS0001",
                "title": "JobsAddon",
                "versions": [("1.4.0", ["FAPI0001"])],
            },
            "fabric-api": {
                "project_id": "FAPI0001",
                "title": "Fabric API",
                "versions": [("0.110.0", [])],
                "mod_id": "fabric-api",
            },
        },
        mc=MC,
    )
    yield client
    client.__exit__(None, None, None)


def features(client):
    found = client.get("/api/servers/test/quests").json()["features"]
    return {f["name"]: f for f in found}


def on(client):
    return {name for name, f in features(client).items() if f["on"]}


def apply(client, key):
    answer = client.post(f"{SETS}/{key}")
    assert answer.status_code == 200, answer.text
    return answer.json()


# ------------------------------------------------------------ the sets
def test_each_set_holds_its_features():
    names = {
        k: [roleplay.FEATURES[f].name for f in s.features] for k, s in roleplay.STARTER_SETS.items()
    }
    assert names["kids"] == list(KIDS)  # no bounties and no PvP
    assert names["friends"] == [*KIDS, "Jobs", "Player shops"]
    assert names["community"] == [*KIDS, "Jobs", "Player shops", "Bounties", "Towns"]
    assert names["fantasy"] == ["Skills", "Magic", "Races", "NPCs", "Dungeons"]


def test_the_page_lists_the_sets(vanilla):
    sets = vanilla.get("/api/servers/test/quests").json()["sets"]
    assert [s["name"] for s in sets] == ["Kids", "Friends", "Community", "Fantasy"]
    assert sets[0]["features"] == list(KIDS) and sets[0]["sentence"]


# ------------------------------------------------------------ applying one
def test_kids_on_vanilla_turns_on_the_built_in_features_and_greys_the_rest(vanilla):
    found = apply(vanilla, "kids")
    assert found.get("card") is None
    reason = features(vanilla)["Land claims"]["reason"]
    assert found["skipped"] == [{"name": "Land claims", "reason": reason}]
    assert on(vanilla) == {"Money", "Daily rewards", "Titles", "Events"}
    claims = features(vanilla)["Land claims"]
    assert claims["state"] == "greyed" and claims["reason"] and not claims["on"]
    assert files(vanilla) == []


def test_kids_on_fabric_shows_one_card_and_turns_on_nothing_until_install(fabric):
    card = apply(fabric, "kids")["card"]
    assert card["set"] == "kids" and card["name"] == "Kids starter set"
    assert card["turns_on"] == list(KIDS)
    assert [m["name"] for m in card["mods"]] == ["Open Parties and Claims", "Fabric API"]
    # Cancel is not pressing Install: nothing was added and nothing is on.
    assert on(fabric) == set() and files(fabric) == []
    answer = fabric.post(f"{SETS}/kids/install", json={"card": card["id"]})
    assert answer.status_code == 200, answer.text
    assert on(fabric) == set(KIDS)
    assert len(files(fabric)) == 2
    # A card is used once.
    assert fabric.post(f"{SETS}/kids/install", json={"card": card["id"]}).status_code == 400


def test_the_owner_can_untick_any_feature_afterwards(fabric):
    card = apply(fabric, "kids")["card"]
    fabric.post(f"{SETS}/kids/install", json={"card": card["id"]})
    for key in ("titles", "land_claims"):
        answer = fabric.put(f"/api/servers/test/quests/features/{key}", json={"on": False})
        assert answer.status_code == 200, answer.text
    assert on(fabric) == {"Money", "Daily rewards", "Events"}


def test_friends_lists_a_shared_mod_once_and_says_what_stays_off(fabric):
    card = apply(fabric, "friends")["card"]
    assert [m["name"] for m in card["mods"]].count("Fabric API") == 1
    assert {"name": "Player shops", "reason": features(fabric)["Player shops"]["reason"]} in card[
        "skipped"
    ]
    assert "Player shops" not in card["turns_on"]
    answer = fabric.post(f"{SETS}/friends/install", json={"card": card["id"]})
    assert answer.status_code == 200, answer.text
    assert on(fabric) == {*KIDS, "Jobs"}
    used = {m["mod_id"]: m["used_by"] for m in fabric.get("/api/mods").json()["mods"]}
    assert sorted(used["fabric-api"]) == ["Jobs", "Land claims"]


def test_a_mod_two_features_need_that_was_turned_off_is_turned_on_once(fabric, monkeypatch):
    # Jobs needing the land claims mod as well gives both features one jar.
    claims = roleplay_mods.NEEDED["land_claims"]["mods"]
    jobs = roleplay_mods.NEEDED["jobs"]
    monkeypatch.setitem(roleplay_mods.NEEDED, "jobs", {**jobs, "mods": (*jobs["mods"], *claims)})
    card = apply(fabric, "friends")["card"]
    fabric.post(f"{SETS}/friends/install", json={"card": card["id"]})
    for key in ("jobs", "land_claims"):
        answer = fabric.put(f"/api/servers/test/quests/features/{key}", json={"on": False})
        assert answer.status_code == 200, answer.text
    card = apply(fabric, "friends")["card"]
    assert [m["name"] for m in card["mods"]].count("Open Parties and Claims") == 1
    assert {m["state"] for m in card["mods"]} == {"turn_on"}
    answer = fabric.post(f"{SETS}/friends/install", json={"card": card["id"]})
    assert answer.status_code == 200, answer.text
    assert on(fabric) == {*KIDS, "Jobs"}
    used = {m["mod_id"]: m["used_by"] for m in fabric.get("/api/mods").json()["mods"]}
    assert sorted(used["openpartiesandclaims"]) == ["Jobs", "Land claims"]


def test_a_failed_download_leaves_the_built_in_features_on(fabric, monkeypatch):
    card = apply(fabric, "kids")["card"]
    mods = core_of(fabric).servers["test"].mods

    async def broken(*args, **kwargs):
        raise roleplay.RoleplayError("Modrinth didn't answer.")

    monkeypatch.setattr(mods.installer, "install_from_site", broken)
    answer = fabric.post(f"{SETS}/kids/install", json={"card": card["id"]})
    assert answer.status_code == 400
    assert "Modrinth didn't answer." in answer.json()["detail"]
    assert on(fabric) == {"Money", "Daily rewards", "Titles", "Events"}
    assert files(fabric) == []


def test_features_already_on_are_left_alone(vanilla):
    vanilla.put("/api/servers/test/quests/features/titles", json={"on": True})
    apply(vanilla, "community")
    assert "Bounties" not in on(vanilla)  # whether PvP is on can't be read here
    assert {"Money", "Daily rewards", "Titles", "Events"} <= on(vanilla)


def test_a_card_from_another_set_is_refused(fabric):
    card = apply(fabric, "kids")["card"]
    answer = fabric.post(f"{SETS}/friends/install", json={"card": card["id"]})
    assert answer.status_code == 400
    assert on(fabric) == set()


def test_an_unknown_set_is_not_found(vanilla):
    assert vanilla.post(f"{SETS}/pirates").status_code == 404
    assert vanilla.post(f"{SETS}/pirates/install", json={"card": "x"}).status_code == 404


def test_applying_a_set_needs_manage_mods_too(vanilla):
    owner = dict(vanilla.headers)
    sam = add_helper(vanilla, owner, servers=["test"])
    vanilla.put("/api/accounts/sam", json={"grants": {"test": ["quests.manage"]}}, headers=owner)
    assert vanilla.post(f"{SETS}/kids", headers=sam).status_code == 403
    assert on(vanilla) == set()


def test_the_routes_are_in_the_phones_route_list():
    routes = (Path(__file__).parent.parent / "mobile" / "api-routes.txt").read_text().splitlines()
    assert "POST /api/servers/{server_id}/quests/sets/{key}" in routes
    assert "POST /api/servers/{server_id}/quests/sets/{key}/install" in routes
