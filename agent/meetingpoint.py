"""Apps reach this PC through the meeting point, from anywhere.

The meeting point is our small Cloudflare Worker (meeting-point/ in this
repo). The agent keeps one WebSocket open to it, going out, so nothing on the
router has to be opened. When an app wants this PC, the meeting point passes
the app's WebRTC offer here and this PC's answer back. Then the app and this
PC connect to each other directly (hole punching), or through Cloudflare's
TURN relay when they can't. The meeting point never sees what they send.

Each WebRTC data channel the app opens carries one TCP connection to this
agent's own port on 127.0.0.1 (agent/databridge.py). The app's pinned HTTPS
runs inside it, so the relay and the meeting point only ever see encrypted
bytes. The answer is also signed with this PC's local CA key, together with
the app's own offer, so an app knows the answer came from this PC, for this
offer, and not from someone in the middle.

Off until network.meeting_point is set, and while network.relay is off.
Never logs offers, answers or candidates (they hold IP addresses), the PC id or the PC secret.

Like a Java class that owns one socket (MeetingPoint) and a map of open
WebRTC connections (Session), with a timer that drops the ones nobody uses.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import random
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import downloads
from .config import meeting_point_url
from .databridge import Bridge
from .events import Event
from .security.auth import meeting_key

log = logging.getLogger("msc.meetingpoint")
# The WebSocket library writes every header (the PC secret) and every message
# (IP addresses) at DEBUG. Its own logger here, held at INFO, keeps them out
# of the log even when the owner turns on debug logging.
_SOCKET_LOG = logging.getLogger("msc.meetingpoint.socket")
_SOCKET_LOG.setLevel(logging.INFO)
# The WebRTC libraries write candidates (IP addresses) at INFO and DEBUG.
for _name in ("aioice", "aiortc"):
    logging.getLogger(_name).setLevel(logging.WARNING)

PC_ID_ENV = "MCSC_RELAY_PC_ID"
SECRET_ENV = "MCSC_RELAY_SECRET"
# Same formats the meeting point checks (meeting-point/src/index.js).
PC_ID = re.compile(r"[a-z2-7]{26}")  # 128 random bits in base32
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")  # 256 random bits in base64url
SESSION = re.compile(r"[0-9a-f]{32}")
SIGNED_AS = "commandblock-webrtc-v1"  # the apps check this same text
MAX_MESSAGE = 16 * 1024  # the meeting point closes the socket over this

FIRST_WAIT = 1.0
MAX_WAIT = 300.0
BUSY_WAIT = 60.0  # after "too many requests"; the meeting point counts per minute
PING_EVERY = 30.0

MAX_WAITING = 8  # sessions still connecting at once
MAX_SESSIONS = 16  # apps connected at once
MAX_CANDIDATES = 64  # per session
MAX_CHANNELS = 6  # TCP connections per app, like a web browser's 6 per site
WAITING_SECONDS = 120.0  # a session that hasn't connected by now never will
QUIET_SECONDS = 300.0  # a connected app with no open connection this long is gone
SWEEP_EVERY = 15.0
KEYS_EVERY = 5.0  # how often the list of apps to let in is checked
MAX_KEYS = 200  # the meeting point refuses a longer list
STEADY_SECONDS = 60.0  # a socket up this long counts as working: the wait starts over
OUTAGE_SECONDS = 600.0  # not connected this long: the owner is told once

# The meeting point's daily count per PC (meeting-point/src/index.js levelOf):
# ok, warn at 80%, paused at 100% until resetAt. "connections" is every way
# in from outside; "turn" is only the backup relay that strict networks need.
LEVELS = {"ok": 0, "warn": 1, "paused": 2}
CAP_WORDS = {
    ("connections", "warn"): "80% of today's outside connections are used.",
    ("connections", "paused"): "Outside connections are paused {until}. Home Wi-Fi still works.",
    ("turn", "warn"): "80% of today's backup relay is used.",
    ("turn", "paused"): "Phones on strict networks can't connect from outside {until}. "
    "Home Wi-Fi still works.",
}

# The states: off, connecting, connected, cant_reach, wrong_secret (another PC
# holds this id), replaced (another agent uses it) or broken (this PC's id or
# signing key couldn't be read or made).
OFF = "off"


def known_pc_id() -> str | None:
    """This PC's id if it has one already. Never makes one. An id without a
    working secret doesn't count, because identity() replaces both."""
    value = os.environ.get(PC_ID_ENV, "")
    secret = os.environ.get(SECRET_ENV, "")
    return value if PC_ID.fullmatch(value) and SECRET.fullmatch(secret) else None


