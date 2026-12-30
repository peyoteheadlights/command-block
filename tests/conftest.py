import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.config import DEFAULTS, Config, _deep_merge  # noqa: E402

FAKE_SERVER = Path(__file__).resolve().parent / "fixtures" / "fake_server.py"
FAKE_BEDROCK = Path(__file__).resolve().parent / "fixtures" / "fake_bedrock_server.py"
PASSWORD = "correct horse battery"


def api_routes_source() -> str:
    """The source of every API router, for tests that inspect route code."""
    import inspect

    from agent.api import routes

    return "\n".join(inspect.getsource(module) for module in (routes, *routes.MODULES))


def make_server_folder(folder: Path, port: int = 25565) -> Path:
    """A throwaway Minecraft server folder with a jar, worlds and a log."""
    for sub in (
        "mods",
        "config",
        "world",
        "world_nether",
        "world_the_end",
        "logs",
        "crash-reports",
    ):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    (folder / "fabric-server-launch.jar").write_bytes(b"not a real jar")
    (folder / "server.properties").write_text(
        f"server-port={port}\nmax-players=20\n", encoding="utf-8"
    )
    (folder / "world" / "level.dat").write_bytes(b"x" * 2048)
    (folder / "logs" / "latest.log").write_text(
        "[10:00:00] [Server thread/INFO]: hello\n", encoding="utf-8"
    )
    return folder


def fake_server_entry(server_id: str, name: str, folder: Path, port: int = 25565) -> dict:
    return {
        "id": server_id,
        "name": name,
        "directory": str(folder),
        "raw_command": [sys.executable, str(FAKE_SERVER)],
        "port": port,
        "stop_timeout": 10,
        "start_timeout": 20,
    }


def make_bedrock_folder(folder: Path, port: int = 19132, level: str = "Bedrock level") -> Path:
    """A throwaway Bedrock Dedicated Server folder laid out like Mojang's
    download after a first start: the program, server.properties, the
    player files and a world with a LevelDB folder."""
    from . import nbt_files

    world = folder / "worlds" / level
    (world / "db").mkdir(parents=True, exist_ok=True)
    (world / "db" / "000005.ldb").write_bytes(b"L" * 4096)
    (world / "db" / "CURRENT").write_text("MANIFEST-000004\n", encoding="utf-8")
    (world / "level.dat").write_bytes(nbt_files.bedrock_level(level, [1, 21, 95, 1, 0]))
    (world / "levelname.txt").write_text(level, encoding="utf-8")
    (folder / "bedrock_server.exe").write_bytes(b"MZ not a real program")
    (folder / "behavior_packs" / "vanilla").mkdir(parents=True, exist_ok=True)
    (folder / "resource_packs" / "vanilla").mkdir(parents=True, exist_ok=True)
    (folder / "server.properties").write_text(
        "# Mojang's comments stay\n"
        "server-name=Dedicated Server\n"
        "gamemode=survival\n"
        f"server-port={port}\n"
        f"server-portv6={port + 1}\n"
        f"level-name={level}\n"
        "max-players=10\n"
        "allow-list=false\n",
        encoding="utf-8",
    )
    (folder / "allowlist.json").write_text("[]", encoding="utf-8")
    (folder / "permissions.json").write_text("[]", encoding="utf-8")
    return folder


def bedrock_entry(server_id: str, name: str, folder: Path, port: int = 19132) -> dict:
    return {
        "id": server_id,
        "name": name,
        "directory": str(folder),
        "type": "bedrock",
        "jar": "bedrock_server.exe",
        "jvm_args": [],
        "raw_command": [sys.executable, str(FAKE_BEDROCK)],
        "port": port,
        "stop_timeout": 10,
        "start_timeout": 20,
    }


def build_bedrock_config(tmp_path: Path, java: bool = False, **overrides) -> Config:
    """One fake Bedrock server (and, with ``java``, a fake Java one too)."""
    entries = [bedrock_entry("bedrock", "Bedrock", make_bedrock_folder(tmp_path / "bedrock"))]
    if java:
        folder = make_server_folder(tmp_path / "servers" / "Java", 25565)
        entries.append(fake_server_entry("java", "Java", folder, 25565))
    data = {
        "servers": entries,
        "paths": {"data_dir": str(tmp_path / "mcsc-data")},
        "monitor": {"auto_restart": False, "restart_delay": 0.2, "sample_interval": 1},
        "notifications": {"discord_enabled": False, "email_enabled": False},
        # A CI machine can have under 20 GB free: no "Low disk space" alerts.
        "thresholds": {"disk_free_gb": 0},
    }
    merged = _deep_merge({k: v for k, v in DEFAULTS.items() if k != "server"}, data)
    for key, value in overrides.items():
        node = merged
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    cfg = Config(merged, tmp_path / "config.yaml")
    cfg.ensure_dirs()
    return cfg


