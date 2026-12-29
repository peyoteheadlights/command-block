"""Jobs in Roleplay and Quests: turning it on shows a download card first,
Install adds Jobs Reborn (Paper) or JobsAddon (Fabric) through the normal
mod downloads, the Mods page says which mods the feature uses, and the
"Reach job level X" goal reads levels from the plugin's or mod's own files.
Spiget and Modrinth are fakes; nothing leaves the machine."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import httpx
import pytest

from agent import downloads
from agent.quests import joblevels, roleplay_mods
from tests import nbt_files
from tests.conftest import build_config
from tests.test_dependency_resolution import FakeModrinth
from tests.test_discord import core_of, signed_in
from tests.test_discord_levels import ALEX, call
from tests.test_hangar_and_links import plugin_jar
from tests.test_roleplay_features import on_quest, player, progress

MC = "1.21.4"
JOBS = "/api/servers/test/quests/features/jobs"
SPIGET = {
    "4216": ("Jobs Reborn", "Jobs", "5.2.6.0"),
    "87610": ("CMILib", "CMILib", "1.5.4.4"),
}


class FakeSpiget:
    """api.spiget.org as the downloader sees it. ``broken``: resource ids
    whose download fails."""

    def __init__(self) -> None:
        self.broken: set[str] = set()
        self.downloaded: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.removeprefix("/v2/resources/").split("/")
        name, jar_name, version = SPIGET[parts[0]]
        if parts[1:] == []:
            return httpx.Response(
                200,
                json={
                    "id": int(parts[0]),
                    "name": name,
                    "premium": False,
                    "external": False,
                    "file": {"type": ".jar", "size": 2.1, "sizeUnit": "MB"},
                    "testedVersions": ["1.20", "1.21"],
                },
            )
        if parts[1:] == ["versions", "latest"]:
            return httpx.Response(200, json={"id": 100 + len(version), "name": version})
        if parts[1:] == ["download"]:
            if parts[0] in self.broken:
                return httpx.Response(500)
            self.downloaded.append(parts[0])
            return httpx.Response(200, content=plugin_jar(jar_name, version))
        return httpx.Response(404)


@pytest.fixture
def spiget(monkeypatch):
    fake = FakeSpiget()
    monkeypatch.setattr(downloads, "TRANSPORT", httpx.MockTransport(fake))
    return fake


@pytest.fixture
def paper(tmp_path, monkeypatch, spiget):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    roleplay_mods._cards.clear()
    client = signed_in(build_config(tmp_path, **{"server.type": "paper"}), monkeypatch)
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


class SidedModrinth(FakeModrinth):
    """Modrinth's project answer with the license and whether players need it."""

    def _info(self, slug):
        return {
            **super()._info(slug),
            "license": "GPL-3.0",
            "client_side": "required" if slug == "jobsaddon" else "optional",
            "description": f"{slug} description",
        }


def files(client):
    return sorted(p.name for p in core_of(client).servers["test"].mods.mods_dir.glob("*.jar"))


def jobs_on(client):
    found = client.get("/api/servers/test/quests").json()
    return next(f for f in found["features"] if f["key"] == "jobs")["on"]


def card_of(client):
    answer = client.put(JOBS, json={"on": True})
    assert answer.status_code == 200, answer.text
    return answer.json()["card"]


def install(client, card):
    return client.post(f"{JOBS}/install", json={"card": card["id"]})


# ------------------------------------------------------------ the card
def test_turning_jobs_on_shows_a_card_and_downloads_nothing(paper, spiget):
    card = card_of(paper)
    assert [m["name"] for m in card["mods"]] == ["Jobs Reborn", "CMILib"]
    reborn = card["mods"][0]
    assert reborn["feature"] == "Jobs"
    assert reborn["source"] == "SpigotMC"
    assert reborn["license"] == "Apache-2.0 or GPL-3.0"
    assert reborn["size"] == "2.1 MB"
    assert reborn["sentence"]
    assert reborn["players_need"] is False  # a plugin is never on the player's side
    assert "version_id" not in reborn and "project" not in reborn
    # Cancel is not pressing Install: nothing was added and the feature is off
    assert spiget.downloaded == [] and files(paper) == []
    assert jobs_on(paper) is False


