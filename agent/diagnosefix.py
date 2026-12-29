"""The changes Diagnose server offers after a run, and putting back the ones
that didn't help.

After the joins, ``find()`` reads what went wrong (the run's lines, the
server's console and its newest crash) and lists the changes that may fix
it, each Safe or Risky, with what and why. The owner picks Apply all, Apply
safe or Deny all. The picked changes are made together through the
safe-change routine (one backup, one "Undo Diagnose changes"), then the
joins run again. A change whose problem is still there after that didn't
help, so it is put back. ``find()`` then looks again: a round that finds
nothing new ends it.

Most problems are found through the known problems list
(agent/knownproblems.py): a pattern in a join's line, the console or the
newest crash, and the change it points at. A change is only offered for a
problem this run saw (house rule 1), and a
change already tried in this run is never offered again. Nothing here
deletes a world, a mod or a backup.

The ways in (agent/waysin.py) add Tailscale back on and the firewall rule;
the join with all mods (agent/fullmods.py) adds another version of the mod
the game won't start with, or turning it off.

When the server didn't start, two more: stopping a leftover copy of it
(still running in its folder, holding the port and the world), and the Java
it needs (one already on this PC, or Eclipse Temurin installed). A port held
by some other program only gets a "Do it yourself" line.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psutil

from installer import java_setup

from . import diagnose, firewall, fullmods, knownproblems, memory, tailscale, waysin
from .knownproblems import Problem
from .minecraft.java import required_java
from .minecraft.playeractions import REASON_RE, read_list
from .minecraft.state import ServerState
from .ports import is_free
from .safechange import SafeChange, SafeChangeError, run_safe_change
from .servertypes.create import EULA_URL, write_eula
from .winproc import run_elevated

if TYPE_CHECKING:
    from .core import ServerContext
    from .jobs import JobHandle

TITLE = "Diagnose changes"


@dataclass
class Fix:
    """One change Diagnose can offer. ``group`` names the result lines that
    show whether it helped."""

    key: str
    title: str
    why: str
    safe: bool
    group: str
    do: Callable[[], Awaitable[Any]]
    # Puts it back when it didn't help. None: nothing to put back (a restart).
    undo: Callable[[], Awaitable[Any]] | None = None
    # Files in the server's folder it changes, backed up before.
    files: tuple[str, ...] = ()

    def view(self) -> dict[str, Any]:
        return {"key": self.key, "title": self.title, "why": self.why, "safe": self.safe}


def find(ctx: ServerContext, result: dict[str, Any]) -> list[Fix]:
    """The changes for what this run saw go wrong, safe ones first."""
    found: dict[str, Fix] = {}
    failed = [line for line in result["lines"] if line["ok"] is False]
    if any(line["group"] == diagnose.SERVER_GROUP for line in failed):
        if ctx.server.eula_required or ctx.server.launch.eula_not_accepted():
            found["eula"] = _eula(ctx)
        for fix in (_leftover(ctx), _java(ctx, result)):
            if fix:
                found[fix.key] = fix
    for _problem, fix in known(ctx, result):
        if fix and fix.key not in found:
            found[fix.key] = fix
    for line in failed:
        if line["group"] == waysin.TAILSCALE and line["detail"] == waysin.SWITCHED_OFF:
            found["tailscale"] = _tailscale()
    found.update(_firewall(ctx, result["lines"], result["tried"]))
    for line in fullmods.broken_lines(result):
        fix = _mod(ctx, line, result["by"])
        if fix:
            found[fix.key] = fix
    return sorted(found.values(), key=lambda fix: not fix.safe)


def known(ctx: ServerContext, result: dict[str, Any]) -> list[tuple[Problem, Fix | None]]:
    """The known problems this run saw (agent/knownproblems.py), each with
    the change it points at when that change can be made here."""
    joins = {join.group: join for join in diagnose.joins(ctx)}
    found: list[tuple[Problem, Fix | None]] = []
    for problem, line in knownproblems.matches(ctx, result, set(joins)):
        fix = None
        group = line["group"] if line else diagnose.SERVER_GROUP
        join = joins.get(group)
        name = diagnose.player_name(ctx, join) if join and join.microsoft else None
        if problem.change == "restart" and ctx.server.state == ServerState.ONLINE:
            if line is None or line["what"] == diagnose.STEP_WORDS["connect"]:
                fix = _restart(ctx, group)
        elif problem.change == "eula" and (
            ctx.server.eula_required or ctx.server.launch.eula_not_accepted()
        ):
            fix = _eula(ctx)
        elif problem.change == "memory":
            fix = _more_memory(ctx, result["started_at"])
        elif problem.change == "whitelist" and name:
            fix = _whitelist(ctx, name, group)
        elif (
            problem.change == "unban"
            and name
            and ctx.config.server_type.dialect == "java"
            and not any(f and f.key == f"whitelist {name}" for _p, f in found)
        ):
            fix = _unban(ctx, name, group)
        elif problem.change == "leftover":
            fix = _leftover(ctx)
        found.append((problem, fix))
    return found


# ------------------------------------------------------------- the changes
def _restart(ctx: ServerContext, group: str) -> Fix:
    async def do() -> None:
        await ctx.server.restart(actor=f"Diagnose server ({TITLE})")

    return Fix(
        "restart",
        "Restart the server",
        "It says Online, but nothing answers on its game port from this PC. "
        "A restart often gets it answering again.",
        True,
        group,
        do,
    )


def _more_memory(ctx: ServerContext, since: float) -> Fix | None:
    """1 GB more, only when the start just ran out of memory and the PC has
    room for it next to the other running servers."""
    newest = ctx.crashes.list_crashes(1)
    if not newest or newest[0]["ts"] < since:
        return None
    crash = newest[0]
    if crash["category"] != "OutOfMemoryError" or crash["confidence"] not in (
        "confirmed",
        "likely",
    ):
        return None
    limit = memory.memory_limit_mb(ctx.config.server.jvm_args)
    total = memory.total_ram_mb()
    if not ctx.config.server_type.takes_memory_limit or not limit or not total:
        return None  # no limit set or the PC's memory unknown: nothing to add to
    together, _rows = memory.together_mb(ctx)
    more = limit + 1024
    if together - limit + more > total:
        return None
    before = list(ctx.config.server.jvm_args)

    async def put(args: list[str]) -> None:
        old = list(ctx.config.server.jvm_args)
        ctx.config.set("server.jvm_args", args)
        try:
            ctx.config.save()
        except OSError:
            ctx.config.set("server.jvm_args", old)
            raise

    return Fix(
        "memory",
        f"Give the server more memory ({limit / 1024:g} GB to {more / 1024:g} GB)",
        "It ran out of memory while starting. This PC has room for 1 GB more. "
        "Memory is a setting: Undo doesn't change it back, the memory slider in "
        "Game settings does.",
        True,
        diagnose.SERVER_GROUP,
        lambda: put(memory.with_limit(before, more)),
        lambda: put(before),
    )


def _tailscale() -> Fix:
    async def switch(on: bool) -> None:
        await asyncio.to_thread(tailscale.switch, on)

    return Fix(
        "tailscale",
        "Turn Tailscale back on",
        waysin.SWITCHED_OFF,
        True,
        waysin.TAILSCALE,
        lambda: switch(True),
        lambda: switch(False),
    )


def _firewall(ctx: ServerContext, lines: list[dict[str, Any]], tried: list[str]) -> dict[str, Fix]:
    """Let a port through Windows Firewall, when it answers on this PC but
    not from outside (the other PC or the internet; playit comes in through
    its own program, so not playit). A rule of ours that is there already
    isn't offered, unless this run made it (then it's being checked)."""
    here = {(x["protocol"], x["port"]) for x in lines if x.get("outside") is False and x["ok"]}
    found: dict[str, Fix] = {}
    if not firewall.IS_WINDOWS:
        return found
    for line in lines:
        where = (line.get("protocol"), line.get("port"))
        if (
            not line.get("outside")
            or line["ok"] is not False
            or line["detail"] != waysin.NO_ANSWER
            or line["group"] == waysin.PLAYIT
            or where not in here
        ):
            continue
        port = int(line["port"])
        if where[0] != "raknet":
            protocols = ["tcp"]
        elif ctx.config.server_type.edition == "bedrock":
            # Bedrock 1.26.50+ (NetherNet) joins over TCP, then plays over UDP
            # on the same number (agent/ports.py set_udp_ports); older ones UDP only.
            protocols = ["tcp", "udp"]
        else:
            protocols = ["udp"]  # Geyser
        for protocol in protocols:
            key = f"firewall {protocol} {port}"
            if key in found:
                continue
            name = firewall.rule_name(ctx.server_id, protocol, port)
            if key not in tried and firewall.has_rule(name):
                continue
            found[key] = _rule(key, name, protocol, port, line["group"])
    return found


def _rule(key: str, name: str, protocol: str, port: int, group: str) -> Fix:
    async def do() -> None:
        await asyncio.to_thread(firewall.add, name, protocol, port)

    async def undo() -> None:
        await asyncio.to_thread(firewall.remove, name)

    return Fix(
        key,
        f"Let port {port} ({protocol.upper()}) through Windows Firewall",
        "The server answers on this PC but not from outside it, so the Windows Firewall "
        "may be blocking it. Windows asks for permission first. Undo doesn't take the "
        "rule away; Diagnose does when it didn't help.",
        False,
        group,
        do,
        undo,
    )


def _mod(ctx: ServerContext, line: dict[str, Any], by: str) -> Fix | None:
    """The other version the game started with (safe), or turning the mod
    off (risky). Both need the server stopped; it is started again after."""
    from .mods.jarinfo import DISABLED_SUFFIX

    try:
        mod = ctx.mods.find(line["broken"])
    except Exception:
        return None  # changed by hand since: nothing to offer
    name = line.get("name") or mod.mod_id
    user = f"Diagnose server ({by})"
    if line.get("version_id"):
        kept: dict[str, Any] = {}

        async def update() -> None:
            done = await ctx.mods.updates.update(mod.filename, user, line["version_id"])
            kept.update(done)

        async def back() -> None:
            await ctx.mods.updates.rollback(mod.mod_id, kept["rollback_archive"], user)

        return Fix(
            f"mod {mod.mod_id}",
            f"Change {name} to version {line['version']}",
            f"The game won't start with {name} {mod.version}, but it does with "
            f"{line['version']}. Players need the same version.",
            True,
            fullmods.GROUP,
            lambda: _stopped(ctx, update),
            lambda: _stopped(ctx, back),
            ("mods",),
        )

    async def turn(on: bool) -> None:
        filename = mod.filename if not on else mod.filename + DISABLED_SUFFIX
        await ctx.mods.set_enabled(filename, on, user)

    return Fix(
        f"mod {mod.mod_id}",
        f"Turn off {name}",
        f"The game won't start with {name}, and no other version of it helped. "
        "Turning it off takes it out of the game for everyone; it isn't deleted.",
        False,
        fullmods.GROUP,
        lambda: _stopped(ctx, lambda: turn(False)),
        lambda: _stopped(ctx, lambda: turn(True)),
        ("mods",),
    )


async def _stopped(ctx: ServerContext, change: Callable[[], Awaitable[Any]]) -> None:
    """Mods change only while the server is stopped; it starts again after."""
    running = ctx.server.running
    if running:
        await ctx.server.stop(actor=f"Diagnose server ({TITLE})")
    try:
        await change()
    finally:
        if running:
            await ctx.server.start(actor=f"Diagnose server ({TITLE})")


def _eula(ctx: ServerContext) -> Fix:
    folder = ctx.config.server_dir

    async def do() -> None:
        write_eula(folder, True)
        ctx.server.eula_required = False

    async def undo() -> None:
        write_eula(folder, False)

    return Fix(
        "eula",
        "Accept the Minecraft EULA",
        "The server won't start until its owner agrees to Minecraft's rules "
        f"({EULA_URL}). Applying this means you agree to them.",
        False,
        diagnose.SERVER_GROUP,
        do,
        undo,
        ("eula.txt",),
    )


def _whitelist(ctx: ServerContext, name: str, group: str) -> Fix:
    async def do() -> None:
        await ctx.player_actions.send("whitelist_add", name)

    async def undo() -> None:
        await ctx.player_actions.send("whitelist_remove", name)

    return Fix(
        f"whitelist {name}",
        f"Add {name} to the whitelist",
        f"The server turned your account ({name}) away because it isn't on the whitelist.",
        False,
        group,
        do,
        undo,
        ("whitelist.json", "allowlist.json"),
    )


def _unban(ctx: ServerContext, name: str, group: str) -> Fix:
    banned = read_list(ctx.config.server_dir, "banned-players")["players"] or []
    entry: dict[str, Any] = next(
        (p for p in banned if p.get("name", "").lower() == name.lower()), {}
    )
    reason = entry.get("reason") or ""
    reason = reason if REASON_RE.match(reason) else ""

    async def do() -> None:
        await ctx.player_actions.send("pardon", name)

    async def undo() -> None:
        await ctx.player_actions.send("ban", name, reason)

    return Fix(
        f"unban {name}",
        f"Unban {name}",
        f"The server turned your account ({name}) away because it is banned there.",
        False,
        group,
        do,
        undo,
        ("banned-players.json",),
    )


# Program names a leftover Minecraft server runs as. A Bedrock server is
# found by its program being in the server's folder instead.
JAVA_NAMES = {"java", "javaw", "java.exe", "javaw.exe"}
JAVA_FOLDER = "java"  # in the agent's data folder: Temurin's installer while it installs
INSTALL_WAIT_MS = 900_000  # Windows asks first, then Windows Installer runs
STILL_ACTIVE = 259  # the exit code Windows gives while it hasn't finished
CLASS_VERSION = re.compile(r"class file version (\d+)\.\d+")


def leftovers(ctx: ServerContext) -> list[psutil.Process]:
    """Copies of this server still running in its folder though the agent
    doesn't run it (started by hand, or left when the agent was closed).
    Never one of the agent's own servers or the agent itself."""
    if ctx.server.running or not ctx.config.server_dir_configured:
        return []
    try:
        folder = ctx.config.server_dir.resolve()
    except OSError:
        return []
    ours = {os.getpid()}
    for other in ctx.core.servers.values():
        if other.server.running and other.server.pid:
            ours.add(other.server.pid)
            try:
                kids = psutil.Process(other.server.pid).children(recursive=True)
            except psutil.Error:
                kids = []
            ours.update(kid.pid for kid in kids)
    found = []
    for proc in psutil.process_iter(["name", "cwd", "exe"]):
        info = proc.info
        if proc.pid in ours or not info.get("cwd"):
            continue  # another account's process: no folder to compare
        try:
            here = Path(info["cwd"]).resolve() == folder
            exe = Path(info["exe"]).resolve() if info.get("exe") else None
        except OSError:
            continue
        name = (info.get("name") or "").lower()
        if here and (name in JAVA_NAMES or (exe is not None and exe.parent == folder)):
            found.append(proc)
    return found