def build_multi_config(tmp_path: Path, servers=None, **overrides) -> Config:
    """Two (or more) fake servers side by side in one agent."""
    servers = servers or [("survival", "Survival", 25565), ("creative", "Creative", 25566)]
    entries = []
    for server_id, name, port in servers:
        folder = make_server_folder(tmp_path / "servers" / name, port)
        entries.append(fake_server_entry(server_id, name, folder, port))
    data = {
        "servers": entries,
        "paths": {"data_dir": str(tmp_path / "mcsc-data")},
        "monitor": {"auto_restart": False, "restart_delay": 0.2, "sample_interval": 1},
        "notifications": {"discord_enabled": False, "email_enabled": False},
        # A CI machine can have under 20 GB free: no "Low disk space" alerts.
        "thresholds": {"disk_free_gb": 0},
    }
    merged = _deep_merge({k: v for k, v in DEFAULTS.items() if k != "server"}, data)
    for key, value in overrides.items():
        node = merged
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    cfg = Config(merged, tmp_path / "config.yaml")
    cfg.ensure_dirs()
    return cfg


def build_config(tmp_path: Path, **overrides) -> Config:
    """A config pointing at a throwaway 'Minecraft Server' folder.

    The launch command is replaced with a small Python fake server, so the
    whole lifecycle is exercised without a JVM and without touching a real
    world folder.
    """
    mc_dir = tmp_path / "Minecraft Server"
    for sub in (
        "mods",
        "config",
        "world",
        "world_nether",
        "world_the_end",
        "logs",
        "crash-reports",
    ):
        (mc_dir / sub).mkdir(parents=True, exist_ok=True)
    (mc_dir / "fabric-server-launch.jar").write_bytes(b"not a real jar")
    (mc_dir / "server.properties").write_text(
        "server-port=25565\nmax-players=20\n", encoding="utf-8"
    )
    (mc_dir / "world" / "level.dat").write_bytes(b"x" * 2048)
    (mc_dir / "logs" / "latest.log").write_text(
        "[10:00:00] [Server thread/INFO]: hello\n", encoding="utf-8"
    )

    data = {
        "server": {
            "id": "test",
            "name": "Test Server",
            "directory": str(mc_dir),
            "raw_command": [sys.executable, str(FAKE_SERVER)],
            "stop_timeout": 10,
            "start_timeout": 20,
        },
        "paths": {"data_dir": str(tmp_path / "mcsc-data")},
        "monitor": {"auto_restart": False, "restart_delay": 0.2, "sample_interval": 1},
        "notifications": {"discord_enabled": False, "email_enabled": False},
        # A CI machine can have under 20 GB free: no "Low disk space" alerts.
        "thresholds": {"disk_free_gb": 0},
    }
    merged = _deep_merge(DEFAULTS, data)
    for key, value in overrides.items():
        node = merged
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    # Point the config at a throwaway file so anything that calls save()
    # (the settings API, for instance) writes into tmp_path, never into
    # the real project folder.
    cfg = Config(merged, tmp_path / "config.yaml")
    cfg.ensure_dirs()
    return cfg


@pytest.fixture
def config(tmp_path):
    return build_config(tmp_path)


@pytest.fixture
def make_config(tmp_path):
    def _make(**overrides):
        return build_config(tmp_path, **overrides)

    return _make


