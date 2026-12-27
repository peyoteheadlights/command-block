"""The Windows installer's engine: finding old copies, moving a setup.ps1
install, updating an installer copy, rolling back a failed update, refusing
to go backwards, honest progress, and an install log with no secrets.

Windows itself (Task Scheduler, the firewall, the registry, the running
app) is replaced by FakeSystem, which records what would have happened.
The real calls are exercised on windows-latest in CI.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import string
from pathlib import Path

import pytest

from agent import appinfo, datafolder
from agent.config import SECRET_ENV_KEYS
from agent.security.auth import hash_password
from installer import detect, engine, fileops, layout, restorepoint, uninstall
from installer import serveruser as serveruser_setup
from installer import system as installer_system
from installer.engine import Choices, Engine
from installer.progress import Progress

PROJECT = Path(__file__).resolve().parent.parent
PASSWORD = "a secret password 9"


class FakeSystem:
    """Stands in for installer.system.System."""

    host = "127.0.0.1"
    tailscale: str | None = None

    def __init__(self):
        self.running = False
        self.hosts_asked: list[str] = []
        self.calls: list[tuple] = []
        self.servers = [{"id": "main", "name": "Survival", "state": "OFFLINE"}]
        self.fail_start = False
        self.start_count = 0
        self.task_launch = None
        self.task_enabled = True
        self.other_setup_running = False

    def is_admin(self):
        return True

    def hold_setup_lock(self):
        return not self.other_setup_running

    def agent_answers(self, port, tls=True):
        self.hosts_asked.append(self.host)
        return self.running

    def wait_for_agent(self, port, tls, timeout=90.0):
        self.hosts_asked.append(self.host)
        return self.running

    def tailscale_address(self):
        return self.tailscale

    def api(self, port, tls, token, method, path, body=None):
        self.calls.append(("api", method, path, body))
        if path == "/servers":
            return {"servers": self.servers}
        if path.endswith("/server/stop"):
            for row in self.servers:
                row["state"] = "OFFLINE"
        return {"ok": True}

    def remove_after_exit(self, setup_exe, folder):
        self.calls.append(("remove_after_exit", str(setup_exe), str(folder)))

    def stop_agent(self, port, tls):
        self.calls.append(("stop_agent",))
        self.running = False
        return True

    def pause_startup(self):
        self.calls.append(("pause_startup",))
        self.task_enabled = False
        return True

    def resume_startup(self):
        self.calls.append(("resume_startup",))
        self.task_enabled = True
        return True

    def start_agent(self):
        self.calls.append(("start_agent",))
        if not self.task_enabled:
            # Like schtasks /Run on a disabled task.
            raise installer_system.SystemError_("the startup task is disabled")
        self.start_count += 1
        # A failing update: the new version never answers, the old one does.
        self.running = not (self.fail_start and self.start_count == 1)

    def register_startup(self, launch, mode):
        self.calls.append(("register_startup", launch["command"], mode))
        self.task_launch = {**launch, "mode": mode}
        self.task_enabled = True  # schtasks /Create makes an enabled task
        return {}

    def previous_startup_launch(self):
        return self.task_launch

    def firewall(self, script, port, redirect_port, remove=False):
        self.calls.append(("firewall", port))

    def server_ports(self, script, ports):
        self.calls.append(("server_ports", tuple(ports)))

    def register_updater_task(self, program_dir, reopen=True):
        self.calls.append(("updater_task", str(program_dir), reopen))

    def create_shortcuts(self, program_dir, folder=None, desktop=False, app_link=True):
        self.calls.append(("shortcuts", folder, desktop))
        self.app_link = app_link
        return ["Command Block.lnk"]

    def write_uninstall_entry(self, program_dir, version, size_kb, per_user=False):
        self.calls.append(("uninstall_entry", version, per_user))

    def open_at_sign_in(self, program_dir):
        self.calls.append(("open_at_sign_in", program_dir))

    def remove_user_entries(self):
        self.calls.append(("remove_user_entries",))

    def sign_out_here(self):
        self.calls.append(("sign_out_here",))
        return ["signed this device out on 100.64.0.1"], []

    def relaunch_as_admin(self, program, arguments):
        self.calls.append(("relaunch_as_admin", str(program), arguments))
        return True

    def secure_data_folder(self, root):
        Path(root).mkdir(parents=True, exist_ok=True)

    def install_msi(self, command):
        self.calls.append(("msi", command))

    def make_server_user(self, name, password):
        self.calls.append(("make_server_user", name))
        self.server_user_password = password

    def remove_server_user(self, name):
        self.calls.append(("remove_server_user", name))

    starter_running = False

    def current_user_sid(self):
        return "S-1-5-21-1-2-3-1001"

    def install_starter(self, program_dir, password, agent_user):
        self.calls.append(("install_starter", str(program_dir), agent_user))
        self.starter_password = password
        self.starter_running = True

    def remove_starter(self):
        self.calls.append(("remove_starter",))
        self.starter_running = False

    def stop_starter(self):
        self.calls.append(("stop_starter",))
        was, self.starter_running = self.starter_running, False
        return was

    def start_starter(self):
        self.calls.append(("start_starter",))
        self.starter_running = True

    def remove_startup(self):
        self.calls.append(("remove_startup",))

    def remove_updater_task(self):
        self.calls.append(("remove_updater_task",))

    def remove_shortcuts(self):
        self.calls.append(("remove_shortcuts",))

    def remove_uninstall_entry(self):
        self.calls.append(("remove_uninstall_entry",))

    def remove_alerts_entry(self):
        self.calls.append(("remove_alerts_entry",))

    def remove_old_startup(self):
        self.calls.append(("remove_old_startup",))

    def remove_old_names(self):
        self.calls.append(("remove_old_names",))

    def open_as_user(self, program):
        self.calls.append(("open_as_user", str(program)))

    def close_app(self):
        self.calls.append(("close_app",))

    def reopen_app(self, program_dir=None):
        self.calls.append(("reopen_app", program_dir))

    def called(self, name):
        return [c for c in self.calls if c[0] == name]


@pytest.fixture(autouse=True)
def clean_secrets(monkeypatch):
    """Loading a .env puts its values in the environment; registering the
    keys here takes them out again after each test."""
    for key in SECRET_ENV_KEYS:
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    monkeypatch.setattr("agent.tailscale.tailscale_binary", lambda: None)


@pytest.fixture(autouse=True)
def user_profile(tmp_path, monkeypatch):
    """The person's own folders, where a copy for connecting only goes."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))


@pytest.fixture
def program_files(tmp_path):
    """What the new version's setup.exe unpacks: a stand-in program folder."""
    folder = tmp_path / "payload"
    (folder / "_internal" / "config").mkdir(parents=True)
    (folder / "CommandBlockAgent.exe").write_bytes(b"new agent")
    (folder / "CommandBlock.exe").write_bytes(b"new desktop app")
    (folder / "mcsc.exe").write_bytes(b"new cli")
    (folder / "_internal" / "lib.bin").write_bytes(b"x" * 5000)
    shutil.copy(
        PROJECT / "config" / "config.example.yaml",
        folder / "_internal" / "config" / "config.example.yaml",
    )
    return folder


@pytest.fixture
def places(tmp_path):
    return {"program": tmp_path / "Program Files" / layout.PRODUCT, "data": tmp_path / "data"}


def assert_env_kept(new: str, old: str) -> None:
    """Every line of the old .env is kept as it was; the only lines added
    are this PC's meeting point id and secret, which setup makes so the
    certificate can carry the PC's name."""
    from agent.meetingpoint import PC_ID, PC_ID_ENV, SECRET, SECRET_ENV

    assert new.startswith(old)
    added = dict(line.split("=", 1) for line in new[len(old) :].splitlines())
    assert set(added) <= {PC_ID_ENV, SECRET_ENV}
    if added:
        assert PC_ID.fullmatch(added[PC_ID_ENV]) and SECRET.fullmatch(added[SECRET_ENV])


