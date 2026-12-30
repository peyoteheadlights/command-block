"""Which state a server may go to next, and stopping or starting one in
the moment between the stop and the start of a restart."""

import asyncio
import itertools

import pytest

from agent.events import EventBus
from agent.minecraft import process
from agent.minecraft.process import MinecraftServer, ServerError
from agent.minecraft.state import MOVES, ServerState, StopFor


def test_every_state_has_its_moves():
    assert set(MOVES) == set(ServerState)
    # UNKNOWN is only for before the first look.
    assert not any(ServerState.UNKNOWN in moves for moves in MOVES.values())


async def test_a_start_is_refused_from_the_moment_a_restart_is_asked_for(config):
    server = MinecraftServer(config, EventBus())
    server.state = ServerState.RESTARTING
    with pytest.raises(ServerError, match="already restarting"):
        await server.start()
    assert server.process is None


async def test_a_move_not_in_the_table_is_logged_and_still_shown(config, caplog):
    server = MinecraftServer(config, EventBus())
    server.state = ServerState.OFFLINE
    await server.set_state(ServerState.ONLINE)
    assert server.state is ServerState.ONLINE
    assert "server state went from OFFLINE to ONLINE" in caplog.text
    caplog.clear()  # on purpose here, so the check in conftest.py stays quiet


# ------------------------------------- between a restart's stop and its start
async def a_restart(make_config, monkeypatch, before_launch=None):
    """A running server that was just asked to restart, with the events so
    far and the restart still waiting."""
    events = []
    bus = EventBus()
    bus.subscribe(events.append)
    server = MinecraftServer(make_config(), bus)
    await server.start()
    assert await server.wait_online(timeout=20)
    server.before_launch = before_launch
    monkeypatch.setattr(process, "RESTART_GAP", 0.3)
    return server, events, asyncio.create_task(server.restart())


async def in_the_gap(make_config, monkeypatch, before_launch=None):
    """The same, once it has stopped and not started again yet."""
    server, events, restart = await a_restart(make_config, monkeypatch, before_launch)
    assert await server.wait_exit(timeout=20)
    assert server.state is ServerState.OFFLINE and not server.running
    return server, events, restart


def count(events, kind):
    return len([e for e in events if e.type == kind])


def launches(events):
    return len([e for e in events if e.type == "state" and e.data.get("state") == "STARTING"])


@pytest.mark.parametrize("how", ["stop", "kill"])
async def test_a_stop_in_the_middle_of_a_restart_keeps_it_off(make_config, monkeypatch, how):
    server, events, restart = await in_the_gap(make_config, monkeypatch)
    told = []
    server.restart_called_off = lambda: told.append(True)
    await getattr(server, how)(actor="Alex")
    assert told == [True]
    # The restart says so right away, not after its two minutes are up.
    answer = await asyncio.wait_for(restart, timeout=2)
    assert answer["restarted"] is False and answer["called_off"] is True
    await asyncio.sleep(0.5)
    assert server.state is ServerState.OFFLINE and launches(events) == 1
    assert count(events, "server_restart_failed") == 0
    with pytest.raises(ServerError, match="isn't running"):  # nothing left to call off
        await server.stop()


async def test_a_stop_while_the_restart_checks_the_files_keeps_it_off(make_config, monkeypatch):
    checking, go_on = asyncio.Event(), asyncio.Event()

    async def before_launch():
        checking.set()
        await go_on.wait()
        return []

    server, events, restart = await in_the_gap(make_config, monkeypatch, before_launch)
    await asyncio.wait_for(checking.wait(), timeout=5)
    await server.stop(actor="Alex")
    go_on.set()
    assert (await asyncio.wait_for(restart, timeout=2))["restarted"] is False
    assert server.state is ServerState.OFFLINE and launches(events) == 1
    assert count(events, "server_restart_failed") == 0


async def test_a_start_in_the_middle_of_a_restart_is_the_only_one(make_config, monkeypatch):
    server, events, restart = await in_the_gap(make_config, monkeypatch)
    await server.start(actor="Alex")
    assert (await asyncio.wait_for(restart, timeout=2))["restarted"] is True
    await asyncio.sleep(0.5)
    assert launches(events) == 2  # the first one, and Alex's
    assert count(events, "server_restart_failed") == 0
    await server.stop()


async def test_a_restart_that_cannot_start_still_says_so(make_config, monkeypatch):
    async def before_launch():
        raise ServerError("a file is in the way")

    server, events, restart = await in_the_gap(make_config, monkeypatch, before_launch)
    answer = await asyncio.wait_for(restart, timeout=5)
    assert answer["restarted"] is False and "called_off" not in answer
    assert count(events, "server_restart_failed") == 1


