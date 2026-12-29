"""Diagnose server when the server didn't start: a leftover copy of it, a
game port another program holds, and the Java it needs
(agent/diagnosefix.py)."""

# ruff: noqa: F811
# (pytest fixtures from tests/test_diagnose.py: "core" is used by name)
from __future__ import annotations

import re
import socket
import subprocess
import sys

import psutil
import pytest

from agent import diagnose, diagnosefix, firewall, knownproblems
from installer import java_setup
from installer.java_setup import JavaFound

from .test_diagnose import core  # noqa: F401


def didnt_start(ctx) -> dict:
    out = diagnose.Run(ctx, "admin")
    out.line(diagnose.SERVER_GROUP, "Start the server", False, "It didn't finish starting.")
    return out.result


@pytest.fixture
def sleeper(core):
    """A stand-in for a leftover server: a program running in the server's
    folder that the agent didn't start."""
    folder = core.get_server("survival").config.server_dir
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=folder)
    try:
        yield proc
    finally:
        proc.kill()
        proc.wait()


async def test_a_leftover_copy_is_offered_as_risky_and_stopped(core, sleeper, monkeypatch):
    name = psutil.Process(sleeper.pid).name().lower()
    monkeypatch.setattr(diagnosefix, "JAVA_NAMES", {name})
    ctx = core.get_server("survival")
    fixes = {fix.key: fix for fix in diagnosefix.find(ctx, didnt_start(ctx))}
    fix = fixes["leftover"]
    assert fix.safe is False
    assert f"process {sleeper.pid}" in fix.why
    assert "hadn't saved" in fix.why

    await fix.do()
    assert sleeper.wait(timeout=10) is not None


async def test_a_program_in_another_folder_is_no_leftover(core, sleeper, monkeypatch):
    name = psutil.Process(sleeper.pid).name().lower()
    monkeypatch.setattr(diagnosefix, "JAVA_NAMES", {name})
    other = core.get_server("creative")
    assert diagnosefix.leftovers(other) == []
    # And nothing is offered while the server started fine.
    ctx = core.get_server("survival")
    assert "leftover" not in {f.key for f in diagnosefix.find(ctx, diagnose.Run(ctx, "a").result)}


def test_the_port_and_world_lock_lines_are_known_problems():
    said = {
        "port-in-use": [
            "[Server thread/WARN]: **** FAILED TO BIND TO PORT!",
            "java.net.BindException: Address already in use: bind",
            "[ERROR] Network port occupied, can't start server.",
        ],
        "world-locked": [
            "net.minecraft.util.DirectoryLock$LockException: ./world/session.lock: "
            "already locked (possibly by other Minecraft instance?)",
        ],
    }
    problems = {p.id: p for p in knownproblems.problems()}
    for id, lines in said.items():
        assert problems[id].change == "leftover"
        assert all(problems[id].pattern.search(line) for line in lines)


async def test_a_port_another_program_holds_gets_a_do_it_yourself_line(core):
    ctx = core.get_server("survival")
    holder = socket.socket()
    holder.bind(("0.0.0.0", 0))
    holder.listen()
    port = holder.getsockname()[1]
    path = ctx.config.server_dir / "server.properties"
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"server-port=\d+", f"server-port={port}", text), encoding="utf-8")
    try:
        result = didnt_start(ctx)
        diagnosefix.offer(ctx, result)
    finally:
        holder.close()
    assert len(result["steps"]) == 1
    assert result["steps"][0].startswith(f"Port {port} (TCP) is in use by ")
    assert "Game settings" in result["steps"][0]


async def test_a_free_port_gets_no_line(core):
    ctx = core.get_server("survival")
    result = didnt_start(ctx)
    diagnosefix.offer(ctx, result)
    assert result["steps"] == []


def needs_java(ctx, monkeypatch, required: int) -> None:
    """The server set to an old Java, so it won't start."""
    ctx.config.set("server.raw_command", [])
    ctx.config.set("server.java", "/old/java")
    monkeypatch.setattr(
        ctx.server.launch,
        "java_compatibility",
        lambda: {"verdict": "incompatible", "required": required, "detail": "too old"},
    )


async def test_the_closest_java_on_this_pc_is_offered_as_safe(core, monkeypatch, tmp_path):
    ctx = core.get_server("survival")
    needs_java(ctx, monkeypatch, 21)
    found = [JavaFound(f"/jdk/{m}/java", m, str(m)) for m in (25, 21, 17)]
    monkeypatch.setattr(java_setup, "find_java", lambda paths=None: found)
    monkeypatch.setattr(ctx.config, "save", lambda: None)
    fix = next(f for f in diagnosefix.find(ctx, didnt_start(ctx)) if f.key == "java")
    assert (fix.title, fix.safe) == ("Use Java 21 that's already on this PC", True)

    ctx.server.java_info = object()
    await fix.do()
    assert ctx.config.server.java == "/jdk/21/java"
    assert ctx.server.java_info is None  # checked again on the next start
    assert fix.undo is not None
    await fix.undo()
    assert ctx.config.server.java == "/old/java"