def make_server(tmp_path, name="Survival") -> Path:
    server = tmp_path / name
    server.mkdir()
    (server / "fabric-server-launch.jar").write_bytes(b"jar")
    (server / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
    return server


def make_setup_ps1_install(tmp_path, data_root: Path) -> Path:
    """An older install made with setup.ps1: a project folder with .venv,
    config/config.yaml (two servers, data in data_root), .env with a
    password, and a backup in the database."""
    project = tmp_path / "minecraft-server-controller"
    (project / "agent").mkdir(parents=True)
    (project / "agent" / "main.py").write_text("# the agent\n", encoding="utf-8")
    (project / "agent" / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
    (project / ".venv").mkdir()
    (project / "config").mkdir()
    one, two = make_server(tmp_path, "One"), make_server(tmp_path, "Two")
    (project / "config" / "config.yaml").write_text(
        "# my settings\n"
        f"paths:\n  data_dir: '{data_root}'\n"
        "servers:\n"
        f"  - id: one\n    name: One\n    directory: '{one}'\n"
        f"  - id: two\n    name: Two\n    directory: '{two}'\n    port: 25566\n",
        encoding="utf-8",
    )
    (project / ".env").write_text(
        f"MCSC_ADMIN_USERNAME=admin\nMCSC_ADMIN_PASSWORD_HASH={hash_password(PASSWORD)}\n"
        "MCSC_API_TOKEN=token-from-the-old-install\n",
        encoding="utf-8",
    )
    data_root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(data_root / "mcsc.sqlite3")
    db.execute("CREATE TABLE backups (id INTEGER PRIMARY KEY, path TEXT)")
    db.execute("INSERT INTO backups (path) VALUES ('backup-1.zip')")
    db.commit()
    db.close()
    (data_root / "backups").mkdir()
    (data_root / "backups" / "backup-1.zip").write_bytes(b"world")
    return project


def make_installer_copy(places, version="1.0.0", servers=1) -> detect.Found:
    """An install made by an earlier release of this installer."""
    program, data = places["program"], places["data"]
    program.mkdir(parents=True)
    (program / "CommandBlockAgent.exe").write_bytes(b"old agent")
    (program / "install.json").write_text(
        json.dumps({"product": layout.PRODUCT, "version": version, "data_root": str(data)}),
        encoding="utf-8",
    )
    (data / "config").mkdir(parents=True)
    entries = "".join(
        f"  - id: s{i}\n    name: S{i}\n    directory: '{data / f's{i}'}'\n" for i in range(servers)
    )
    (data / "config" / "config.yaml").write_text(
        f"paths:\n  data_dir: '{data}'\nservers:\n{entries}", encoding="utf-8"
    )
    (data / "config" / ".env").write_text(
        f"MCSC_ADMIN_PASSWORD_HASH={hash_password(PASSWORD)}\nMCSC_API_TOKEN=tok-1234567\n",
        encoding="utf-8",
    )
    db = sqlite3.connect(data / "mcsc.sqlite3")
    db.execute("CREATE TABLE t (v TEXT)")
    db.execute("INSERT INTO t VALUES ('before')")
    db.commit()
    db.close()
    found = detect.classify(program)
    assert found is not None
    return found


def run_engine(choices, program_files, system=None, version="1.2.0"):
    system = system or FakeSystem()
    eng = Engine(choices, program_files, system=system, version=version)
    return eng, eng.run(), system


# ====================================================================
# finding old copies
# ====================================================================
def test_a_setup_ps1_install_is_found_and_described(tmp_path, places):
    project = make_setup_ps1_install(tmp_path, places["data"])
    found = detect.find_installs(
        task_folder=project, data_root=places["data"], places=[tmp_path / "nowhere"]
    )
    assert len(found) == 1
    assert found[0].kind == detect.PROJECT
    assert found[0].version == "1.0.0"
    assert found[0].server_count == 2
    assert found[0].used_by_startup_task
    assert found[0].legacy  # its agent/__init__.py doesn't name Command Block
    assert found[0].describe() == "We found Minecraft Server Controller 1.0.0 with 2 servers."


def test_several_copies_list_the_startup_task_one_first(tmp_path, places):
    project = make_setup_ps1_install(tmp_path, places["data"])
    installed = make_installer_copy(places)
    found = detect.find_installs(
        task_folder=installed.program_dir, places=[project], data_root=tmp_path / "x"
    )
    assert [f.kind for f in found] == [detect.INSTALLER, detect.PROJECT]
    assert found[0].used_by_startup_task and not found[1].used_by_startup_task


def test_a_folder_that_is_not_the_app_is_not_mistaken_for_one(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text("x: 1\n")
    assert detect.classify(tmp_path) is None
    assert detect.classify(tmp_path / "missing") is None


# ====================================================================
# moving a setup.ps1 install
# ====================================================================
def test_a_setup_ps1_install_is_moved_verified_and_left_in_place(tmp_path, places, program_files):
    project = make_setup_ps1_install(tmp_path, places["data"])
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    found = detect.classify(project)
    action, _ = engine.decide_action(found, "1.2.0")
    assert action == engine.MIGRATE
    choices = Choices(
        action=action, program_dir=places["program"], data_root=places["data"], found=found
    )
    eng, result, system = run_engine(choices, program_files)
    assert result.ok, result.message + result.details

    # settings and password copied exactly; the backup and database kept
    moved = places["data"] / "config"
    # (Making the certificate this old copy never had then saved its paths,
    # which keeps the file as it was copied in config.yaml.original.)
    copied = moved / "config.yaml.original"
    assert copied.read_bytes() == (project / "config" / "config.yaml").read_bytes()
    assert detect.count_servers(moved / "config.yaml") == 2
    assert_env_kept((moved / ".env").read_text(), (project / ".env").read_text())
    assert (places["data"] / "backups" / "backup-1.zip").read_bytes() == b"world"
    # the old folder is untouched
    assert {p: p.read_bytes() for p in project.rglob("*") if p.is_file()} == before
    # the startup task points at the new copy
    assert system.called("register_startup")[-1][1] == str(
        places["program"] / "CommandBlockAgent.exe"
    )
    # the cleanup card has what it needs
    record = json.loads((places["data"] / engine.OLD_COPY_RECORD).read_text())
    assert record["path"] == str(project)
    # and the new copy knows where its data is
    installed = json.loads((places["program"] / "install.json").read_text())
    assert installed == {
        "product": layout.PRODUCT,
        "version": "1.2.0",
        "data_root": str(places["data"]),
        "installed_by": "installer",
        "start_with_pc": True,
        "allow_devices": True,
        "server_ports_only": True,
    }
    assert detect.classify(places["program"]).kind == detect.INSTALLER


# ====================================================================
# the app from before the rename to Command Block
# ====================================================================
def make_old_installer_copy(tmp_path, monkeypatch, version="1.4.0", migration=None):
    """An install made by the installer before the rename: Program Files and
    ProgramData folders under the old name, no product in install.json."""
    from agent.config import old_data_root

    monkeypatch.setenv("ProgramW6432", str(tmp_path / "Program Files"))
    program = layout.default_program_dir(layout.OLD_PRODUCT)
    data = old_data_root()
    program.mkdir(parents=True)
    (program / "MinecraftServerController.exe").write_bytes(b"old agent")
    (program / "install.json").write_text(
        json.dumps({"version": version, "data_root": str(data)}), encoding="utf-8"
    )
    (data / "config").mkdir(parents=True)
    server = make_server(tmp_path)
    (data / "config" / "config.yaml").write_text(
        f"servers:\n  - id: s0\n    name: S0\n    directory: '{server}'\n", encoding="utf-8"
    )
    (data / "config" / ".env").write_text(
        f"MCSC_ADMIN_PASSWORD_HASH={hash_password(PASSWORD)}\nMCSC_API_TOKEN=tok-1234567\n",
        encoding="utf-8",
    )
    from agent.database.db import MIGRATIONS, Database

    Database(data / "mcsc.sqlite3").close()
    if migration is not None:
        db = sqlite3.connect(data / "mcsc.sqlite3")
        db.execute("INSERT INTO schema_version VALUES (?, 0)", (migration,))
        db.commit()
        db.close()
    assert max(n for n, _ in MIGRATIONS) > 0
    return program, data


def test_the_old_app_is_found_under_its_old_names(tmp_path, monkeypatch):
    program, data = make_old_installer_copy(tmp_path, monkeypatch)
    found = detect.find_installs(places=[])
    assert [f.program_dir for f in found] == [program]
    assert found[0].legacy and found[0].data_root == data
    assert found[0].describe() == "We found Minecraft Server Controller 1.4.0 with 1 server."


def test_the_old_app_is_upgraded_whatever_its_version(tmp_path, monkeypatch, program_files):
    program, data = make_old_installer_copy(tmp_path, monkeypatch, version="1.4.0")
    found = detect.find_installs(places=[])[0]
    action, why = engine.decide_action(found, "0.9.0")
    assert action == engine.MIGRATE and layout.OLD_PRODUCT in why
    new_program = layout.default_program_dir()
    choices = Choices(action=action, program_dir=new_program, found=found)
    assert choices.data_root != data
    _, result, system = run_engine(choices, program_files, version="0.9.0")
    assert result.ok, result.message + result.details
    # settings copied into the new data folder; the database is the agent's to move
    root = choices.data_root
    assert_env_kept((root / "config" / ".env").read_text(), (data / "config" / ".env").read_text())
    assert (data / "mcsc.sqlite3").is_file()
    assert (new_program / "CommandBlock.exe").read_bytes() == b"new desktop app"
    installed = json.loads((new_program / "install.json").read_text())
    assert installed["product"] == layout.PRODUCT and installed["data_root"] == str(root)
    # the old startup task can't start the old copy again, and the rest of
    # its names go once the new copy answers
    names = [c[0] for c in system.calls]
    assert names.index("remove_old_startup") < names.index("register_startup")
    assert names.index("remove_old_names") > names.index("start_agent")
    assert not program.exists()
    assert not (root / engine.OLD_COPY_RECORD).exists()

    from agent.config import Config

    config = Config.load(root / "config" / "config.yaml", root / "config" / ".env")
    assert config.legacy_data_dir == data
    moved = datafolder.apply_at_startup(config)
    assert moved is not None and moved.ok, moved.message
    assert (root / "mcsc.sqlite3").is_file()


def test_an_old_program_folder_holding_a_server_is_kept(tmp_path, monkeypatch, program_files):
    program, data = make_old_installer_copy(tmp_path, monkeypatch)
    server = make_server(program, "servers")
    (data / "config" / "config.yaml").write_text(
        f"servers:\n  - id: s0\n    name: S0\n    directory: '{server}'\n", encoding="utf-8"
    )
    found = detect.find_installs(places=[])[0]
    choices = Choices(action=engine.MIGRATE, program_dir=layout.default_program_dir(), found=found)
    _, result, _ = run_engine(choices, program_files, version="0.9.0")
    assert result.ok, result.message + result.details
    assert (server / "server.properties").is_file()


def test_the_old_app_with_newer_data_is_refused(tmp_path, monkeypatch):
    from agent.database.db import MIGRATIONS

    newer = max(n for n, _ in MIGRATIONS) + 1
    make_old_installer_copy(tmp_path, monkeypatch, migration=newer)
    found = detect.find_installs(places=[])[0]
    with pytest.raises(engine.Refused) as refused:
        engine.decide_action(found, "0.9.0")
    assert "newer version" in refused.value.message


def test_a_first_release_setup_ps1_copy_moves_its_data_on_the_first_start(tmp_path, program_files):
    """The old app's only release (1.1.0): one server, its data and logs in
    the server folder's mcsc-data, an empty agent/__init__.py."""
    project = tmp_path / "minecraft-server-controller"
    (project / "agent").mkdir(parents=True)
    (project / "agent" / "main.py").write_text("# the agent\n", encoding="utf-8")
    (project / "agent" / "__init__.py").write_text("", encoding="utf-8")
    (project / ".venv").mkdir()
    (project / "config").mkdir()
    server = make_server(tmp_path)
    (project / "config" / "config.yaml").write_text(
        f"server:\n  directory: '{server}'\npaths:\n  data_dir: ''\n", encoding="utf-8"
    )
    (project / ".env").write_text(
        f"MCSC_ADMIN_PASSWORD_HASH={hash_password(PASSWORD)}\nMCSC_API_TOKEN=tok-old-123456\n",
        encoding="utf-8",
    )
    old = server / "mcsc-data"
    (old / "logs").mkdir(parents=True)
    (old / "logs" / "agent.log").write_text("old log", encoding="utf-8")
    db = sqlite3.connect(old / "mcsc.sqlite3")
    db.execute("CREATE TABLE backups (id INTEGER PRIMARY KEY, path TEXT)")
    db.execute("INSERT INTO backups (path) VALUES (?)", (str(old / "backups" / "b.zip"),))
    db.commit()
    db.close()
    (old / "backups").mkdir()
    (old / "backups" / "b.zip").write_bytes(b"world")
    found = detect.classify(project)
    assert found is not None and found.legacy and found.version is None
    action, _ = engine.decide_action(found, "0.9.0")
    assert action == engine.MIGRATE
    choices = Choices(action=action, program_dir=tmp_path / "Program Files" / "CB", found=found)
    _, result, _ = run_engine(choices, program_files, version="0.9.0")
    assert result.ok, result.message + result.details

    from agent.config import Config

    root = choices.data_root
    config = Config.load(root / "config" / "config.yaml", root / "config" / ".env")
    moved = datafolder.apply_at_startup(config)
    assert moved is not None and moved.ok, moved.message
    assert (root / "backups" / "b.zip").read_bytes() == b"world"
    assert (root / "logs" / "agent.log").read_text(encoding="utf-8") == "old log"
    db = sqlite3.connect(root / "mcsc.sqlite3")
    (path,) = db.execute("SELECT path FROM backups").fetchone()
    db.close()
    assert path == str(root / "backups" / "b.zip")


# ====================================================================
# updating an installer copy
# ====================================================================
def test_an_installer_copy_is_updated_keeping_everything(tmp_path, places, program_files):
    found = make_installer_copy(places, "1.0.0", servers=2)
    env_before = found.env_path.read_text()
    system = FakeSystem()
    system.running = True
    system.servers = [{"id": "s0", "name": "S0", "state": "ONLINE"}]
    system.task_launch = {
        "command": str(places["program"] / "CommandBlockAgent.exe"),
        "arguments": "--launched-by task",
        "working_directory": str(places["program"]),
        "mode": "logon",
    }
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    assert (places["program"] / "CommandBlockAgent.exe").read_bytes() == b"new agent"
    assert (places["program"] / "CommandBlock.exe").read_bytes() == b"new desktop app"
    assert not (places["program"].with_name(layout.PRODUCT + ".previous")).exists()
    # passwords and phone alert keys kept: phones keep getting alerts
    assert_env_kept(found.env_path.read_text(), env_before)
    # the running server was stopped cleanly first and started again after
    paths = [c[2] for c in system.called("api")]
    assert "/servers/s0/server/stop" in paths and "/servers/s0/server/start" in paths
    assert paths.index("/servers/s0/server/stop") < paths.index("/servers/s0/server/start")
    # how it starts with Windows was already answered, so it is kept
    assert system.called("register_startup")[-1][2] == "logon"
    # a restore point was saved
    point = restorepoint.latest(places["data"])
    assert point is not None and point.version == "1.0.0"
    assert set(point.manifest["files"]) == {"config.yaml", ".env", "database.sqlite3"}


@pytest.mark.parametrize("fails", [False, True])
def test_an_update_from_the_app_closes_the_desktop_app_and_opens_it_again(
    places, program_files, fails
):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    system.fail_start = fails
    choices = Choices(
        action=engine.UPDATE,
        program_dir=places["program"],
        data_root=places["data"],
        found=found,
        from_app=True,
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok is not fails
    names = [c[0] for c in system.calls]
    # Shut before its folder is swapped, opened again even after a roll back.
    assert names.index("close_app") < names.index("reopen_app")


def test_the_reopen_task_opens_the_app_in_the_persons_session_with_normal_rights():
    from installer.system import updater_task_xml

    xml = updater_task_xml(
        "PC\\mark",
        "C:\\Program Files\\Command Block\\CommandBlock.exe",
        "C:\\Program Files\\Command Block",
        name=layout.REOPEN_TASK,
        arguments="--after-update",
        logon="InteractiveToken",
        run_level="LeastPrivilege",
    )
    assert "<LogonType>InteractiveToken</LogonType>" in xml
    assert "<RunLevel>LeastPrivilege</RunLevel>" in xml
    assert "CommandBlock.exe</Command>" in xml and "<Arguments>--after-update<" in xml


def test_an_update_from_the_setup_window_leaves_opening_to_its_button(places, program_files):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok and system.called("close_app") and not system.called("reopen_app")


def test_an_update_points_only_the_picked_servers_at_the_new_java(places, program_files):
    found = make_installer_copy(places, "1.0.0", servers=2)
    java = r"C:\Program Files\Eclipse Adoptium\jre-21\bin\java.exe"
    choices = Choices(
        action=engine.UPDATE,
        program_dir=places["program"],
        data_root=places["data"],
        found=found,
        java_path=java,
        java_servers=["s1", "gone"],
    )
    _, result, _ = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    from agent.config import Config

    config = Config.load(found.config_path, found.env_path)
    assert config.server_settings("s1").java == java
    assert config.server_settings("s0").java == "java"  # not picked: unchanged


def test_the_same_version_again_is_a_repair(places):
    found = make_installer_copy(places, "1.2.0")
    assert engine.decide_action(found, "1.2.0")[0] == engine.REPAIR


def test_going_backwards_is_refused_before_anything_changes(tmp_path, places, program_files):
    found = make_installer_copy(places, "2.0.0")
    with pytest.raises(engine.Refused) as refused:
        engine.decide_action(found, "1.2.0")
    assert "can't go back" in refused.value.message
    before = {p: p.read_bytes() for p in places["data"].rglob("*") if p.is_file()}
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, system = run_engine(choices, program_files)
    assert not result.ok and result.failed_step == "check"
    assert result.rolled_back is None  # nothing had been changed
    after = {
        p: p.read_bytes()
        for p in places["data"].rglob("*")
        if p.is_file() and "logs" not in p.parts and "updates" not in p.parts
    }
    assert after == before
    assert (places["program"] / "CommandBlockAgent.exe").read_bytes() == b"old agent"
    assert not system.called("stop_agent")


# ====================================================================
# a failed update rolls back by itself
# ====================================================================
def test_a_failed_update_rolls_back_to_the_restore_point(tmp_path, places, program_files):
    found = make_installer_copy(places, "1.0.0")
    config_before = found.config_path.read_bytes()
    env_before = found.env_path.read_bytes()
    system = FakeSystem()
    system.running = True
    system.fail_start = True  # the new version never answers

    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    eng = Engine(choices, program_files, system=system, version="1.2.0")
    # Pretend the new version changed the database before it failed.
    real_start = system.start_agent

    def start_and_touch():
        if system.start_count == 0:
            db = sqlite3.connect(places["data"] / "mcsc.sqlite3")
            db.execute("UPDATE t SET v = 'after'")
            db.commit()
            db.close()
        real_start()

    system.start_agent = start_and_touch
    result = eng.run()

    assert not result.ok and result.failed_step == "verify"
    assert result.rolled_back is True, result.rollback_detail
    assert "started the previous version again" in result.rollback_detail
    assert (places["program"] / "CommandBlockAgent.exe").read_bytes() == b"old agent"
    assert found.config_path.read_bytes() == config_before
    assert found.env_path.read_bytes() == env_before
    db = sqlite3.connect(places["data"] / "mcsc.sqlite3")
    assert db.execute("SELECT v FROM t").fetchone()[0] == "before"
    db.close()
    snapshot = eng.progress.snapshot()
    assert snapshot["failed"]["key"] == "verify"
    assert not snapshot["finished"]
    # the apps can tell what happened once it is back
    last = json.loads((places["data"] / "updates" / engine.UPDATE_RESULT).read_text())
    assert last["ok"] is False and last["rolled_back"] is True


def test_the_startup_task_cannot_start_the_old_copy_while_it_is_replaced(places, program_files):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    enabled_while_copying = []
    real_close = system.close_app

    def close_and_check():
        enabled_while_copying.append(system.task_enabled)
        real_close()

    system.close_app = close_and_check
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)

    assert result.ok, result.message
    assert enabled_while_copying == [False]
    names = [c[0] for c in system.calls]
    assert names.index("pause_startup") < names.index("stop_agent")
    assert system.task_enabled


def test_a_rolled_back_update_turns_the_startup_task_back_on(places, program_files):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    system.fail_start = True
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)

    assert result.rolled_back is True, result.rollback_detail
    assert system.task_enabled
    names = [c[0] for c in system.calls]
    last_stop = len(names) - 1 - names[::-1].index("stop_agent")
    assert "pause_startup" in names[:last_stop]
    assert names.index("resume_startup", last_stop) < len(names) - 1 - names[::-1].index(
        "start_agent"
    )


def test_a_roll_back_that_fails_halfway_still_turns_the_startup_task_back_on(
    places, program_files, monkeypatch
):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    system.fail_start = True

    def broken(point):
        raise OSError("the settings copy is gone")

    monkeypatch.setattr(engine.restorepoint, "restore", broken)
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)

    assert result.rolled_back is False
    assert system.task_enabled


def test_an_update_that_crashes_turns_the_startup_task_back_on(places, program_files):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True

    def crash(port, tls):
        raise RuntimeError("something nobody expected")

    system.stop_agent = crash
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)

    assert not result.ok and "unexpected" in result.message
    assert system.task_enabled


