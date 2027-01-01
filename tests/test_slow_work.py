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
from agent.servertypes import create


@pytest.fixture
def server(config):
    db = Database(config.database_path)
    db.register_server("test", "Test", str(config.server_dir))
    return MinecraftServer(config, EventBus(), db)


@pytest.fixture
def backups(config, server):
    return BackupManager(config, server.bus, server.db, server)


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
