"""Writes small NBT files (level.dat, player .dat) for the tests. The agent
only ever reads them (agent/minecraft/nbt.py)."""

from __future__ import annotations

import gzip
import struct
from typing import Any

from agent.minecraft.nbt import COMPOUND, END, INT, LIST, LONG, STRING


def java_level(level: dict[str, Any], wrap: bool = True) -> bytes:
    """A gzip-compressed level.dat holding ``level`` as its Data compound
    (``wrap`` False: as the root, like a player's .dat file). Only strings,
    ints (as TAG_Long when large), nested dicts and lists of dicts."""

    def encode(value: Any) -> tuple[int, bytes]:
        if isinstance(value, dict):
            body = b"".join(named(k, v) for k, v in value.items()) + bytes([END])
            return COMPOUND, body
        if isinstance(value, str):
            raw = value.encode("utf-8")
            return STRING, struct.pack(">H", len(raw)) + raw
        if isinstance(value, int):
            if -(2**31) <= value < 2**31:
                return INT, struct.pack(">i", value)
            return LONG, struct.pack(">q", value)
        if isinstance(value, list):
            items = [encode(v)[1] for v in value]
            return LIST, bytes([COMPOUND]) + struct.pack(">i", len(items)) + b"".join(items)
        raise TypeError(type(value))

    def named(key: str, value: Any) -> bytes:
        tag, body = encode(value)
        raw = key.encode("utf-8")
        return bytes([tag]) + struct.pack(">H", len(raw)) + raw + body

    root = named("", {"Data": level} if wrap else level)
    return gzip.compress(root)


def bedrock_level(name: str, version: list[int], last_played: int = 0) -> bytes:
    """A Bedrock level.dat with a name, lastOpenedWithVersion and
    LastPlayed, laid out the way Bedrock writes it."""

    def text(value: str) -> bytes:
        raw = value.encode("utf-8")
        return struct.pack("<H", len(raw)) + raw

    body = bytes([STRING]) + text("LevelName") + text(name)
    body += bytes([LIST]) + text("lastOpenedWithVersion") + bytes([INT])
    body += struct.pack("<i", len(version)) + b"".join(struct.pack("<i", n) for n in version)
    body += bytes([LONG]) + text("LastPlayed") + struct.pack("<q", last_played)
    root = bytes([COMPOUND]) + text("") + body + bytes([END])
    return struct.pack("<i", 10) + struct.pack("<i", len(root)) + root
