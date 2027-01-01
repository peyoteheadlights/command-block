"""Agent entry point.

    python -m agent.main            serve (HTTPS by default)
    python -m agent.main --check    full diagnostic report, no serving
    python -m agent.main --check --deep   also performs a real TLS handshake

HTTPS is the production interface. The agent binds to one address - normally
this machine's Tailscale address - and is never intended to be reachable from
the public internet.

Path handling: every path the agent uses is resolved to an absolute path from
the project root or from the configured data directory. Nothing depends on the
current working directory, because a Windows Service starts with a different
one (usually C:\\Windows\\system32).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import logging
import socket
import ssl
import sys
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from . import __version__, pairing, requestid, startup_diag
from .api.errors import error_response, register_error_handlers
from .api.routes import router
from .api.ws import ws_router
from .config import Config
from .core import AgentCore
from .datafolder import MovePlan, MoveResult, apply_at_startup, use_data_in_use
from .diagnostics import run_diagnostics
from .events import Event
from .logging_setup import setup_logging
from .security.tls import inspect_certificate

log = logging.getLogger("msc.main")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OLD_ADDRESS_PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Command Block</title>
<h1>Command Block</h1>
<p>This address doesn't show a web page any more. Command Block now has a desktop app and phone apps.</p>
<p>On this PC, open Command Block from the Start menu. On a phone, use the
Command Block phone app. On another Windows PC, install the desktop app and
choose "Connect to someone else's PC".</p>
"""

LOOPBACK = {"127.0.0.1", "localhost", "::1", "0:0:0:0:0:0:0:1"}


def lock_down_data_folder(config: Config, startup_diag) -> None:
    """The fixed app-data folder holds the database (sign-in sessions) and
    the HTTPS private key. A folder made inside ProgramData lets every
    account on the PC read it, so make it private to the agent's account,
    SYSTEM and Administrators, and record what its access really is. A data
    folder set in config.yaml is the owner's choice and is left alone."""
    from .config import default_data_root
    from .security.certs import folder_access, secure_directory

    if config.data_dir_configured or config.data_dir != default_data_root():
        return
    if folder_access(config.data_dir)[0] != "private":
        secure_directory(config.data_dir)
    status, detail = folder_access(config.data_dir)
    startup_diag.record("data_folder_access", ok=status == "private", detail=detail, status=status)
    if status != "private":
        log.warning("data folder %s is not private: %s", config.data_dir, detail)


class TLSConfigError(RuntimeError):
    """Raised when HTTPS is requested but cannot be served honestly."""


def resolve_tls(config: Config) -> tuple[str, str] | None:
    """Verify the certificate and key before uvicorn is handed them.

    Failing here with a clear message is far better than a TLS handshake that
    breaks in a browser with no explanation.
    """
    if not config.tls_enabled:
        return None
    cert = config.tls_certificate
    key = config.tls_private_key
    if not cert or not key:
        raise TLSConfigError(
            "tls.enabled is true but tls.certificate or tls.private_key is empty. "
            "Run: python -m installer.make_certs"
        )
    info = inspect_certificate(cert, key)
    if info.certificate_present is False:
        raise TLSConfigError(
            f"TLS certificate not found: {cert}\nRun: python -m installer.make_certs"
        )
    if info.key_present is False:
        raise TLSConfigError(
            f"TLS private key not found: {key}\nRun: python -m installer.make_certs"
        )
    if not info.parsed:
        raise TLSConfigError(f"The TLS certificate could not be parsed: {info.parse_error}")
    if info.key_matches_certificate is False:
        raise TLSConfigError(
            "The TLS private key does not match the certificate. "
            "Re-issue both together: python -m installer.make_certs --renew"
        )
    if info.expired:
        raise TLSConfigError(
            "The TLS certificate is outside its validity window. "
            "Renew it: python -m installer.make_certs --renew"
        )
    return str(cert), str(key)


