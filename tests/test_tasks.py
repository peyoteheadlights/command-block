"""Stopping background tasks."""

import asyncio

from agent.tasks import stop_tasks


async def test_every_task_stops_and_an_error_is_logged(caplog):
    async def forever():
        await asyncio.sleep(3600)

    async def broken():
        raise RuntimeError("disk full")

    bad = asyncio.create_task(broken(), name="broken-loop")
    good = asyncio.create_task(forever())
    await asyncio.sleep(0)
    await stop_tasks(bad, None, good)
    assert good.cancelled()
    assert "broken-loop ended with an error" in caplog.text
    assert "disk full" in caplog.text