def local_time(value: Any) -> str | None:
    """The meeting point's reset time (ISO, UTC) as this PC's clock shows it,
    or None when it can't be read."""
    from datetime import datetime

    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
    return when.astimezone().strftime("%H:%M")


def pc_name(pc_id: str) -> str:
    """The name on the agent's certificate that the apps check, whatever
    address they used. A .invalid name never resolves, so it can only ever
    mean this PC's certificate."""
    return f"{pc_id}.commandblock.invalid"


def identity(env_path: Path | None) -> tuple[str, str]:
    """This PC's id and secret at the meeting point, made once and kept in
    .env. If either is missing or broken both are made new: the meeting point
    only takes the secret it first saw for an id."""
    pc_id = os.environ.get(PC_ID_ENV, "")
    secret = os.environ.get(SECRET_ENV, "")
    if PC_ID.fullmatch(pc_id) and SECRET.fullmatch(secret):
        return pc_id, secret
    from installer.setup_tool import write_env_value

    from .appinfo import default_env_path

    pc_id = base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=").lower()
    secret = secrets.token_urlsafe(32)
    path = env_path or default_env_path()
    write_env_value(path, PC_ID_ENV, pc_id)
    write_env_value(path, SECRET_ENV, secret)
    os.environ[PC_ID_ENV] = pc_id
    os.environ[SECRET_ENV] = secret
    return pc_id, secret