def test_install_adds_the_plugins_and_turns_jobs_on(paper, spiget):
    answer = install(paper, card_of(paper))
    assert answer.status_code == 200, answer.text
    assert sorted(spiget.downloaded) == ["4216", "87610"]
    assert len(files(paper)) == 2
    assert jobs_on(paper) is True
    mods = paper.get("/api/mods").json()["mods"]
    assert {m["mod_id"]: m["used_by"] for m in mods} == {"Jobs": ["Jobs"], "CMILib": ["Jobs"]}
    # A card is used once
    again = install(paper, {"id": answer.json().get("card") or "gone"})
    assert again.status_code == 400


def test_a_failed_download_leaves_jobs_off_and_the_folder_as_it_was(paper, spiget):
    spiget.broken.add("87610")
    answer = install(paper, card_of(paper))
    assert answer.status_code == 400
    assert answer.json()["detail"].startswith("Jobs wasn't turned on:")
    assert files(paper) == []  # Jobs Reborn came out again
    assert jobs_on(paper) is False


def test_a_card_id_that_is_too_long_is_refused(paper):
    card = card_of(paper)
    answer = paper.post(f"{JOBS}/install", json={"card": "x" * 41})
    assert answer.status_code == 422
    assert install(paper, card).status_code == 200


def test_removing_a_mod_jobs_uses_warns_and_turns_jobs_off(paper):
    install(paper, card_of(paper))
    jar = next(m for m in paper.get("/api/mods").json()["mods"] if m["mod_id"] == "Jobs")
    impact = paper.get(f"/api/mods/impact?filename={jar['filename']}").json()
    assert "turns off Jobs in Roleplay and Quests" in impact["warning"]
    (core_of(paper).servers["test"].mods.mods_dir / "Jobs").mkdir()
    answer = paper.post("/api/mods/remove", json={"filename": jar["filename"]})
    assert answer.status_code == 200, answer.text
    assert jobs_on(paper) is False
    assert (core_of(paper).servers["test"].mods.mods_dir / "Jobs").is_dir()  # data kept


def test_turning_jobs_off_turns_off_what_it_added_and_on_again_turns_them_on(paper, spiget):
    install(paper, card_of(paper))
    answer = paper.put(JOBS, json={"on": False})
    assert answer.status_code == 200, answer.text
    assert jobs_on(paper) is False
    mods = paper.get("/api/mods").json()["mods"]
    assert len(mods) == 2 and not any(m["enabled"] for m in mods)
    card = card_of(paper)
    assert {m["state"] for m in card["mods"]} == {"turn_on"}
    assert install(paper, card).status_code == 200
    assert all(m["enabled"] for m in paper.get("/api/mods").json()["mods"])
    assert sorted(spiget.downloaded) == ["4216", "87610"]  # not downloaded twice


def test_jobsaddon_is_marked_for_players_and_brings_fabric_api(fabric):
    card = card_of(fabric)
    by_name = {m["name"]: m for m in card["mods"]}
    assert by_name["JobsAddon"]["players_need"] is True
    assert by_name["JobsAddon"]["source"] == "Modrinth"
    assert by_name["JobsAddon"]["license"] == "GPL-3.0"
    assert by_name["Fabric API"]["players_need"] is False
    assert install(fabric, card).status_code == 200
    assert jobs_on(fabric) is True
    assert len(files(fabric)) == 2


def test_turning_jobs_on_again_turns_fabric_api_back_on_too(fabric):
    install(fabric, card_of(fabric))
    assert fabric.put(JOBS, json={"on": False}).status_code == 200
    mods = fabric.get("/api/mods").json()["mods"]
    assert len(mods) == 2 and not any(m["enabled"] for m in mods)
    card = card_of(fabric)
    assert sorted((m["name"], m["state"]) for m in card["mods"]) == [
        ("Fabric API", "turn_on"),
        ("JobsAddon", "turn_on"),
    ]
    assert install(fabric, card).status_code == 200
    assert all(m["enabled"] for m in fabric.get("/api/mods").json()["mods"])
    assert jobs_on(fabric) is True


