"""The install, update and repair steps behind the installer's screens.

One engine does all of it, whether the person runs the installer or the
app starts an update (``--update --from-app``):

* **install**: a PC with no copy of the app.
* **update**: an installer copy of an older version.
* **repair**: the same version again.
* **migrate**: an older ``setup.ps1`` project folder. Its settings are
  copied into the app-data folder and checked (file counts and SHA-256),
  the startup task is pointed at the new copy, and the old folder is never
  deleted; the apps offer to remove it some days later.

Rules it keeps:

* Going backwards is refused before anything changes (database changes
  only go forward).
* Before changing anything on a PC that already has the app, a restore
  point is saved (settings, secrets, database, and the previous program
  folder kept beside the new one). If a later step fails, the engine rolls
  back by itself, starts the old version again, and says it did.
* Everything that's yours is kept: settings, passwords, phone alert keys,
  certificates, servers and backups. Questions already answered are not
  asked again.
* Minecraft servers that are running are stopped cleanly through the app
  first (only after asking, when players are online), and started again
  afterwards.
* The progress bar moves only for finished work (``installer/progress.py``)
  and every step is written to the install log without secrets
  (``installer/installlog.py``).
"""

from __future__ import annotations

import json
import os
import shutil
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent import __version__, appinfo

from . import detect, fileops, layout, restorepoint
from .installlog import InstallLog
from .progress import Progress
from .system import LOOPBACK, System, SystemError_, contact_host, read_address
from .uninstall import servers_inside

INSTALL, UPDATE, REPAIR, MIGRATE = "install", "update", "repair", "migrate"
OLD_COPY_RECORD = "old-copy.json"
UPDATE_RESULT = "last-update.json"
# Install answers kept in the install record for updates and repairs.
REMEMBERED_ANSWERS = ("start_with_pc", "allow_devices", "server_ports_only")
# Kept in the data folder while a new install is unfinished: only then may
# the password it saved be replaced by the one typed on a try again.
INSTALL_UNFINISHED = "install-unfinished"


class StepFailed(Exception):
    """One plain sentence for the screen, and the real error for details."""

    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.message = message
        self.details = details


class Refused(StepFailed):
    """Refused before anything changed (for example, going backwards)."""


@dataclass
class Choices:
    action: str = INSTALL
    program_dir: Path = field(default_factory=layout.default_program_dir)
    data_root: Path = field(default_factory=layout.data_root)
    found: detect.Found | None = None
    # New installs: [{"folder", "name", "color", "type"}]
    servers: list[dict[str, Any]] = field(default_factory=list)
    password: str | None = None
    start_with_pc: bool = True
    allow_devices: bool = True
    # One firewall rule per Minecraft server port instead of Windows' broad
    # "allow Java on every port" rule.
    server_ports_only: bool = True
    import_file: Path | None = None
    import_to: Path | None = None
    import_passphrase: str | None = None
    java_path: str | None = None  # an existing java.exe chosen for the servers
    install_java: int | None = None  # a Temurin version to install
    # Existing installs: the servers to switch to that Java (or to java_path)
    java_servers: list[str] = field(default_factory=list)
    setup_exe: Path | None = None  # this installer, kept for repair and uninstall
    from_app: bool = False
    # "Connect to someone else's PC": the desktop app only, no agent here,
    # for this Windows user. Its two questions; None (an update) keeps what
    # was chosen at install.
    connect_only: bool = False
    desktop_shortcut: bool = False
    open_at_sign_in: bool | None = None
    # "Agent only": the agent, Java and the servers, no desktop app, for a
    # weak PC run from a phone or another PC. Kept in the install record.
    agent_only: bool = False
    # "Agent only": the first-run answers asked by setup, sent to the agent
    # for the owner ({"first_time", "kinds", "played_by"}).
    welcome: dict[str, Any] | None = None

    def to_log(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "program_dir": str(self.program_dir),
            "data_root": str(self.data_root),
            "found": self.found.to_dict() if self.found else None,
            "servers": [
                {k: v for k, v in s.items() if k in ("folder", "name", "type")}
                for s in self.servers
            ],
            "password_given": bool(self.password),
            "start_with_pc": self.start_with_pc,
            "allow_devices": self.allow_devices,
            "server_ports_only": self.server_ports_only,
            "import_file": str(self.import_file) if self.import_file else None,
            "install_java": self.install_java,
            "java_path": self.java_path,
            "java_servers": self.java_servers,
            "from_app": self.from_app,
            "connect_only": self.connect_only,
            "agent_only": self.agent_only,
            "welcome": self.welcome,
            "desktop_shortcut": self.desktop_shortcut,
            "open_at_sign_in": self.open_at_sign_in,
        }


@dataclass
class Result:
    ok: bool
    action: str
    version: str
    failed_step: str | None = None
    message: str = ""
    details: str = ""
    rolled_back: bool | None = None  # None: there was nothing to roll back
    rollback_detail: str = ""
    log_path: str = ""
    certificate_renewed: bool = False
    agent_url: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def decide_action(found: detect.Found | None, version: str = __version__) -> tuple[str, str]:
    """What running this installer would do, and why, before anything changes.
    Raises Refused for an older version.

    The app from before the rename to Command Block has higher version
    numbers (1.x) than Command Block's first ones, so for it the database
    decides instead: refused only when its data is newer than this version
    can read. It is then moved over like a setup.ps1 copy."""
    if found is None:
        return INSTALL, "No copy of the app was found, so this is a new install."
    verdict = layout.compare_versions(version, found.version)
    if found.legacy:
        check_old_data(found)
        if found.kind == detect.INSTALLER:
            return MIGRATE, f"{layout.OLD_PRODUCT} was found; it will be moved over."
    elif verdict == "older":
        raise Refused(
            f"This installer is version {version}, but version {found.version} is already "
            "installed. It can't go back, because your data has already been upgraded "
            f"for {found.version}. Download {found.version} or newer instead.",
            f"installer {version} < installed {found.version} at {found.program_dir}",
        )
    if found.kind == detect.PROJECT:
        return MIGRATE, "An older copy set up with setup.ps1 was found; it will be moved."
    if verdict == "same":
        return REPAIR, f"Version {version} is already installed, so it will be repaired."
    return UPDATE, f"Version {found.version or 'unknown'} will be updated to {version}."


