"""Changing plugins on a running Paper server: "Reload live" through
PlugManX's console commands, "Install and restart", and /reload after a
datapack is added to a running world."""

from __future__ import annotations

import pytest

from agent.core import AgentCore
from agent.mods import addfrom, live
from agent.mods.manager import ModError
from agent.safechange import SafeChangeError

from .conftest import build_multi_config
from .test_hangar_and_links import DATAPACK, plugin_jar, zip_of
from .test_less_downtime import finish, said
from .test_multi_server import wait_for

SERVERS = [("survival", "Survival", 25565)]


def paper_plugin_jar(name: str) -> bytes:
    """A plugin that has paper-plugin.yml as well as plugin.yml."""
    yml = f"name: {name}\nversion: '1.0'\nmain: x.Main\napi-version: '1.21'"
    return zip_of({"plugin.yml": yml, "paper-plugin.yml": yml, "x/Main.class": b"\xca\xfe"})


async def paper_server(tmp_path, monkeypatch, version="1.21.4", plugmanx=True, start=True):
    monkeypatch.setenv("FAKE_TYPE", "paper")
    monkeypatch.setenv("FAKE_MC_VERSION", version)
    monkeypatch.setattr(live, "WARN_SECONDS", 0.05)
    cfg = build_multi_config(tmp_path, servers=SERVERS)
    cfg.set_server_value("survival", "server.type", "paper")
    core = AgentCore(cfg)
    ctx = core.servers["survival"]
    folder = ctx.mods.mods_dir
    folder.mkdir(parents=True, exist_ok=True)
    if plugmanx:
        (folder / "PlugManX-3.2.1.jar").write_bytes(paper_plugin_jar("PlugManX"))
    await ctx.start()
    if start:
        await ctx.server.start()
        assert await ctx.server.wait_online(20)
    ctx.mods.scan()
    return core, ctx, folder


def commands(ctx) -> list[str]:
    return [line.removeprefix("> ") for line in said(ctx) if line.startswith("> ")]


# ---------------------------------------------------------------- readiness
async def test_reload_live_is_offered_only_when_plugmanx_is_in_and_the_server_runs(
    tmp_path, monkeypatch
):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch, plugmanx=False)
    try:
        hint = live.readiness(ctx)
        assert hint == {
            "ready": False,
            "can_install": True,
            "reason": "Install PlugManX from Modrinth to change plugins without a restart.",
        }
        (folder / "PlugManX-3.2.1.jar").write_bytes(paper_plugin_jar("PlugManX"))
        ctx.mods.scan()
        assert live.readiness(ctx)["ready"] is True
        await ctx.server.stop()
        assert live.readiness(ctx) == {
            "ready": False,
            "can_install": False,
            "reason": "The server isn't running.",
        }
    finally:
        await finish(core)


@pytest.mark.parametrize("version", ["1.20.1", "1.8.8"])
async def test_reload_live_is_hidden_on_versions_plugmanx_has_no_build_for(
    tmp_path, monkeypatch, version
):
    core, ctx, _ = await paper_server(tmp_path, monkeypatch, version=version)
    try:
        assert live.readiness(ctx) == {"ready": False, "can_install": False, "reason": None}
    finally:
        await finish(core)


async def test_reload_live_is_hidden_on_a_fabric_server(tmp_path):
    core = AgentCore(build_multi_config(tmp_path, servers=SERVERS))
    ctx = core.servers["survival"]
    try:
        assert live.readiness(ctx)["can_install"] is False
        with pytest.raises(ModError):
            live.check(ctx, "live", "change it")
    finally:
        core.db.close()


# ---------------------------------------------------------------- live changes
async def test_a_plugin_added_live_is_loaded_by_plugmanx_with_a_backup_and_undo(
    tmp_path, monkeypatch
):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch)
    try:
        added = await addfrom.add_file(
            ctx,
            "Trees-1.0.jar",
            plugin_jar("Trees"),
            "admin",
            confirm=True,
            own_jar=True,
            how="live",
        )
        assert (folder / "Trees-1.0.jar").is_file()
        assert ctx.server.running, "never stopped"
        assert "plugman load Trees" in commands(ctx)
        assert added["loaded_detail"] == live.LOADED_DETAIL
        assert added["safety_backup"]
    finally:
        await finish(core)


async def test_turning_a_plugin_off_live_unloads_it_first_and_loads_nothing(tmp_path, monkeypatch):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch)
    (folder / "Trees-1.0.jar").write_bytes(plugin_jar("Trees"))
    ctx.mods.scan()
    try:
        await ctx.mod_change(
            "Turning off",
            lambda: ctx.mods.set_enabled("Trees-1.0.jar", False, user="admin"),
            "admin",
            how="live",
            targets=("Trees-1.0.jar",),
        )
        sent = commands(ctx)
        assert "plugman unload Trees" in sent
        assert not any(c.startswith("plugman load") for c in sent)
        assert ctx.server.running
    finally:
        await finish(core)


async def test_a_failed_live_change_loads_the_unloaded_plugin_again(tmp_path, monkeypatch):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch)
    (folder / "Trees-1.0.jar").write_bytes(plugin_jar("Trees"))
    ctx.mods.scan()

    async def broken():
        raise ModError("disk full")

    try:
        with pytest.raises(ModError):
            await ctx.mod_change(
                "Updating", broken, "admin", how="live", targets=("Trees-1.0.jar",)
            )
        assert commands(ctx)[-2:] == ["plugman unload Trees", "plugman load Trees"]
    finally:
        await finish(core)


