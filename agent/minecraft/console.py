"""Parsing of Minecraft server console output, plus a bounded console buffer.

Every server type prints its version and its loader differently, so each
has its own pattern (see LOADER_PATTERNS). Until one of those lines
appears, the version stays unknown: it is never taken from a jar name or
from the type that was chosen.

The buffer is deliberately capped. The browser is only ever served a slice of
it (tail / since / search), so a 40 MB latest.log can never be pushed into a
phone browser.
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

# Vanilla:        [12:34:56] [Server thread/INFO]: message
# Fabric/Quilt:   [12:34:56] [Server thread/INFO] (Minecraft) message
# Forge/NeoForge: [12:34:56] [Server thread/INFO] [minecraft/MinecraftServer]: message
# The Forge logger group always has a "/" in it and is followed by ":", so a
# message that itself begins with brackets ("[Server] hi", "[Not Secure]
# <Alex> hi") is never mistaken for it.
LINE_RE = re.compile(
    r"^\[(?P<time>\d{2}:\d{2}:\d{2})\]\s*\[(?P<thread>[^/\]]+)/(?P<level>[A-Z]+)\]"
    r"(?:\s*\[(?P<logger>[^\]/]+/[^\]]*)\](?=:))?"
    r"\s*(?:\((?P<mod>[^)]*)\)\s*)?:?\s?(?P<msg>.*)$"
)
# Paper, Purpur and Spigot print their console differently from their log
# file: [12:34:56 INFO]: message
BUKKIT_LINE_RE = re.compile(r"^\[(?P<time>\d{2}:\d{2}:\d{2}) (?P<level>[A-Z]+)\]:\s?(?P<msg>.*)$")
# Bedrock Dedicated Server: [2025-07-15 16:33:49:805 INFO] message
# (older builds leave the milliseconds off: [2020-05-14 16:27:38 INFO]).
BEDROCK_LINE_RE = re.compile(
    r"^\[(?P<date>\d{4}-\d{2}-\d{2}) (?P<time>\d{2}:\d{2}:\d{2})(?::\d{1,3})? "
    r"(?P<level>[A-Z]+)\]\s?(?P<msg>.*)$"
)
# Colour codes a console may print even into a pipe. They are kept in the raw
# line and left out of the message the parsers read.
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

DONE_RE = re.compile(r'Done \((?P<secs>[0-9.]+)s\)! For help, type "help"')
MC_VERSION_RE = re.compile(r"Starting minecraft server version (?P<ver>[\w.\-]+)")
# Each server type's version-and-loader line, as the real servers print it.
# "mc" is the Minecraft version, "loader" the loader or build version, and
# "name" (when matched) the loader's own name.
LOADER_PATTERNS = (
    # Fabric: "Loading Minecraft 1.21.1 with Fabric Loader 0.16.5"
    re.compile(
        r"Loading Minecraft (?P<mc>[\w.\-]+) with (?P<name>Fabric|Quilt) Loader "
        r"(?P<loader>[\w.\-+]+)"
    ),
    # Forge/NeoForge: "ML: javafml, 47.3.0, ..." comes later; the start line is
    # "MinecraftForge v47.3.0 Initialized" / "NeoForge v21.1.9 Initialized"
    re.compile(r"(?P<name>MinecraftForge|NeoForge) v(?P<loader>[\w.\-+]+) Initialized"),
    # Forge's own banner: "Forge Mod Loader version 47.3.0 for Minecraft 1.20.1"
    re.compile(
        r"(?P<name>Forge|NeoForge) Mod Loader version (?P<loader>[\w.\-+]+) "
        r"for Minecraft (?P<mc>[\w.\-]+)"
    ),
    # Forge and NeoForge, early in the log:
    # "Forge mod loading, version 47.3.0, for MC 1.20.1 with MCP 20230612.114412"
    re.compile(
        r"(?P<name>Forge|NeoForge) mod loading, version (?P<loader>[\w.\-+]+), "
        r"for MC (?P<mc>[\w.\-]+)"
    ),
    # Paper and its forks (Purpur, Leaf, a notes-file type such as Folia):
    # "This server is running Paper version 1.21.1-129-main@... (MC: 1.21.1)"
    re.compile(
        r"^This server is running (?P<name>[A-Z][A-Za-z]{1,30})[\w\s]*? version "
        r"(?P<loader>[^\s(]+).*?\(MC: (?P<mc>[\w.\-]+)\)"
    ),
    # Newer Paper leaves the "(MC: ...)" off: "This server is running Paper
    # version 1.21.4-232-ver/1.21.4@12ff3e3 (2025-03-12...) (Implementing API
    # version 1.21.4-R0.1-SNAPSHOT)". The Minecraft version then comes from
    # Minecraft's own "Starting minecraft server version" line.
    re.compile(
        r"^This server is running (?P<name>[A-Z][A-Za-z]{1,30})[\w\s]*? version (?P<loader>[^\s(]+)"
    ),
)
LOADER_NAMES = {
    "fabric": "Fabric Loader",
    "quilt": "Quilt Loader",
    "minecraftforge": "Forge",
    "forge": "Forge",
    "neoforge": "NeoForge",
    "paper": "Paper",
    "purpur": "Purpur",
    "leaf": "Leaf",
}
# A player name, with Floodgate's prefix for a Bedrock player ("." by
# default) allowed in front of it. The name is always shown as printed.
PLAYER = r"\.?[A-Za-z0-9_]{1,16}"
# Joins, leaves and /list replies count only when the line *is* that
# message. Searching anywhere in the line let a player fake one in chat
# ("<Bob> Steve left the game"), which marked people as gone.
JOIN_RE = re.compile(
    rf"^(?P<name>{PLAYER})(?:\[[^\]]*\])?(?: \(formerly known as {PLAYER}\))? joined the game$"
)
LEAVE_RE = re.compile(rf"^(?P<name>{PLAYER}) left the game$")
# Deaths and advancements, in vanilla's own words. Like joins, they count
# only when the whole line is that message (chat lines start with "<Name>"),
# and the player tracker also wants the name to be someone who's online.
DEATH_RE = re.compile(
    rf"^(?P<name>{PLAYER}) (?:was |walked into |fell |went (?:up in flames|off with a bang)"
    r"|drowned|died|blew up|burned to death|froze to death|starved to death|withered away"
    r"|hit the ground too hard|experienced kinetic energy|tried to swim in lava"
    r"|discovered the floor was lava|suffocated in a wall|left the confines of this world"
    r"|didn't want to live in the same world as ).*$"
)  # A mob with a name tag died: "Named entity Skeleton['Bone King'/12, ...] died:
# Bone King was slain by Steve". Only the death message after "died: " is kept.
NAMED_DEATH_RE = re.compile(r"^Named entity .+? died: (?P<said>.+)$")

ADVANCEMENT_RE = re.compile(
    rf"^(?P<name>{PLAYER}) has (?:made the advancement|completed the challenge|reached the goal)"
    r" \[[^\]]+\]$"
)
# The Companion mod's line after each join check (Fabric, Forge and NeoForge log it
# under their own logger name; Paper puts the plugin's name in front).
COMPANION_RE = re.compile(
    rf"^(?:\[CommandBlockCompanion\] )?Companion check: (?P<name>{PLAYER}) "
    r"(?P<result>passed|failed), modpack (?P<version>[\w.+?-]{1,32})$"
)
# The Companion mod's quest lines (companion/PROTOCOL.md). Only the server
# itself can log them: a chat line starts "<Name>", /say "[Name]", /me "* Name".
COMPANION_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
COMPANION_EVENTS_RE = re.compile(r"^(?:\[CommandBlockCompanion\] )?Companion events: on$")
COMPANION_KILL_RE = re.compile(
    rf"^(?:\[CommandBlockCompanion\] )?Companion event: kill (?P<uuid>{COMPANION_ID}) "
    r"(?P<entity>[a-z0-9_.-]+:[a-z0-9_./-]+) (?P<name>[^\x00-\x1f]{1,64})$"
)
COMPANION_NPC_RE = re.compile(
    rf"^(?:\[CommandBlockCompanion\] )?Companion event: npc (?P<uuid>{COMPANION_ID}) "
    r"(?P<name>[^\x00-\x1f]{1,64})$"
)
COMPANION_STRUCTURE_RE = re.compile(
    rf"^(?:\[CommandBlockCompanion\] )?Companion event: structure (?P<uuid>{COMPANION_ID}) "
    r"(?P<structure>[a-z0-9_.-]+:[a-z0-9_./-]+) (?P<x>-?\d{1,9}) (?P<z>-?\d{1,9})$"
)
COMPANION_QUESTS_RE = re.compile(
    rf"^(?:\[CommandBlockCompanion\] )?Companion quests: (?P<uuid>{COMPANION_ID})"
    r"(?: (?P<words>[^\x00-\x1f]{1,100}))?$"
)
UUID_RE = re.compile(rf"^UUID of player (?P<name>{PLAYER}) is (?P<uuid>[0-9a-fA-F-]{{32,36}})")
STOPPING_RE = re.compile(r"^(Stopping the server|Stopping server|Saving worlds|Server closed)")
PORT_RE = re.compile(r"Starting Minecraft server on (?P<host>[^:\s]*):(?P<port>\d+)")
MODS_LOADED_RE = re.compile(r"Loading (?P<count>\d+) mods:")
# Forge and NeoForge: "Found 23 mod files" / Paper: "Loaded 4 plugins"
CONTENT_COUNT_RES = (
    re.compile(r"Found (?P<count>\d+) mod file"),
    re.compile(r"Loading (?P<count>\d+) plugin"),
    re.compile(r"Loaded (?P<count>\d+) plugin"),
)
# Paper's "tps" answer: "TPS from last 1m, 5m, 15m: 20.0, 20.0, 20.0"
EULA_RE = re.compile(r"You need to agree to the EULA in order to run the server", re.IGNORECASE)
PLAYER_LIST_RE = re.compile(
    r"^There are (?P<online>\d+) of a max of (?P<max>\d+) players online:\s*(?P<names>.*)"
)

# Bedrock Dedicated Server's own lines, as it prints them (see
# tests/fixtures/bedrock_console.txt). Each is matched against the whole
# message, so nothing a player does can produce one: Bedrock's console
# doesn't print chat at all.
BEDROCK_VERSION_RE = re.compile(r"^Version:? (?P<ver>\d+(?:\.\d+){1,3})$")
BEDROCK_STARTED_RE = re.compile(r"^Server started\.$")
# A gamertag can hold spaces but never a comma.
BEDROCK_PLAYER = r"[^,\x00-\x1f]{1,32}"
BEDROCK_JOIN_RE = re.compile(
    rf"^Player connected: (?P<name>{BEDROCK_PLAYER}), xuid: (?P<xuid>\d*)(?:, pfid: \S*)?$"
)
BEDROCK_LEAVE_RE = re.compile(
    rf"^Player disconnected: (?P<name>{BEDROCK_PLAYER}), xuid: (?P<xuid>\d*)(?:, pfid: \S*)?$"
)
BEDROCK_PORT_RE = re.compile(r"^IPv4 supported, port: (?P<port>\d+)")
BEDROCK_LIST_RE = re.compile(r"^There are (?P<online>\d+)/(?P<max>\d+) players online:$")
BEDROCK_STOPPING_RE = re.compile(r"^(Server stop requested\.|Stopping server\.\.\.)$")

# TPS/MSPT answers differ per mod/server. We support the common shapes and
# report "unknown" instead of inventing a number when nothing answers.
TPS_PATTERNS = [
    re.compile(r"TPS:\s*(?P<tps>[0-9.]+)\s*MSPT:\s*(?P<mspt>[0-9.]+)", re.IGNORECASE),  # Carpet
    re.compile(r"TPS from last[^:]*:\s*\*?(?P<tps>[0-9.]+)", re.IGNORECASE),  # spark
    re.compile(r"\bTPS[:=]\s*\*?(?P<tps>[0-9.]+)", re.IGNORECASE),  # generic
]
# Vanilla `tick query` (1.20.3+) prints the *target* rate, which is a setting,
# not a measurement. It is captured separately and never reported as TPS; the
# measured value comes from "Average time per tick".
TARGET_TPS_RE = re.compile(r"Target tick rate:\s*(?P<target>[0-9.]+) per second", re.IGNORECASE)
UNKNOWN_COMMAND_RE = re.compile(r"Unknown or incomplete command|Unknown command", re.IGNORECASE)

MSPT_PATTERNS = [
    re.compile(r"Average time per tick:\s*(?P<mspt>[0-9.]+)\s*ms", re.IGNORECASE),
    re.compile(r"(?:MSPT|mean tick time)[^0-9]{0,12}(?P<mspt>[0-9.]+)", re.IGNORECASE),
]


@dataclass
class ConsoleLine:
    seq: int
    ts: float
    raw: str
    level: str = "INFO"
    thread: str = ""
    message: str = ""
    source: str = "stdout"  # stdout | agent | command

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "raw": self.raw,
            "level": self.level,
            "thread": self.thread,
            "message": self.message,
            "source": self.source,
        }


def parse_line(raw: str, seq: int, source: str = "stdout") -> ConsoleLine:
    raw = raw.rstrip("\r\n")
    plain = ANSI_RE.sub("", raw) if "\x1b" in raw else raw
    m = LINE_RE.match(plain) or BUKKIT_LINE_RE.match(plain) or BEDROCK_LINE_RE.match(plain)
    if m:
        level = m.group("level").upper()
        if level not in {"INFO", "WARN", "ERROR", "DEBUG", "FATAL", "TRACE"}:
            level = "INFO"
        return ConsoleLine(
            seq=seq,
            ts=time.time(),
            raw=raw,
            level=level,
            thread=m.groupdict().get("thread") or "",
            message=m.group("msg") or "",
            source=source,
        )
    upper = raw.upper()
    level = "INFO"
    if raw.startswith("\tat ") or "EXCEPTION" in upper or "ERROR" in upper or "CAUSED BY" in upper:
        level = "ERROR"
    elif "WARN" in upper:
        level = "WARN"
    return ConsoleLine(seq=seq, ts=time.time(), raw=raw, level=level, message=plain, source=source)


class ConsoleBuffer:
    def __init__(self, maxlen: int = 2000):
        self._lines: deque[ConsoleLine] = deque(maxlen=maxlen)
        self._seq = 0

    @property
    def maxlen(self) -> int:
        return self._lines.maxlen or 0

    def append(self, raw: str, source: str = "stdout") -> ConsoleLine:
        self._seq += 1
        line = parse_line(raw, self._seq, source)
        self._lines.append(line)
        return line

    def tail(self, count: int = 100) -> list[ConsoleLine]:
        count = max(1, min(int(count), self.maxlen or 2000))
        return list(self._lines)[-count:]

    def since(self, seq: int, limit: int = 500) -> list[ConsoleLine]:
        return [ln for ln in self._lines if ln.seq > seq][-limit:]

    def search(self, needle: str, limit: int = 200, level: str | None = None) -> list[ConsoleLine]:
        needle_l = needle.lower()
        found = [
            ln
            for ln in self._lines
            if needle_l in ln.raw.lower() and (level is None or ln.level == level.upper())
        ]
        return found[-limit:]

    def by_level(self, level: str, limit: int = 100) -> list[ConsoleLine]:
        return [ln for ln in self._lines if ln.level == level.upper()][-limit:]

    def all_raw(self) -> list[str]:
        return [ln.raw for ln in self._lines]

    def clear(self) -> None:
        self._lines.clear()

    def __len__(self) -> int:
        return len(self._lines)


@dataclass
class ParsedSignals:
    """Facts extracted from a single console line."""

    done_seconds: float | None = None
    mc_version: str | None = None
    loader_version: str | None = None
    # The loader's own name as the console printed it ("Fabric Loader",
    # "Paper"), so a server whose type was set wrong can be spotted.
    loader_name: str | None = None
    port: int | None = None
    eula_required: bool = False
    player_joined: str | None = None
    player_left: str | None = None
    player_uuid: tuple[str, str] | None = None
    player_list: tuple[int, int, list[str]] | None = None
    # (name, the whole line) for a death or an advancement.
    player_died: tuple[str, str] | None = None
    advancement: tuple[str, str] | None = None
    named_death: str | None = None  # a named mob's death message
    stopping: bool = False
    tps: float | None = None
    mspt: float | None = None
    mod_count: int | None = None
    target_tps: float | None = None
    unknown_command: bool = False
    # Bedrock: "Server started." (no time given; the supervisor measures it)
    # and the header of a "list" answer, whose names come on the next line.
    started: bool = False
    list_header: tuple[int, int] | None = None
    # (name, passed, the modpack version they have or None): the Companion's check.
    companion_check: tuple[str, bool, str | None] | None = None
    # The Companion's quest lines: it's reporting events, a kill
    # (player id, mob type, mob name), an NPC talked to (player id, NPC name),
    # a structure walked into (player id, structure id, where it starts: x, z)
    # and /quests (player id, what followed).
    companion_events: bool = False
    companion_kill: tuple[str, str, str] | None = None
    companion_npc: tuple[str, str] | None = None
    companion_structure: tuple[str, str, int, int] | None = None
    companion_quests: tuple[str, str] | None = None
    extras: dict = field(default_factory=dict)


def bedrock_signals(line: ConsoleLine) -> ParsedSignals:
    """What one Bedrock Dedicated Server line says."""
    sig = ParsedSignals()
    if line.source != "stdout":
        return sig
    said = (line.message or line.raw).strip()
    if m := BEDROCK_VERSION_RE.match(said):
        sig.mc_version = m.group("ver")
    elif BEDROCK_STARTED_RE.match(said):
        sig.started = True
    elif m := BEDROCK_JOIN_RE.match(said):
        sig.player_joined = m.group("name")
        if m.group("xuid"):
            sig.player_uuid = (m.group("name"), m.group("xuid"))
    elif m := BEDROCK_LEAVE_RE.match(said):
        sig.player_left = m.group("name")
    elif m := BEDROCK_PORT_RE.match(said):
        sig.port = int(m.group("port"))
    elif m := BEDROCK_LIST_RE.match(said):
        sig.list_header = (int(m.group("online")), int(m.group("max")))
    elif BEDROCK_STOPPING_RE.match(said):
        sig.stopping = True
    return sig


def _loader_signals(sig: ParsedSignals, text: str) -> None:
    for pattern in LOADER_PATTERNS:
        if m := pattern.search(text):
            groups = m.groupdict()
            sig.mc_version = sig.mc_version or groups.get("mc")
            sig.loader_version = groups.get("loader")
            name = (groups.get("name") or "").lower()
            sig.loader_name = LOADER_NAMES.get(name, groups.get("name"))
            break


def _player_signals(sig: ParsedSignals, said: str) -> bool:
    """Who is on: the answer to "list", a join, a leave. False: none of these."""
    if m := PLAYER_LIST_RE.match(said):
        names = [n.strip() for n in m.group("names").split(",") if n.strip()]
        sig.player_list = (int(m.group("online")), int(m.group("max")), names)
    elif m := JOIN_RE.match(said):
        sig.player_joined = m.group("name")
    elif m := LEAVE_RE.match(said):
        sig.player_left = m.group("name")
    else:
        return False
    return True


def _game_signals(sig: ParsedSignals, said: str) -> None:
    """What happened in the game, only from lines the server itself printed."""
    if m := ADVANCEMENT_RE.match(said):
        sig.advancement = (m.group("name"), said)
    elif m := DEATH_RE.match(said):
        sig.player_died = (m.group("name"), said)
    elif m := NAMED_DEATH_RE.match(said):
        sig.named_death = m.group("said")
    elif m := COMPANION_KILL_RE.match(said):
        sig.companion_kill = (m.group("uuid"), m.group("entity"), m.group("name"))
    elif m := COMPANION_NPC_RE.match(said):
        sig.companion_npc = (m.group("uuid"), m.group("name"))
    elif m := COMPANION_STRUCTURE_RE.match(said):
        sig.companion_structure = (
            m.group("uuid"),
            m.group("structure"),
            int(m.group("x")),
            int(m.group("z")),
        )
    elif m := COMPANION_QUESTS_RE.match(said):
        sig.companion_quests = (m.group("uuid"), m.group("words") or "")
    elif COMPANION_EVENTS_RE.match(said):
        sig.companion_events = True


def _speed_signals(sig: ParsedSignals, text: str) -> None:
    """How fast the world runs: TPS and MSPT."""
    for pattern in TPS_PATTERNS:
        if m := pattern.search(text):
            try:
                sig.tps = float(m.group("tps"))
            except (TypeError, ValueError):
                pass
            groups = m.groupdict()
            if groups.get("mspt"):
                sig.mspt = float(groups["mspt"])
            break
    if sig.mspt is None:
        for pattern in MSPT_PATTERNS:
            if m := pattern.search(text):
                try:
                    sig.mspt = float(m.group("mspt"))
                except (TypeError, ValueError):
                    pass
                break


def extract_signals(line: ConsoleLine, dialect: str = "java") -> ParsedSignals:
    if dialect == "bedrock":
        return bedrock_signals(line)
    sig = ParsedSignals()
    text = line.message or line.raw

    if m := DONE_RE.search(text):
        sig.done_seconds = float(m.group("secs"))
    if m := MC_VERSION_RE.search(text):
        sig.mc_version = m.group("ver")
    _loader_signals(sig, text)
    if EULA_RE.search(text):
        sig.eula_required = True
    if m := PORT_RE.search(text):
        sig.port = int(m.group("port"))
    said = text.strip()
    if m := COMPANION_RE.match(said):
        version = m.group("version")
        sig.companion_check = (
            m.group("name"),
            m.group("result") == "passed",
            None if version == "-" else version,
        )
    if m := UUID_RE.match(said):
        sig.player_uuid = (m.group("name"), m.group("uuid"))
    from_server = line.source == "stdout"
    if not _player_signals(sig, said) and from_server:
        _game_signals(sig, said)
    if from_server and STOPPING_RE.match(said):
        sig.stopping = True
    if m := MODS_LOADED_RE.search(text):
        sig.mod_count = int(m.group("count"))
    else:
        for pattern in CONTENT_COUNT_RES:
            if m := pattern.search(text):
                sig.mod_count = int(m.group("count"))
                break

    if m := TARGET_TPS_RE.search(text):
        sig.target_tps = float(m.group("target"))
    if UNKNOWN_COMMAND_RE.search(text):
        sig.unknown_command = True

    _speed_signals(sig, text)
    return sig
