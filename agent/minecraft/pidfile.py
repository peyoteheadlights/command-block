"""The file that says which process a server runs as.

It is written in the server's folder while the agent runs it, so an agent that
died without stopping it finds it again instead of starting a second copy on
the same world.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psutil

from ..files import write_file

if TYPE_CHECKING:
    from ..config import ServerConfig

log = logging.getLogger("msc.process")

PID_FILE = ".command-block.pid"


def _path(config: ServerConfig) -> Path | None:
    return config.server_dir / PID_FILE if config.server_dir_configured else None


def write(config: ServerConfig, pid: int, behind_guard: int | None, launch_args: list[str]) -> None:
    path = _path(config)
    if path is None:
        return
    try:
        created = psutil.Process(pid).create_time()
        write_file(
            path,
            json.dumps(
                {
                    "pid": pid,
                    "created": created,
                    "behind_guard": behind_guard,
                    "launch_args": launch_args,
                }
            ),
        )
    except (OSError, psutil.Error):
        log.warning("could not save the server's process id", exc_info=True)


def clear(config: ServerConfig) -> None:
    path = _path(config)
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def find(config: ServerConfig) -> tuple[psutil.Process, dict[str, Any]] | None:
    """The process the id file names, only when it is still the same
    process (same start time, so not a reused number) running in this
    server's folder."""
    path = _path(config)
    if path is None:
        return None
    try:
        saved: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        proc = psutil.Process(int(saved["pid"]))
        same = abs(proc.create_time() - float(saved["created"])) < 1.0
        here = Path(proc.cwd()).resolve() == config.server_dir.resolve()
        alive = proc.status() != psutil.STATUS_ZOMBIE
    except (OSError, ValueError, TypeError, KeyError, psutil.Error):
        return None
    return (proc, saved) if same and here and alive else None


async def wait_gone(proc: psutil.Process) -> int | None:
    """Wait until a process that isn't the agent's own child ends. Its exit
    code, or None when the PC doesn't tell."""
    while True:
        try:
            # Short waits, so no thread outlives the agent.
            return await asyncio.to_thread(proc.wait, 1)
        except psutil.TimeoutExpired:
            continue
        except psutil.Error:
            return None
