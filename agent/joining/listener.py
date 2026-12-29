"""One server's public port while the guard holds it."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from .packets import (
    PROXY_V2,
    Bad,
    Feed,
    disconnect,
    login_name,
    mc_string,
    packet,
    proxy_header,
    read_proxy,
    read_string,
    read_varint,
)
from .rules import STATE_LOCK, THIS_PC, Rules, address_key, plain

if TYPE_CHECKING:
    pass
    from .guard import GuardHub


log = logging.getLogger("msc.joinguard")

HANDSHAKE_SECONDS = 5.0
# Under the game's 30-second read timeout.
HOLD_SECONDS = 25.0
CACHE_SECONDS = 1.0
LOG_KEPT = 500


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()


class Listener:
    """One server's public port, while the guard holds it."""

    def __init__(self, hub: GuardHub, server_id: str, port: int, host: str = ""):
        self.hub = hub
        self.server_id = server_id
        self.port = port
        self.host = host
        self.mode = "proxy"  # or "asleep": the server is slept, a login starts it
        self.private: int | None = None
        self.header = False  # the server reads PROXY headers (its add-on is on)
        self.rules = Rules()
        self.server: asyncio.Server | None = None
        self.sockets: list[socket.socket] = []
        self.status_cache: tuple[bytes, float] | None = None
        self.playit_seen = 0.0  # when this PC last sent a PROXY header with an address
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_KEPT)
        self.unsaved: list[dict[str, Any]] = []
        self.asleep_words = ""
        self.version = ""
        self.max_players = 20

    # -- the socket --------------------------------------------------------
    def bind(self) -> None:
        """Take the port. Raises OSError when something else holds it."""
        found: list[socket.socket] = []
        hosts = [self.host] if self.host else ["::", "0.0.0.0"]
        for host in hosts:
            family = socket.AF_INET6 if ":" in host else socket.AF_INET
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)
            except OSError:
                continue
            try:
                exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # Windows
                if exclusive is not None:
                    sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
                else:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                sock.bind((host, self.port))
                sock.listen(128)
                sock.setblocking(False)
            except OSError:
                sock.close()
                if family == socket.AF_INET6 and not self.host:
                    continue  # no IPv6 here: IPv4 alone
                for other in found:
                    other.close()
                raise
            found.append(sock)
            if family == socket.AF_INET6:
                break  # one dual-stack socket covers IPv4 too
        if not found:
            raise OSError(f"port {self.port} couldn't be opened")
        self.sockets = found

    async def serve(self) -> None:
        servers = [await asyncio.start_server(self.handle, sock=sock) for sock in self.sockets]
        self.server = servers[0]
        self._others: list[asyncio.Server] = servers[1:]

    def close(self) -> None:
        servers = [x for x in [self.server, *getattr(self, "_others", [])] if x is not None]
        for server in servers:
            server.close()  # closes its socket too
        if not servers:
            for sock in self.sockets:
                sock.close()
        self.server, self._others = None, []

    # -- one connection ------------------------------------------------------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:  # noqa: C901
        peer = writer.get_extra_info("peername") or ("0.0.0.0", 0)
        src: tuple[str, int] = (plain(peer[0]), int(peer[1]))
        key, counted = "", ""
        try:
            feed = Feed(reader)
            this_pc = src[0] in THIS_PC
            key = address_key(src[0])
            if not this_pc:
                if not self._let_in(key, src[0]):
                    return
                counted = key
            # One 5-second limit for everything up to Login Start.
            deadline = time.monotonic() + HANDSHAKE_SECONDS

            def left() -> float:
                return max(0.01, deadline - time.monotonic())

            try:
                first = await asyncio.wait_for(reader.readexactly(2), left())
                if this_pc and first in (PROXY_V2[:2], b"PR"):
                    told = await asyncio.wait_for(read_proxy(reader, first), left())
                    if told:
                        src, self.playit_seen = told, time.time()
                    first = await asyncio.wait_for(reader.readexactly(2), left())
            except TimeoutError:
                if not this_pc:
                    self.rules.broke(key, "handshake")
                return
            except (asyncio.IncompleteReadError, Bad, ValueError):
                return
            if this_pc and src[0] not in THIS_PC:  # playit's real address
                this_pc, key = False, address_key(src[0])
                if not self._let_in(key, src[0]):
                    return
                counted = key
            feed.kept += first
            if first[0] == 0xFE:  # an old client's server list ping
                if not this_pc and not self.rules.ping(key):
                    self.rules.broke(key, "pings")
                elif self.mode == "proxy":
                    await self.pipe(reader, writer, bytes(feed.kept), src)
                return
            feed.reader = _Prefixed(reader, first)  # type: ignore[assignment]
            feed.kept.clear()
            try:
                protocol, intent, hello, second = await asyncio.wait_for(
                    self.read_hello(feed), left()
                )
            except TimeoutError:
                if not this_pc:
                    self.rules.broke(key, "handshake")
                return
            except (asyncio.IncompleteReadError, Bad):
                if not this_pc:
                    self.rules.broke(key, "bad_packet")
                return
            try:
                go = await self.decide(
                    (protocol, intent), hello, second, key, this_pc, reader, writer
                )
            except (ConnectionError, OSError, asyncio.IncompleteReadError):
                return
            except Bad:
                if not this_pc:
                    self.rules.broke(key, "bad_packet")
                return
            except Exception:
                log.exception("a Join protection check failed; the player was let through")
                self.hub.failed_open(self.server_id, "check")
                go = self.mode == "proxy"
            if go:
                await self.pipe(reader, writer, hello + second, src)
        except (ConnectionError, OSError):
            pass
        finally:
            if counted:
                self.rules.disconnect(counted)
            writer.close()

    def _let_in(self, key: str, host: str) -> bool:
        """The checks on an address before anything is read: blocks,
        home-only and open connections. A check that throws lets it in."""
        try:
            if self.rules.refused(key, host):
                self.rules.count_away()
                return False
            if not self.rules.connect(key):
                self.rules.broke(key, "connections")
                return False
        except Exception:
            log.exception("a Join protection check failed; the player was let through")
            self.hub.failed_open(self.server_id, "check")
        return True

    async def read_hello(self, feed: Feed) -> tuple[int, int, bytes, bytes]:
        """The handshake's protocol and intent, and its bytes and the next
        packet's."""
        packet_id, body = await feed.packet()
        if packet_id != 0:
            raise Bad("not a handshake")
        protocol, pos = read_varint(body, 0)
        _, pos = read_string(body, pos, 255)
        intent, _ = read_varint(body, pos + 2)
        hello = bytes(feed.kept)
        feed.kept.clear()
        await feed.packet()
        return protocol, intent, hello, bytes(feed.kept)

    async def decide(
        self,
        handshake: tuple[int, int],
        hello: bytes,
        second: bytes,
        key: str,
        this_pc: bool,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> bool:
        """What to do with this player. True: pass them on to the server."""
        rules = self.rules
        protocol, intent = handshake
        if intent == 1:
            if not this_pc and not rules.ping(key):
                rules.broke(key, "pings")
                return False
            if self.mode == "asleep":
                await self.answer(reader, writer, self.asleep_status(protocol))
                return False
            cached = self.status_cache
            if cached and (rules.burst or time.time() - cached[1] < CACHE_SECONDS):
                await self.answer(reader, writer, cached[0])
                return False
            fresh = await self.ask_server(hello + second)
            if fresh is None:
                return False
            self.status_cache = (fresh, time.time())
            await self.answer(reader, writer, fresh)
            return False
        if intent not in (2, 3):
            raise Bad("unknown intent")
        name = login_name(second)
        if self.mode == "asleep":
            verdict, words = ("in", None) if this_pc else rules.login(name, key, False)
            if verdict != "refuse":
                self.hub.wake(self.server_id)
                words = "join.starting"
            self.remember(name, key, "asleep")
            writer.write(disconnect(self.hub.words(words or "join.starting")))
            await writer.drain()
            return False
        verdict, words = rules.login(name, key, this_pc)
        if verdict == "wait":
            verdict = await self.hold(name, key, reader)
            if verdict == "gone":
                return False
            if verdict == "line":
                place = rules.place(name, key)
                self.remember(name, key, "in_line")
                writer.write(disconnect(self.hub.words("join.in_line", place=place)))
                await writer.drain()
                return False
        if verdict == "refuse":
            words = words or "join.known_only"
            self.remember(name, key, words.split(".", 1)[1])
            writer.write(disconnect(self.hub.words(words)))
            await writer.drain()
            return False
        self.remember(name, key, "in")
        return True

    async def hold(self, name: str, key: str, reader: asyncio.StreamReader) -> str:
        """Keep the player on "Logging in..." until it's their turn, at most
        25 seconds. "in", "line" (send their place) or "gone"."""
        deadline = time.time() + HOLD_SECONDS
        while time.time() < deadline:
            if reader.at_eof():
                self.rules.leave(name, key)
                return "gone"
            if self.rules.turn(name, key):
                return "in"
            await asyncio.sleep(0.5)
        self.rules.leave(name, key)
        return "line"

    async def ask_server(self, data: bytes) -> bytes | None:
        """The server's own answer to a server list ping, or None."""
        if not self.private:
            return None
        try:
            up_r, up_w = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", self.private), 2
            )
        except (TimeoutError, OSError):
            return None
        try:
            if self.header:
                up_w.write(proxy_header(("127.0.0.1", 0), ("127.0.0.1", self.private)))
            up_w.write(data)
            await up_w.drain()
            feed = Feed(up_r)
            packet_id, _ = await asyncio.wait_for(feed.packet(), 3)
            return bytes(feed.kept) if packet_id == 0 else None
        except (TimeoutError, OSError, asyncio.IncompleteReadError, Bad):
            return None
        finally:
            up_w.close()

    async def answer(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, status: bytes
    ) -> None:
        """Answer a server list ping without the server: the status, then
        the ping's own bytes back (Minecraft's pong is the same packet)."""
        writer.write(status)
        await writer.drain()
        try:
            feed = Feed(reader)
            packet_id, _ = await asyncio.wait_for(feed.packet(), HANDSHAKE_SECONDS)
            if packet_id == 1:
                writer.write(bytes(feed.kept))
                await writer.drain()
        except (TimeoutError, asyncio.IncompleteReadError, Bad):
            pass

    def asleep_status(self, protocol: int) -> bytes:
        status = {
            "version": {"name": self.version, "protocol": protocol},
            "players": {"max": self.max_players, "online": 0},
            "description": {"text": self.asleep_words},
            # The Companion's title-screen button says "Asleep, ask to start"
            # (Minecraft ignores fields it doesn't know).
            "commandblock": {"asleep": True},
        }
        return packet(0, mc_string(json.dumps(status)))

    async def pipe(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        data: bytes,
        src: tuple[str, int],
    ) -> None:
        if not self.private:
            return
        try:
            up_r, up_w = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", self.private), 5
            )
        except (TimeoutError, OSError):
            return
        if self.header:
            up_w.write(proxy_header(src, ("127.0.0.1", self.private)))
        up_w.write(data)
        await asyncio.gather(_copy(reader, up_w), _copy(up_r, writer))

    def remember(self, name: str, key: str, result: str) -> None:
        row = {"name": name, "address": key, "result": result, "ts": time.time()}
        with STATE_LOCK:
            self.log.append(row)
            self.unsaved.append(row)


class _Prefixed:
    """A stream with two bytes already read put back in front."""

    def __init__(self, reader: asyncio.StreamReader, start: bytes):
        self.reader = reader
        self.start = bytearray(start)

    async def readexactly(self, count: int) -> bytes:
        taken = bytes(self.start[:count])
        del self.start[:count]
        if len(taken) < count:
            taken += await self.reader.readexactly(count - len(taken))
        return taken
