"""How the desktop app talks to the agent: its API only, like the phone apps.

On a real PC the connection is pinned to the agent's certificate: the app
checks the certificate's SHA-256 against the pairing link's fingerprint
before it sends anything, then trusts that one certificate and nothing else.
A newer pairing link pins the PC's own CA instead (its ``ca``), so a renewed
certificate still connects.

With a newer link the app also tries more than one way to the PC, in this
order: the home Wi-Fi address (``home``), the link's address, then the
meeting point (``mp``, agent/meetingclient.py).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import ssl
import threading
from pathlib import Path
from typing import Any

import httpx
from websockets.exceptions import InvalidHandshake
from websockets.sync.client import ClientConnection, connect

from agent import appinfo
from agent.pairing import PAIRING_FILE

# websockets logs every frame at debug level, and the first one holds the
# token, so the feed's own logger never goes below info.
FEED_LOG = logging.getLogger("msc.desktop.feed")
FEED_LOG.setLevel(logging.INFO)
# Backups, restores and world imports answer only once done. Waiting stops
# after two hours of silence, so a PC that went to sleep doesn't hold on forever.
SLOW = httpx.Timeout(15, read=7200, write=120)
STILL_WORKING = "The PC hasn't answered for a long time. It may still be working on it."
CHUNK = 1024 * 1024
# The agent closes a connection after 5 s with no calls. Ours are dropped
# sooner, so a call never goes out on one the agent is closing right then
# (that fails as "Can't reach the agent").
KEEP_ALIVE = httpx.Limits(keepalive_expiry=2)
HOME_SECONDS = 1.5  # the home Wi-Fi answers fast or the PC isn't on it
HOME_NETWORKS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")  # home Wi-Fi addresses
WRONG_CERTIFICATE = (
    "This PC's certificate isn't the one in the pairing link, so Command Block "
    "won't connect. Get a new pairing link from the PC."
)


class AgentError(Exception):
    """The agent said no, in words a person can read."""

    problems: dict[str, str] = {}  # a form's reasons, by field, when the agent gave them
    line: int | None = None  # a refused settings file: the line it is about
    status: int | None = None  # the agent's HTTP answer (403: not allowed), when it gave one


class Unreachable(AgentError):
    pass


class SignedOut(AgentError):
    pass


class WrongCertificate(AgentError):
    pass


def local_pairing() -> dict[str, Any] | None:
    """The pairing file the agent on this PC writes, or None without one."""
    try:
        return json.loads((appinfo.settings_dir() / PAIRING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def link_extras(query: dict[str, list[str]]) -> dict[str, str]:
    """The pairing link's optional parts (a parsed query string): ``id``
    (the PC at the meeting point), ``ca`` (the SHA-256 of the PC's own CA),
    ``home`` (its home Wi-Fi address) and ``mp`` (the meeting point).
    ValueError when one is there but isn't right."""
    from agent.config import ConfigError, meeting_point_url
    from agent.meetingpoint import PC_ID

    extras = {k: (query.get(k) or [""])[0] for k in ("id", "ca", "home", "mp")}
    extras["ca"] = extras["ca"].lower()
    extras = {k: v for k, v in extras.items() if v}
    if "id" in extras and not PC_ID.fullmatch(extras["id"]):
        raise ValueError("id")
    if "ca" in extras and not re.fullmatch(r"[0-9a-f]{64}", extras["ca"]):
        raise ValueError("ca")
    if "home" in extras:
        home = ipaddress.IPv4Address(extras["home"])  # ValueError when it isn't one
        if not any(home in ipaddress.IPv4Network(net) for net in HOME_NETWORKS):
            raise ValueError("home")
    if "mp" in extras:
        try:
            meeting_point_url(extras["mp"])
        except ConfigError as exc:
            raise ValueError("mp") from exc
    return extras


def pinned_context(
    host: str, port: int, fingerprint: str, ca: str = "", pc_id: str = "", timeout: float = 5
) -> ssl.SSLContext:
    """A TLS context that trusts only the certificate with this fingerprint,
    or with ``ca`` and ``pc_id``, only certificates from the PC's own CA."""
    from agent.security import tls

    try:
        if ca and pc_id:
            from agent.meetingpoint import pc_name

            return tls.ca_pinned_context(host, port, ca, pc_name(pc_id), timeout)
        return tls.pinned_context(host, port, fingerprint, timeout)
    except tls.WrongCertificate as exc:
        raise WrongCertificate(WRONG_CERTIFICATE) from exc
    except OSError as exc:
        raise Unreachable(f"Can't reach {host}:{port}.") from exc


class AgentClient:
    def __init__(self, http: httpx.Client | None, place: str = "this PC") -> None:
        self.http = http  # None until the agent could be reached (see connect)
        self.place = place  # which PC, for its saved sign-in
        self.token: str | None = None
        self.ssl: ssl.SSLContext | None = None  # the pinned certificate, for the live feed
        self.address: tuple[str, int, str, bool] | None = None
        self.extras: dict[str, str] = {}  # the pairing link's extras (link_extras)
        self.several = False  # more than one way to the PC
        self.tunnel: Any = None  # the meeting point's way, once used (agent/meetingclient.py)
        # The live feed's thread and the window's workers share this client.
        self._lock = threading.Lock()

    @classmethod
    def connect(
        cls,
        host: str,
        port: int,
        fingerprint: str | None,
        tls: bool = True,
        extras: dict[str, str] | None = None,
        token: str | None = None,
    ):
        """A client for the agent at host:port (``extras``: see link_extras).
        If the agent isn't running yet, the certificate is checked on the
        first request instead, so the window can open and say so. A saved
        ``token`` goes in before that, so the meeting point's way can be direct."""
        client = cls(None, "this PC" if host == "127.0.0.1" else host)
        client.address = (host, port, fingerprint or "", tls)
        client.extras = extras or {}
        client.token = token
        try:
            client.reach()
        except Unreachable:
            pass
        return client

    def ways(self) -> list[tuple[str, int, float] | None]:
        """Where to try the PC, in order; None is the meeting point."""
        assert self.address is not None
        host, port, _, _ = self.address
        home = self.extras.get("home")
        ways: list[tuple[str, int, float] | None] = []
        if home and home != host:
            ways.append((home, port, HOME_SECONDS))
        ways.append((host, port, 5))
        if all(self.extras.get(k) for k in ("mp", "id", "ca")):
            ways.append(None)
        return ways

    def reach(self) -> httpx.Client:
        with self._lock:
            return self._reach()

    def _reach(self) -> httpx.Client:
        if self.http is None:
            assert self.address is not None
            host, port, fingerprint, tls = self.address
            if not tls:
                self.http = httpx.Client(
                    base_url=f"http://{host}:{port}", timeout=15, limits=KEEP_ALIVE
                )
            else:
                self.http = self._first_way(fingerprint)
        return self.http

    def _first_way(self, fingerprint: str) -> httpx.Client:
        ca, pc_id = self.extras.get("ca", ""), self.extras.get("id", "")
        ways = self.ways()
        self.several = len(ways) > 1
        problem: AgentError | None = None
        home = self.extras.get("home")
        for way in ways:
            try:
                if way is None:
                    host, port = "127.0.0.1", self._tunnel_port()
                    self.ssl = pinned_context(host, port, fingerprint, ca, pc_id, timeout=15)
                    # The PC takes six connections per app this way; the live feed needs one.
                    limits = httpx.Limits(max_connections=4, keepalive_expiry=2)
                else:
                    host, port, timeout = way
                    self.ssl = pinned_context(host, port, fingerprint, ca, pc_id, timeout)
                    limits = KEEP_ALIVE
            except (Unreachable, WrongCertificate) as exc:
                if way is None:
                    self._close_tunnel()
                if way is not None and way[0] == home and isinstance(exc, WrongCertificate):
                    # Another network can have something else on the home address.
                    exc = Unreachable(f"Can't reach {home}:{way[1]}.")
                # A wrong certificate on one way (another PC on that address) isn't the
                # last word while another way may still reach the right PC.
                if not isinstance(problem, WrongCertificate):
                    problem = exc
                continue
            if way is not None:
                self._close_tunnel()
            return httpx.Client(
                base_url=f"https://{host}:{port}", verify=self.ssl, timeout=15, limits=limits
            )
        assert problem is not None
        raise problem

    def _tunnel_port(self) -> int:
        """The meeting point's way: a port here that leads to the PC."""
        from agent.meetingclient import MeetingError, Tunnel, WrongPC

        if self.tunnel is not None and self.tunnel.working:
            return self.tunnel.port
        self._close_tunnel()
        extras = self.extras
        self.tunnel = Tunnel(extras["mp"], extras["id"], extras["ca"], self.token)
        try:
            return self.tunnel.open()
        except WrongPC as exc:
            raise WrongCertificate(WRONG_CERTIFICATE) from exc
        except MeetingError as exc:
            raise Unreachable(str(exc)) from exc

    def _close_tunnel(self) -> None:
        if self.tunnel is not None:
            self.tunnel.close()
            self.tunnel = None

    def lost(self) -> None:
        """The connection dropped: with more than one way, the next call
        picks a way again (the PC may have moved from the home Wi-Fi)."""
        with self._lock:
            if self.several and self.http is not None:
                self.http.close()
                self.http = None

    def open_feed(self) -> ClientConnection:
        """The live feed (the agent's /ws), signed in. Read it with recv()."""
        url = str(self.reach().base_url.join("/ws")).replace("http", "ws", 1)
        try:
            ws = connect(url, ssl=self.ssl, open_timeout=10, logger=FEED_LOG)
        except (OSError, InvalidHandshake) as exc:
            self.lost()
            raise Unreachable("Can't reach the agent.") from exc
        ws.send(json.dumps({"type": "auth", "token": self.token}))
        return ws

    def call(self, method: str, path: str, body: dict | None = None, slow: bool = False) -> Any:
        """``slow`` for work the agent answers only once it is done (a
        backup, a restore), which can take many minutes on a big world."""
        return self.request(method, path, body, slow).json()

    def download(self, path: str) -> bytes:
        """A small file the agent made, like the Get help zip."""
        return self.request("GET", path).content

    def download_to(self, path: str, target: str) -> None:
        """A file that can be big (a backup), written as it comes so it never
        sits in memory. It goes to ``target``.part and takes the real name
        only when complete, so quitting half way (which skips any clean-up)
        never leaves a cut-off file that looks like a good backup."""
        part = Path(target + ".part")
        try:
            with self.reach().stream(
                "GET", "/api" + path, headers=self.headers(), timeout=SLOW
            ) as response:
                self.check(response, streamed=True)
                with open(part, "wb") as out:
                    for chunk in response.iter_bytes(CHUNK):
                        out.write(chunk)
            os.replace(part, target)
        except BaseException as exc:
            part.unlink(missing_ok=True)
            if isinstance(exc, httpx.TransportError):
                self.lost()
                raise Unreachable("The download stopped: can't reach the agent.") from exc
            if isinstance(exc, OSError):
                raise AgentError(f"The file couldn't be saved: {exc.strerror or exc}") from exc
            raise

    def upload(self, path: str, file: str) -> Any:
        """Sends a file (a world zip) to a route that takes one; httpx reads
        it in pieces, so a big world isn't read into memory first."""
        with open(file, "rb") as data:
            return self.request("POST", path, slow=True, files={"file": data}).json()

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        slow: bool = False,
        files: dict | None = None,
    ) -> httpx.Response:
        try:
            response = self.reach().request(
                method,
                "/api" + path,
                json=body,
                files=files,
                headers=self.headers(),
                timeout=SLOW if slow else httpx.USE_CLIENT_DEFAULT,
            )
        except httpx.ReadTimeout as exc:
            if slow:
                raise AgentError(STILL_WORKING) from exc
            raise Unreachable("Can't reach the agent.") from exc
        except httpx.TransportError as exc:
            self.lost()
            raise Unreachable("Can't reach the agent.") from exc
        self.check(response)
        return response

    def check(self, response: httpx.Response, streamed: bool = False) -> None:
        if response.status_code >= 400:
            if streamed:
                response.read()
            try:
                body = response.json()
            except ValueError:
                body = None
            detail = body.get("detail") if isinstance(body, dict) else None
            message = (
                detail if isinstance(detail, str) else f"The agent said {response.status_code}."
            )
            if response.status_code == 401:
                self.token = None
                raise SignedOut(message)
            error = AgentError(message)
            found = body.get("problems") if isinstance(body, dict) else None
            error.problems = found if isinstance(found, dict) else {}
            line = body.get("line") if isinstance(body, dict) else None
            error.line = line if isinstance(line, int) else None
            error.status = response.status_code
            raise error

    def sign_in(self, username: str, password: str, remember: bool, device: str) -> dict:
        result = self.call(
            "POST",
            "/auth/login",
            {
                "username": username,
                "password": password,
                "remember": remember,
                "device": device,
                "app": True,
            },
        )
        self.token = result["token"]
        return result

    def sign_in_once(self, code: str, device: str) -> dict:
        """The installer's one-time code: signs the owner in, kept until
        signed out, from the agent's own PC only."""
        result = self.call("POST", "/auth/once", {"code": code, "device": device})
        self.token = result["token"]
        return result

    def check_invite(self, token: str) -> dict:
        """Who an invite is for, before choosing a password."""
        return self.call("POST", "/invite/check", {"token": token})

    def accept_invite(self, token: str, password: str, device: str) -> dict:
        """Choose the invite's password; signs in, kept until signed out."""
        result = self.call(
            "POST", "/invite/accept", {"token": token, "password": password, "device": device}
        )
        self.token = result["token"]
        return result

    def sign_out(self) -> None:
        try:
            self.call("POST", "/auth/logout")
        finally:
            self.token = None

    def on(
        self, server_id: str, method: str, path: str, body: dict | None = None, slow: bool = False
    ) -> Any:
        """Any route of one server, for the pages: ``on(sid, "GET", "/chat")``."""
        return self.call(method, f"/servers/{server_id}{path}", body, slow)

    def servers(self) -> list[dict]:
        return self.call("GET", "/servers")["servers"]

    def server_action(self, server_id: str, action: str) -> dict:
        if action == "force_stop":
            return self.call("POST", f"/servers/{server_id}/server/stop", {"force": True})
        return self.call("POST", f"/servers/{server_id}/server/{action}", {})

    def preferences(self) -> dict:
        return self.call("GET", "/account/preferences")

    def set_mode(self, mode: str) -> dict:
        return self.call("PUT", "/account/preferences", {"mode": mode})

    def changes(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/changes")

    def move_change(self, server_id: str, which: str, change_id: int, start_after: bool) -> dict:
        """Undo or Redo the newest change, only if it is still ``change_id``;
        the server is started again after when start_after."""
        return self.call(
            "POST",
            f"/servers/{server_id}/changes/{which}",
            {"start_after": start_after, "change_id": change_id},
            slow=True,
        )

    def players(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/players")

    def schedules(self, server_id: str) -> list[dict]:
        return self.call("GET", f"/servers/{server_id}/schedules")["schedules"]

    def suggestions(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/recommendations")

    def suggestion(self, server_id: str, rec_id: str, verb: str) -> dict:
        """Snooze or dismiss one; returns the suggestions left."""
        return self.call("POST", f"/servers/{server_id}/recommendations/{rec_id}", {"action": verb})

    def checklist(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/getting-started")

    def dismiss_checklist(self, server_id: str) -> dict:
        return self.call("POST", f"/servers/{server_id}/getting-started/dismiss", {})

    def support_ask(self) -> dict:
        return self.call("GET", "/support-ask")

    def answer_support_ask(self, answer: str) -> dict:
        return self.call("POST", "/support-ask", {"answer": answer})

    def join(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/join")

    def protection(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/protection")

    def protection_fix(self, server_id: str, fix: str, port: int | None = None) -> dict:
        body = {"fix": fix, "port": port} if port else {"fix": fix}
        return self.call("POST", f"/servers/{server_id}/protection/fix", body, slow=True)

    def backups(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/backups")

    def back_up(self, server_id: str) -> dict:
        return self.call("POST", f"/servers/{server_id}/backups", {}, slow=True)

    def mods(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/mods")

    def addons(self, server_id: str) -> dict:
        """A Bedrock server's packs, which it has instead of mods."""
        return self.call("GET", f"/servers/{server_id}/addons")

    def performance(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/performance?hours=1&storage=false")

    def status(self, server_id: str) -> dict:
        return self.call("GET", f"/servers/{server_id}/status")

    def logs(self, server_id: str, lines: int = 12) -> dict:
        return self.call("GET", f"/servers/{server_id}/logs?lines={lines}")

    def health(self) -> dict:
        """Needs no sign-in: is the agent running, and which API version."""
        return self.call("GET", "/health")

    def version(self) -> dict:
        return self.call("GET", "/version")

    def me(self) -> dict:
        """Who is signed in, and what they may do on each server."""
        return self.call("GET", "/auth/me")

    def alerts(self, after: int = 0) -> dict:
        """Alerts newer than the id ``after``, oldest first (0: the newest 200)."""
        return self.call("GET", f"/alerts?after={after}&limit=200")

    def mark_alerts_read(self, up_to: int) -> dict:
        """This account has read every alert up to the id ``up_to``."""
        return self.call("POST", "/alerts/read", {"up_to": up_to})

    def events(self, server_id: str, limit: int = 20) -> list[dict]:
        return self.call("GET", f"/servers/{server_id}/events?limit={limit}")["events"]

    def tailscale(self) -> dict:
        """The Tailscale step's state (owner only)."""
        return self.call("GET", "/tailscale")

    def tailscale_move(self) -> dict:
        """Ask the agent to move onto Tailscale once Tailscale says connected."""
        return self.call("POST", "/tailscale/move", {})

    def tailscale_skip(self) -> dict:
        return self.call("POST", "/tailscale/skip", {})

    def pairing(self) -> dict:
        """The phone pairing link and its QR rows, or why there isn't one."""
        return self.call("GET", "/pairing")