def test_an_update_failing_before_anything_changed_turns_the_startup_task_back_on(
    places, program_files
):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True

    def refuse(port, tls):
        system.calls.append(("stop_agent",))
        return False

    system.stop_agent = refuse
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)

    assert not result.ok
    assert system.called("pause_startup")
    assert system.task_enabled


# ====================================================================
# a new install, and its log
# ====================================================================
def test_a_new_install_sets_everything_up(tmp_path, places, program_files):
    server = make_server(tmp_path)
    system = FakeSystem()
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        servers=[{"folder": str(server), "name": "Survival", "color": "teal"}],
        password=PASSWORD,
        java_path="/opt/java/bin/java",
    )
    system.running = False
    original_start = system.start_agent

    def start():
        original_start()
        system.servers = [{"id": "survival", "name": "Survival", "state": "OFFLINE"}]

    system.start_agent = start
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    env = (places["data"] / "config" / ".env").read_text()
    assert "MCSC_ADMIN_PASSWORD_HASH=scrypt$" in env
    assert PASSWORD not in env
    config = (places["data"] / "config" / "config.yaml").read_text()
    assert str(server) in config and "path\\to" not in config
    assert system.called("firewall") and system.called("shortcuts")
    # One rule for the server's own port in place of "allow Java everywhere".
    assert ("server_ports", (("tcp", 25565),)) in system.calls
    assert system.called("register_startup")[-1][2] == "boot"
    assert ("api", "PUT", "/servers/survival/color", {"color": "teal"}) in system.calls


