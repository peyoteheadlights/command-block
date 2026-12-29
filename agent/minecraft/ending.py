"""What the console says about why a server ended."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from .console import ConsoleBuffer

log = logging.getLogger("msc.process")

# Paper and Spigot start a plugin's console lines with its name: "[Essentials] ...".
PLUGIN_TAG = re.compile(r"\[([A-Za-z0-9_.\-]{1,64})\] ")
# Said when the server ended without Stop and without a crash report.
STOPPED_BY_ITSELF = "The server stopped without Stop being pressed and left no crash report."


def saw_clean_shutdown(console: ConsoleBuffer) -> bool:
    markers = (
        "Stopping the server",
        "Stopping server",
        "Saving worlds",
        "Server closed",
        "Quit correctly",  # Bedrock
    )
    return any(any(mk in ln.raw for mk in markers) for ln in console.tail(60))


def _last_plugin_seen(
    console: ConsoleBuffer, plugin_names: Callable[[], set[str]] | None
) -> str | None:
    """The installed plugin that last wrote to the console, from the
    "[Name]" at the start of its line. None when no line names one."""
    if not plugin_names:
        return None
    try:
        names = {n.lower(): n for n in plugin_names() if n}
    except Exception:
        log.exception("could not list plugins")
        return None
    for line in reversed(console.tail(300)):
        tag = PLUGIN_TAG.match(line.message) if line.source == "stdout" else None
        if tag and tag.group(1).lower() in names:
            return names[tag.group(1).lower()]
    return None


def stopped_by_itself(
    console: ConsoleBuffer, plugin_names: Callable[[], set[str]] | None
) -> dict[str, Any]:
    """What the stop event carries when nobody pressed Stop and there
    is no crash report: a flag and the last plugin seen, if any. Empty
    when someone typed stop in the console or in the game."""
    for line in console.tail(300):
        typed = line.source == "command" and line.raw.strip() in ("> stop", "> /stop")
        if typed or "issued server command: /stop" in line.message:
            return {}
    plugin = _last_plugin_seen(console, plugin_names)
    message = STOPPED_BY_ITSELF
    if plugin:
        message += f" The last plugin in the log was {plugin}."
    return {"stopped_by_itself": True, "last_plugin": plugin, "message": message}