def test_a_pay_boost_is_refused_on_a_mods_server(fabric):
    install(fabric, card_of(fabric))
    answer = fabric.post(
        "/api/servers/test/quests",
        json={
            "title": "Boost",
            "kind": "playtime",
            "count": 1,
            "rewards": [{"kind": "job_pay_boost", "job": "miner", "percent": 20, "minutes": 10}],
        },
    )
    assert answer.status_code == 400
    assert "no pay boost" in answer.json()["detail"]


# ------------------------------------------------------------ job levels
def jobs_db(folder, levels):
    (folder / "Jobs").mkdir(exist_ok=True)
    with closing(sqlite3.connect(folder / "Jobs" / "jobs.sqlite.db")) as db:
        db.executescript(
            "CREATE TABLE users (id INTEGER, player_uuid TEXT);"
            "CREATE TABLE jobNames (id INTEGER, name TEXT);"
            "CREATE TABLE jobs (userid INTEGER, jobid INTEGER, job TEXT, level INTEGER);"
            "INSERT INTO jobNames VALUES (1, 'Miner'), (2, 'Farmer');"
        )
        db.execute("INSERT INTO users VALUES (7, ?)", (ALEX,))
        for jobid, level in levels.items():
            db.execute("INSERT INTO jobs VALUES (7, ?, '', ?)", (jobid, level))
        db.commit()


def test_plugin_levels_are_read_and_a_missing_file_cant_be_checked(paper):
    ctx = core_of(paper).servers["test"]
    assert joblevels.levels(ctx, ALEX) is None
    jobs_db(ctx.mods.mods_dir, {1: 12, 2: 3})
    assert joblevels.levels(ctx, ALEX) == {"miner": 12, "farmer": 3}


def test_mod_levels_are_read_from_playerdata(fabric):
    from agent.addons import world_path

    ctx = core_of(fabric).servers["test"]
    folder = world_path(ctx) / "playerdata"
    folder.mkdir(parents=True, exist_ok=True)
    assert joblevels.levels(ctx, ALEX) == {}  # not joined since: no job yet
    data = nbt_files.java_level({"Jobs": [{"Key": "jobsaddon:miner", "Level": 4}]}, wrap=False)
    (folder / f"{ALEX}.dat").write_bytes(data)
    assert joblevels.levels(ctx, ALEX) == {"miner": 4}


def test_a_job_level_quest_finishes_or_says_it_cant_check(paper):
    install(paper, card_of(paper))
    core = core_of(paper)
    ctx = core.servers["test"]
    answer = paper.post(
        "/api/servers/test/quests",
        json={
            "title": "Miner 10",
            "kind": "job",
            "goal": "Miner",
            "count": 10,
            "rewards": [{"kind": "job_xp", "job": "miner", "amount": 500}],
        },
    )
    assert answer.status_code == 200, answer.text
    quest = answer.json()["quests"][-1]
    assert quest["goal"] == "miner"
    player(core, "test", "Alex", ALEX)
    on_quest(paper, ctx, quest, ALEX)
    call(paper, core.quests.progress.check)
    board = paper.get("/api/servers/test/quests").json()["quests"]
    assert board[-1]["paused"] == joblevels.CANT_CHECK  # no jobs file: never a guess
    jobs_db(ctx.mods.mods_dir, {1: 10})
    call(paper, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 10
    assert progress(core, quest, ALEX)[1] is not None
    owed = core.db.query("SELECT kind, value FROM quest_rewards")
    assert [(r["kind"], json.loads(r["value"])["amount"]) for r in owed] == [("job_xp", 500)]


def test_a_quest_naming_a_job_that_isnt_there_is_refused(paper):
    install(paper, card_of(paper))
    answer = paper.post(
        "/api/servers/test/quests",
        json={"title": "Pilot", "kind": "job", "goal": "pilot", "count": 2},
    )
    assert answer.status_code == 400
    assert "no pilot job here" in answer.json()["detail"]


def test_the_install_route_is_in_the_phones_route_list():
    from pathlib import Path

    routes = (Path(__file__).parents[1] / "mobile" / "api-routes.txt").read_text()
    assert "POST /api/servers/{server_id}/quests/features/{key}/install" in routes