def _leftover(ctx: ServerContext) -> Fix | None:
    procs = leftovers(ctx)
    if not procs:
        return None
    pids = ", ".join(str(p.pid) for p in procs)

    def stop() -> None:
        for proc in procs:
            try:
                kids = proc.children(recursive=True)
            except psutil.Error:
                kids = []
            for kid in [*kids, proc]:
                try:
                    kid.kill()
                except psutil.NoSuchProcess:
                    pass
        _gone, alive = psutil.wait_procs(procs, timeout=15)
        if alive:
            raise RuntimeError(f"It is still running (process {alive[0].pid}).")

    async def do() -> None:
        await asyncio.to_thread(stop)

    return Fix(
        "leftover",
        "Stop the leftover copy of this server",
        f"Another copy of this server is still running in its folder (process {pids}), "
        "holding its port and its world, so this one can't start. It is stopped "
        "at once: anything it hadn't saved yet is lost.",
        False,
        diagnose.SERVER_GROUP,
        do,
    )


def java_needed(ctx: ServerContext, result: dict[str, Any]) -> int | None:
    """The Java version the server needs, when its Java is the reason it
    didn't start: too old for its Minecraft version, missing, or the game
    said so in the console ("class file version 69.0": Java 25). None when
    Java isn't the problem or the version isn't known."""
    server = ctx.server
    if not ctx.config.server_type.needs_java or ctx.config.server.raw_command:
        return None
    verdict = server.launch.java_compatibility() or {}
    if verdict.get("verdict") == "incompatible":
        return int(verdict["required"])
    java = ctx.config.server.java
    if not (Path(java).is_file() or shutil.which(java)):
        return required_java(server.mc_version)
    for line in server.console.since(result.get("console_seq", 0), limit=2000):
        match = CLASS_VERSION.search(line.raw[: knownproblems.MAX_TEXT])
        if match and int(match.group(1)) > 52:  # 52 is Java 8
            return int(match.group(1)) - 44
    return None