async def test_paper_plugins_and_plugmanx_itself_are_never_reloaded_live(tmp_path, monkeypatch):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch)
    (folder / "Fancy-1.0.jar").write_bytes(paper_plugin_jar("Fancy"))
    ctx.mods.scan()
    try:
        for name, words in (
            ("Fancy-1.0.jar", "paper-plugin.yml"),
            ("PlugManX-3.2.1.jar", "itself"),
        ):
            with pytest.raises(ModError, match=words):
                await ctx.mod_change(
                    "Turning off",
                    lambda name=name: ctx.mods.set_enabled(name, False, user="admin"),
                    "admin",
                    how="live",
                    targets=(name,),
                )
        with pytest.raises(SafeChangeError, match="paper-plugin.yml"):
            await addfrom.add_file(
                ctx,
                "Shiny-1.0.jar",
                paper_plugin_jar("Shiny"),
                "admin",
                confirm=True,
                own_jar=True,
                how="live",
            )
        assert not (folder / "Shiny-1.0.jar").exists()
        assert (folder / "Fancy-1.0.jar").is_file()
        assert not any(c.startswith("plugman") for c in commands(ctx))
    finally:
        await finish(core)


# ---------------------------------------------------------------- install and restart
async def test_install_and_restart_warns_stops_changes_and_starts_again(tmp_path, monkeypatch):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch, plugmanx=False)
    events = []
    core.bus.subscribe(lambda e: events.append(e.type))
    try:
        added = await addfrom.add_file(
            ctx,
            "Trees-1.0.jar",
            plugin_jar("Trees"),
            "admin",
            confirm=True,
            own_jar=True,
            how="restart",
        )
        assert (folder / "Trees-1.0.jar").is_file()
        assert added["server_started"] is True and ctx.server.running
        assert "server_stopped" in events
        assert "restore_start_failed" not in events
    finally:
        await finish(core)


async def test_install_and_restart_is_refused_when_the_server_is_stopped(tmp_path, monkeypatch):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch, start=False)
    try:
        with pytest.raises(ModError, match="isn't running"):
            await addfrom.add_file(
                ctx,
                "Trees-1.0.jar",
                plugin_jar("Trees"),
                "admin",
                confirm=True,
                own_jar=True,
                how="restart",
            )
        assert not (folder / "Trees-1.0.jar").exists()
    finally:
        await finish(core)


async def test_a_change_without_a_way_still_needs_the_server_stopped(tmp_path, monkeypatch):
    core, ctx, folder = await paper_server(tmp_path, monkeypatch)
    try:
        with pytest.raises(ModError):
            await addfrom.add_file(
                ctx, "Trees-1.0.jar", plugin_jar("Trees"), "admin", confirm=True, own_jar=True
            )
        assert not (folder / "Trees-1.0.jar").exists()
    finally:
        await finish(core)


# ---------------------------------------------------------------- datapacks
async def test_a_datapack_added_to_a_running_world_is_turned_on_with_reload(tmp_path, monkeypatch):
    core, ctx, _ = await paper_server(tmp_path, monkeypatch)
    try:
        added = await addfrom.add_file(ctx, "trees.zip", DATAPACK, "admin", own_jar=True)
        assert (ctx.config.server_dir / "world" / "datapacks" / "trees.zip").is_file()
        assert ctx.server.running
        assert await wait_for(
            lambda: any("[Console] minecraft:reload" in line for line in said(ctx)), 5
        )
        assert "/reload" in added["loaded_detail"]
    finally:
        await finish(core)


# ---------------------------------------------------------------- permission
def test_reload_live_needs_its_own_permission_and_restart_needs_start_and_stop(multi_client):
    from agent.security import permissions as P

    from .test_helpers import add_helper
    from .test_moderators import give

    owner = dict(multi_client.headers)
    multi_client.headers.pop("Authorization")
    sam = add_helper(multi_client, owner)
    give(multi_client, owner, {"survival": {P.MODS_MANAGE, P.SERVER_VIEW}})
    url = "/api/servers/survival/mods"
    body = {"filename": "Trees-1.0.jar", "how": "live"}
    refused = multi_client.post(f"{url}/disable", json=body, headers=sam)
    assert refused.status_code == 403 and "Reload plugins" in refused.json()["detail"]
    body["how"] = "restart"
    refused = multi_client.post(f"{url}/disable", json=body, headers=sam)
    assert refused.status_code == 403 and "Start and stop" in refused.json()["detail"]
    assert multi_client.get(url, headers=sam).json()["live_reload"]["allowed"] is False
    assert multi_client.get(url, headers=owner).json()["live_reload"]["allowed"] is True
    give(multi_client, owner, {"survival": {P.MODS_MANAGE, P.SERVER_VIEW, P.PLUGINS_RELOAD}})
    body["how"] = "live"
    # Past the permission: refused now only because this server isn't Paper.
    assert multi_client.post(f"{url}/disable", json=body, headers=sam).status_code == 400


def test_reload_live_is_off_for_moderators_until_ticked():
    from agent.security import permissions as P

    assert P.PLUGINS_RELOAD in P.ALL
    for level in (P.START_AND_STOP, P.RUN_IT):
        assert P.PLUGINS_RELOAD not in level
