"""Work that reads or deletes a whole folder runs in a worker thread, so one
server's backup or crash doesn't hold up every other server and screen."""

import asyncio
import shutil
import threading
from types import SimpleNamespace

import pytest

from agent.api.routes.backups import verify_backup
from agent.api.routes.server import worlds
from agent.backups import BackupError, BackupManager, making
from agent.database.db import Database
from agent.events import EventBus
from agent.minecraft.crash import CrashReporter
from agent.minecraft.process import MinecraftServer
from agent.minecraft.state import ExitReason
from agent.mods import manager as mod_manager
from agent.mods.manager import ModManager
from agent.mods.rules import ModError
from agent.servertypes import create

from .test_mods import make_jar


@pytest.fixture
def server(config):
    db = Database(config.database_path)
    db.register_server("test", "Test", str(config.server_dir))
    return MinecraftServer(config, EventBus(), db)


@pytest.fixture
def backups(config, server):
    return BackupManager(config, server.bus, server.db, server)


@pytest.fixture
def mods(config, server):
    return ModManager(config, server.bus, server.db, server)


@pytest.fixture
def watch(monkeypatch):
    """Notes whether each call to a function was made on the main thread."""

    def on(owner, name):
        real, seen = getattr(owner, name), []

        def noted(*args, **kwargs):
            seen.append(threading.current_thread() is threading.main_thread())
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, noted)
        return seen

    return on


async def test_a_backup_is_measured_and_checked_in_a_worker(backups, watch):
    measured, checked = watch(backups.maker, "_plan"), watch(making, "verify_archive")
    await backups.create(user="tester")
    assert (measured, checked) == ([False], [False])


async def test_two_backups_never_start_together(backups):
    results = await asyncio.gather(backups.create(), backups.create(), return_exceptions=True)
    assert [isinstance(r, BackupError) for r in results].count(True) == 1
    assert not backups.running


async def test_a_backup_with_nothing_to_copy_lets_the_next_one_run(backups, monkeypatch):
    with monkeypatch.context() as nothing:
        nothing.setattr(backups.maker, "sources", lambda includes=None: [])
        with pytest.raises(BackupError, match="Nothing to back up"):
            await backups.create()
    assert (await backups.create())["verified"]


async def test_checking_and_restoring_a_backup_read_it_in_a_worker(backups, watch):
    made = await backups.create(user="tester")
    checked, sizes = watch(backups, "verify"), watch(backups, "world_summary")
    ctx = SimpleNamespace(backups=backups)
    assert (await verify_backup(made["id"], None, ctx))["ok"]
    await backups.restore(made["id"], user="tester")
    assert (await worlds(None, ctx))["worlds"]
    assert (checked, sizes) == ([False, False], [False])


async def test_a_crash_is_looked_into_in_a_worker(config, server, watch):
    reporter = CrashReporter(config, server.db, server)
    (config.server_dir / "logs").mkdir(exist_ok=True)
    (config.server_dir / "logs" / "latest.log").write_text("the last line", encoding="utf-8")
    copied = watch(reporter, "_latest_log")
    context = await reporter.collect(1, ExitReason.CRASH)
    assert copied == [False]
    assert (context["exit_code"], context["reason"]) == (1, ExitReason.CRASH.value)
    assert [c["id"] for c in reporter.list_crashes()] == [context["id"]]


async def test_a_start_waits_until_the_crash_is_looked_into(server):
    order, looking = [], asyncio.Event()

    async def look(code, reason):
        looking.set()
        order.append("look")
        await asyncio.sleep(0.5)
        order.append("done")
        return {}

    server.crash_hook = look
    server.before_launch = lambda: _launch(order)
    await server.start()
    await server.wait_online(timeout=15)
    order.clear()
    await server.send_command("crash")
    await asyncio.wait_for(looking.wait(), timeout=10)
    await server.start()
    assert order == ["look", "done", "launch"]
    assert not server._exited_event.is_set()
    await server.stop()


async def _launch(order):
    order.append("launch")
    return []


async def test_a_half_made_servers_folder_is_deleted_in_a_worker(tmp_path, watch):
    async def remove_server(server_id, user):
        return None

    folder = tmp_path / "half-made"
    folder.mkdir()
    deleted = watch(shutil, "rmtree")
    core = SimpleNamespace(remove_server=remove_server)
    await create._take_off(core, "half", folder, existed=False, user="tester")
    assert deleted == [False]
    assert not folder.exists()


async def test_changing_a_servers_mods_reads_them_in_a_worker(mods, config, tmp_path, watch):
    new = make_jar(tmp_path / "new.jar", "lamps")
    read = watch(mod_manager, "read_mod_jar")
    await mods.installer.install_local_file("lamps.jar", new.read_bytes(), user="tester")
    await mods.set_enabled("lamps.jar", False, user="tester")
    await mods.remove("lamps.jar.disabled", user="tester")
    assert read and not any(read)
    assert not list(config.mods_dir.iterdir())


async def test_two_uploads_never_take_the_same_name(mods, config, tmp_path):
    jars = [make_jar(tmp_path / f"{v}.jar", "lamps", v).read_bytes() for v in ("1.0.0", "2.0.0")]
    install = mods.installer.install_local_file
    results = await asyncio.gather(
        *(install("lamps.jar", jar, user="tester") for jar in jars), return_exceptions=True
    )
    assert [isinstance(r, ModError) for r in results].count(True) == 1
    kept = next(r for r in results if not isinstance(r, Exception))["installed"]["version"]
    assert mods.find("lamps.jar").version == kept


async def test_a_list_read_while_the_folder_changed_is_not_remembered(mods, config, monkeypatch):
    make_jar(config.mods_dir / "lamps.jar", "lamps")
    real = mod_manager.read_mod_jar

    def changed_meanwhile(path):
        mods.forget_scan()
        return real(path)

    with monkeypatch.context() as patch:
        patch.setattr(mod_manager, "read_mod_jar", changed_meanwhile)
        mods.scan()
    (config.mods_dir / "lamps.jar").unlink()
    assert mods.scan(use_cache=True) == []


async def test_the_clean_up_spares_a_backup_kept_while_it_was_deleting(backups, monkeypatch):
    made = [await backups.create(user="tester") for _ in range(4)]
    backups.db.execute("UPDATE backups SET kind = 'scheduled'")
    real, deleted = backups._remove, []

    def remove(row):
        if not deleted:  # the owner keeps every other one during the first delete
            for other in made:
                if other["id"] != row["id"]:
                    backups.set_kept(other["id"], True)
        deleted.append((row["id"], threading.current_thread() is threading.main_thread()))
        real(row)

    monkeypatch.setattr(backups, "_remove", remove)
    await backups.apply_retention()
    assert len(deleted) == 1
    assert deleted[0][1] is False
    left = {b["id"] for b in backups.list_backups()}
    assert left == {b["id"] for b in made} - {deleted[0][0]}