def _java(ctx: ServerContext, result: dict[str, Any]) -> Fix | None:
    """The Java the server needs: the closest one already on this PC (safe),
    else Eclipse Temurin installed (risky, Windows only)."""
    needed = java_needed(ctx, result)
    if needed is None:
        return None
    before = ctx.config.server.java

    async def use(path: str) -> None:
        ctx.config.set("server.java", path)
        try:
            ctx.config.save()
        except OSError:
            ctx.config.set("server.java", before)
            raise
        ctx.server.java_info = None  # checked again on the next start

    here = [
        j
        for j in java_setup.find_java()
        if j.major is not None and j.major >= needed and j.path != before
    ]
    if here:
        best = min(here, key=lambda j: j.major or 0)
        return Fix(
            "java",
            f"Use Java {best.major} that's already on this PC",
            f"The server needs Java {needed} or newer and was set to use another one. "
            f"Java {best.major} is at {best.path}. Undo doesn't change it back; "
            "Diagnose does when it didn't help.",
            True,
            diagnose.SERVER_GROUP,
            lambda: use(best.path),
            lambda: use(before),
        )
    if not firewall.IS_WINDOWS:
        return None
    major = java_setup.temurin_major(needed)
    folder = ctx.core.config.data_dir / JAVA_FOLDER

    async def install() -> None:
        fetched = await asyncio.to_thread(java_setup.download_temurin, major, folder)
        msi = Path(fetched["path"])
        try:
            command = java_setup.install_command(msi, folder / "java-install.log")
            code = await asyncio.to_thread(run_elevated, command[0], command[1:], INSTALL_WAIT_MS)
        finally:
            try:
                msi.unlink(missing_ok=True)
            except OSError:
                pass  # still open in Windows Installer; the next download replaces it
        if code is None:
            raise RuntimeError("Windows didn't let it install Java (No at the prompt?).")
        if code == STILL_ACTIVE:
            raise RuntimeError("Java is still installing. Run Diagnose again when it's done.")
        if code not in (0, 3010):  # 3010: installed, a restart finishes it
            raise RuntimeError(f"Java didn't install (Windows Installer code {code}).")
        found = await asyncio.to_thread(java_setup.installed_java, major)
        if found is None:
            raise RuntimeError(f"Java {major} was installed but doesn't run.")
        await use(found.path)

    return Fix(
        "java",
        f"Install Java {major} (Eclipse Temurin) and use it",
        f"The server needs Java {needed} or newer, and there isn't one on this PC. "
        "Diagnose downloads Eclipse Temurin from Adoptium, checks it against the "
        "checksum Adoptium publishes, and installs it. Windows asks for permission "
        "first. When it didn't help the server goes back to its old Java; Java "
        "stays installed.",
        False,
        diagnose.SERVER_GROUP,
        install,
        lambda: use(before),
    )