async def test_no_right_java_installs_temurin_after_windows_asks(core, monkeypatch, tmp_path):
    ctx = core.get_server("survival")
    needs_java(ctx, monkeypatch, 21)
    monkeypatch.setattr(java_setup, "find_java", lambda paths=None: [])
    monkeypatch.setattr(firewall, "IS_WINDOWS", True)
    monkeypatch.setattr(ctx.config, "save", lambda: None)
    msi = tmp_path / "temurin.msi"
    msi.write_bytes(b"msi")
    ran: list[list[str]] = []
    monkeypatch.setattr(
        java_setup, "download_temurin", lambda major, folder: {"path": str(msi), "major": major}
    )

    def elevated(program, arguments, wait_ms):
        ran.append([program, *arguments])
        return 0

    monkeypatch.setattr(diagnosefix, "run_elevated", elevated)
    monkeypatch.setattr(
        java_setup, "installed_java", lambda major: JavaFound(f"/temurin/{major}/java", major, "")
    )
    fix = next(f for f in diagnosefix.find(ctx, didnt_start(ctx)) if f.key == "java")
    assert (fix.title, fix.safe) == ("Install Java 21 (Eclipse Temurin) and use it", False)

    await fix.do()
    assert ran[0][:3] == ["msiexec.exe", "/i", str(msi)]
    assert not msi.exists()  # the installer isn't kept
    assert ctx.config.server.java == "/temurin/21/java"


async def test_no_at_the_windows_prompt_changes_nothing(core, monkeypatch, tmp_path):
    ctx = core.get_server("survival")
    needs_java(ctx, monkeypatch, 21)
    monkeypatch.setattr(java_setup, "find_java", lambda paths=None: [])
    monkeypatch.setattr(firewall, "IS_WINDOWS", True)
    msi = tmp_path / "temurin.msi"
    msi.write_bytes(b"msi")
    monkeypatch.setattr(java_setup, "download_temurin", lambda major, folder: {"path": str(msi)})
    monkeypatch.setattr(diagnosefix, "run_elevated", lambda *a: None)
    fix = next(f for f in diagnosefix.find(ctx, didnt_start(ctx)) if f.key == "java")
    with pytest.raises(RuntimeError, match="No at the prompt"):
        await fix.do()
    assert ctx.config.server.java == "/old/java"
    assert not msi.exists()


async def test_the_java_the_game_asked_for_in_the_console(core, monkeypatch):
    ctx = core.get_server("survival")
    ctx.config.set("server.raw_command", [])
    ctx.config.set("server.java", sys.executable)  # there, so not "missing"
    monkeypatch.setattr(ctx.server.launch, "java_compatibility", lambda: None)
    result = didnt_start(ctx)
    ctx.server.console.append(
        "Error: LinkageError occurred while loading main class net.minecraft.server.Main "
        "java.lang.UnsupportedClassVersionError: has been compiled by a more recent version "
        "of the Java Runtime (class file version 69.0), this version of the Java Runtime "
        "only recognizes class file versions up to 61.0"
    )
    assert diagnosefix.java_needed(ctx, result) == 25


async def test_java_isnt_offered_when_it_isnt_the_problem(core, monkeypatch):
    ctx = core.get_server("survival")  # the fake server runs without Java
    monkeypatch.setattr(java_setup, "find_java", lambda paths=None: pytest.fail("ran Java"))
    assert "java" not in {f.key for f in diagnosefix.find(ctx, didnt_start(ctx))}


async def test_java_still_installing_when_the_wait_ends(core, monkeypatch, tmp_path):
    ctx = core.get_server("survival")
    needs_java(ctx, monkeypatch, 21)
    monkeypatch.setattr(java_setup, "find_java", lambda paths=None: [])
    monkeypatch.setattr(firewall, "IS_WINDOWS", True)
    msi = tmp_path / "temurin.msi"
    msi.write_bytes(b"msi")
    monkeypatch.setattr(java_setup, "download_temurin", lambda major, folder: {"path": str(msi)})
    monkeypatch.setattr(diagnosefix, "run_elevated", lambda *a: diagnosefix.STILL_ACTIVE)
    fix = next(f for f in diagnosefix.find(ctx, didnt_start(ctx)) if f.key == "java")
    with pytest.raises(RuntimeError, match="still installing"):
        await fix.do()
    assert ctx.config.server.java == "/old/java"