def create_app(config: Config, data_move: MoveResult | None = None) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        startup_diag.record("controller_initializing")
        try:
            core = AgentCore(config)
            app.state.core = core
            core.restart = getattr(app.state, "restart", None)
            await core.start()
            await asyncio.to_thread(pairing.write_pairing_file, config)
            if data_move is not None:
                # Shown in the apps' history, so the move (or why it
                # did not happen) is visible without reading log files.
                await core.bus.publish(
                    Event(
                        type="data_folder_moved" if data_move.ok else "data_folder_not_moved",
                        level="success" if data_move.ok else "warn",
                        message=data_move.message,
                        data=data_move.to_dict(),
                    )
                )
        except Exception as exc:
            startup_diag.record_exception("controller_initialization", exc)
            raise
        startup_diag.record(
            "controller_initialized",
            ok=True,
            detail=", ".join(
                f"{sid}: state={ctx.server.state.value}, java={ctx.server.java_version or 'unknown'}"
                for sid, ctx in core.servers.items()
            ),
            url=config.base_url,
        )
        log.info("agent ready on %s", config.base_url)
        try:
            yield
        finally:
            await core.stop()
            log.info("agent stopped")
            # Close the startup record here, inside the server's own graceful
            # shutdown. uvicorn re-raises the stop signal after this hook, which
            # ends the process before main() regains control, so this is the
            # last reliable point to record how the run ended.
            startup_diag.record("controller_stopped")
            startup_diag.finish("stopped", detail="graceful shutdown")

    app = FastAPI(
        title="Command Block",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.config = config

    # CORS stays off: the desktop and phone apps aren't browsers, so they
    # don't need it. If you ever host a web page that calls the API, list its
    # exact origin - never "*", which would be an open door on authenticated routes.
    origins = [str(o) for o in config.network.allowed_origins]
    if origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,  # bearer tokens, never cookies
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
        )

    hsts_enabled = config.tls.hsts and config.tls_enabled
    hsts_value = f"max-age={config.tls.hsts_max_age}"
    if config.tls.hsts_include_subdomains:
        hsts_value += "; includeSubDomains"

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        # The agent serves no web pages besides the plain old-address one,
        # so a browser may load nothing at all.
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        # HSTS is only meaningful, and only safe, over a real HTTPS connection.
        # It is never sent on loopback, so http://127.0.0.1 development is not
        # poisoned into being permanently HTTPS-only in the browser.
        if hsts_enabled and request.url.scheme == "https" and request.url.hostname not in LOOPBACK:
            response.headers["Strict-Transport-Security"] = hsts_value
        return response

    @app.middleware("http")
    async def audit_every_action(request: Request, call_next):
        """Every change made through the API is in the audit log with who
        made it. Routes that write their own, more specific entry mark the
        request (deps.audit); any other signed-in POST, PUT or DELETE gets a
        plain entry here, including the ones refused for lack of permission."""
        response = await call_next(request)
        if request.method in ("POST", "PUT", "DELETE") and request.url.path.startswith("/api/"):
            state = request.scope.get("state") or {}
            principal = state.get("principal")
            if principal is not None and not state.get("audited"):
                core = getattr(request.app.state, "core", None)
                route = request.scope.get("route")
                status = response.status_code
                result = "ok" if status < 400 else "denied" if status in (401, 403) else "failed"
                if core is not None:
                    try:
                        core.db.audit(
                            f"{request.method} {getattr(route, 'path', request.url.path)}",
                            user=principal.user,
                            target=request.url.path[:200],
                            result=result,
                            detail=f"HTTP {status}",
                            source_ip=state.get("client_ip"),
                            server_id=(request.scope.get("path_params") or {}).get("server_id"),
                        )
                    except Exception:
                        log.warning("Could not write to the audit log", exc_info=True)
        return response

    @app.middleware("http")
    async def request_ids(request: Request, call_next):
        """Added last, so it runs first: every other middleware, route and
        log line sees the ID (agent/requestid.py)."""
        rid = requestid.accept(request.headers.get(requestid.HEADER))
        request.state.request_id = rid
        requestid.current.set(rid)
        response = await call_next(request)
        response.headers[requestid.HEADER] = rid
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # The stack trace goes to the log file, never to the browser.
        rid = getattr(request.state, "request_id", None)
        token = requestid.current.set(rid)
        try:
            log.exception("unhandled error on %s %s", request.method, request.url.path)
        finally:
            requestid.current.reset(token)
        return error_response(
            request,
            500,
            {
                "detail": "The agent hit an unexpected error. Use Get help in PC settings "
                "and quote the error number."
            },
        )

    register_error_handlers(app)
    app.include_router(router)
    app.include_router(ws_router)

    # Old bookmarks and home-screen icons land here.
    @app.get("/", include_in_schema=False)
    async def old_address():
        return HTMLResponse(OLD_ADDRESS_PAGE)

    return app