class Signer:
    """Signs answers with the local CA key (agent/security/certs.py). The app
    pins this CA, so a signature it checks can only come from this PC."""

    def __init__(self, cert_dir: Path) -> None:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        from .security.certs import create_ca

        cert_path, key_path = create_ca(cert_dir)
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError("The local CA key isn't an RSA key")
        self._key = key
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        self.ca = base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()

    def sign(self, session: str, offer: str, answer: str) -> str:
        """Signs the session, a SHA-256 of the app's offer and the answer, so
        an old answer can't be sent again for another offer."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        offer_hash = hashlib.sha256(offer.encode()).hexdigest()
        signed = f"{SIGNED_AS}\n{session}\n{offer_hash}\n{answer}".encode()
        return base64.b64encode(
            self._key.sign(signed, padding.PKCS1v15(), hashes.SHA256())
        ).decode()


@dataclass(eq=False)
class Session:
    id: str
    since: float = field(default_factory=time.monotonic)
    pc: Any = None  # aiortc's RTCPeerConnection
    task: asyncio.Task | None = None  # making the answer
    connected: bool = False
    quiet_since: float = 0.0
    candidates: int = 0
    early: list[Any] | None = field(default_factory=list)  # candidates before the offer was read
    channels: set[asyncio.Task] = field(default_factory=set)


def _data_only(sdp: str) -> bool:
    """Only data channels: no audio or video, which would run FFmpeg's
    decoders on what a stranger sent."""
    from aiortc.sdp import SessionDescription

    media = SessionDescription.parse(sdp).media
    return bool(media) and all(m.kind == "application" for m in media)


def _ice_servers(raw: Any) -> list[Any]:
    """The STUN/TURN servers the meeting point gave for this session. Always
    a list: an empty one means host candidates only, never a default server."""
    from aiortc import RTCIceServer

    servers = []
    for item in raw[:4] if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        urls = item.get("urls")
        urls = [urls] if isinstance(urls, str) else urls
        if not isinstance(urls, list):
            continue
        good = [
            u
            for u in urls
            if isinstance(u, str) and u.split(":", 1)[0] in ("stun", "turn", "turns")
        ]
        if not good:
            continue
        user, credential = item.get("username"), item.get("credential")
        servers.append(
            RTCIceServer(
                urls=good[:8],
                username=user if isinstance(user, str) else None,
                credential=credential if isinstance(credential, str) else None,
            )
        )
    return servers


def _candidate(message: dict[str, Any]) -> Any:
    """An app's ICE candidate, or None for anything that isn't one."""
    from aiortc.sdp import candidate_from_sdp

    text = message.get("candidate")
    if not isinstance(text, str) or not text.startswith("candidate:"):
        return None
    try:
        candidate = candidate_from_sdp(text.removeprefix("candidate:"))
        # Only IP addresses: a name.local would make this PC ask the home
        # network for it, and wait up to a second for each one.
        ipaddress.ip_address(candidate.ip)
    except (ValueError, IndexError):
        return None
    mid, index = message.get("sdpMid"), message.get("sdpMLineIndex")
    candidate.sdpMid = mid if isinstance(mid, str) else None
    candidate.sdpMLineIndex = (
        index if isinstance(index, int) and not isinstance(index, bool) else None
    )
    if candidate.sdpMid is None and candidate.sdpMLineIndex is None:
        candidate.sdpMLineIndex = 0  # only one m-line: the data channel
    return candidate


# The WebSocket connector; tests point it at a fake meeting point.
def _connect(url: str, secret: str):
    from websockets.asyncio.client import connect

    return connect(
        url,
        additional_headers={"Authorization": f"Bearer {secret}"},
        user_agent_header=downloads.USER_AGENT,
        max_size=MAX_MESSAGE,
        open_timeout=20,
        ping_interval=PING_EVERY,
        logger=_SOCKET_LOG,
    )


CONNECT = _connect


class MeetingPoint:
    def __init__(self, core) -> None:
        self.core = core
        self.state = OFF
        self.usage: dict[str, Any] | None = None  # the meeting point's last count for today
        self.sessions: dict[str, Session] = {}
        self._ws: Any = None
        self._signer: Signer | None = None
        self._tasks: list[asyncio.Task] = []
        self._ending: set[asyncio.Task] = set()  # sessions WebRTC said ended
        self._told: dict[str, int] = {}  # the highest level told today, per count
        self._told_day: Any = None
        self._down_since: float | None = None
        self._told_down = False
        self._keys_sent: tuple[Any, list[str]] | None = (
            None  # (socket, hashes) the meeting point has
        )

    def status(self) -> dict[str, Any]:
        connected = sum(1 for s in self.sessions.values() if s.connected)
        return {"state": self.state, "usage": self.usage, "apps": connected}

    def start(self) -> None:
        network = self.core.config.network
        url = meeting_point_url(network.meeting_point)
        if not url or not network.relay or self._tasks:
            return
        if ":" in network.host:
            # Windows listens on IPv6 only then, and the data bridge needs 127.0.0.1.
            log.warning(
                "The meeting point needs network.host to be an IPv4 address, so it stays off"
            )
            return
        self.state = "connecting"
        self._tasks = [
            asyncio.create_task(self._run(url), name="meeting-point"),
            asyncio.create_task(self._sweep(), name="meeting-point-sweep"),
            asyncio.create_task(self._keys_loop(), name="meeting-point-keys"),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks = []
        for session_id in list(self.sessions):
            await self._end(session_id, tell=False)
        if self._ending:
            await asyncio.gather(*self._ending, return_exceptions=True)
        self.state = OFF
        self.usage = None
        self._down_since, self._told_down = None, False

    # -- the socket to the meeting point -----------------------------------
    async def _run(self, url: str) -> None:
        config = self.core.config
        try:
            pc_id, secret = await asyncio.to_thread(identity, config.env_path)
            self._signer = await asyncio.to_thread(Signer, config.cert_dir)
        except Exception as exc:  # a locked .env, a broken CA file
            self.state = "broken"
            log.warning(
                "The meeting point stays off: this PC's id or signing key couldn't be read (%s)",
                type(exc).__name__,
            )
            return
        from websockets.exceptions import InvalidHandshake, InvalidStatus

        wait = FIRST_WAIT
        while True:
            self.state = "connecting"
            close_code = None
            up_since = None
            try:
                async with CONNECT(f"{url}/v1/pc/{pc_id}/agent", secret) as ws:
                    self._ws = ws
                    self.state = "connected"
                    log.info("Connected to the meeting point")
                    up_since = time.monotonic()
                    try:
                        async for raw in ws:
                            await self._handle(raw)
                    finally:
                        # Read here too: a close code other than 1000 ends the loop with an error.
                        self._ws = None
                        close_code = ws.close_code
            except InvalidStatus as exc:
                status = exc.response.status_code
                if status == 401:
                    self.state = "wrong_secret"
                    log.warning("The meeting point says another PC holds this PC's id")
                    wait = MAX_WAIT
                else:
                    self.state = "cant_reach"
                    log.warning("The meeting point answered %s", status)
                    if status == 429:
                        wait = max(wait, BUSY_WAIT)
            except (OSError, TimeoutError, InvalidHandshake) as exc:
                self.state = "cant_reach"
                log.warning("Can't reach the meeting point (%s)", type(exc).__name__)
            except Exception as exc:  # a dropped socket mid-read, say
                self.state = "cant_reach"
                log.warning("Lost the meeting point (%s)", type(exc).__name__)
            if close_code == 4000:
                self.state = "replaced"
                log.warning("Another agent connected to the meeting point with this PC's id")
                wait = MAX_WAIT
            elif close_code is not None:
                self.state = "cant_reach"
            if (
                up_since is not None
                and time.monotonic() - up_since > STEADY_SECONDS
                and wait < MAX_WAIT
            ):
                wait = FIRST_WAIT
            await asyncio.sleep(random.uniform(wait / 2, wait))
            wait = min(wait * 2, MAX_WAIT)

    def _app_keys(self) -> list[str]:
        """The SHA-256 of the app key of each app this PC lets in through
        the meeting point: signed-in apps, open invites, the owner's other PCs
        and the pairing code on show (see meeting_key)."""
        core = self.core
        digests = core.auth.meeting_digests()
        digests += [
            str(pc["body"].get("sync_key_hash") or "")
            for pc in core.auth.records.all("pc")
            if pc["key"] != core.auth.records.pc
        ]
        from .pairing import open_pairing_key

        digests.append(open_pairing_key() or "")
        keys = {hashlib.sha256(meeting_key(d).encode()).hexdigest() for d in digests if d}
        return sorted(keys)[:MAX_KEYS]

    async def _keys_loop(self) -> None:
        """Tells the meeting point which apps to let in, when it changes and
        on every new connection. An app that isn't listed is turned away
        before it costs a connection or gets a TURN login."""
        while True:
            ws = self._ws
            if ws is not None:
                try:
                    keys = await asyncio.to_thread(self._app_keys)
                except Exception as exc:  # a database that is busy; the next pass tries again
                    log.warning("The list of apps couldn't be made (%s)", type(exc).__name__)
                    keys = None
                if keys is not None and self._keys_sent != (ws, keys):
                    await self._send({"type": "keys", "hashes": keys})
                    self._keys_sent = (ws, keys)
            await asyncio.sleep(KEYS_EVERY)

    async def _send(self, message: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return
        with contextlib.suppress(Exception):  # the socket closed meanwhile
            await ws.send(json.dumps(message))

    async def _handle(self, raw: str | bytes) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "usage":
            self.usage = {k: message.get(k) for k in ("connections", "turn", "resetAt")}
            await self._tell_usage()
            return
        session_id = message.get("session")
        if not isinstance(session_id, str) or not SESSION.fullmatch(session_id):
            return
        if kind == "offer":
            await self._offer(session_id, message)
        elif kind == "candidate":
            await self._remote_candidate(session_id, message)
        elif kind == "bye":
            # The meeting point says bye when the app's socket closes, which it
            # does within two minutes even once WebRTC works. A connected app
            # ends when WebRTC says so, or in the quiet sweep.
            session = self.sessions.get(session_id)
            if session is not None and not session.connected:
                await self._end(session_id, tell=False)

    async def _tell_usage(self) -> None:
        """Tells the owner once when a count reaches 80% and once at 100%,
        each day."""
        usage = self.usage or {}
        if usage.get("resetAt") != self._told_day:
            self._told_day, self._told = usage.get("resetAt"), {}
        for count in ("connections", "turn"):
            part = usage.get(count)
            level = part.get("level") if isinstance(part, dict) else None
            if not isinstance(level, str) or LEVELS.get(level, 0) <= self._told.get(count, 0):
                continue
            self._told[count] = LEVELS[level]
            at = local_time(usage.get("resetAt"))
            until = f"until {at}" if at else "for today"
            await self.core.bus.publish(
                Event(
                    type="relay_paused" if level == "paused" else "relay_usage",
                    level="error" if level == "paused" else "warn",
                    message=CAP_WORDS[(count, level)].format(until=until),
                    data={"count": count, "reset_at": usage.get("resetAt")},
                )
            )

    async def _watch_outage(self, now: float) -> None:
        """Tells the owner once per outage when the meeting point has been
        out of reach for OUTAGE_SECONDS: apps then only work at home."""
        if self.state not in ("connecting", "cant_reach"):  # the rest say why on their own
            self._down_since, self._told_down = None, False
            return
        if self._down_since is None:
            self._down_since = now
        if self._told_down or now - self._down_since < OUTAGE_SECONDS:
            return
        self._told_down = True
        await self.core.bus.publish(
            Event(
                type="meeting_point_down",
                level="error",
                message="Can't reach the meeting point, so apps only reach this PC "
                "on the home Wi-Fi",
                data={"state": self.state},
            )
        )

    # -- one app ------------------------------------------------------------
    async def _offer(self, session_id: str, message: dict[str, Any]) -> None:
        if session_id in self.sessions:
            return
        waiting = sum(1 for s in self.sessions.values() if not s.connected)
        sdp = message.get("sdp")
        if waiting >= MAX_WAITING or len(self.sessions) >= MAX_SESSIONS or not isinstance(sdp, str):
            await self._send({"type": "bye", "session": session_id})
            return
        session = Session(session_id)
        self.sessions[session_id] = session
        direct = self._may_go_direct(sdp, message.get("direct"))
        session.task = asyncio.create_task(
            self._answer(session, sdp, message.get("iceServers"), direct)
        )

    def _may_go_direct(self, sdp: str, proof: Any) -> bool:
        """Only a signed-in owner's app, another of the owner's PCs (or a
        moderator's app, when the owner allows it) gets this PC's own
        addresses. Anyone else only gets relay candidates, so they never
        learn the home IP."""
        auth = getattr(self.core, "auth", None)
        role = auth.direct_role(sdp, proof) if auth and proof else None
        if role in ("owner", "pc"):
            return True
        return role is not None and self.core.config.network.moderators_direct

    def _current(self, session: Session) -> bool:
        """Still this session, not one that ended and a new one with its id."""
        return self.sessions.get(session.id) is session

    async def _answer(self, session: Session, sdp: str, ice: Any, direct: bool) -> None:
        from aiortc import (
            RTCConfiguration,
            RTCIceTransportPolicy,
            RTCPeerConnection,
            RTCSessionDescription,
        )

        try:
            if not _data_only(sdp):
                raise ValueError("not only a data channel")
            policy = RTCIceTransportPolicy.ALL if direct else RTCIceTransportPolicy.RELAY
            pc = RTCPeerConnection(
                RTCConfiguration(iceServers=_ice_servers(ice), iceTransportPolicy=policy)
            )
            session.pc = pc
            pc.on("datachannel", lambda channel: self._channel(session, channel))
            pc.on("connectionstatechange", lambda: self._state(session))
            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
            for candidate in session.early or []:
                await pc.addIceCandidate(candidate)
            session.early = None
            # aiortc gathers every candidate here, so they all go in the answer.
            await pc.setLocalDescription(await pc.createAnswer())
            answer = pc.localDescription.sdp
            if self._signer is None:
                raise ValueError("no signing key yet")
            reply = {
                "type": "answer",
                "session": session.id,
                "sdp": answer,
                "signature": self._signer.sign(session.id, sdp, answer),
                "ca": self._signer.ca,
            }
            if len(json.dumps(reply).encode()) > MAX_MESSAGE:
                raise ValueError("answer too big for the meeting point")
            await self._send(reply)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("An app's offer couldn't be answered (%s)", type(exc).__name__)
            if self._current(session):
                await self._end(session.id, tell=True)

    async def _remote_candidate(self, session_id: str, message: dict[str, Any]) -> None:
        session = self.sessions.get(session_id)
        if session is None or session.candidates >= MAX_CANDIDATES:
            return
        session.candidates += 1
        candidate = _candidate(message)
        if candidate is None:
            return
        if session.early is not None:
            session.early.append(candidate)
            return
        try:
            await session.pc.addIceCandidate(candidate)
        except Exception as exc:
            log.debug("An app's candidate wasn't usable (%s)", type(exc).__name__)

    def _state(self, session: Session) -> None:
        state = session.pc.connectionState
        if state == "connected" and not session.connected:
            session.connected = True
            session.quiet_since = time.monotonic()
            log.info("An app connected through the meeting point")
        elif state in ("failed", "closed") and self._current(session):
            task = asyncio.create_task(self._end(session.id, tell=True))
            self._ending.add(task)
            task.add_done_callback(self._ending.discard)

    def _channel(self, session: Session, channel: Any) -> None:
        if len(session.channels) >= MAX_CHANNELS or not self._current(session):
            channel.close()
            return
        task = asyncio.create_task(Bridge(channel, self.core.config.network.port).run())
        session.channels.add(task)

        def done(_task: asyncio.Task) -> None:
            session.channels.discard(task)
            session.quiet_since = time.monotonic()

        task.add_done_callback(done)

    async def _end(self, session_id: str, tell: bool) -> None:
        session = self.sessions.pop(session_id, None)
        if session is None:
            return
        if session.task is not None and session.task is not asyncio.current_task():
            session.task.cancel()
        for task in list(session.channels):
            task.cancel()
        if session.pc is not None:
            with contextlib.suppress(Exception):
                await session.pc.close()
        if tell:
            await self._send({"type": "bye", "session": session_id})

    async def _sweep(self) -> None:
        """The meeting point only clears an app that went quiet when the next
        app connects, so this PC drops its own."""
        while True:
            await asyncio.sleep(SWEEP_EVERY)
            now = time.monotonic()
            await self._watch_outage(now)
            for session in list(self.sessions.values()):
                waited_out = not session.connected and now - session.since > WAITING_SECONDS
                quiet = (
                    session.connected
                    and not session.channels
                    and now - session.quiet_since > QUIET_SECONDS
                )
                if waited_out or quiet:
                    await self._end(session.id, tell=True)