def test_server_port_rules_are_an_offer_that_never_stops_the_install(
    tmp_path, places, program_files
):
    from installer.system import SystemError_

    server = make_server(tmp_path)
    (server / "server.properties").write_text("server-port=25570\n", encoding="utf-8")
    system = FakeSystem()

    def refuse(script, ports):
        system.calls.append(("server_ports", tuple(ports)))
        raise SystemError_("Windows said no.", "firewall.ps1 exited 1")

    system.server_ports = refuse
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        servers=[{"folder": str(server), "name": "Survival"}],
        password=PASSWORD,
    )
    eng, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    assert ("server_ports", (("tcp", 25570),)) in system.calls
    assert any("one rule per server port" in note for note in eng.notes)
    assert system.called("firewall"), "the agent's own rule is still made"

    kept = FakeSystem()
    choices.server_ports_only = False
    run_engine(choices, program_files, kept)
    assert not kept.called("server_ports")


def test_a_new_install_with_no_server_yet_keeps_the_java_for_the_first_one(places, program_files):
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        password=PASSWORD,
        java_path="/opt/java21/bin/java",
    )
    _, result, _ = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    from agent.config import Config

    config = Config.load(places["data"] / "config" / "config.yaml")
    # New servers made in the apps copy the first entry's Java.
    assert config.server.java == "/opt/java21/bin/java"


def test_a_failed_install_log_names_the_step_and_holds_no_secrets(tmp_path, places, program_files):
    server = make_server(tmp_path)
    system = FakeSystem()

    def refuse(script, port, redirect_port, remove=False):
        from installer.system import SystemError_

        raise SystemError_(
            f"Couldn't open port {port} because another program is using it.",
            f"firewall.ps1 exited 1 while handling {PASSWORD}",
        )

    system.firewall = refuse
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        servers=[{"folder": str(server), "name": "Survival"}],
        password=PASSWORD,
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert not result.ok and result.failed_step == "firewall"
    assert "another program is using it" in result.message
    text = Path(result.log_path).read_text()
    events = [json.loads(line) for line in text.splitlines()]
    failed = [e for e in events if e["event"] == "step_failed"]
    assert failed and failed[0]["step"] == "firewall"
    assert "exited 1" in failed[0]["error"]
    env = (places["data"] / "config" / ".env").read_text()
    password_hash = next(
        line.split("=", 1)[1] for line in env.splitlines() if line.startswith("MCSC_ADMIN_PASSWORD")
    )
    token = next(line.split("=", 1)[1] for line in env.splitlines() if line.startswith("MCSC_API"))
    for secret in (PASSWORD, password_hash, token):
        assert secret not in text
    assert PASSWORD not in result.details


def test_install_logs_keep_the_last_few(tmp_path):
    from installer.installlog import InstallLog

    for _ in range(layout.KEEP_INSTALL_LOGS + 3):
        InstallLog(tmp_path).write("x")
    assert len(list(tmp_path.glob("install-*.log"))) == layout.KEEP_INSTALL_LOGS


# ====================================================================
# the progress bar never lies
# ====================================================================
def test_progress_moves_only_for_finished_or_measured_work():
    progress = Progress()
    progress.add("a", "Copying", 30)
    progress.add("b", "Checking", 10)
    assert progress.snapshot()["percent"] == 0
    progress.start("a")
    snap = progress.snapshot()
    assert snap["indeterminate"] and snap["current"] == "Copying" and snap["percent"] == 0
    progress.advance("a", 50, 100)
    snap = progress.snapshot()
    assert not snap["indeterminate"] and snap["percent"] == pytest.approx(37.5)
    progress.finish("a")
    progress.start("b")
    snap = progress.snapshot()
    assert snap["percent"] == 75 and snap["indeterminate"] and snap["current"] == "Checking"
    progress.fail("b", "It didn't answer.")
    with pytest.raises(RuntimeError):
        progress.complete()  # never "Done" after a failure
    assert not progress.snapshot()["finished"]


def test_done_appears_only_after_every_step_passed():
    progress = Progress()
    progress.add("a", "A", 1)
    with pytest.raises(RuntimeError):
        progress.complete()
    progress.start("a")
    progress.finish("a")
    progress.complete()
    assert progress.snapshot() | {} and progress.snapshot()["finished"]
    assert progress.snapshot()["percent"] == 100


def test_the_setup_file_checks_every_file_it_unpacks(tmp_path):
    from installer import bootstrap
    from scripts.build_installer import make_payload

    program = tmp_path / "dist" / "CommandBlock"
    (program / "desktop" / "images").mkdir(parents=True)
    (program / "mcsc.exe").write_bytes(b"MZ program")
    (program / "desktop" / "images" / "app.ico").write_text("ico", encoding="utf-8")
    archive, manifest = make_payload(program, tmp_path / "payload")
    listed = json.loads(manifest.read_text(encoding="utf-8"))
    assert sorted(listed["files"]) == ["program/desktop/images/app.ico", "program/mcsc.exe"]

    unpacked = bootstrap.unpack(archive, listed, tmp_path / "out")
    assert (unpacked / "mcsc.exe").read_bytes() == b"MZ program"

    listed["files"]["program/mcsc.exe"] = "0" * 64
    with pytest.raises(RuntimeError, match="damaged"):
        bootstrap.unpack(archive, listed, tmp_path / "again")


def test_the_setup_file_carries_no_tests_or_build_scripts(tmp_path):
    from scripts.build_installer import make_payload

    (tmp_path / "CommandBlock" / "_internal" / "tests").mkdir(parents=True)
    with pytest.raises(SystemExit, match="must not ship: _internal/tests"):
        make_payload(tmp_path / "CommandBlock", tmp_path / "payload")