@pytest.fixture
def client(config, monkeypatch):
    """The real app, signed in as admin with PASSWORD."""
    from fastapi.testclient import TestClient

    from agent.main import create_app
    from agent.security.auth import hash_password

    monkeypatch.setenv("MCSC_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("MCSC_ADMIN_PASSWORD_HASH", hash_password(PASSWORD, rounds=1000))
    monkeypatch.delenv("MCSC_API_TOKEN", raising=False)
    with TestClient(create_app(config)) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def quick_password_hashing(monkeypatch):
    """Tests hash with a tiny scrypt (the real one takes about a quarter of a
    second per sign-in); test_password_rehash covers the real figures."""
    from agent.security.auth import passwords

    monkeypatch.setattr(passwords, "SCRYPT_N", 16)
    monkeypatch.setattr(passwords, "SCRYPT_P", 1)


@pytest.fixture(autouse=True)
def no_wait_before_the_agent_stops(monkeypatch):
    """Players get ten seconds' warning when the agent stops. A test with a
    player online would wait them out each time; test_less_downtime sets its
    own time and checks the warning."""
    from agent import downtime

    monkeypatch.setattr(downtime, "WARN_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def isolated_startup_log(tmp_path_factory, monkeypatch):
    """Never let a test write into the project's real logs/startup.log."""
    from agent import startup_diag

    directory = tmp_path_factory.mktemp("startup-logs")
    monkeypatch.setenv("MCSC_STARTUP_LOG_DIR", str(directory))
    startup_diag.set_log_dir(directory)
    yield directory
    startup_diag.set_log_dir(directory)


@pytest.fixture(autouse=True)
def isolated_app_data(tmp_path_factory, monkeypatch):
    """The default data folder (%ProgramData% or ~/.local/share) always
    points into a throwaway folder, never at the real one."""
    base = tmp_path_factory.mktemp("app-data")
    monkeypatch.setenv("ProgramData", str(base))
    monkeypatch.setenv("XDG_DATA_HOME", str(base))
    return base


@pytest.fixture(autouse=True)
def isolated_saved_lists(monkeypatch):
    """Saved site answers and what they taught (Java, safety notes) never
    carry over from one test to the next."""
    from agent import notes, savedlists
    from agent.minecraft import java

    monkeypatch.setattr(savedlists, "_root", None)
    monkeypatch.setattr(java, "FROM_MOJANG", {})
    monkeypatch.setattr(java, "NOTES_ROWS", [])
    monkeypatch.setattr(notes, "BAD_FILES", {})


@pytest.fixture(autouse=True)
def no_shipped_suggestions(monkeypatch, tmp_path_factory):
    """No add-on suggestions unless a test sets some, so no route asks
    Modrinth about them in the background."""
    from agent import notes

    monkeypatch.setattr(notes, "SHIPPED", tmp_path_factory.mktemp("notes") / "none.json")
    monkeypatch.setattr(notes, "RECOMMENDED", [])


@pytest.fixture(autouse=True)
def no_real_sites(monkeypatch):
    """Downloads and site lists never reach the real internet in a test
    (on CI they could: a search then got real CurseForge results). A test
    that needs a site sets its own fake transport over this one."""
    import httpx

    from agent import downloads

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no internet in tests", request=request)

    monkeypatch.setattr(downloads, "TRANSPORT", httpx.MockTransport(offline))


@pytest.fixture(autouse=True)
def simple_words(monkeypatch):
    """Every test starts with the desktop app's words in Simple. The mode is
    one shared value, so a window left in Technical would change the words
    a later test without a window checks."""
    from desktop import words

    monkeypatch.setitem(words.mode, "technical", False)


@pytest.fixture(autouse=True)
def no_certificate_watch(monkeypatch):
    """Test configs have HTTPS on but no certificate file, so the agent's
    certificate watch adds a "certificate problem" alert 5 seconds after it
    starts. A slow test would then find an alert it never made. The check
    itself has its own test (test_no_fabrication.py)."""
    from agent.core import AgentCore

    async def no_watch(self) -> None:
        return None

    monkeypatch.setattr(AgentCore, "_certificate_watch_loop", no_watch)


@pytest.fixture(autouse=True)
def fresh_curseforge_sign_in(monkeypatch):
    """Each test signs in to the CurseForge relay afresh, with its own pace."""
    from agent.mods import curseforge
    from agent.mods.hangar import Pace

    monkeypatch.setattr(curseforge, "SIGN_IN", curseforge.SignIn())
    monkeypatch.setattr(curseforge, "PACE", Pace(60, 60.0))
    monkeypatch.delenv(curseforge.ENV_KEY, raising=False)


@pytest.fixture(autouse=True)
def clean_fake_env():
    keys = [
        "FAKE_CRASH_ON_START",
        "FAKE_CRASH_WHEN_ONLINE",
        "FAKE_MIXIN_CRASH",
        "FAKE_HANG",
        "FAKE_BOOT_DELAY",
        "FAKE_TYPE",
        "FAKE_MC_VERSION",
        "FAKE_LOADER_VERSION",
        "FAKE_CHECK_EULA",
        "FAKE_BEDROCK_VERSION",
        "FAKE_SAVE_QUERY",
        # This PC's meeting point id and secret: setup makes them.
        "MCSC_RELAY_PC_ID",
        "MCSC_RELAY_SECRET",
    ]
    saved = {k: os.environ.pop(k, None) for k in keys}
    yield
    for k, v in saved.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v


@pytest.fixture
def multi(tmp_path):
    return build_multi_config(tmp_path)


@pytest.fixture
def multi_client(multi, monkeypatch):
    """The real app with several servers, signed in as admin."""
    from fastapi.testclient import TestClient

    from agent.main import create_app
    from agent.security.auth import hash_password

    monkeypatch.setenv("MCSC_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("MCSC_ADMIN_PASSWORD_HASH", hash_password(PASSWORD, rounds=1000))
    monkeypatch.delenv("MCSC_API_TOKEN", raising=False)
    with TestClient(create_app(multi)) as client:
        token = client.post(
            "/api/auth/login", json={"username": "admin", "password": PASSWORD}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


# ------------------------------------------------------------ desktop app
class LiveAgent:
    """The real agent on a real port on 127.0.0.1, so the desktop app's live
    feed (a websocket) connects exactly as it does on a PC. Plain HTTP: the
    certificate pinning has its own tests."""

    def __init__(self, config) -> None:
        import socket

        self.config = config
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]

    def start(self) -> None:
        import threading
        import time

        import uvicorn

        from agent.main import create_app

        self.app = create_app(self.config)
        self.server = uvicorn.Server(
            uvicorn.Config(
                self.app, host="127.0.0.1", port=self.port, log_level="warning", access_log=False
            )
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.server.started:
            assert time.monotonic() < deadline, "the agent did not start"
            time.sleep(0.02)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=20)


@pytest.fixture
def agent_http(tmp_path, monkeypatch):
    """The real agent with two fake servers, not signed in: the desktop app
    signs itself in, exactly as it does against a real PC. ``.agent`` is the
    running agent (``.agent.app.state.core``, ``.agent.stop()``)."""
    import httpx

    from agent.security.auth import hash_password

    monkeypatch.setenv("MCSC_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("MCSC_ADMIN_PASSWORD_HASH", hash_password(PASSWORD, rounds=1000))
    monkeypatch.delenv("MCSC_API_TOKEN", raising=False)
    # Every request here comes from one test client, the test's own checks
    # included. No TLS, so no "certificate can't be read" alert either.
    config = build_multi_config(
        tmp_path, **{"security.rate_limit_requests": 10_000, "tls.enabled": False}
    )
    agent = LiveAgent(config)
    agent.start()
    # Prices read just now, so the anti-cheat card on the Mods page doesn't
    # ask Spiget (the real site, or a test's fake one that only knows its own hosts).
    import time

    from agent import anticheat

    agent.app.state.core.db.set_setting(
        anticheat.PRICES_SETTING, {"vulcan": {"tried_at": time.time()}}
    )
    # A PC that's been set up: the first-run questions were answered (skipped)
    # already, so they don't pop up over every test. tests/test_desktop_welcome.py
    # takes this away to ask them.
    agent.app.state.core.db.set_setting("user:admin:welcome", {"first_time": None, "kinds": []})
    from desktop.agent import KEEP_ALIVE

    with httpx.Client(
        base_url=f"http://127.0.0.1:{agent.port}", timeout=15, limits=KEEP_ALIVE
    ) as client:
        client.agent = agent  # type: ignore[attr-defined]
        yield client
    if not agent.server.should_exit:
        agent.stop()


@pytest.fixture(autouse=True)
def only_listed_moves(caplog):
    """Fails a test in which a server made a move that isn't in MOVES
    (agent/minecraft/state.py)."""
    yield
    records = caplog.get_records("setup") + caplog.get_records("call")
    assert not [r.getMessage() for r in records if str(r.msg).startswith("server state went from")]


@pytest.fixture(scope="session")
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 is in requirements-dev")
    app = widgets.QApplication.instance() or widgets.QApplication([])
    app.setStyle("Fusion")
    yield app


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_teardown(item, nextitem):
    """Close the desktop app's windows after each test, before its agent
    stops, so their live feeds stop instead of trying the next test's agent
    with an old sign-in. Then delete them: a closed window keeps its timers,
    and processEvents() alone never runs deleteLater(), so old windows piled
    up and kept calling closed agents until later tests timed out."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets else None
    windows = [w for w in app.topLevelWidgets() if hasattr(w, "feed")] if app else []
    if not windows:
        return
    from PySide6.QtCore import QEvent, QThreadPool

    for window in windows:
        window.quitting = True
        window.close()
    # Let running agent calls finish while the agent is still up.
    QThreadPool.globalInstance().waitForDone(5000)
    app.processEvents()
    for window in windows:
        window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
