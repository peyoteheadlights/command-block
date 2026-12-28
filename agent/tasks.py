"""The loops the agent runs in the background: repeating one and stopping one."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

log = logging.getLogger("msc.tasks")


async def repeat(
    work: Callable[[], Awaitable[object]], every: float, what: str, *, first: float | None = None
) -> None:
    """Do ``work`` every ``every`` seconds until the task is cancelled, the
    first time after ``first`` seconds (``every`` when not given). A run that
    fails is logged as ``what``, and the next one still happens."""
    await asyncio.sleep(every if first is None else first)
    while True:
        try:
            await work()
        except Exception:
            log.exception("%s failed", what)
        await asyncio.sleep(every)


async def stop_tasks(*tasks: asyncio.Task | None) -> None:
    """Cancel the tasks and wait until they have ended. One that ended with an
    error is logged, so stopping the others goes on."""
    running = [task for task in tasks if task]
    for task in running:
        task.cancel()
    for task in running:
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("%s ended with an error", task.get_name())