def test_the_setup_file_refuses_paths_outside_its_folder(tmp_path):
    import zipfile

    from installer import bootstrap

    archive = tmp_path / "payload.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(RuntimeError, match="unsafe path"):
        bootstrap.unpack(archive, {"files": {}}, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_a_setup_file_that_cant_unpack_during_an_app_update_says_so_and_reopens_the_app(
    tmp_path, places, monkeypatch
):
    from installer import bootstrap

    make_installer_copy(places, "1.0.0")
    shown, reopened = [], []
    monkeypatch.setattr(bootstrap, "bundle_dir", lambda: tmp_path / "empty")  # no payload
    monkeypatch.setattr(bootstrap, "message", shown.append)
    monkeypatch.setattr(bootstrap, "reopen_app", lambda: reopened.append(True))
    monkeypatch.setattr(
        "sys.argv",
        [
            "setup.exe",
            bootstrap.RELAUNCHED,
            "--update",
            "--quiet",
            "--from-app",
            "--program-dir",
            str(places["program"]),
        ],
    )

    assert bootstrap.main() == 3
    assert shown == []  # nobody sees a box under the update task
    assert reopened == [True]
    last = json.loads((places["data"] / "updates" / engine.UPDATE_RESULT).read_text())
    assert last["ok"] is False and last["from_app"] is True
    assert last["failed_step"] == "unpack" and "couldn't be opened" in last["message"]


def test_a_setup_that_cant_start_during_an_app_update_says_so_and_reopens_the_app(
    tmp_path, places, monkeypatch
):
    from installer import bootstrap

    make_installer_copy(places, "1.0.0")
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle" / "payload.json").write_text('{"version": "2.0.0"}')
    reopened = []
    monkeypatch.setattr(bootstrap, "bundle_dir", lambda: tmp_path / "bundle")
    monkeypatch.setattr(bootstrap, "unpack", lambda *a: tmp_path / "program")
    monkeypatch.setattr(bootstrap, "reopen_app", lambda program=None: reopened.append(program))

    def blocked(*a, **k):
        raise OSError("blocked by antivirus")

    monkeypatch.setattr(bootstrap.subprocess, "call", blocked)
    monkeypatch.setattr(
        "sys.argv",
        [
            "setup.exe",
            bootstrap.RELAUNCHED,
            "--update",
            "--quiet",
            "--from-app",
            "--program-dir",
            str(places["program"]),
        ],
    )

    assert bootstrap.main() == 3
    assert reopened == [None]
    last = json.loads((places["data"] / "updates" / engine.UPDATE_RESULT).read_text())
    assert last["ok"] is False and last["version"] == "2.0.0"
    assert "blocked by antivirus" in last["message"]


def test_a_failed_update_of_a_connect_only_copy_opens_the_app_itself(places, monkeypatch):
    from installer import bootstrap

    make_installer_copy(places, "1.0.0")
    record = json.loads((places["program"] / "install.json").read_text())
    (places["program"] / "install.json").write_text(json.dumps({**record, "connect_only": True}))
    reopened = []
    monkeypatch.setattr(bootstrap, "reopen_app", lambda program=None: reopened.append(program))

    bootstrap.update_failed(["--program-dir", str(places["program"])], "2.0.0", "broken")
    assert reopened == [places["program"]]  # a connect-only copy has no reopen task


def test_the_setup_file_names_the_same_places_as_the_installer():
    from installer import bootstrap

    assert bootstrap.REOPEN_TASK == layout.REOPEN_TASK
    assert bootstrap.RESULT_FILE == engine.UPDATE_RESULT
    assert bootstrap.DESKTOP_EXE == appinfo.DESKTOP_EXE
    assert layout.updates_dir(Path("x")) == Path("x") / bootstrap.UPDATES


def test_a_crash_outside_the_steps_still_ends_with_a_result_and_reopens_the_app(
    places, program_files, monkeypatch
):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    reopened = []
    system.reopen_app = lambda program_dir=None: reopened.append(True)
    choices = Choices(
        action=engine.UPDATE,
        program_dir=places["program"],
        data_root=places["data"],
        found=found,
        from_app=True,
    )
    eng = Engine(choices, program_files, system=system, version="1.2.0")

    def broken():
        raise RuntimeError("disk full")

    monkeypatch.setattr(eng.progress, "complete", broken)
    result = eng.run()

    assert not result.ok and "disk full" in result.details
    assert reopened == [True]
    last = json.loads((places["data"] / "updates" / engine.UPDATE_RESULT).read_text())
    assert last["ok"] is False and last["from_app"] is True


def test_a_failed_lock_down_fails_the_password_step_and_rolls_back(
    tmp_path, places, program_files, monkeypatch
):
    monkeypatch.setattr("agent.security.certs._restrict_file", lambda path: "icacls exit 1332")
    server = make_server(tmp_path)
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        servers=[{"folder": str(server), "name": "Survival", "color": "teal"}],
        password=PASSWORD,
        java_path="/opt/java/bin/java",
    )
    _, result, _ = run_engine(choices, program_files)
    assert not result.ok
    assert result.failed_step == "password"
    assert "couldn't be made private" in result.message and "administrator" in result.message
    assert "icacls exit 1332" in result.details


# ====================================================================
# audit fixes
# ====================================================================
def test_an_update_failing_before_the_new_program_is_in_place_starts_the_old_one_again(
    places, program_files, monkeypatch
):
    """Copying the new program can fail (a full disk, a file held open by
    antivirus) after the app and its servers were stopped. They come back."""
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    system.servers = [{"id": "s0", "name": "S0", "state": "ONLINE"}]

    def full_disk(pairs, report=None):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(fileops, "copy_files", full_disk)
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, system = run_engine(choices, program_files, system=system)
    assert not result.ok and result.failed_step == "program"
    assert result.rolled_back is True, result.rollback_detail
    assert "started the previous version again" in result.rollback_detail
    assert system.called("start_agent")
    assert ("api", "POST", "/servers/s0/server/start", None) in system.calls
    assert (places["program"] / "CommandBlockAgent.exe").read_bytes() == b"old agent"


def test_servers_stopped_before_the_app_refused_to_stop_are_started_again(places, program_files):
    found = make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.running = True
    system.servers = [{"id": "s0", "name": "S0", "state": "ONLINE"}]
    system.stop_agent = lambda port, tls: False
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, system = run_engine(choices, program_files, system=system)
    assert not result.ok and result.failed_step == "stop"
    assert result.rolled_back is True
    assert ("api", "POST", "/servers/s0/server/start", None) in system.calls


def test_a_moved_copy_keeps_relative_server_folders_pointing_where_they_did(
    tmp_path, places, program_files
):
    project = make_setup_ps1_install(tmp_path, places["data"])
    inside = project / "servers" / "survival"
    inside.mkdir(parents=True)
    (inside / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
    config = project / "config" / "config.yaml"
    text = config.read_text(encoding="utf-8")
    one = str(tmp_path / "One")
    config.write_text(text.replace(f"'{one}'", "'servers/survival'"), encoding="utf-8")
    found = detect.classify(project)
    choices = Choices(
        action=engine.MIGRATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    from agent.config import Config

    moved = Config.load(
        places["data"] / "config" / "config.yaml", places["data"] / "config" / ".env"
    )
    assert moved.for_server("one").server_dir == inside.resolve()
    assert moved.for_server("two").server_dir == tmp_path / "Two"


def test_an_update_started_by_the_app_unpacks_next_to_the_program_folder(tmp_path):
    from installer import apply_update, bootstrap

    program = tmp_path / "Program Files" / layout.PRODUCT
    staged = apply_update.staging_dir(program) / "CommandBlock-Setup-1.2.1.exe"
    assert bootstrap.unpack_parent(staged) == staged.parent
    downloaded = tmp_path / "Downloads" / "CommandBlock-Setup-1.2.1.exe"
    assert bootstrap.unpack_parent(downloaded) is None


def test_removing_data_never_removes_a_server_folder_inside_it(places):
    from installer import uninstall

    make_installer_copy(places, "1.2.0", servers=1)
    server = places["data"] / "s0"
    server.mkdir()
    (server / "level.dat").write_bytes(b"world")
    staging = places["program"].with_name(places["program"].name + ".update")
    staging.mkdir()
    result = uninstall.uninstall(
        places["program"], places["data"], remove_data=True, system=FakeSystem()
    )
    assert (server / "level.dat").read_bytes() == b"world"
    assert any("holds a Minecraft server folder" in p for p in result["problems"])
    assert not places["program"].exists() and not staging.exists()

    (places["data"] / "config" / "config.yaml").write_text(
        f"paths:\n  data_dir: '{places['data']}'\nservers:\n"
        f"  - id: s0\n    name: S0\n    directory: '{places['data'].parent / 'elsewhere'}'\n",
        encoding="utf-8",
    )
    result = uninstall.uninstall(
        places["program"], places["data"], remove_data=True, system=FakeSystem()
    )
    assert not places["data"].exists(), result


# ====================================================================
# the address the app listens on
# ====================================================================
@pytest.mark.parametrize(
    "network_host, contacted",
    [
        ("127.0.0.1", "127.0.0.1"),
        ("", "127.0.0.1"),
        ("0.0.0.0", "127.0.0.1"),
        ("::", "127.0.0.1"),
        ("localhost", "127.0.0.1"),
        ("100.101.102.103", "100.101.102.103"),
        ("fd7a:115c:a1e0::1", "[fd7a:115c:a1e0::1]"),
    ],
)
def test_the_installer_reaches_the_app_where_it_listens(network_host, contacted):
    from installer.system import contact_host

    assert contact_host(network_host) == contacted


def new_install(places, **choices):
    return Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        password=PASSWORD,
        **choices,
    )


def test_a_new_install_without_tailscale_names_an_address_that_answers(places, program_files):
    from agent.config import Config

    _, result, system = run_engine(new_install(places), program_files)
    assert result.ok, result.message + result.details
    config = Config.load(places["data"] / "config" / "config.yaml")
    assert config.network.host == "127.0.0.1"
    # The PC's own name isn't where it listens, so the address is localhost.
    assert result.agent_url == f"https://localhost:{config.network.port}"
    assert set(system.hosts_asked) == {"127.0.0.1"}


def test_a_new_install_with_tailscale_listens_on_its_address(places, program_files):
    from agent.config import Config

    system = FakeSystem()
    system.tailscale = "100.101.102.103"
    _, result, _ = run_engine(new_install(places), program_files, system)
    assert result.ok, result.message + result.details
    config = Config.load(places["data"] / "config" / "config.yaml")
    assert config.network.host == "100.101.102.103"
    assert system.hosts_asked and set(system.hosts_asked) == {"100.101.102.103"}
    assert result.agent_url == config.base_url


def test_a_new_install_for_this_pc_only_stays_on_127_0_0_1(places, program_files):
    from agent.config import Config

    system = FakeSystem()
    system.tailscale = "100.101.102.103"
    _, result, _ = run_engine(new_install(places, allow_devices=False), program_files, system)
    assert result.ok, result.message + result.details
    config = Config.load(places["data"] / "config" / "config.yaml")
    assert config.network.host == "127.0.0.1"


def test_an_update_reaches_an_app_on_its_tailscale_address(places, program_files):
    found = make_installer_copy(places)
    config_file = places["data"] / "config" / "config.yaml"
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + "network:\n  host: 100.101.102.103\n",
        encoding="utf-8",
    )
    action, _ = engine.decide_action(found, "1.2.0")
    system = FakeSystem()
    system.running = True
    choices = Choices(
        action=action, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    assert system.hosts_asked and set(system.hosts_asked) == {"100.101.102.103"}


# ====================================================================
# the program folder's own setup.exe
# ====================================================================
def test_the_running_setup_copy_is_removed_once_it_exits(places, monkeypatch, tmp_path):
    """Uninstalling from Installed apps runs the program folder's setup.exe,
    which stays open (and locked, on Windows) until the uninstall ends."""
    from installer import uninstall

    make_installer_copy(places, "1.2.0")
    program = places["program"]
    (program / layout.SETUP_COPY).write_bytes(b"setup")

    def rmtree_but_setup(path, ignore_errors=False):
        for item in sorted(Path(path).rglob("*"), reverse=True):
            if item.name == layout.SETUP_COPY:
                continue
            item.unlink() if item.is_file() else item.rmdir()

    monkeypatch.setattr(uninstall.shutil, "rmtree", rmtree_but_setup)
    monkeypatch.setattr(uninstall.time, "sleep", lambda _s: None)
    system = FakeSystem()
    temp_copy = tmp_path / "mcsc-setup-x" / "setup.exe"
    result = uninstall.uninstall(program, places["data"], system=system, setup_exe=temp_copy)
    assert result["ok"], result
    assert system.called("remove_after_exit") == [
        ("remove_after_exit", str(temp_copy), str(program))
    ]


def test_any_other_locked_file_is_reported(places, monkeypatch):
    from installer import uninstall

    make_installer_copy(places, "1.2.0")
    program = places["program"]
    monkeypatch.setattr(uninstall.shutil, "rmtree", lambda path, ignore_errors=False: None)
    monkeypatch.setattr(uninstall.time, "sleep", lambda _s: None)
    system = FakeSystem()
    result = uninstall.uninstall(
        program, places["data"], system=system, setup_exe=program / layout.SETUP_COPY
    )
    assert not result["ok"]
    assert any("were in use" in p for p in result["problems"])
    assert system.called("remove_after_exit") == []


def test_the_leftover_remover_never_touches_an_installed_folder(tmp_path):
    from installer import bootstrap

    installed = tmp_path / "Installed"
    installed.mkdir()
    (installed / "install.json").write_text("{}", encoding="utf-8")
    assert bootstrap.remove_leftovers(installed, tries=1, wait=0) == 1
    assert (installed / "install.json").exists()

    leftover = tmp_path / "Leftover"
    leftover.mkdir()
    (leftover / "setup.exe").write_bytes(b"setup")
    assert bootstrap.remove_leftovers(leftover, tries=1, wait=0) == 0
    assert not leftover.exists()


# ====================================================================
# "Connect to someone else's PC", and "Open Command Block"
# ====================================================================
def test_connect_only_installs_the_app_and_no_agent(places, program_files):
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        connect_only=True,
    )
    eng, result, system = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    assert [s.key for s in eng.progress.steps] == ["check", "program", "menu"]
    # For this Windows user only: their Start menu, their "Installed apps".
    assert system.called("shortcuts") == [("shortcuts", layout.user_start_menu_dir(), False)]
    assert system.called("uninstall_entry")[0][2] is True
    for nothing in ("register_startup", "firewall", "start_agent", "updater_task"):
        assert not system.called(nothing)
    assert not system.called("open_at_sign_in")  # None: keep what was chosen
    assert not (places["data"] / "config" / ".env").exists()
    record = json.loads((places["program"] / "install.json").read_text())
    assert record["connect_only"] is True  # a later update keeps it that way


