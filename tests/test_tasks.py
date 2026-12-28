"""Repeating and stopping background tasks."""

import asyncio

from agent.tasks import repeat, stop_tasks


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


async def test_a_failed_run_is_logged_and_the_next_one_still_happens(caplog):
    done = asyncio.Event()
    runs = []

    async def work():
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("no internet")
        done.set()

    task = asyncio.create_task(repeat(work, 0.01, "the update check", first=0))
    await asyncio.wait_for(done.wait(), 5)
    await stop_tasks(task)
    assert task.cancelled()
    assert "the update check failed" in caplog.text
    assert "no internet" in caplog.text