def old_database(found: detect.Found) -> Path | None:
    """The database of a copy from before the rename: in the data folder its
    settings name, else its own data folder, the old app-data folder, or
    (before several servers) the first server folder's ``mcsc-data``."""
    import yaml

    from agent.config import old_data_root

    try:
        data = yaml.safe_load(found.config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    data = data if isinstance(data, dict) else {}
    servers = data.get("servers")
    first = servers[0] if isinstance(servers, list) and servers else data.get("server")
    roots = [found.data_root, old_data_root()]
    if isinstance(first, dict) and str(first.get("directory") or "").strip():
        server = Path(str(first["directory"])).expanduser()
        roots.append(
            (found.program_dir / server if not server.is_absolute() else server) / "mcsc-data"
        )
    for root in roots:
        if root is None:
            continue
        db = restorepoint.database_path(found.config_path, root)
        if db and db.is_file():
            return db
    return None


def check_old_data(found: detect.Found) -> None:
    """Refused when the old copy's database has changes this version doesn't
    know (it was made by a newer one). Reads the database without changing it."""
    import sqlite3

    from agent.database.db import MIGRATIONS

    db = old_database(found)
    if db is None:
        return
    newest = max(number for number, _ in MIGRATIONS)
    try:
        conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
            # No table yet counts as none applied, as in Database.migrate().
            row = (
                conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
                if "schema_version" in tables
                else (0,)
            )
        finally:
            conn.close()
        have = int(row[0] or 0)
    except (sqlite3.Error, ValueError, TypeError) as exc:
        raise Refused(
            f"The database of {layout.OLD_PRODUCT} couldn't be read, so nothing was changed.",
            f"{db}: {exc}",
        ) from exc
    if have > newest:
        raise Refused(
            f"Your data was already upgraded by a newer version than this installer "
            f"({__version__}). Download the newest {layout.PRODUCT} instead.",
            f"database {db} is at migration {have}, this version knows up to {newest}",
        )


class Engine:
    def __init__(
        self,
        choices: Choices,
        source_dir: Path,
        system: System | None = None,
        log: InstallLog | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        version: str = __version__,
    ):
        self.c = choices
        self.source_dir = Path(source_dir)
        self.system = system or System()
        self.version = version
        self.log = log or InstallLog(layout.logs_dir(choices.data_root))
        self.log.hide(choices.password, choices.import_passphrase)
        self.progress = Progress(on_change=on_progress)
        self.point: restorepoint.RestorePoint | None = None
        self.previous_program: Path | None = None
        self.new_program_created = False
        self.created_settings: list[Path] = []
        self.previous_launch: dict[str, str] | None = None
        self.stopped_servers: list[str] = []
        self.agent_stopped = False
        self.startup_paused = False
        self.certificate_renewed = False
        self.server_user_made = False  # set once step_server_user made it
        self.starter_stopped = False  # the starter service, stopped to replace its files
        self.notes: list[str] = []
        self._keep_install_answers()
        self._plan()

    # ------------------------------------------------------------ paths
    @property
    def config_path(self) -> Path:
        return layout.config_path(self.c.data_root)

    @property
    def env_path(self) -> Path:
        return layout.env_path(self.c.data_root)

    @property
    def existing(self) -> bool:
        return self.c.action in (UPDATE, REPAIR, MIGRATE)

    def _keep_install_answers(self) -> None:
        """Updates and repairs don't ask these again, so the answers given at
        install (kept in the install record) are used instead of defaults."""
        if not (self.existing and self.c.found):
            return
        record = appinfo.install_record(self.c.found.program_dir) or {}
        for key in REMEMBERED_ANSWERS:
            if isinstance(record.get(key), bool):
                setattr(self.c, key, record[key])

    # ------------------------------------------------------------ plan
    def _plan(self) -> None:
        c, add = self.c, self.progress.add
        add("check", "Checking this PC", 1)
        if c.connect_only:
            add("program", "Copying the app's files", 30)
            add("menu", "Adding it to the Start menu and Installed apps", 3)
            return
        if self.existing:
            add("restore", "Saving a restore point", 5)
            add("stop", "Stopping the server panel", 4)
        add("program", "Copying the app's files", 30)
        add(
            "settings",
            {
                INSTALL: "Saving your settings",
                MIGRATE: "Moving your settings",
            }.get(c.action, "Checking your settings"),
            4,
        )
        if c.import_file:
            add("import", "Importing from your other PC", 15)
        if c.install_java:
            add("java", f"Installing Java {c.install_java}", 25)
        if c.action == INSTALL and c.servers:
            add("servers", "Adding your servers", 2)
        if (c.install_java or c.java_path) and (
            (self.existing and c.java_servers) or (c.action == INSTALL and not c.servers)
        ):
            add("java_servers", "Pointing your servers at the new Java", 1)
        if c.action == INSTALL:
            add("server_user", "Making the separate Windows user for your servers", 2)
        add("password", "Saving your password", 2)
        add("certificate", "Setting up secure connection", 5)
        add("firewall", "Letting your phone and other devices connect", 3)
        add("startup", "Making the server panel start with your PC", 3)
        add("menu", "Adding it to the Start menu and Installed apps", 3)
        add("start", "Starting the server panel", 4)
        add("verify", "Checking the server panel answers", 6)
        add("finish", "Finishing up", 2)

    # ------------------------------------------------------------ run
    def run(self) -> Result:
        """Every way out gives a Result: the window, the quiet run and the
        apps (last-update.json) all wait for one."""
        try:
            return self._run()
        except Exception as exc:
            result = Result(
                ok=False,
                action=self.c.action,
                version=self.version,
                message="Something unexpected went wrong. The log has the details.",
                details=self.log.scrub(f"{type(exc).__name__}: {exc}"),
                log_path=str(self.log.path),
            )
            self._record_result(result)
            if self.existing:
                self._resume_startup()
            self._reopen_app()
            try:
                self.log.write("install_crashed", traceback=traceback.format_exc()[-4000:])
            except Exception:
                pass
            return result

    def _run(self) -> Result:
        self.log.write(
            "install_started",
            version=self.version,
            choices=self.c.to_log(),
            log=str(self.log.path),
        )
        steps: list[tuple[str, Callable[[], str | None]]] = [
            ("check", self.step_check),
            ("restore", self.step_restore),
            ("stop", self.step_stop),
            ("program", self.step_program),
            ("settings", self.step_settings),
            ("import", self.step_import),
            ("java", self.step_java),
            ("servers", self.step_servers),
            ("java_servers", self.step_java_servers),
            ("server_user", self.step_server_user),
            ("password", self.step_password),
            ("certificate", self.step_certificate),
            ("firewall", self.step_firewall),
            ("startup", self.step_startup),
            ("menu", self.step_menu),
            ("start", self.step_start),
            ("verify", self.step_verify),
            ("finish", self.step_finish),
        ]
        planned = {s.key for s in self.progress.steps}
        for key, action in steps:
            if key not in planned:
                continue
            name = self.progress.step(key).name
            self.progress.start(key)
            self.log.write("step_started", step=key, name=name)
            try:
                skipped = action()
            except Exception as exc:
                return self._failed(key, exc)
            if skipped:
                self.progress.skip(key, skipped)
                self.log.write("step_skipped", step=key, reason=skipped)
            else:
                self.progress.finish(key)
                self.log.write("step_finished", step=key, result="ok")
        self.progress.complete()
        result = Result(
            ok=True,
            action=self.c.action,
            version=self.version,
            log_path=str(self.log.path),
            certificate_renewed=self.certificate_renewed,
            agent_url=self._agent_url(),
            notes=self.notes,
        )
        self._record_result(result)
        self._reopen_app()
        self.log.write("install_finished", result="ok", action=self.c.action)
        return result

    def _failed(self, key: str, exc: Exception) -> Result:
        from .setup_tool import LockDownError

        if isinstance(exc, StepFailed):
            message, details = exc.message, exc.details
        elif isinstance(exc, SystemError_):
            message, details = str(exc), exc.details
        elif isinstance(exc, LockDownError):
            message, details = f"{exc.message} {exc.fix}", exc.problem
        else:
            message = "Something unexpected went wrong in this step."
            details = f"{type(exc).__name__}: {exc}"
        details = details or "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        self.progress.fail(key, message, self.log.scrub(details))
        self.log.write(
            "step_failed",
            step=key,
            message=message,
            error=details[-4000:],
            traceback="".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[
                -4000:
            ],
        )
        rolled_back, rollback_detail = self.roll_back()
        result = Result(
            ok=False,
            action=self.c.action,
            version=self.version,
            failed_step=key,
            message=message,
            details=self.log.scrub(details),
            rolled_back=rolled_back,
            rollback_detail=rollback_detail,
            log_path=str(self.log.path),
        )
        self._record_result(result)
        self._reopen_app()
        self.log.write(
            "install_finished",
            result="failed",
            failed_step=key,
            rolled_back=rolled_back,
            rollback_detail=rollback_detail,
        )
        return result

    # ------------------------------------------------------------ helpers
    def _settings(self) -> tuple[int, bool, str]:
        """The agent's port, whether it uses HTTPS, and the API token."""
        from .setup_tool import read_env

        host, port, tls = read_address(self._current_config())
        self.system.host = host
        token = read_env(self._current_env()).get("MCSC_API_TOKEN", "")
        self.log.hide(token)
        return port, tls, token

    def _current_config(self) -> Path:
        """The settings in use now: the data folder's, or before a move, the
        old copy's."""
        if self.config_path.is_file() or self.c.found is None:
            return self.config_path
        return self.c.found.config_path

    def _current_env(self) -> Path:
        if self.c.found and self.c.action == MIGRATE and not self.env_path.is_file():
            return self.c.found.env_path
        return self.env_path

    def _setup_context(self):
        from .setup_tool import Context

        return Context(
            mode="setup",
            interactive=False,
            root=self.c.program_dir,
            config_file=self.config_path,
            env_file=self.env_path,
            password=self.c.password,
            say=lambda line: self.log.write("detail", text=line),
        )

    def _agent_url(self) -> str | None:
        try:
            from agent.config import Config

            config = Config.load(self.config_path, self.env_path)
            if contact_host(config.network.host) == LOOPBACK:
                # It listens on this PC only, so the PC's name (which the
                # certificate is made for) points at an address nothing
                # answers on.
                scheme = "https" if config.tls_enabled else "http"
                return f"{scheme}://localhost:{config.network.port}"
            return config.base_url
        except Exception:
            return None

    def _record_result(self, result: Result) -> None:
        record_result(self.c, result)

    def _reopen_app(self) -> None:
        reopen_app(self.system, self.c, self.log)

    # ------------------------------------------------------------ steps
    def step_check(self) -> str | None:
        decide_action(self.c.found, self.version)
        if not self.source_dir.is_dir():
            raise StepFailed(
                "The installer's own files are missing. Download the installer again.",
                f"no program files at {self.source_dir}",
            )
        need = fileops.folder_size(self.source_dir) * 2
        free = shutil.disk_usage(_existing_parent(self.c.program_dir)).free
        if free < need:
            raise StepFailed(
                f"There isn't enough free space on the drive ({need // 2**20} MB needed). "
                "Free some space and select Try again.",
                f"free {free} bytes, need {need}",
            )
        self.log.write(
            "detected",
            found=self.c.found.to_dict() if self.c.found else None,
            free_bytes=free,
            admin=self.system.is_admin(),
        )
        return None

    def step_restore(self) -> str | None:
        found = self.c.found
        assert found is not None
        self.point = restorepoint.create(
            self.c.data_root,
            version=found.version,
            config_path=found.config_path,
            env_path=found.env_path,
            program_dir=found.program_dir,
            reason=f"before {self.c.action} to {self.version}",
            report=self.progress.reporter("restore"),
        )
        self.log.write("restore_point_saved", folder=str(self.point.folder))
        return None

    def step_stop(self) -> str | None:
        skipped = self._stop()
        if self.c.found and self.c.found.legacy:
            # The old copy's startup task (under its old name) must not start
            # it again. Rolling back registers it again under the new name.
            self.previous_launch = self.system.previous_startup_launch()
            self.system.remove_old_startup()
        return skipped

    def _pause_startup(self) -> None:
        # The task's keep-alive starts the app again within a minute, even
        # one that wasn't running, so it is off until the install is done.
        self.startup_paused = True
        if not self.system.pause_startup():
            self.log.write("startup_task_not_paused")

    def _resume_startup(self) -> None:
        if self.startup_paused and not self.system.resume_startup():
            self.log.write("startup_task_not_resumed")
        self.startup_paused = False

    def _stop(self) -> str | None:
        self._pause_startup()
        port, tls, token = self._settings()
        if not self.system.agent_answers(port, tls):
            return "The server panel wasn't running."
        if token:
            try:
                rows = self.system.api(port, tls, token, "GET", "/servers")["servers"]
            except Exception as exc:
                rows = []
                self.log.write("servers_not_listed", error=str(exc))
            for row in rows:
                if row.get("state") in ("ONLINE", "STARTING"):
                    self.system.api(port, tls, token, "POST", f"/servers/{row['id']}/server/stop")
                    self.stopped_servers.append(row["id"])
            if self.stopped_servers:
                self.log.write("servers_stopping", servers=self.stopped_servers)
                self._wait_servers_stopped(port, tls, token)
        self.agent_stopped = True
        if not self.system.stop_agent(port, tls):
            raise StepFailed(
                "The server panel didn't stop. Restart the PC and select Try again.",
                f"port {port} still answers after stopping the task",
            )
        return None

    def _wait_servers_stopped(self, port: int, tls: bool, token: str) -> None:
        import time

        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            rows = self.system.api(port, tls, token, "GET", "/servers")["servers"]
            if all(r.get("state") in ("OFFLINE", "CRASHED") for r in rows):
                return
            time.sleep(2)
        raise StepFailed(
            "A Minecraft server didn't stop in time. Stop it from the desktop app, "
            "then select Try again.",
            "servers still running after 180 s",
        )

    def step_program(self) -> str | None:
        target = self.c.program_dir
        incoming = target.with_name(target.name + ".incoming")
        shutil.rmtree(incoming, ignore_errors=True)
        # Agent only leaves the desktop app out (an earlier full copy's goes
        # with the old folder).
        skip = (appinfo.INSTALL_RECORD, *((appinfo.DESKTOP_EXE,) if self.c.agent_only else ()))
        pairs = [
            (self.source_dir / rel, incoming / rel)
            for rel in fileops.list_files(self.source_dir, skip=skip)
        ]
        if self.c.setup_exe and Path(self.c.setup_exe).is_file():
            pairs.append((Path(self.c.setup_exe), incoming / layout.SETUP_COPY))
        copied = fileops.copy_files(pairs, self.progress.reporter("program"))
        record: dict[str, Any] = {
            "product": layout.PRODUCT,
            "version": self.version,
            "data_root": str(self.c.data_root),
            "installed_by": "installer",
            **{key: getattr(self.c, key) for key in REMEMBERED_ANSWERS},
        }
        if self.c.connect_only:
            record["connect_only"] = True
        if self.c.agent_only:
            record["agent_only"] = True
        (incoming / appinfo.INSTALL_RECORD).write_text(json.dumps(record, indent=2), "utf-8")
        if target.exists():
            self.system.close_app()
            # The starter service runs mcsc.exe from this folder.
            self.starter_stopped = self.system.stop_starter()
            previous = target.with_name(target.name + ".previous")
            shutil.rmtree(previous, ignore_errors=True)
            try:
                _rename_when_free(target, previous)
            except OSError as exc:
                raise StepFailed(
                    "Some of the app's files are still in use. Restart the PC and select "
                    "Try again.",
                    f"rename {target} -> {previous}: {exc}",
                ) from exc
            self.previous_program = previous
        incoming.rename(target)
        self.new_program_created = True
        if self.starter_stopped:
            self.system.start_starter()
        self.log.write("program_copied", files=copied.files, bytes=copied.bytes, to=str(target))
        return None

    def step_settings(self) -> str | None:
        settings = layout.settings_dir(self.c.data_root)
        self.system.secure_data_folder(self.c.data_root)
        settings.mkdir(parents=True, exist_ok=True)
        if self.c.action == MIGRATE:
            return self._move_settings()
        if self.config_path.is_file():
            self._check_config()
            if self.c.agent_only and self.existing and self._on_this_pc_only():
                # Run again to connect Tailscale: nothing else can reach an
                # "Agent only" PC, so it moves now (the restore point has the
                # settings as they were).
                return self._listen_on_tailscale()
            return None
        if self.c.action != INSTALL:
            raise StepFailed(
                "Your settings file is missing from the app's data folder.",
                f"{self.config_path} not found",
            )
        example = Path(self.source_dir / "_internal" / "config" / "config.example.yaml")
        if not example.is_file():
            example = appinfo.PROJECT_ROOT / "config" / "config.example.yaml"
        shutil.copyfile(example, self.config_path)
        self.created_settings.append(self.config_path)
        self._check_config()
        return self._listen_on_tailscale()

    def _on_this_pc_only(self) -> bool:
        from agent.config import Config

        return Config.load(self.config_path, self.env_path).network.host == LOOPBACK

    def _listen_on_tailscale(self) -> str | None:
        """A new install that lets other devices in listens on this PC's
        Tailscale address, which the agent's address and certificate name
        and the firewall rule allows. Without Tailscale it stays on this PC
        only (127.0.0.1)."""
        if not self.c.allow_devices:
            return None
        address = self.system.tailscale_address()
        if not address:
            self.log.write("listen_address", host=LOOPBACK, reason="Tailscale not connected")
            return "Tailscale isn't connected, so only this PC can reach the agent for now."
        from agent.config import Config

        config = Config.load(self.config_path, self.env_path)
        config.set("network.host", address)
        config.save(self.config_path)
        self.created_settings.extend(
            path
            for path in (
                self.config_path.with_name(self.config_path.name + suffix)
                for suffix in (".original", ".bak")
            )
            if path.exists() and path not in self.created_settings
        )
        self.log.write("listen_address", host=address)
        return None

    def _move_settings(self) -> str | None:
        found = self.c.found
        assert found is not None
        pairs = []
        for source in (
            found.config_path,
            found.config_path.with_name("config.yaml.original"),
            found.config_path.with_name("config.yaml.bak"),
            found.env_path,
        ):
            target = layout.settings_dir(self.c.data_root) / source.name
            if source.is_file():
                if target.is_file():
                    keep = target.with_name(target.name + ".before-move")
                    shutil.copyfile(target, keep)
                pairs.append((source, target))
        copied = fileops.copy_files(pairs, self.progress.reporter("settings"))
        self.created_settings.extend(t for _, t in pairs)
        problems = [
            f"different: {dst}"
            for src, dst in pairs
            if fileops.sha256_file(src) != fileops.sha256_file(dst)
        ]
        if problems or copied.files != len(pairs):
            raise StepFailed(
                "Your settings couldn't be copied exactly, so nothing was switched over.",
                "; ".join(problems),
            )
        if found.kind == detect.PROJECT:
            # For the apps' "Remove the old copy" card. An installer
            # copy's program folder is removed at the end instead.
            record = {
                "path": str(found.program_dir),
                "version": found.version,
                "moved_at": _now(),
                "files": {str(d): h for d, h in copied.hashes.items()},
            }
            (self.c.data_root / OLD_COPY_RECORD).write_text(json.dumps(record, indent=2), "utf-8")
        self.log.write("settings_moved", files=copied.files, from_=str(found.program_dir))
        self._check_config()
        self._anchor_server_folders(found.program_dir)
        return None

    def _anchor_server_folders(self, old_folder: Path) -> None:
        """A setup.ps1 copy ran from its own folder, so a server folder
        written as a relative path (``servers/survival``) meant one inside
        it. The installed copy runs from Program Files, so such a path is
        written out in full, pointing where it always did."""
        from agent.config import Config

        config = Config.load(self.config_path, self.env_path)
        changed = {}
        for server_id in config.server_ids:
            directory = config.for_server(server_id).server.directory.strip()
            if directory and not Path(directory).expanduser().is_absolute():
                full = str((old_folder / directory).resolve())
                config.set_server_value(server_id, "server.directory", full)
                changed[server_id] = full
        if not changed:
            return
        extras = [
            self.config_path.with_name(self.config_path.name + suffix)
            for suffix in (".original", ".bak")
        ]
        new_extras = [path for path in extras if not path.exists()]
        config.save(self.config_path)
        self.created_settings.extend(path for path in new_extras if path.exists())
        self.log.write("server_folders_made_absolute", servers=changed)

    def _check_config(self) -> None:
        from agent.config import Config

        try:
            Config.load(self.config_path, self.env_path)
        except Exception as exc:
            raise StepFailed(
                "Your settings file couldn't be read, so nothing was changed in it.",
                f"{self.config_path}: {exc}",
            ) from exc

    def step_import(self) -> str | None:
        from agent.transfer import TransferError, import_all

        from .setup_tool import write_env_value

        target = self.c.import_to or Path.home() / "Minecraft Servers"
        try:
            result = import_all(
                Path(self.c.import_file or ""),
                target,
                self.config_path,
                self.env_path,
                passphrase=self.c.import_passphrase,
                write_env=write_env_value,
            )
        except (TransferError, OSError) as exc:
            raise StepFailed(f"The import stopped: {exc}", str(exc)) from exc
        self.log.write(
            "imported",
            servers=len(result["servers"]),
            files=result["files"],
            backups=result["backups"],
            secrets=bool(result["secrets"]),
        )
        return None

    def step_java(self) -> str | None:
        from . import java_setup

        major = int(self.c.install_java or 0)
        folder = layout.updates_dir(self.c.data_root) / "java"
        fetched = java_setup.download_temurin(major, folder, self._java_report())
        self.log.write("java_downloaded", version=fetched["version"], sha256=fetched["sha256"])
        msi = Path(fetched["path"])
        self.system.install_msi(
            java_setup.install_command(msi, layout.logs_dir(self.c.data_root) / "java-install.log")
        )
        found = java_setup.installed_java(major)
        if found is None:
            raise StepFailed(
                f"Java {major} was installed but doesn't run. Select Try again.",
                "no working java.exe under Eclipse Adoptium after msiexec",
            )
        self.c.java_path = found.path
        msi.unlink(missing_ok=True)
        self.log.write("java_installed", path=found.path, version=found.version)
        return None

    def _java_report(self) -> Callable[[int, int | None], None]:
        def report(done: int, total: int | None) -> None:
            if total:
                self.progress.advance("java", done, total)

        return report

    def step_servers(self) -> str | None:
        from . import servers

        java = self.c.java_path or "java"
        try:
            entries = servers.entries(
                self.c.servers, java, protected=[self.c.program_dir, self.c.data_root]
            )
        except servers.ServerFolderError as exc:
            raise StepFailed(str(exc)) from exc
        servers.write_servers(self.config_path, self.env_path, entries)
        self.log.write("servers_added", servers=[e["id"] for e in entries])
        return None

    def step_java_servers(self) -> str | None:
        """An update or repair with Java picked for some servers: those
        servers run on it from now on, and the others keep the Java they
        have. A new install with no server yet sets it on the starting
        settings, so the first server made in the apps uses it."""
        from agent.config import Config

        java = self.c.java_path
        if not java:
            raise StepFailed("There's no Java to use. Select Try again.")
        config = Config.load(self.config_path, self.env_path)
        picked = self.c.java_servers if self.existing else config.server_ids
        changed = []
        for server_id in picked:
            if config.has_server(server_id):
                config.set_server_value(server_id, "server.java", java)
                changed.append(server_id)
        if not changed:
            return "Those servers aren't in your settings any more."
        config.save(self.config_path)
        self.log.write("java_servers", servers=changed, java=java)
        return None

    def step_server_user(self) -> str | None:
        """New installs run servers as the separate Windows user
        (installer/serveruser.py). An install over settings that were
        already there keeps their choice, like an update does."""
        from agent.config import Config

        from . import serveruser

        if self.config_path not in self.created_settings:
            return "Your settings were already here, so their choice is kept."
        config = Config.load(self.config_path, self.env_path)
        try:
            serveruser.make(self.system, self.c.program_dir)
        except (SystemError_, OSError) as exc:
            self.log.write("server_user_failed", error=str(exc))
            return (
                "The separate Windows user couldn't be made, so servers run as you for "
                "now. Turn it on in Settings."
            )
        self.server_user_made = True
        config.set("security.separate_windows_user", True)
        config.save(self.config_path)
        return None

    def step_password(self) -> str | None:
        from agent.security.auth import hash_password, is_password_hash

        from .setup_tool import read_env, step_secrets, write_env_value

        has_password = is_password_hash(read_env(self.env_path).get("MCSC_ADMIN_PASSWORD_HASH", ""))
        unfinished = self.c.data_root / INSTALL_UNFINISHED
        # A saved password is only replaced while a new install is unfinished
        # (tried again with a new password). A finished install's password is
        # the owner's.
        retyped = self.c.action == INSTALL and self.c.password and unfinished.is_file()
        if has_password and not retyped:
            step_secrets(self._setup_context())  # adds an API token if one is missing
            return "Your existing password is kept."
        if self.c.action == INSTALL:
            unfinished.parent.mkdir(parents=True, exist_ok=True)
            unfinished.touch()
        if has_password and self.c.password:
            # A new install tried again with a different password: use the
            # one typed this time.
            write_env_value(
                self.env_path, "MCSC_ADMIN_PASSWORD_HASH", hash_password(self.c.password)
            )
        ctx = self._setup_context()
        step = step_secrets(ctx)
        if step.status != "OK":
            raise StepFailed(
                "The password couldn't be saved. Go back and type it again.", step.detail
            )
        if not self.env_path.is_file():
            raise StepFailed("The password couldn't be saved.", "no .env written")
        self.created_settings.append(self.env_path)
        return None

    def step_certificate(self) -> str | None:
        from agent.security.tls import inspect_certificate

        from .setup_tool import _load_config, step_certificate

        ctx = self._setup_context()
        before = None
        try:
            config = _load_config(ctx)
            before = inspect_certificate(config.tls_certificate, config.tls_private_key)
        except Exception:
            pass
        step = step_certificate(ctx)
        if step.status == "FAIL":
            raise StepFailed(
                "The secure connection couldn't be set up.", f"{step.detail}. {step.fix}"
            )
        renewed = step.detail.startswith("created") and bool(before and before.parsed)
        if renewed:
            self.certificate_renewed = True
            self.notes.append(
                "The secure connection was renewed, so each phone has to scan the code again."
            )
        return None if step.status == "OK" else step.detail

    def step_firewall(self) -> str | None:
        from agent.config import Config

        script = Path(__file__).resolve().parent / "firewall.ps1"
        config = Config.load(self.config_path, self.env_path)
        if self.c.server_ports_only:
            self.server_port_rules(config, script)
        if not self.c.allow_devices:
            if self.c.action == INSTALL:
                return "Skipped: only this PC can reach the agent."
            return "Left as it was."
        port, _, _ = self._settings()
        self.system.firewall(script, port, config.tls.http_redirect_port)
        return None

    def server_port_rules(self, config, script: Path) -> None:
        """Every server's game ports (Java TCP, Bedrock and Geyser UDP), one
        rule each. Only an offer: if Windows refuses, the install goes on and
        the note says so."""
        from agent.ports import bedrock_v6_port, game_port

        ports: set[tuple[str, int]] = set()
        for server_id in config.server_ids:
            server = config.for_server(server_id)
            kind = server.server_type
            found = game_port(server.server_dir, None, kind.game_protocol, kind.default_port)
            ports.add((found.protocol, found.port))
            if kind.edition == "bedrock":
                ports.add(("udp", bedrock_v6_port(server.server_dir).port))
            if server.server.crossplay and server.server.bedrock_port:
                ports.add(("udp", int(server.server.bedrock_port)))
        if not ports:
            return
        try:
            self.system.server_ports(script, sorted(ports))
        except SystemError_ as exc:
            self.log.write("server_ports_failed", error=str(exc), details=exc.details)
            self.notes.append(
                "Windows didn't let the installer add one rule per server port, so the firewall "
                "was left as it was."
            )
            return
        self.log.write("server_ports", ports=[f"{p}:{n}" for p, n in sorted(ports)])

    def step_startup(self) -> str | None:
        self.previous_launch = self.previous_launch or self.system.previous_startup_launch()
        mode = "boot" if self.c.start_with_pc else "manual"
        if self.existing and self.previous_launch:
            # Already answered once: keep how it starts.
            mode = self.previous_launch.get("mode") or mode
        launch = {
            "command": str(self.c.program_dir / appinfo.AGENT_EXE),
            "arguments": "--launched-by task",
            "working_directory": str(self.c.program_dir),
        }
        self.system.register_startup(launch, mode)
        self.startup_paused = False  # registering makes an enabled task
        self.log.write("startup_task", mode=mode, **launch)
        return None

    def step_menu(self) -> str | None:
        c = self.c
        size_kb = fileops.folder_size(c.program_dir) // 1024
        if c.connect_only:
            # For this Windows user only: no task, nothing for all users.
            links = self.system.create_shortcuts(
                c.program_dir, layout.user_start_menu_dir(), desktop=c.desktop_shortcut
            )
            if c.open_at_sign_in is not None:
                self.system.open_at_sign_in(c.program_dir if c.open_at_sign_in else None)
            self.system.write_uninstall_entry(c.program_dir, self.version, size_kb, per_user=True)
        else:
            self.system.register_updater_task(c.program_dir, reopen=not c.agent_only)
            links = self.system.create_shortcuts(c.program_dir, app_link=not c.agent_only)
            if c.agent_only:
                self.system.open_at_sign_in(None)  # a full copy's app opened at sign-in
            self.system.write_uninstall_entry(c.program_dir, self.version, size_kb)
        self.log.write("registered", shortcuts=links, size_kb=size_kb)
        return None

    def step_start(self) -> str | None:
        self.system.start_agent()
        return None

    def step_verify(self) -> str | None:
        port, tls, _ = self._settings()
        if not self.system.wait_for_agent(port, tls):
            raise StepFailed(
                f"The server panel didn't answer on port {port}. Another program may be "
                "using that port: close it and select Try again.",
                f"no answer from {self.system.host}:{port}/api/health within the wait",
            )
        self.log.write("agent_answered", port=port, tls=tls)
        return None

    def step_finish(self) -> str | None:
        port, tls, token = self._settings()
        done = []
        if self.c.action == INSTALL and self.c.servers and token:
            listed = self.system.api(port, tls, token, "GET", "/servers")["servers"]
            by_name = {row["name"]: row["id"] for row in listed}
            for pick in self.c.servers:
                server_id = by_name.get(str(pick.get("name") or ""))
                if server_id and pick.get("color"):
                    self.system.api(
                        port,
                        tls,
                        token,
                        "PUT",
                        f"/servers/{server_id}/color",
                        {"color": pick["color"]},
                    )
                    done.append(f"color for {server_id}")
        if self.c.welcome and self.c.agent_only and self.c.action == INSTALL and token:
            # No desktop app here to ask the first-run questions: setup did.
            # Not saved is no reason to undo the install: the owner's desktop
            # app on another PC asks them at its first sign-in instead.
            try:
                self.system.api(port, tls, token, "PUT", "/account/welcome", self.c.welcome)
                done.append("saved the first-run answers")
            except SystemError_ as exc:
                done.append(f"first-run answers not saved ({exc}); the app asks them")
        for server_id in self.stopped_servers:
            self.system.api(port, tls, token, "POST", f"/servers/{server_id}/server/start")
            done.append(f"started {server_id}")
        if self._remove_user_copy():
            done.append("removed the copy that only connected to someone else's PC")
        if self.previous_program and self.previous_program.exists():
            # The update is checked, so the previous program isn't needed any
            # more (the restore point keeps the settings and database).
            shutil.rmtree(self.previous_program, ignore_errors=True)
        found = self.c.found
        if found and found.legacy:
            self.system.remove_old_names()
            done.append(f"removed what {layout.OLD_PRODUCT} left in Windows")
            if found.kind == detect.INSTALLER and found.program_dir != self.c.program_dir:
                # Its settings were copied over, and its data folder is copied
                # by the agent on its first start. A server folder inside it
                # is never removed, so neither is the folder.
                inside = servers_inside(self.c.data_root, found.program_dir)
                if inside:
                    done.append(f"kept {found.program_dir}, it holds the server {inside[0]}")
                else:
                    shutil.rmtree(found.program_dir, ignore_errors=True)
                    done.append(f"removed {found.program_dir}")
        (self.c.data_root / INSTALL_UNFINISHED).unlink(missing_ok=True)
        self.log.write("finished", done=done)
        return None if done else "Nothing else to do."

    def _remove_user_copy(self) -> bool:
        """A moderator who now runs servers here (the agent is added in
        Program Files) no longer needs their own copy of the app. Their
        sign-ins and the app's settings are kept: they may still moderate."""
        folder = layout.user_program_dir()
        if os.path.normcase(str(folder)) == os.path.normcase(str(self.c.program_dir)) or not (
            appinfo.install_record(folder) or {}
        ).get("connect_only"):
            return False
        self.system.close_app()
        self.system.remove_user_entries()
        shutil.rmtree(folder, ignore_errors=True)
        return True

    # ------------------------------------------------------------ roll back
    def roll_back(self) -> tuple[bool | None, str]:
        """Put the PC back the way it was. Returns (rolled back?, what was
        done). None means nothing had been changed that needed it."""
        changed = self.new_program_created or self.created_settings
        if not changed and not self.agent_stopped and not self.stopped_servers:
            self._resume_startup()
            return None, "Nothing had been changed yet."
        actions = []
        try:
            if not changed and not self.agent_stopped:
                self._resume_startup()
                # Only Minecraft servers were stopped, through the app,
                # which is still running: start them again.
                port, tls, token = self._settings()
                for server_id in self.stopped_servers:
                    self.system.api(port, tls, token, "POST", f"/servers/{server_id}/server/start")
                actions.append("started the Minecraft servers it had stopped")
                self.log.write("rolled_back", actions=actions)
                return True, "; ".join(actions)
            port, tls, _ = self._settings()
            self._pause_startup()
            self.system.stop_agent(port, tls)
            if self.new_program_created:
                shutil.rmtree(self.c.program_dir, ignore_errors=True)
                actions.append("removed the new program files")
                if self.previous_program and self.previous_program.exists():
                    self.previous_program.rename(self.c.program_dir)
                    actions.append("put the previous program back")
            if self.starter_stopped:
                self.system.start_starter()
                actions.append("started the starter service again")
            if self.point is not None:
                if self.c.action == MIGRATE:
                    for path in self.created_settings:
                        path.unlink(missing_ok=True)
                    (self.c.data_root / OLD_COPY_RECORD).unlink(missing_ok=True)
                    actions.append("removed the copied settings (the old copy wasn't changed)")
                else:
                    restorepoint.restore(self.point)
                    actions.append("put your settings and database back")
            if self.server_user_made:
                from . import serveruser

                serveruser.remove(self.system)
                actions.append("removed the separate Windows user it had made")
            if self.previous_launch and self.previous_launch.get("command"):
                launch = {
                    k: self.previous_launch[k]
                    for k in ("command", "arguments", "working_directory")
                }
                self.system.register_startup(launch, self.previous_launch.get("mode") or "manual")
                actions.append("pointed the startup task back at the old copy")
            if self.existing:
                self._resume_startup()
                self.system.start_agent()
                port, tls, token = self._settings()
                if self.system.wait_for_agent(port, tls):
                    actions.append("started the previous version again")
                    for server_id in self.stopped_servers:
                        self.system.api(
                            port, tls, token, "POST", f"/servers/{server_id}/server/start"
                        )
                else:
                    actions.append("the previous version didn't answer after starting")
                    self.log.write("rollback_incomplete", actions=actions)
                    return False, "; ".join(actions)
        except Exception as exc:
            if self.existing:
                self._resume_startup()
            self.log.write("rollback_failed", error=f"{type(exc).__name__}: {exc}", actions=actions)
            return False, "; ".join([*actions, f"then: {exc}"])
        self.log.write("rolled_back", actions=actions)
        return True, "; ".join(actions)


def record_result(c: Choices, result: Result) -> None:
    """Where the apps read how the last update went."""
    try:
        folder = layout.updates_dir(c.data_root)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / UPDATE_RESULT).write_text(
            json.dumps({**result.to_dict(), "from_app": c.from_app}, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def reopen_app(system: System, c: Choices, log: InstallLog | None = None) -> None:
    """An update from the app closed the desktop app; open it again,
    whether the update worked or was put back."""
    if not c.from_app or c.agent_only:
        return
    try:
        system.reopen_app(c.program_dir if c.connect_only else None)
    except Exception as exc:
        if log:
            log.write("app_not_reopened", error=str(exc))


def _rename_when_free(source: Path, target: Path, tries: int = 10) -> None:
    """A program just ended (taskkill) can hold its files for a moment."""
    import time

    for _ in range(tries - 1):
        try:
            source.rename(target)
            return
        except OSError:
            time.sleep(1)
    source.rename(target)


def _existing_parent(path: Path) -> Path:
    path = Path(path)
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def _now() -> str:
    import datetime as dt

    return dt.datetime.now().astimezone().isoformat(timespec="seconds")