# ====================================================================
# "Agent only": the agent without the desktop app
# ====================================================================
def test_agent_only_installs_the_agent_without_the_desktop_app(places, program_files):
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        password=PASSWORD,
        agent_only=True,
    )
    _, result, system = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    program = places["program"]
    assert (program / "CommandBlockAgent.exe").is_file() and (program / "mcsc.exe").is_file()
    assert not (program / "CommandBlock.exe").exists()
    # Everything an install with the app has: the agent starts with the PC,
    # devices may connect, updates work.
    for done in ("register_startup", "firewall", "start_agent"):
        assert system.called(done), done
    # Updates still run, but nothing opens a desktop app afterwards.
    assert system.called("updater_task") == [("updater_task", str(program), False)]
    assert system.app_link is False  # only the setup in the Start menu
    record = json.loads((program / "install.json").read_text())
    assert record["agent_only"] is True  # a later update keeps it that way


def test_agent_only_sends_setups_first_run_answers_to_the_agent(places, program_files):
    answers = {"first_time": False, "kinds": ["mods"], "played_by": "kids"}
    _, result, system = run_engine(
        new_install(places, agent_only=True, welcome=answers), program_files
    )
    assert result.ok, result.message + result.details
    assert ("api", "PUT", "/account/welcome", answers) in system.calls
    # A full install leaves them to the desktop app's own questions.
    _, result, system = run_engine(new_install(places, welcome=answers), program_files)
    assert not [c for c in system.calls if c[:3] == ("api", "PUT", "/account/welcome")]


