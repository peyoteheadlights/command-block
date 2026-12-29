"""Which state a server may go to next, and stopping or starting one in
the moment between the stop and the start of a restart."""

import pytest

from agent.events import EventBus
from agent.minecraft.process import MinecraftServer, ServerError
from agent.minecraft.state import MOVES, ServerState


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
