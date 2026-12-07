"""The installer's brain, behind its window.

``mcsc.exe setup`` (started by setup.exe) opens the setup window
(``installer/app``, a native Windows app). The window only asks; this class
answers its questions (what is installed already, is this a server folder,
is an older version in that folder, who is playing) and starts
``installer/engine.py`` on a thread of its own, whose real progress the
window shows.

With ``--quiet`` there is no window at all: the engine runs with what the
command line and the found install say (used by CI and by updates started
from the apps).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from agent import __version__, appinfo, colors

from . import detect, engine, java_setup, layout
from .detect import Found as FoundInstall
from .installlog import InstallLog
from .system import System

ALREADY_RUNNING = "Another setup is already running. Let it finish, then try again."


class Wizard:
    """What the screens know and what they asked for."""

    def __init__(self, args: argparse.Namespace, system: System | None = None):
        self.args = args
        self.system = system or System()
        self.data_root = Path(args.data_root) if args.data_root else self._data_root(args)
        self.source_dir = Path(args.source) if args.source else appinfo.program_dir()
        self.found: list[detect.Found] = []
        self.engine: engine.Engine | None = None
        self.result: engine.Result | None = None
        self.snapshot: dict[str, Any] | None = None
        self.thread: threading.Thread | None = None
        self.java: list[java_setup.JavaFound] = []
        # The command line as given, without what setup.exe adds itself:
        # to start again with Administrator rights (relaunch_as_admin).
        self.argv: list[str] = []
        # The Tailscale step ("Agent only"): its work runs on a thread.
        self.tailscale_thread: threading.Thread | None = None
        self.tailscale_page: str | None = None
        self.tailscale_problem = ""
        self.detect()

    @staticmethod
    def _data_root(args: argparse.Namespace) -> Path:
        """The data folder of the copy named with --program-dir (repair,
        uninstall and updates name it), else the standard one."""
        if args.program_dir:
            record = appinfo.install_record(Path(args.program_dir))
            if record and record.get("data_root"):
                return Path(record["data_root"])
        return layout.data_root()

    # ------------------------------------------------------------ what is here
    def detect(self) -> None:
        probes = detect.probe_windows()
        self.found = detect.find_installs(
            task_folder=probes["task_folder"],
            registry_folder=probes["registry_folder"],
            data_root=self.data_root,
        )
        try:
            self.java = java_setup.find_java()
        except Exception:
            self.java = []

    def state(self) -> dict[str, Any]:
        choices = []
        for found in self.found:
            try:
                action, why = engine.decide_action(found)
                refused = None
            except engine.Refused as exc:
                action, why, refused = "refused", "", exc.message
            choices.append(
                {
                    **found.to_dict(),
                    "describe": found.describe(),
                    "action": action,
                    "why": why,
                    "refused": refused,
                    "servers": self.server_javas(found),
                    "agent_only": bool(
                        (appinfo.install_record(found.program_dir) or {}).get("agent_only")
                    ),
                }
            )
        best = java_setup.best_java(self.java)
        return {
            "version": __version__,
            "found": choices,
            "admin": self.system.is_admin(),
            "program_dir": str(layout.default_program_dir()),
            "data_root": str(self.data_root),
            "palette": colors.palette(),
            "java": {
                "found": [j.to_dict() for j in self.java],
                "best": best.to_dict() if best else None,
                "needed": java_setup.NEWEST_NEEDED,
                "install": java_setup.temurin_major(java_setup.NEWEST_NEEDED),
            },
            "uninstall": bool(self.args.uninstall),
            # Removing a copy for connecting only needs no Administrator rights.
            "connect_only": bool(
                (appinfo.install_record(Path(self.args.program_dir)) or {}).get("connect_only")
            )
            if self.args.program_dir
            else False,
            "run_servers": bool(getattr(self.args, "run_servers", False)),
            "default_import_to": str(Path.home() / "Minecraft Servers"),
        }

    def server_javas(self, found: FoundInstall) -> list[dict[str, Any]]:
        """Each server of a found install with the Java it runs on, read by
        running it (``major`` None: it doesn't run). Empty when the settings
        can't be read; the update itself reports that."""
        from agent.config import Config

        try:
            config = Config.load(found.config_path, found.env_path)
            ids = config.server_ids
        except Exception:
            return []
        known = {j.path: j.major for j in self.java}
        out = []
        for server_id in ids:
            settings = config.server_settings(server_id)
            java = settings.java or "java"
            if java not in known:
                known[java] = java_setup.find_java([Path(java)])[0].major
            out.append({"id": server_id, "name": settings.name, "java": java, "major": known[java]})
        return out

    # ------------------------------------------------------------ checks the screens ask for
    def check_folder(self, path: str) -> dict[str, Any]:
        from .servers import describe_folder

        return describe_folder(path, protected=[layout.default_program_dir(), self.data_root])

    def check_install_folder(self, path: str) -> dict[str, Any]:
        """For the Advanced folder field: is an older version already there?"""
        folder = Path(path.strip().strip('"'))
        if not folder.is_absolute():
            return {"ok": False, "problem": "Enter the whole path, for example C:\\Apps."}
        found = detect.classify(folder)
        if found is None:
            return {"ok": True, "older": False}
        verdict = layout.compare_versions(__version__, found.version)
        return {
            "ok": verdict != "older",
            "older": verdict in ("newer", "unknown"),
            "same": verdict == "same",
            "found": found.to_dict(),
            "problem": None
            if verdict != "older"
            else f"A newer version ({found.version}) is installed there, so it can't be replaced.",
        }

    def check_import(self, path: str) -> dict[str, Any]:
        from agent.transfer import TransferError, read_manifest

        try:
            manifest = read_manifest(Path(path.strip().strip('"')))
        except (TransferError, OSError) as exc:
            return {"ok": False, "problem": str(exc)}
        return {
            "ok": True,
            "servers": [s.get("name") for s in manifest.get("servers", [])],
            "includes": manifest.get("includes", {}),
        }

    def players(self, index: int) -> dict[str, Any]:
        """Who is playing on the copy about to be updated, from the app itself."""
        found = self.found[index]
        from .setup_tool import read_env
        from .system import read_address

        token = read_env(found.env_path).get("MCSC_API_TOKEN", "")
        self.system.host, port, tls = read_address(found.config_path)
        if not token or not self.system.agent_answers(port, tls):
            return {"known": False, "online": None, "running": 0}
        try:
            rows = self.system.api(port, tls, token, "GET", "/servers")["servers"]
        except Exception:
            # The app answers but wouldn't list its servers: one may be
            # running with people on it, so ask rather than assume.
            return {"known": False, "online": None, "running": None}
        counts = [r.get("players_online") for r in rows if r.get("state") in ("ONLINE", "STARTING")]
        if any(c is None for c in counts):
            return {"known": False, "online": None, "running": len(counts)}
        return {"known": True, "online": sum(counts), "running": len(counts)}

    # ------------------------------------------------------------ Tailscale ("Agent only")
    def tailscale(self) -> dict[str, Any]:
        """The Tailscale step's state, for an "Agent only" PC whose owner
        asked for Tailscale under Advanced: setup does the step the desktop
        app does elsewhere. Connected only when Tailscale itself says so."""
        from agent.tailscale import tailscale_status

        report = tailscale_status()
        return {
            "installed": bool(report.get("cli_found")),
            "connected": self.system.tailscale_address() is not None,
            "account": report.get("account"),
            "error": report.get("error") or "",
            "busy": self.tailscale_thread is not None and self.tailscale_thread.is_alive(),
            "page": self.tailscale_page,
            "problem": self.tailscale_problem,
        }

    def connect_tailscale(self) -> dict[str, Any]:
        """After a click: install Tailscale when it isn't (its own setup,
        refused unless Tailscale Inc. signed it), then ``tailscale up``. The
        same calls as the desktop app's step (desktop/pc.py); the window
        asks tailscale() until it connects."""
        if self.tailscale_thread is not None and self.tailscale_thread.is_alive():
            return {"ok": False}
        self.tailscale_page, self.tailscale_problem = None, ""

        def work() -> None:
            from agent.tailscale import tailscale_binary
            from desktop.pc import PCError, WindowsPC

            pc = WindowsPC()
            try:
                if tailscale_binary() is None:
                    pc.install_tailscale()
                self.tailscale_page = pc.tailscale_up()
            except PCError as exc:
                self.tailscale_problem = str(exc)

        self.tailscale_thread = threading.Thread(target=work, name="tailscale", daemon=True)
        self.tailscale_thread.start()
        return {"ok": True}

    # ------------------------------------------------------------ the work
    def choices_from(self, body: dict[str, Any]) -> engine.Choices:
        index = body.get("found")
        found = self.found[int(index)] if index is not None and self.found else None
        connect_only = bool(body.get("connect_only"))
        program_dir = Path(
            body.get("program_dir")
            or (layout.user_program_dir() if connect_only else layout.default_program_dir())
        )
        # Asked on the first screen; an update keeps what was chosen then.
        record = appinfo.install_record(program_dir) or {}
        connect_only = connect_only or bool(record.get("connect_only"))
        # An install from before the rename moves to the new folders.
        keep = found if found is not None and not found.legacy else None
        if keep is not None and keep.kind == detect.INSTALLER:
            program_dir = keep.program_dir
            record = appinfo.install_record(program_dir) or {}
        # "Agent only" or "Full app": an update keeps what was chosen, unless
        # setup was run again to switch.
        agent_only = body.get("agent_only")
        if agent_only is None:
            agent_only = record.get("agent_only")
        try:
            action = engine.decide_action(found)[0]
        except engine.Refused:
            action = engine.UPDATE  # the engine refuses it again, before changing anything
        install_java = body.get("install_java")
        if connect_only:
            data_root = Path(record.get("data_root") or layout.user_data_root())
        elif keep is not None and keep.data_root:
            data_root = keep.data_root
        else:
            data_root = self.data_root
        return engine.Choices(
            action=action,
            program_dir=program_dir,
            data_root=data_root,
            found=found,
            servers=[s for s in body.get("servers", []) if s.get("folder")],
            password=body.get("password") or None,
            start_with_pc=bool(body.get("start_with_pc", True)),
            allow_devices=bool(body.get("allow_devices", True)),
            server_ports_only=bool(body.get("server_ports_only", True)),
            import_file=Path(body["import_file"]) if body.get("import_file") else None,
            import_to=Path(body["import_to"]) if body.get("import_to") else None,
            import_passphrase=body.get("import_passphrase") or None,
            java_path=body.get("java_path") or None,
            install_java=int(install_java) if install_java else None,
            java_servers=[str(i) for i in body.get("java_servers") or []],
            setup_exe=Path(self.args.setup_exe) if self.args.setup_exe else None,
            from_app=bool(self.args.from_app),
            connect_only=connect_only,
            agent_only=bool(agent_only) and not connect_only,
            welcome=body.get("welcome") if agent_only and not connect_only else None,
            desktop_shortcut=bool(body.get("desktop_shortcut")),
            open_at_sign_in=body.get("open_at_sign_in"),
        )

    def start(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.thread and self.thread.is_alive():
            return {"ok": False, "problem": "It's already running."}
        if not self.system.hold_setup_lock():
            return {"ok": False, "problem": ALREADY_RUNNING}
        choices = self.choices_from(body)
        log = InstallLog(layout.logs_dir(choices.data_root))
        self.result = None
        self.engine = engine.Engine(
            choices, self.source_dir, self.system, log, on_progress=self._on_progress
        )
        self.snapshot = self.engine.progress.snapshot()

        def work() -> None:
            assert self.engine is not None
            self.result = self.engine.run()

        self.thread = threading.Thread(target=work, name="install", daemon=True)
        self.thread.start()
        return {"ok": True}

    def _on_progress(self, snapshot: dict[str, Any]) -> None:
        self.snapshot = snapshot

    def progress(self) -> dict[str, Any]:
        out: dict[str, Any] = {"progress": self.snapshot, "result": None}
        if self.result is not None:
            out["result"] = self.result.to_dict()
            if self.result.ok:
                out["pairing"] = self._pairing()
        return out

    def _pairing(self) -> dict[str, Any] | None:
        try:
            from agent.config import Config
            from agent.pairing import pairing_code

            assert self.engine is not None
            config = Config.load(self.engine.config_path, self.engine.env_path)
            return pairing_code(config)
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}

    def open_app(self) -> None:
        """ "Open Command Block": the desktop app, started as the person rather
        than as this Administrator setup. On the agent's PC it signs in once
        with a code: the agent keeps only the code's hash, and the app finds
        the code in its own settings, under the person's Windows account."""
        assert self.engine is not None
        c = self.engine.c
        if not c.connect_only:
            from agent.config import Config
            from agent.security.auth import write_one_time_sign_in
            from desktop.pc import WindowsPC

            config = Config.load(self.engine.config_path, self.engine.env_path)
            pc = WindowsPC()
            pc.set_setting("sign_in_username", config.admin_username)
            pc.set_setting("one_time_sign_in", write_one_time_sign_in(config.data_dir))
        self.system.open_as_user(c.program_dir / appinfo.DESKTOP_EXE)

    def relaunch_as_admin(self, run_servers: bool = False) -> bool:
        """Start this setup again with Administrator rights, for anything
        but connecting only. False: it couldn't (or the person said No)."""
        if not self.args.setup_exe:
            return False
        from .bootstrap import RELAUNCHED

        again = [RELAUNCHED, *self.argv]
        if run_servers and "--run-servers" not in again:
            again.append("--run-servers")
        return self.system.relaunch_as_admin(Path(self.args.setup_exe), again)

    def log_text(self) -> str:
        if self.engine is None:
            return ""
        return self.engine.log.text()

    # ------------------------------------------------------------ uninstall
    def uninstall(self, remove_data: bool) -> dict[str, Any]:
        from .uninstall import uninstall

        if not self.system.hold_setup_lock():
            return {"ok": False, "done": [], "problems": [ALREADY_RUNNING], "notes": []}

        return uninstall(
            Path(self.args.program_dir or appinfo.program_dir()),
            self.data_root,
            remove_data=remove_data,
            system=self.system,
            setup_exe=Path(self.args.setup_exe) if self.args.setup_exe else None,
        )


# ====================================================================
# quiet: no screens
# ====================================================================
def quiet(wizard: Wizard) -> int:
    args = wizard.args
    if args.uninstall:
        result = wizard.uninstall(remove_data=args.remove_data)
        _write_result(args, result)
        return 0 if result.get("ok") else 1
    index = 0 if wizard.found else None
    if args.program_dir and wizard.found:
        wanted = os.path.normcase(str(Path(args.program_dir)))
        index = next(
            (
                i
                for i, f in enumerate(wizard.found)
                if os.path.normcase(str(f.program_dir)) == wanted
            ),
            index,
        )
    body: dict[str, Any] = {
        "found": index,
        "program_dir": args.program_dir,
        "password": os.environ.get(args.password_env) if args.password_env else None,
        "start_with_pc": not args.no_startup,
        "allow_devices": not args.no_firewall,
        "server_ports_only": not args.keep_java_rule,
        "servers": [{"folder": f, "name": Path(f).name} for f in args.server_folder or []],
        "java_path": args.java,
    }
    try:
        started = wizard.start(body)
    except Exception as exc:
        started = {"ok": False, "problem": f"Setup couldn't start: {exc}"}
    if not started["ok"]:
        choices = wizard.choices_from(body)
        failed = engine.Result(
            ok=False, action=choices.action, version=__version__, message=started["problem"]
        )
        if args.from_app:
            # The app was closed for this update and waits for its result.
            engine.record_result(choices, failed)
            engine.reopen_app(wizard.system, choices)
        _write_result(args, failed.to_dict())
        print(json.dumps({"ok": False, "message": started["problem"]}))
        return 1
    assert wizard.thread is not None
    wizard.thread.join()
    assert wizard.result is not None
    result = wizard.result.to_dict()
    _write_result(args, result)
    print(json.dumps({k: result[k] for k in ("ok", "action", "failed_step", "message")}))
    return 0 if wizard.result.ok else 1


def _write_result(args: argparse.Namespace, result: dict[str, Any]) -> None:
    if args.result_file:
        Path(args.result_file).write_text(json.dumps(result, indent=2, default=str), "utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="setup", description="Install or update the app.")
    parser.add_argument("--quiet", action="store_true", help="no screens (automation, updates)")
    parser.add_argument("--update", action="store_true", help="update the copy that's installed")
    parser.add_argument("--from-app", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--run-servers", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--remove-data", action="store_true", help="with --uninstall")
    parser.add_argument("--program-dir", help="where to install (Advanced)")
    parser.add_argument("--data-root", help=argparse.SUPPRESS)
    parser.add_argument("--source", help=argparse.SUPPRESS)
    parser.add_argument("--setup-exe", help=argparse.SUPPRESS)
    parser.add_argument("--server-folder", action="append", help="with --quiet")
    parser.add_argument("--java", help="with --quiet: the java.exe for the servers")
    parser.add_argument(
        "--password-env",
        help="with --quiet: the environment variable holding the password "
        "(never put a password on a command line)",
    )
    parser.add_argument("--no-startup", action="store_true")
    parser.add_argument("--no-firewall", action="store_true")
    parser.add_argument("--keep-java-rule", action="store_true")
    parser.add_argument("--result-file", help="write the outcome here as JSON")
    return parser


def _without_setup_exe(argv: list[str]) -> list[str]:
    out, skip = [], False
    for arg in argv:
        if skip:
            skip = False
        elif arg == "--setup-exe":
            skip = True
        elif not arg.startswith("--setup-exe="):
            out.append(arg)
    return out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    wizard = Wizard(args)
    wizard.argv = _without_setup_exe(argv)
    if args.quiet:
        return quiet(wizard)
    from .app.window import run

    return run(wizard)


if __name__ == "__main__":
    sys.exit(main())