def test_switching_a_full_copy_to_agent_only_removes_the_desktop_app(places, program_files):
    found = make_installer_copy(places, "1.0.0")
    (places["program"] / "CommandBlock.exe").write_bytes(b"old desktop app")
    system = FakeSystem()
    system.running = True
    choices = Choices(
        action=engine.UPDATE,
        program_dir=places["program"],
        data_root=places["data"],
        found=found,
        agent_only=True,
        from_app=True,
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    assert not (places["program"] / "CommandBlock.exe").exists()
    assert system.called("close_app")  # the open app was shut first
    assert not system.called("reopen_app")  # and isn't opened again: it's gone
    assert system.called("open_at_sign_in") == [("open_at_sign_in", None)]


@pytest.mark.parametrize("agent_only", [True, False])
def test_running_setup_again_moves_an_agent_only_pc_onto_tailscale(
    places, program_files, agent_only
):
    """Nothing else can reach an Agent only PC on 127.0.0.1, so setup run
    again after connecting Tailscale moves it. A full copy has its app's
    Tailscale step for that, so it's left alone."""
    from agent.config import Config

    found = make_installer_copy(places)
    system = FakeSystem()
    system.running = True
    system.tailscale = "100.101.102.103"
    choices = Choices(
        action=engine.REPAIR,
        program_dir=places["program"],
        data_root=places["data"],
        found=found,
        agent_only=agent_only,
    )
    _, result, _ = run_engine(choices, program_files, system, version="1.0.0")
    assert result.ok, result.message + result.details
    host = Config.load(places["data"] / "config" / "config.yaml").network.host
    assert host == ("100.101.102.103" if agent_only else "127.0.0.1")


def test_an_update_keeps_agent_only_unless_setup_switches_it(places, program_files, monkeypatch):
    from installer import wizard

    found = make_installer_copy(places, "1.0.0")
    record = json.loads((places["program"] / "install.json").read_text())
    (places["program"] / "install.json").write_text(json.dumps({**record, "agent_only": True}))
    monkeypatch.setattr(
        wizard.detect,
        "probe_windows",
        lambda: {"task_folder": places["program"], "registry_folder": None},
    )
    w = connect_wizard(program_files, FakeSystem(), data_root=str(places["data"]))
    assert w.state()["found"][0]["agent_only"] is True  # the window picks it again
    assert w.choices_from({"found": 0}).agent_only is True  # an update from the app
    assert w.choices_from({"found": 0, "agent_only": False}).agent_only is False
    assert found.program_dir == places["program"]


@pytest.mark.parametrize("signed", [True, False])
def test_setup_installs_and_signs_in_tailscale_for_agent_only(program_files, monkeypatch, signed):
    from desktop import pc as desktop_pc
    from installer import wizard

    did: list[str] = []

    class Tailscale:
        """The two desktop/pc.py calls setup uses, after the click."""

        def install_tailscale(self):
            did.append("install")
            if not signed:
                raise desktop_pc.PCError("The download wasn't signed by Tailscale Inc.")

        def tailscale_up(self):
            did.append("up")
            return "https://login.tailscale.com/a/1234"

    monkeypatch.setattr(desktop_pc, "WindowsPC", Tailscale)
    monkeypatch.setattr(
        "agent.tailscale.tailscale_status", lambda: {"cli_found": False, "connected": None}
    )
    monkeypatch.setattr(
        wizard.detect, "probe_windows", lambda: {"task_folder": None, "registry_folder": None}
    )
    system = FakeSystem()
    w = connect_wizard(program_files, system)
    assert did == []  # nothing runs before the click
    assert w.tailscale()["connected"] is False and not w.tailscale()["installed"]
    assert w.connect_tailscale()["ok"]
    assert w.tailscale_thread is not None
    w.tailscale_thread.join(5)
    state = w.tailscale()
    assert not state["busy"]
    if signed:
        assert did == ["install", "up"]
        assert state["page"] == "https://login.tailscale.com/a/1234" and not state["problem"]
        assert state["connected"] is False  # the sign-in isn't done yet
        system.tailscale = "100.64.1.2"  # Tailscale itself says connected
        assert w.tailscale()["connected"] is True
    else:
        assert did == ["install"]  # never signed in with a setup it refused
        assert "Tailscale Inc." in state["problem"] and state["page"] is None


def connect_wizard(program_files, system, **args):
    import argparse

    from installer import wizard

    values = dict(
        data_root=None,
        source=str(program_files),
        program_dir=None,
        setup_exe=None,
        from_app=False,
        uninstall=False,
    )
    values.update(args)
    return wizard.Wizard(argparse.Namespace(**values), system=system)


def test_a_second_setup_waits_for_the_one_already_running(places, program_files, monkeypatch):
    from installer import wizard

    monkeypatch.setattr(
        wizard.detect, "probe_windows", lambda: {"task_folder": None, "registry_folder": None}
    )
    make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    system.other_setup_running = True
    reopened = []
    system.reopen_app = lambda program_dir=None: reopened.append(True)
    args = wizard.build_parser().parse_args(
        [
            "--quiet",
            "--update",
            "--from-app",
            "--program-dir",
            str(places["program"]),
            "--source",
            str(program_files),
        ]
    )
    w = wizard.Wizard(args, system=system)
    assert w.start({})["problem"] == wizard.ALREADY_RUNNING
    assert w.engine is None and not system.called("stop_agent")

    # The quiet update from the app tells the app and opens it again.
    assert wizard.quiet(w) == 1
    assert reopened == [True]
    last = json.loads((places["data"] / "updates" / engine.UPDATE_RESULT).read_text())
    assert last["ok"] is False and last["from_app"] is True
    assert last["message"] == wizard.ALREADY_RUNNING
    assert (places["program"] / "CommandBlockAgent.exe").read_bytes() == b"old agent"


def test_a_quiet_update_that_cant_start_tells_the_app_and_opens_it_again(
    places, program_files, monkeypatch
):
    from installer import wizard

    monkeypatch.setattr(
        wizard.detect, "probe_windows", lambda: {"task_folder": None, "registry_folder": None}
    )
    make_installer_copy(places, "1.0.0")
    system = FakeSystem()
    reopened = []
    system.reopen_app = lambda program_dir=None: reopened.append(True)

    def no_log(folder):
        raise OSError("disk full")

    monkeypatch.setattr(wizard, "InstallLog", no_log)
    args = wizard.build_parser().parse_args(
        [
            "--quiet",
            "--update",
            "--from-app",
            "--program-dir",
            str(places["program"]),
            "--source",
            str(program_files),
        ]
    )

    assert wizard.quiet(wizard.Wizard(args, system=system)) == 1
    assert reopened == [True]
    last = json.loads((places["data"] / "updates" / engine.UPDATE_RESULT).read_text())
    assert last["ok"] is False and "disk full" in last["message"]


def test_connect_only_goes_in_the_persons_own_folders_with_its_two_choices(
    program_files, monkeypatch
):
    from installer import wizard

    monkeypatch.setattr(
        wizard.detect, "probe_windows", lambda: {"task_folder": None, "registry_folder": None}
    )
    system = FakeSystem()
    w = connect_wizard(program_files, system)
    choices = w.choices_from(
        {"connect_only": True, "desktop_shortcut": True, "open_at_sign_in": False}
    )
    assert choices.program_dir == layout.user_program_dir()
    assert choices.data_root == layout.user_data_root()
    assert "Local" in str(choices.program_dir) and "Programs" in str(choices.program_dir)
    eng, result, system = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    assert system.called("shortcuts") == [("shortcuts", layout.user_start_menu_dir(), True)]
    assert system.called("open_at_sign_in") == [("open_at_sign_in", None)]
    # The update the app starts later keeps it a copy for connecting only.
    again = connect_wizard(program_files, system, program_dir=str(choices.program_dir))
    later = again.choices_from({"program_dir": str(choices.program_dir)})
    assert later.connect_only and later.data_root == layout.user_data_root()
    assert later.open_at_sign_in is None


def test_removing_a_copy_for_connecting_only(places, program_files):
    from installer import uninstall

    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        connect_only=True,
    )
    assert run_engine(choices, program_files)[1].ok
    system = FakeSystem()
    result = uninstall.uninstall(places["program"], places["data"], system=system)
    assert result["ok"], result
    names = [c[0] for c in system.calls]
    assert names[:3] == ["sign_out_here", "close_app", "remove_user_entries"]
    for nothing in ("stop_agent", "firewall", "remove_startup", "remove_updater_task"):
        assert not system.called(nothing)
    assert not places["program"].exists() and not places["data"].exists()
    assert "signed this device out on 100.64.0.1" in result["done"]
    assert result["notes"] == ["Tailscale is separate and stays installed."]


def test_running_servers_here_later_removes_the_copy_for_connecting_only(places, program_files):
    user_copy = layout.user_program_dir()
    user_copy.mkdir(parents=True)
    (user_copy / "install.json").write_text(json.dumps({"data_root": "x", "connect_only": True}))
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        password=PASSWORD,
    )
    eng, result, system = run_engine(choices, program_files)
    assert result.ok, result.message + result.details
    assert not user_copy.exists()
    assert system.called("remove_user_entries")
    assert system.called("updater_task")


def test_setup_starts_again_as_administrator_with_the_same_arguments(program_files, monkeypatch):
    from installer import bootstrap, wizard

    monkeypatch.setattr(
        wizard.detect, "probe_windows", lambda: {"task_folder": None, "registry_folder": None}
    )
    argv = ["--setup-exe", r"C:\Temp\setup.exe", "--uninstall", "--program-dir", r"C:\CB"]
    assert wizard._without_setup_exe(argv) == ["--uninstall", "--program-dir", r"C:\CB"]
    system = FakeSystem()
    w = connect_wizard(program_files, system, setup_exe=r"C:\Temp\setup.exe")
    w.argv = wizard._without_setup_exe(argv)
    assert w.relaunch_as_admin(run_servers=True)
    [(_, program, arguments)] = system.called("relaunch_as_admin")
    assert program == str(Path(r"C:\Temp\setup.exe"))
    assert arguments == [
        bootstrap.RELAUNCHED,
        "--uninstall",
        "--program-dir",
        r"C:\CB",
        "--run-servers",
    ]
    # Run from source (no setup.exe): nothing to start again.
    assert not connect_wizard(program_files, system).relaunch_as_admin()


def test_open_command_block_signs_the_app_in_once_as_the_person(
    tmp_path, places, program_files, monkeypatch
):
    import argparse

    from agent.security.auth import ONE_TIME_FILE
    from desktop.pc import WindowsPC
    from installer import wizard

    settings: dict = {}
    monkeypatch.setattr(WindowsPC, "set_setting", lambda self, k, v: settings.__setitem__(k, v))
    monkeypatch.setattr(
        wizard.detect, "probe_windows", lambda: {"task_folder": None, "registry_folder": None}
    )
    args = argparse.Namespace(
        data_root=str(places["data"]),
        source=str(program_files),
        program_dir=None,
        setup_exe=None,
        from_app=False,
    )
    system = FakeSystem()
    system.running = True
    w = wizard.Wizard(args, system=system)
    w.engine = Engine(
        Choices(
            action=engine.INSTALL,
            program_dir=places["program"],
            data_root=places["data"],
            password=PASSWORD,
        ),
        program_files,
        system=system,
    )
    assert w.engine.run().ok
    w.open_app()
    assert system.called("open_as_user") == [
        ("open_as_user", str(places["program"] / "CommandBlock.exe"))
    ]
    assert settings["sign_in_username"] == "admin"
    code = settings["one_time_sign_in"]
    from agent.config import Config

    data_dir = Config.load(w.engine.config_path, w.engine.env_path).data_dir  # the agent's
    stored = (data_dir / ONE_TIME_FILE).read_text()
    assert code and code not in stored


# ====================================================================
# the separate Windows user (installer/serveruser.py)
# ====================================================================
def test_a_new_password_is_long_random_and_complex():
    seen = {serveruser_setup.new_password() for _ in range(50)}
    assert len(seen) == 50
    for password in seen:
        assert len(password) == 40
        assert any(c in string.ascii_uppercase for c in password)
        assert any(c in string.digits for c in password)


def test_a_new_install_makes_the_separate_user_and_turns_it_on(tmp_path, places, program_files):
    server = make_server(tmp_path)
    system = FakeSystem()
    system.running = True
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        servers=[{"folder": str(server), "name": "Survival"}],
        password=PASSWORD,
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    assert system.called("make_server_user") == [("make_server_user", "CommandBlockServer")]
    config = (places["data"] / "config" / "config.yaml").read_text()
    assert "separate_windows_user: true" in config
    # The starter service gets the same password, for the installing account.
    assert system.called("install_starter") == [
        ("install_starter", str(places["program"]), "S-1-5-21-1-2-3-1001")
    ]
    assert system.starter_password == system.server_user_password
    # The password is never in the install log.
    logs = "".join(p.read_text() for p in (places["data"] / "logs").rglob("*") if p.is_file())
    assert system.server_user_password not in logs


def test_a_failed_account_leaves_servers_running_as_the_owner_and_says_so(
    tmp_path, places, program_files
):
    from installer.system import SystemError_

    system = FakeSystem()
    system.running = True

    def refuse(name, password):
        raise SystemError_("The separate Windows user couldn't be made.", "NetUserAdd 5")

    system.make_server_user = refuse
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        password=PASSWORD,
    )
    eng, result, _ = run_engine(choices, program_files, system)
    assert result.ok
    assert eng.progress.step("server_user").state == "skipped"
    assert "Turn it on in Settings" in eng.progress.step("server_user").message
    assert "separate_windows_user: false" in (places["data"] / "config" / "config.yaml").read_text()


