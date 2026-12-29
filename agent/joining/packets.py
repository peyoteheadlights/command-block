"""Reading and writing the few Minecraft packets a guard needs, and the
PROXY header that carries a player's real address.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import struct
from typing import TYPE_CHECKING

from .rules import plain

if TYPE_CHECKING:
    pass


MAX_PACKET = 8192
PROXY_V2 = b"\r\n\r\n\x00\r\nQUIT\n"


class Bad(Exception):
    """The first bytes aren't Minecraft's."""


def varint(value: int) -> bytes:
    out = bytearray()
    value &= 0xFFFFFFFF
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 35, 7):
        if pos >= len(data):
            raise Bad("cut short")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
    raise Bad("varint too long")


def read_string(data: bytes, pos: int, most: int) -> tuple[str, int]:
    length, pos = read_varint(data, pos)
    if length > most * 4 or pos + length > len(data):
        raise Bad("string too long")
    return data[pos : pos + length].decode("utf-8", errors="replace"), pos + length


def login_name(raw: bytes) -> str:
    """The name in a Login Start packet (its raw bytes, length first)."""
    _, pos = read_varint(raw, 0)
    packet_id, pos = read_varint(raw, pos)
    if packet_id != 0:
        raise Bad("not Login Start")
    name, _ = read_string(raw, pos, 16)
    if not name or len(name) > 16:
        raise Bad("bad name")
    return name


def packet(packet_id: int, body: bytes) -> bytes:
    inner = varint(packet_id) + body
    return varint(len(inner)) + inner


def mc_string(text: str) -> bytes:
    data = text.encode("utf-8")
    return varint(len(data)) + data


def disconnect(words: str) -> bytes:
    """Login Disconnect: the message the player sees instead of the game."""
    return packet(0, mc_string(json.dumps({"text": words})))


class Feed:
    """Reads Minecraft packets off a stream, keeping every byte read so they
    can be passed on to the server exactly as they came."""

    def __init__(self, reader: asyncio.StreamReader, start: bytes = b""):
        self.reader = reader
        self.start = start  # bytes already read off the stream
        self.kept = bytearray()

    async def exactly(self, count: int) -> bytes:
        data, self.start = self.start[:count], self.start[count:]
        if len(data) < count:
            data += await self.reader.readexactly(count - len(data))
        self.kept += data
        return data

    async def packet(self) -> tuple[int, bytes]:
        length = 0
        for shift in range(0, 21, 7):
            byte = (await self.exactly(1))[0]
            length |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
        else:
            raise Bad("packet length too long")
        if not 0 < length <= MAX_PACKET:
            raise Bad("packet too big")
        body = await self.exactly(length)
        packet_id, pos = read_varint(body, 0)
        return packet_id, body[pos:]


def proxy_header(src: tuple[str, int], dst: tuple[str, int]) -> bytes:
    """A PROXY protocol v2 header saying the connection comes from ``src``."""
    a, b = ipaddress.ip_address(plain(src[0])), ipaddress.ip_address(plain(dst[0]))
    if a.version != b.version:
        b = ipaddress.ip_address("127.0.0.1" if a.version == 4 else "::1")
    family = 0x11 if a.version == 4 else 0x21
    body = a.packed + b.packed + struct.pack("!HH", src[1], dst[1])
    return PROXY_V2 + bytes([0x21, family]) + struct.pack("!H", len(body)) + body


async def read_proxy(reader: asyncio.StreamReader, start: bytes) -> tuple[str, int] | None:
    """The address in a PROXY header (v1 or v2) someone on this PC sent, as
    playit does. None for a header without one (a health check)."""
    if start == PROXY_V2[:2]:
        rest = await reader.readexactly(14)
        if start + rest[:10] != PROXY_V2:
            raise Bad("not a PROXY header")
        family, length = rest[11], struct.unpack("!H", rest[12:14])[0]
        if length > 512:
            raise Bad("PROXY header too long")
        body = await reader.readexactly(length)
        if family == 0x11 and length >= 12:
            return str(ipaddress.ip_address(body[0:4])), struct.unpack("!H", body[8:10])[0]
        if family == 0x21 and length >= 36:
            return str(ipaddress.ip_address(body[0:16])), struct.unpack("!H", body[32:34])[0]
        return None
    line = start + await reader.readuntil(b"\r\n")
    if len(line) > 107 or not line.startswith(b"PROXY "):
        raise Bad("not a PROXY header")
    parts = line.decode("ascii", errors="replace").split()
    if len(parts) >= 6 and parts[1] in ("TCP4", "TCP6"):
        return plain(parts[2]), int(parts[4])
    return None