def _port_step(ctx: ServerContext, result: dict[str, Any]) -> str | None:
    """A "Do it yourself" line for a game port another program holds, when
    the server didn't start. Our own servers' ports are checked before a
    start already, and a leftover copy of this one has its own change."""
    if ctx.server.running or not any(
        line["group"] == diagnose.SERVER_GROUP and line["ok"] is False for line in result["lines"]
    ):
        return None
    game = ctx.core.ports.port_of(ctx)
    protocol = "tcp" if game.protocol == "tcp" else "udp"
    if is_free(game.port, protocol) or leftovers(ctx):
        return None
    ours = {c.server.pid for c in ctx.core.servers.values() if c.server.running}
    holder = None
    try:
        for conn in psutil.net_connections(protocol):
            if conn.laddr and conn.laddr.port == game.port and conn.pid:
                if protocol == "udp" or conn.status == psutil.CONN_LISTEN:
                    holder = conn.pid
                    break
    except psutil.Error:
        pass
    if holder in ours:
        return None
    what = "another program"
    if holder:
        try:
            what = f"{psutil.Process(holder).name()} (process {holder})"
        except psutil.Error:
            pass
    return (
        f"Port {game.port} ({protocol.upper()}) is in use by {what}, so the server "
        "can't start. Close that program, or give this server another port in "
        "Game settings."
    )