async def test_a_restart_that_cannot_launch_still_says_so(make_config, monkeypatch):
    server, events, restart = await in_the_gap(make_config, monkeypatch)

    async def no_java(*_args, **_kwargs):
        raise OSError("java is gone")

    monkeypatch.setattr(process.serveruser, "start", no_java)
    answer = await asyncio.wait_for(restart, timeout=5)
    assert answer["restarted"] is False and "called_off" not in answer
    assert count(events, "server_restart_failed") == 1


async def test_a_second_restart_does_not_call_off_the_first(make_config, monkeypatch):
    """Pressed just before the server exits, its stop comes just after."""
    server, events, restart = await in_the_gap(make_config, monkeypatch)
    await server.stop(stop_for=StopFor.RESTART)
    assert (await asyncio.wait_for(restart, timeout=5))["restarted"] is True
    assert launches(events) == 2
    await server.kill()


async def test_a_restart_that_breaks_is_not_left_waiting(make_config, monkeypatch):
    async def before_launch():
        raise OSError("the disk is gone")

    server, _, restart = await in_the_gap(make_config, monkeypatch, before_launch)
    assert (await asyncio.wait_for(restart, timeout=5))["restarted"] is False
    assert not server.up_or_restarting


async def test_a_restart_pressed_as_the_server_exits_brings_it_back(make_config, monkeypatch):
    """Its console closes a moment before the process ends."""
    server = MinecraftServer(make_config(), EventBus())
    await server.start()
    assert await server.wait_online(timeout=20)
    monkeypatch.setattr(process, "RESTART_GAP", 0.3)
    stop = asyncio.create_task(server.stop())
    await asyncio.sleep(0)  # the stop is sent, and the server is still up

    async def closed():
        raise ConnectionResetError("Connection lost")

    monkeypatch.setattr(server.process.stdin, "drain", closed)
    assert server.running
    assert (await asyncio.wait_for(server.restart(), timeout=20))["restarted"] is True
    await stop
    await server.kill()


async def test_a_restart_that_could_not_be_sent_is_not_left_waiting(make_config, monkeypatch):
    """The server is still up, so its next stop is a plain stop."""
    server = MinecraftServer(make_config(), EventBus())
    await server.start()
    assert await server.wait_online(timeout=20)
    monkeypatch.setattr(process, "CONSOLE_CLOSED_WAIT", 0.1)

    async def closed(*_args, **_kwargs):
        raise ServerError("Could not write to the server console")

    monkeypatch.setattr(server, "send_command", closed)
    with pytest.raises(ServerError, match="Could not write"):
        await server.restart()
    assert server.running and server.stop_for is None
    await server.kill()


# ------------------------------------------------------------- every order
@pytest.mark.parametrize("from_the", ["request", "gap"])
@pytest.mark.parametrize("steps", itertools.product(["start", "stop", "restart", "kill"], repeat=2))
async def test_any_order_of_buttons_during_a_restart(make_config, monkeypatch, steps, from_the):
    """Whatever is pressed while a restart is under way: never two servers
    at once, no "Restart failed" alert, and the last button taken wins."""
    alive = most = 0
    real_start, real_exit = process.serveruser.start, MinecraftServer._on_exit

    async def counted_start(*args, **kwargs):
        nonlocal alive, most
        started = await real_start(*args, **kwargs)
        alive += 1
        most = max(most, alive)
        return started

    async def counted_exit(server, code):
        nonlocal alive
        alive -= 1
        await real_exit(server, code)

    monkeypatch.setattr(process.serveruser, "start", counted_start)
    monkeypatch.setattr(MinecraftServer, "_on_exit", counted_exit)
    server, events, restart = await a_restart(make_config, monkeypatch)
    if from_the == "gap":
        assert await server.wait_exit(timeout=20)
    pressed, last = [restart], "restart"
    for step in steps:
        task = asyncio.create_task(getattr(server, step)())
        pressed.append(task)
        await asyncio.sleep(0.03)
        if not (task.done() and task.exception()):
            last = step
    answers = await asyncio.wait_for(asyncio.gather(*pressed, return_exceptions=True), timeout=20)
    assert not [a for a in answers if isinstance(a, Exception) and not isinstance(a, ServerError)]
    await asyncio.sleep(0.4)
    assert most == 1
    assert count(events, "server_restart_failed") == 0
    assert server.running is (last in ("start", "restart"))
    if server.running:
        await server.kill()
