"""What a server is started with, what stops it from starting, and the alert
when a start takes too long."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..events import Event
from ..safechange import blocked_message, unfinished
from . import cpu
from .state import ServerState

if TYPE_CHECKING:
    from .java import JavaInfo
    from .process import MinecraftServer

# The only programs a Bedrock server is launched as (house rule 2).
log = logging.getLogger("msc.launch")

EXE_NAMES = frozenset({"bedrock_server.exe", "bedrock_server"})


class PreflightResult:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.warnings: list[str] = []

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "problems": self.problems, "warnings": self.warnings}


class Launch:
    """One server's start command and the checks around its start."""

    def __init__(self, server: MinecraftServer) -> None:
        self.server = server
        self.config = server.config

    def detect_java(self) -> JavaInfo:
        """Detect the Java runtime. Source of truth: `java -version` output."""
        from .java import detect_java as _detect

        self.server.java_info = _detect(self.config.server.java)
        self.server.java_version = self.server.java_info.version_string
        return self.server.java_info

    def java_compatibility(self) -> dict[str, Any] | None:
        from .java import check_compatibility

        if not self.server.java_info or not self.config.server_type.needs_java:
            return None
        return check_compatibility(self.server.java_info, self.server.mc_version)

    def eula_not_accepted(self) -> bool:
        """True when this server's eula.txt is there and doesn't say
        eula=true. A missing file is not a refusal: Minecraft writes it."""
        if not self.config.server_dir_configured:
            return False
        eula = self.config.server_dir / "eula.txt"
        try:
            lines = eula.read_text(encoding="utf-8", errors="replace").lower().splitlines()
        except OSError:
            return False
        return not any(line.strip().replace(" ", "") == "eula=true" for line in lines)

    def build_command(self) -> list[str]:
        """The launch command, from configuration only. Forge and NeoForge
        are launched from the argument file their installer wrote."""
        raw = self.config.server.raw_command
        if raw:
            return [str(x) for x in raw] + self.server.launch_args
        if self.config.server_type.launch == "exe":
            # Bedrock: the program the app unpacked, by its full path inside
            # the server folder (checked in preflight). No Java, no memory
            # flags and no arguments: it reads server.properties itself.
            return [str(self.config.server_dir / self.config.server.jar)]
        java = self.config.server.java
        jvm = [str(a) for a in self.config.server.jvm_args]
        jvm += cpu.jvm_args(self.config.server.cpu_cores, jvm)
        args = [str(a) for a in self.config.server.server_args] + self.server.launch_args
        args_file = self.config.server.args_file.strip()
        if self.config.server_type.launch == "args_file" and args_file:
            # The path is written by the installer this app ran, and is
            # always inside the server folder (checked in preflight).
            return [java, *jvm, f"@{args_file}", *args]
        return [java, *jvm, "-jar", self.config.server.jar, *args]

    def launch_problem(self) -> str | None:
        """Why this server cannot be launched as configured, or None. Forge
        and NeoForge need their argument file; the others need their jar."""
        from ..security.paths import is_inside

        directory = self.config.server_dir
        server_type = self.config.server_type
        if server_type.launch == "args_file":
            relative = self.config.server.args_file.strip()
            if not relative:
                return (
                    f"This {server_type.name} server hasn't been set up yet. Use Change "
                    "version in Server settings to install it."
                )
            path = (directory / relative).resolve()
            if not is_inside(directory, path):
                return "The server's start file isn't inside its own folder, so it wasn't used."
            if not path.is_file():
                return (
                    f"{server_type.name}'s start file is missing: {path}. Reinstall this "
                    "version from Server settings."
                )
            return None
        jar = directory / self.config.server.jar
        if server_type.launch == "exe":
            name = self.config.server.jar.strip()
            if name not in EXE_NAMES or not is_inside(directory, jar.resolve()):
                # Only Mojang's own program, by its own name, from the
                # server's own folder (docs/security.md).
                return (
                    "The server's program isn't Bedrock's own (bedrock_server.exe) inside "
                    "the server's folder, so it wasn't started."
                )
            if not jar.is_file():
                return (
                    f"The {server_type.name} server program isn't there: {jar}. Install it "
                    "again from Server settings."
                )
            return None
        if not jar.is_file():
            return f"The server file isn't there: {jar}"
        return None

    def preflight(self, job_id: str | None = None) -> PreflightResult:
        result = PreflightResult()
        doing = self.server.busy(job_id) if self.server.busy else self.server.held_by
        if doing:
            result.problems.append(
                f"Wait for '{doing}' to finish first. The server's files are being "
                "changed, so it cannot start until that is done."
            )
            return result
        left = unfinished(self.server.db) if self.server.db is not None else None
        if left:
            result.problems.append(blocked_message(left))
            return result
        if not self.config.server_dir_configured:
            result.problems.append(
                "The Minecraft server folder is not set. Open config/config.yaml and set "
                "server.directory to the folder that contains your server jar."
            )
            return result
        directory = self.config.server_dir
        if not directory.is_dir():
            result.problems.append(f"The server's folder isn't there: {directory}")
            return result
        if not self.config.server.raw_command:
            problem = self.launch_problem()
            if problem:
                result.problems.append(problem)
            java = self.config.server.java
            if not self.config.server_type.needs_java:
                pass
            elif not (Path(java).is_file() or shutil.which(java)):
                result.problems.append(f"Java isn't installed on this PC (looked for {java}).")
            else:
                # Detect the runtime and compare it against the Minecraft
                # version we have actually observed. An unknown result is a
                # warning, never a silent pass and never a block.
                info = self.server.java_info or self.detect_java()
                verdict = self.java_compatibility() or {}
                if verdict.get("verdict") == "incompatible":
                    result.problems.append(verdict["detail"])
                elif verdict.get("verdict") == "unknown" and info.version_major is None:
                    result.warnings.append(
                        "The installed Java version could not be detected, so compatibility "
                        "with Minecraft could not be checked."
                    )
        cores = self.config.server.cpu_cores
        if cores:
            result.problems.extend(cpu.problems(cores))
            supported, why = cpu.supported()
            if not supported:
                result.warnings.append(f"{why}, so the server will use every core.")
        if self.server.start_guard:
            result.problems.extend(self.server.start_guard())
        if self.server.start_warnings:
            result.warnings.extend(self.server.start_warnings())
        content = self.config.server_type.content
        if content and not self.config.mods_dir.is_dir():
            result.warnings.append(f"The {content} folder is missing: {self.config.mods_dir}")
        if self.eula_not_accepted():
            result.problems.append(
                "Minecraft's rules (the EULA) haven't been accepted for this server yet, "
                "so it won't start. Accept them in Server settings."
            )
        try:
            free_gb = shutil.disk_usage(directory).free / 1024**3
            if free_gb < 2:
                result.problems.append(f"Only {free_gb:.1f} GB free on the server drive")
            elif free_gb < self.config.thresholds.disk_free_gb:
                result.warnings.append(f"Low disk space: {free_gb:.1f} GB free")
        except OSError as exc:  # pragma: no cover
            result.warnings.append(f"Could not read disk usage: {exc}")
        return result

    def command_changed(self) -> bool:
        """True when this run was started with a different command than the
        settings make now (memory, Java, Java arguments)."""
        if not self.server.running or self.server.launched_command is None:
            return False
        try:
            return self.build_command() != self.server.launched_command
        except Exception:  # a broken setting is the start's business, not this check's
            log.debug("Could not work out the start command", exc_info=True)
            return False

    def start_limit(self) -> float:
        """How long a start may take before the "Starting too long" alert:
        twice the last measured start, or server.start_timeout before this
        server has ever been measured."""
        last = self.server.db.get_setting("startup_seconds") if self.server.db else None
        if isinstance(last, int | float) and last > 0:
            return 2 * float(last)
        return float(self.config.server.start_timeout)

    async def watch_slow(self, started_at: float | None) -> None:
        """Only an alert: the server is never stopped for starting slowly
        (a big modpack can take long, and stopping it would only lose more time)."""
        limit = self.start_limit()
        if await self.server.wait_online(limit):
            return
        if self.server.state != ServerState.STARTING or self.server.started_at != started_at:
            return  # it stopped or crashed meanwhile; that has its own alert
        await self.server.bus.publish(
            Event(
                type="start_slow",
                level="warn",
                message=f"Starting is taking longer than {limit:.0f} seconds. "
                "It keeps trying; watch the console.",
                data={"limit_seconds": round(limit)},
            )
        )