# ------------------------------------------------------------- one round
def offer(ctx: ServerContext, result: dict[str, Any]) -> None:
    """Put the changes this run found, minus the ones tried, on the result."""
    result["changes"] = [fix.view() for fix in find(ctx, result) if fix.key not in result["tried"]]
    step = _port_step(ctx, result)
    if step and step not in result["steps"]:
        result["steps"].append(step)
    # What Diagnose recognised, one line each: what it found, the link, and
    # the change offered for it (or none).
    result["known"] = [
        {
            "id": problem.id,
            "say": problem.say,
            "link": problem.link or None,
            "change": fix.title if fix and fix.key not in result["tried"] else None,
        }
        for problem, fix in known(ctx, result)
    ]


def picked(ctx: ServerContext, result: dict[str, Any], pick: str) -> list[Fix]:
    """The offered changes the owner picked ("all" or "safe"), found again
    now so a problem fixed by hand since isn't changed twice."""
    keys = {c["key"] for c in result.get("changes") or [] if pick == "all" or c["safe"]}
    return [fix for fix in find(ctx, result) if fix.key in keys]


def deny(result: dict[str, Any]) -> None:
    for change in result.get("changes") or []:
        result["done"].append(_done(change["title"], change["safe"], "denied", "Not made."))
        result["tried"].append(change["key"])
    result["changes"] = []