def test_an_update_keeps_the_choice_and_makes_no_account(places, program_files):
    found = make_installer_copy(places)
    system = FakeSystem()
    system.running = True
    choices = Choices(
        action=engine.UPDATE,
        program_dir=places["program"],
        data_root=places["data"],
        found=found,
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    assert system.called("make_server_user") == []


def installed_settings(tmp_path, monkeypatch) -> Path:
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    path = data / "config" / "config.yaml"
    path.write_text(f"paths:\n  data_dir: '{data}'\n", encoding="utf-8")
    monkeypatch.setattr("agent.appinfo.default_config_path", lambda: path)
    monkeypatch.setattr("agent.appinfo.default_env_path", lambda: data / "config" / ".env")
    return data


def test_turn_on_repair_and_turn_off_from_the_command(tmp_path, monkeypatch, capsys):
    installed_settings(tmp_path, monkeypatch)
    system = FakeSystem()
    assert serveruser_setup.main(["on"], system) == 0
    first = system.starter_password
    assert first == system.server_user_password
    assert serveruser_setup.main(["repair"], system) == 0
    assert system.starter_password != first  # a new password, and the service told
    assert system.starter_password == system.server_user_password
    assert len(system.called("make_server_user")) == 2
    assert len(system.called("install_starter")) == 2
    assert serveruser_setup.main(["off"], system) == 0
    assert system.called("remove_server_user") == [("remove_server_user", "CommandBlockServer")]
    assert system.called("remove_starter") == [("remove_starter",)]
    printed = capsys.readouterr()
    assert first not in printed.out + printed.err


def test_a_starter_service_that_fails_leaves_no_account(tmp_path, monkeypatch):
    from installer.system import SystemError_

    installed_settings(tmp_path, monkeypatch)
    system = FakeSystem()

    def refuse(program_dir, password, agent_user):
        raise SystemError_("The starter service didn't start.")

    system.install_starter = refuse
    assert serveruser_setup.main(["on"], system) == 1
    assert system.called("remove_server_user") == [("remove_server_user", "CommandBlockServer")]


def test_an_update_stops_the_starter_service_while_its_files_are_replaced(places, program_files):
    found = make_installer_copy(places)
    system = FakeSystem()
    system.running = True
    system.starter_running = True
    choices = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(choices, program_files, system)
    assert result.ok, result.message + result.details
    names = [c[0] for c in system.calls]
    assert names.index("stop_starter") < names.index("start_starter")
    assert system.starter_running


def test_the_command_needs_administrator_and_a_known_word(tmp_path, monkeypatch):
    installed_settings(tmp_path, monkeypatch)
    system = FakeSystem()
    assert serveruser_setup.main(["sideways"], system) == 2
    system.is_admin = lambda: False
    assert serveruser_setup.main(["on"], system) == 5
    system.is_admin = lambda: True
    # Another administrator said Yes at Windows' prompt: the owner's app
    # couldn't read a password saved for that account, so nothing is made.
    monkeypatch.setenv("USERNAME", "Admin")
    assert serveruser_setup.main(["on", "Mark"], system) == serveruser_setup.NOT_THE_OWNER
    assert system.called("make_server_user") == []
    assert serveruser_setup.main(["on", "admin"], system) == 0


def test_removing_the_app_removes_the_separate_user(places):
    make_installer_copy(places)
    system = FakeSystem()
    result = uninstall.uninstall(places["program"], places["data"], system=system)
    assert ("remove_server_user", "CommandBlockServer") in system.calls
    assert ("remove_starter",) in system.calls
    assert "removed the separate Windows user" in result["done"]


def test_a_failed_install_removes_the_separate_user_it_made(tmp_path, places, program_files):
    system = FakeSystem()
    system.running = True
    choices = Choices(
        action=engine.INSTALL,
        program_dir=places["program"],
        data_root=places["data"],
        password=PASSWORD,
    )
    eng = Engine(choices, program_files, system=system, version="1.2.0")

    def broken():
        raise engine.StepFailed("The certificate couldn't be made.", "test")

    eng.step_certificate = broken
    result = eng.run()
    assert not result.ok
    if not system.called("remove_server_user"):
        eng.roll_back()  # when the run leaves it to the setup window's button
    assert ("remove_server_user", "CommandBlockServer") in system.calls
    assert ("remove_starter",) in system.calls


# ====================================================================
# a power cut in the middle of an install or update
# ====================================================================
def test_a_power_cut_between_the_program_swap_puts_the_old_copy_back(places):
    found = make_installer_copy(places, "1.0.0")
    program = places["program"]
    # The old program was parked, the new one not moved in yet.
    program.rename(program.with_name(program.name + ".previous"))
    (program.with_name(program.name + ".incoming")).mkdir()

    again = detect.find_installs(
        task_folder=program, registry_folder=program, data_root=places["data"], places=[]
    )

    assert [f.version for f in again] == ["1.0.0"]
    assert (program / "CommandBlockAgent.exe").read_bytes() == b"old agent"
    assert engine.decide_action(again[0], "1.2.0")[0] == engine.UPDATE
    assert found.env_path.is_file()


def test_a_parked_folder_that_is_not_the_app_is_left_alone(tmp_path):
    folder = tmp_path / "Command Block"
    previous = folder.with_name(folder.name + ".previous")
    previous.mkdir()
    (previous / "notes.txt").write_text("not the app")
    folder.with_name(folder.name + ".incoming").mkdir()

    assert detect.find_installs(task_folder=folder, data_root=tmp_path / "x", places=[]) == []
    assert previous.is_dir() and not folder.exists()


def test_an_old_parked_copy_without_a_new_one_beside_it_stays_parked(places):
    make_installer_copy(places, "1.0.0")
    program = places["program"]
    # Left over after an update or uninstall that couldn't delete it, then
    # the program folder went away. No update was half done.
    shutil.copytree(program, program.with_name(program.name + ".previous"))
    shutil.rmtree(program)

    detect.find_installs(
        task_folder=program, registry_folder=program, data_root=places["data"], places=[]
    )

    assert not program.exists()


def test_a_new_install_never_replaces_the_password_of_a_finished_install(places, program_files):
    from agent.security.auth import verify_password

    found = make_installer_copy(places, "1.0.0")
    shutil.rmtree(places["program"])  # the program folder is gone, the settings are not
    choices = new_install(places)
    choices.password = "a different long password"

    run_engine(choices, program_files)

    env = found.env_path.read_text()
    saved = env.split("MCSC_ADMIN_PASSWORD_HASH=")[1].split("\n")[0]
    assert verify_password(PASSWORD, saved)


def test_a_new_install_tried_again_uses_the_password_typed_last(places, program_files):
    from agent.security.auth import verify_password

    system = FakeSystem()
    system.fail_start = True  # the first try never answers
    _, first, _ = run_engine(new_install(places), program_files, system)
    assert not first.ok
    choices = new_install(places)
    choices.password = "a different long password"

    _, second, _ = run_engine(choices, program_files)

    assert second.ok, second.message + second.details
    env = (places["data"] / "config" / ".env").read_text()
    saved = env.split("MCSC_ADMIN_PASSWORD_HASH=")[1].split("\n")[0]
    assert verify_password("a different long password", saved)


def test_pausing_the_startup_task_turns_off_both_task_names():
    from installer import autostart
    from installer.system import System

    ran = []

    class Recording(System):
        def run(self, args, timeout=120):
            ran.append(args)
            # Only the current name is registered on this PC.
            return (0, "", "") if args[3] == autostart.TASK_NAME else (1, "", "not found")

    assert Recording().pause_startup() is True
    assert Recording().resume_startup() is True
    assert ["schtasks.exe", "/Change", "/TN", autostart.TASK_NAME, "/DISABLE"] in ran
    assert ["schtasks.exe", "/Change", "/TN", autostart.OLD_TASK_NAME, "/DISABLE"] in ran
    assert ["schtasks.exe", "/Change", "/TN", autostart.TASK_NAME, "/ENABLE"] in ran

    class Refused(System):
        def run(self, args, timeout=120):
            return 1, "", "Access is denied."

    assert Refused().pause_startup() is False


def test_an_update_keeps_the_firewall_and_startup_answers_given_at_install(
    tmp_path, places, program_files
):
    choices = new_install(places, start_with_pc=False, allow_devices=False, server_ports_only=False)
    _, result, _ = run_engine(choices, program_files)
    assert result.ok, result.message
    record = json.loads((places["program"] / "install.json").read_text())
    assert record["start_with_pc"] is False
    assert record["allow_devices"] is False
    assert record["server_ports_only"] is False

    # An update asks nothing, so its choices hold the defaults.
    found = detect.classify(places["program"])
    system = FakeSystem()
    system.running = True
    system.task_launch = None  # the task was removed by hand since
    update = Choices(
        action=engine.UPDATE, program_dir=places["program"], data_root=places["data"], found=found
    )
    _, result, _ = run_engine(update, program_files, system, version="1.3.0")

    assert result.ok, result.message
    assert not system.called("firewall")
    assert not system.called("server_ports")
    assert ("register_startup", str(places["program"] / "CommandBlockAgent.exe"), "manual") in [
        c[:3] for c in system.calls
    ]
    record = json.loads((places["program"] / "install.json").read_text())
    assert record["allow_devices"] is False
