"""One WebRTC data channel carries one TCP connection to this agent.

An app that reached this PC through the meeting point (agent/meetingpoint.py)
opens a data channel for each connection it would have opened to the agent's
port. Each channel is joined to a new connection to 127.0.0.1 on the agent's
own port, and to nothing else: the channel's name and whatever the app sends
can't pick another address or port. The app's pinned HTTPS runs inside the
channel from end to end, the same as over Tailscale or the home Wi-Fi.

The connection comes from 127.0.0.2, not 127.0.0.1, so the agent never takes
an app from outside for this PC (the one-time sign-in only works from
127.0.0.1), and sign-in limits for these apps don't lock out the desktop app.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

log = logging.getLogger("msc.meetingpoint")

READ_SIZE = 16 * 1024  # one data channel message; every WebRTC library takes this size
# Stop reading from the agent while this much waits to go out to the app.
SEND_HIGH = 1024 * 1024
# An app that sends faster than the agent reads is cut off here, so it can't
# fill this PC's memory.
WRITE_HIGH = 2 * 1024 * 1024
FROM = "127.0.0.2"  # where the agent sees these connections come from
IDLE_SECONDS = 600.0  # nothing either way this long: closed, so it can't hold a place
CHECK_EVERY = 30.0


class Bridge:
    """Joins one data channel to 127.0.0.1:port until either side ends."""

    def __init__(self, channel: Any, port: int) -> None:
        self.channel = channel
        self.port = port
        self._early: list[bytes] = []  # what the app sent before the agent answered
        self._writer: asyncio.StreamWriter | None = None
        self._closed = asyncio.Event()
        self._sendable = asyncio.Event()
        self._sendable.set()
        self._last = time.monotonic()  # bytes last went either way
        # Handlers go on now, before anything waits, so no early message is lost.
        channel.bufferedAmountLowThreshold = SEND_HIGH // 2
        channel.on("message", self._from_app)
        channel.on("close", self._on_close)
        channel.on("bufferedamountlow", self._sendable.set)

    def _on_close(self) -> None:
        self._closed.set()
        self._sendable.set()

    def _from_app(self, data: bytes | str) -> None:
        if self._closed.is_set():
            return
        if isinstance(data, str):
            data = data.encode()
        self._last = time.monotonic()
        if self._writer is None:
            self._early.append(data)
            backlog = sum(map(len, self._early))
        else:
            self._writer.write(data)
            backlog = self._writer.transport.get_write_buffer_size()
        if backlog > WRITE_HIGH:
            log.warning("An app sent more than this PC could take in, so its connection was closed")
            self.channel.close()
            self._on_close()

    async def _to_app(self, reader: asyncio.StreamReader) -> None:
        while not self._closed.is_set():
            data = await reader.read(READ_SIZE)
            if not data or self.channel.readyState != "open":
                return
            self.channel.send(data)
            self._last = time.monotonic()
            if self.channel.bufferedAmount > SEND_HIGH:
                self._sendable.clear()
                await self._sendable.wait()

    async def _open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
        """The TCP side, or None when it can't be opened."""
        try:
            return await asyncio.open_connection("127.0.0.1", self.port, local_addr=(FROM, 0))
        except OSError:
            log.warning("An app's connection couldn't reach this agent on port %s", self.port)
            return None

    async def run(self) -> None:
        pair = await self._open()
        if pair is None:
            self.channel.close()
            return
        reader, writer = pair
        self._writer = writer
        for data in self._early:
            writer.write(data)
        self._early.clear()
        pump = asyncio.create_task(self._to_app(reader))
        closed = asyncio.create_task(self._closed.wait())
        try:
            while not (pump.done() or closed.done()):
                await asyncio.wait(
                    {pump, closed}, timeout=CHECK_EVERY, return_when=asyncio.FIRST_COMPLETED
                )
                if time.monotonic() - self._last > IDLE_SECONDS:
                    break
        finally:
            pump.cancel()
            closed.cancel()
            writer.close()
            self.channel.close()