async def make(out: diagnose.Run, fixes: list[Fix], job: JobHandle) -> bool:
    """Make the picked changes together, with one backup and one Undo.
    False when they couldn't be made (and nothing was left half done)."""
    ctx = out.ctx
    folder = ctx.config.server_dir
    files = sorted({f for fix in fixes for f in fix.files if (folder / f).exists()})

    async def change(handle: JobHandle | None) -> dict[str, Any]:
        # A restart last: the other changes take effect with it.
        for fix in sorted(fixes, key=lambda fix: fix.key == "restart"):
            if handle:
                handle.step(fix.title)
            await fix.do()
        return {}

    plan = SafeChange(
        title=TITLE,
        change=change,
        stop_server=False,
        take_backup=bool(files),
        backup_name="pre-diagnose",
        backup_includes=files,
        undo_scope=files,
    )
    out.result["tried"].extend(fix.key for fix in fixes)
    try:
        await run_safe_change(ctx.server, ctx.backups, plan, job=job, user=out.result["by"])
    except SafeChangeError as exc:
        for fix in fixes:
            out.result["done"].append(_done(fix.title, fix.safe, "failed", str(exc)))
        return False
    return True


async def review(out: diagnose.Run, fixes: list[Fix]) -> None:
    """After the joins ran again: keep what helped, put back what didn't,
    then offer what's new."""
    ctx = out.ctx
    again = {fix.key for fix in find(ctx, out.result)}
    for fix in fixes:
        lines = [line for line in out.result["lines"] if line["group"] == fix.group]
        if fix.key in again:
            outcome, detail = "put_back", "It didn't help, so it was put back."
            if fix.undo is None:
                outcome, detail = "no_help", "It didn't help."
            else:
                try:
                    await fix.undo()
                except Exception as exc:
                    outcome = "failed"
                    detail = f"It didn't help, and putting it back failed: {exc}"
        elif not any(line["ok"] is not None for line in lines):
            outcome, detail = "kept", "Kept. Not checked again: an earlier step failed."
        else:
            outcome, detail = "kept", "Kept: that problem is gone."
        out.result["done"].append(_done(fix.title, fix.safe, outcome, detail))
    offer(ctx, out.result)


def _done(title: str, safe: bool, outcome: str, detail: str) -> dict[str, Any]:
    return {"title": title, "safe": safe, "outcome": outcome, "detail": detail}