def create_redirect_app(https_port: int) -> FastAPI:
    """A listener that does nothing but send browsers to HTTPS.

    It serves no API, no static files and no session. Anything that is not a
    GET or HEAD gets 400 rather than a redirect, because silently redirecting a
    POST would invite a client to resend credentials over plain HTTP.
    """
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def to_https(request: Request, path: str = ""):
        host = request.url.hostname or "localhost"
        target = request.url.replace(scheme="https", netloc=f"{host}:{https_port}")
        return RedirectResponse(str(target), status_code=308)

    @app.api_route(
        "/{path:path}",
        methods=["POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        include_in_schema=False,
    )
    async def refuse(request: Request, path: str = ""):
        return JSONResponse(
            status_code=400,
            content={
                "detail": "This agent only accepts API requests over HTTPS. "
                f"Use https://<host>:{https_port}{request.url.path}"
            },
        )

    return app


def _run_redirect_listener(host: str, http_port: int, https_port: int) -> threading.Thread:
    def serve():
        try:
            config = uvicorn.Config(
                create_redirect_app(https_port),
                host=host,
                port=http_port,
                log_level="warning",
                access_log=False,
            )
            asyncio.run(uvicorn.Server(config).serve())
        except OSError as exc:
            log.warning(
                "HTTP redirect listener could not start on %s:%s (%s). HTTPS is unaffected.",
                host,
                http_port,
                exc,
            )
        except Exception:  # pragma: no cover
            log.exception("HTTP redirect listener stopped")

    thread = threading.Thread(target=serve, name="http-redirect", daemon=True)
    thread.start()
    return thread


def listen_sockets(
    host: str, port: int, address_ready: bool, home: str | None = None
) -> list[socket.socket]:
    """The sockets the API listens on. A Tailscale address also gets
    127.0.0.1, so the desktop app on this PC still works when Tailscale is
    down; before the address appears, 127.0.0.1 is used alone. ``home`` (the
    home network address, HTTPS only) is added too, so apps on the same
    Wi-Fi connect straight to this PC. If it can't be used, it is skipped."""
    if host in LOOPBACK or host in ("0.0.0.0", "::"):
        hosts = [host]
    else:
        hosts = ["127.0.0.1", host] if address_ready else ["127.0.0.1"]
    if home and host not in ("0.0.0.0", "::") and home not in hosts:
        hosts.append(home)
    sockets = []
    for name in hosts:
        sock = socket.socket(socket.AF_INET6 if ":" in name else socket.AF_INET)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((name, port))
        except OSError as exc:
            sock.close()
            if name != home:
                raise
            log.warning("Not listening on the home network address: %s", exc)
            continue
        sock.set_inheritable(True)
        sockets.append(sock)
    return sockets


def _restart_when_address_appears(server: uvicorn.Server, host: str, restart: list) -> None:
    """Serving on 127.0.0.1 alone because the address never came: stop once
    it appears, so the startup task's keep-alive starts the agent again on it."""
    while not wait_for_bind_address(host, 60):
        pass
    log.warning("The address %s is available now. Restarting to listen on it.", host)
    restart.append(True)
    server.should_exit = True


def address_missing(host: str, waited: float) -> str:
    """Said when ``host`` never came up. Tailscale is only named when the
    agent was moved onto a Tailscale address."""
    from .tailscale_watch import TAILSCALE_RANGE

    try:
        tailscale = ipaddress.ip_address(host) in TAILSCALE_RANGE
    except ValueError:
        tailscale = False
    hint = " Is Tailscale running?" if tailscale else ""
    return (
        f"The address {host} never became available (waited {waited:.0f}s).{hint} "
        "Listening on 127.0.0.1 only until it does."
    )


def wait_for_bind_address(host: str, timeout: float, interval: float = 3.0) -> bool:
    """Wait until `host` is an address this machine can bind to.

    At boot the Tailscale adapter can take several seconds - sometimes a
    minute - to receive its 100.x address. Binding before then fails with
    WinError 10049, uvicorn exits, and a clean exit is not treated as a failure
    by Windows, so nothing restarts it. Waiting here removes that race.

    Loopback and wildcard addresses are always available and return at once.
    """
    if host in LOOPBACK or host in ("0.0.0.0", "::", ""):
        return True
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    deadline = time.monotonic() + max(timeout, 0)
    attempt = 0
    while True:
        attempt += 1
        try:
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                probe.bind((host, 0))  # port 0: tests the address, not our port
            if attempt > 1:
                startup_diag.record("bind_address_available", host=host, attempts=attempt)
            return True
        except OSError as exc:
            if attempt == 1 or attempt % 5 == 0:
                startup_diag.record(
                    "bind_address_waiting",
                    host=host,
                    attempt=attempt,
                    error=f"{type(exc).__name__}: {exc}",
                )
            if time.monotonic() >= deadline:
                startup_diag.record(
                    "bind_address_gave_up",
                    host=host,
                    attempts=attempt,
                    error=f"{type(exc).__name__}: {exc}",
                )
                return False
            time.sleep(interval)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Command Block agent")
    parser.add_argument("--config", help="Path to config.yaml (absolute path recommended)")
    parser.add_argument("--env", help="Path to the .env file holding secrets")
    parser.add_argument("--host", help="Override the bind address")
    parser.add_argument("--port", type=int, help="Override the bind port")
    parser.add_argument(
        "--check", action="store_true", help="Run diagnostics and exit without serving"
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help="With --check: also perform a real TLS handshake against a running agent",
    )
    parser.add_argument("--json", action="store_true", help="With --check: emit JSON")
    parser.add_argument(
        "--no-tls",
        action="store_true",
        help="Serve plain HTTP. Only permitted on a loopback address.",
    )
    parser.add_argument(
        "--launched-by",
        default="manual",
        help="Recorded in logs/startup.log. The Windows startup task passes 'task'.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point. Every stage is written to logs/startup.log, because when
    Windows starts the agent there is nobody watching a console."""
    raw_argv = list(sys.argv if argv is None else ["agent.main", *argv])
    startup_diag.attach_streams_if_missing()
    startup_diag.install_excepthook()
    launched_by = "manual"
    for index, value in enumerate(raw_argv):
        if value == "--launched-by" and index + 1 < len(raw_argv):
            launched_by = raw_argv[index + 1]
        elif value.startswith("--launched-by="):
            launched_by = value.split("=", 1)[1]
    is_check = "--check" in raw_argv
    if not is_check:
        startup_diag.begin(raw_argv, launched_by)
    try:
        code = _main(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if not is_check:
            startup_diag.finish("exited", exit_code=code)
        raise
    except BaseException as exc:
        if not is_check:
            startup_diag.record_exception("main", exc)
            startup_diag.finish("crashed", error=f"{type(exc).__name__}: {exc}")
        raise
    if not is_check:
        startup_diag.finish("stopped" if code == 0 else "failed", exit_code=code)
    return code


def _use_new_data_folder(config: Config) -> MoveResult | None:
    """Before anything creates folders in the new data folder or reads the
    certificate: an old <server>/mcsc-data is copied there once."""
    data_move = apply_at_startup(config)
    if data_move is not None:
        startup_diag.record(
            "data_folder_moved" if data_move.ok else "data_folder_not_moved",
            ok=data_move.ok,
            detail=data_move.message,
            source=str(data_move.source),
            target=str(data_move.target),
            warnings=data_move.warnings,
        )
    lock_down_data_folder(config, startup_diag)
    return data_move


def _print_check(config: Config, args: argparse.Namespace, data_plan: MovePlan | None) -> int:
    """The --check report. Returns the exit code: 1 when something failed."""
    report = run_diagnostics(config, deep=args.deep, data_plan=data_plan)
    if args.json:
        import json

        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(report.render())
    return 0 if not report.failures else 1


def _https_files(config: Config, host: str, port: int) -> tuple[str, str] | None:
    """The certificate and key to serve with, or None for plain HTTP, which
    only this PC itself may use. Raises TLSConfigError with what to tell the
    person when the agent can't start."""
    if config.tls_enabled:
        try:
            ssl_files = resolve_tls(config)
        except TLSConfigError as exc:
            log.error("HTTPS cannot start: %s", exc)
            startup_diag.record("tls_failed", error=str(exc))
            raise TLSConfigError(f"HTTPS cannot start:\n{exc}") from exc
        if ssl_files:
            startup_diag.record("tls_ready", certificate=ssl_files[0])
        return ssl_files
    if host not in LOOPBACK:
        log.error(
            "Refusing to serve plain HTTP on %s. Credentials would cross the network "
            "unencrypted. Enable tls.enabled, or bind to 127.0.0.1.",
            host,
        )
        raise TLSConfigError(
            f"Refusing to serve plain HTTP on {host}.\n"
            "HTTP is only allowed on 127.0.0.1. Enable TLS in config.yaml "
            "(tls.enabled: true) and run: python -m installer.make_certs"
        )
    log.warning("TLS is disabled. Serving plain HTTP on %s:%s (loopback only).", host, port)
    return None


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = Config.load(args.config, args.env)
    except Exception as exc:
        startup_diag.record_exception("config_load", exc)
        print(f"\nConfiguration could not be loaded: {exc}\n", file=sys.stderr)
        return 2
    if not args.check:
        startup_diag.record(
            "config_loaded",
            source=str(config.source),
            server_directory=str(config.server_dir),
            server_directory_exists=config.server_dir.is_dir(),
            data_directory=str(config.data_dir),
            java=config.server.java,
            host=config.network.host,
            port=config.network.port,
            tls=config.tls_enabled,
            password_configured=bool(config.admin_password_hash),
        )
    if args.host:
        config.override("network.host", args.host)
    if args.port:
        config.override("network.port", args.port)
    if args.no_tls:
        config.override("tls.enabled", False)

    data_move = None
    data_plan = None
    if args.check:
        # Read-only: report on the folder actually in use, create nothing in
        # the new one before the agent has copied the old one there.
        data_plan = use_data_in_use(config)
    else:
        data_move = _use_new_data_folder(config)
    config.ensure_dirs()

    host = config.network.host
    port = config.network.port

    if args.check:
        return _print_check(config, args, data_plan)

    setup_logging(config.log_dir, level=config.logging.level)
    if data_move is not None:
        (log.info if data_move.ok else log.warning)("%s", data_move.message)
        for warning in data_move.warnings:
            log.warning("%s", warning)

    if not config.admin_password_hash and not config.api_token:
        log.error(
            "No MCSC_ADMIN_PASSWORD_HASH or MCSC_API_TOKEN is set. Every API call will be "
            "refused. Run: python -m installer.make_secrets"
        )

    try:
        ssl_files = _https_files(config, host, port)
    except TLSConfigError as exc:
        print(f"\n{exc}\n", file=sys.stderr)
        return 2

    if host in ("0.0.0.0", "::"):
        log.warning(
            "Binding to %s exposes the agent on every interface, including your LAN. "
            "Prefer this machine's Tailscale address.",
            host,
        )

    bind_wait = config.network.bind_wait_seconds
    address_ready = wait_for_bind_address(host, bind_wait)
    if not address_ready:
        log.error(address_missing(host, bind_wait))

    if ssl_files and config.tls.http_redirect and address_ready:
        _run_redirect_listener(host, config.tls.http_redirect_port, port)

    app = create_app(config, data_move=data_move)
    startup_diag.record("server_binding", host=host, port=port, tls=bool(ssl_files))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            port=port,
            log_level="info",
            access_log=False,
            ws_ping_interval=20,
            ws_ping_timeout=20,
            ssl_certfile=ssl_files[0] if ssl_files else None,
            ssl_keyfile=ssl_files[1] if ssl_files else None,
            # TLS 1.2 is the floor; anything older is long broken.
            ssl_version=ssl.PROTOCOL_TLS_SERVER,
        )
    )
    restart: list = []

    def restart_now() -> None:
        restart.append(True)
        server.should_exit = True

    # Asked for after moving onto Tailscale (agent/tailscale_watch.py).
    app.state.restart = restart_now
    if not address_ready:
        threading.Thread(
            target=_restart_when_address_appears, args=(server, host, restart), daemon=True
        ).start()
    # Plain HTTP never leaves this PC, so the home address is for HTTPS only.
    home = pairing.home_address() if ssl_files else None
    sockets = listen_sockets(host, port, address_ready, home)
    bound = {sock.getsockname()[0] for sock in sockets}
    pairing.listening_on_home(home if bound & {home, "0.0.0.0", "::"} else None)
    server.run(sockets=sockets)
    return 3 if restart else 0


if __name__ == "__main__":
    sys.exit(main())
