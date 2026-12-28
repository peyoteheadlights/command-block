"""Stopping the loops the agent runs in the background."""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("msc.tasks")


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
