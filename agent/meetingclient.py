"""The app side of the meeting point: reaching a PC from anywhere.

The desktop app uses this when the PC isn't on the same home Wi-Fi and its
address doesn't answer. It asks the meeting point for that PC's id, sends
one WebRTC offer, and checks that the answer was signed by the PC's own CA
(the pairing link's ``ca``) for exactly this offer. Then it opens a port on
127.0.0.1 here: each connection to that port gets its own data channel to
the PC (agent/databridge.py, the other way round). The app's pinned HTTPS
runs inside it, so it talks to that port as if it were the PC.

WebRTC runs on its own asyncio loop in a background thread, so the desktop
app's code stays plain, blocking calls, like a Java class that keeps an
ExecutorService of its own. Never logs offers, answers or candidates.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json
import logging
import threading
from typing import Any

from . import downloads
from .config import meeting_point_url
from .databridge import Bridge
from .meetingpoint import _SOCKET_LOG, MAX_CHANNELS, MAX_MESSAGE, SESSION, SIGNED_AS, _ice_servers
from .security.auth import direct_proof, meeting_key, token_hash

log = logging.getLogger("msc.meetingclient")

OPEN_SECONDS = 20.0  # the meeting point, the offer, the answer and WebRTC connecting
CHANNEL_SECONDS = 15.0  # one new data channel opening


class MeetingError(OSError):
    """The PC couldn't be reached through the meeting point, in words a
    person can read."""


class WrongPC(MeetingError):
    """The answer wasn't signed by the CA in the pairing link."""


def _paused(until: Any) -> str:
    try:
        at = dt.datetime.fromisoformat(str(until)).astimezone()
    except ValueError:
        return "Outside connections are paused for today. Home Wi-Fi still works."
    return f"Outside connections are paused until {at:%H:%M}. Home Wi-Fi still works."


async def _next(ws: Any) -> dict[str, Any]:
    """The meeting point's next message; its refusals as MeetingError."""
    from websockets.exceptions import ConnectionClosed

    try:
        message = json.loads(await ws.recv())
    except (ConnectionClosed, ValueError) as exc:
        raise MeetingError("The meeting point closed the connection.") from exc
    kind = message.get("type") if isinstance(message, dict) else None
    if kind == "offline":
        raise MeetingError("This PC isn't connected right now.")
    if kind == "paused":
        raise MeetingError(_paused(message.get("until")))
    if kind == "unknown_app":
        raise MeetingError("This PC doesn't know this app. Sign in again or scan its code again.")
    if kind == "busy":
        raise MeetingError("Too many apps are connecting right now. Try again in a minute.")
    if kind == "bye":
        raise MeetingError("The PC couldn't take this connection. Try again in a minute.")
    return message


def check_answer(answer: dict[str, Any], session: str, offer: str, ca_sha256: str) -> str:
    """The answer's SDP, once it is sure the PC with this CA signed it for
    this session and this offer. WrongPC otherwise."""
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    sdp = answer.get("sdp")
    try:
        ca = base64.b64decode(answer.get("ca") or "", validate=True)
        signature = base64.b64decode(answer.get("signature") or "", validate=True)
    except (TypeError, ValueError):
        ca = signature = b""
    if not isinstance(sdp, str) or hashlib.sha256(ca).hexdigest() != ca_sha256.lower():
        raise WrongPC("The answer didn't come from this PC.")
    key = x509.load_der_x509_certificate(ca).public_key()
    signed = f"{SIGNED_AS}\n{session}\n{hashlib.sha256(offer.encode()).hexdigest()}\n{sdp}"
    try:
        if not isinstance(key, rsa.RSAPublicKey):
            raise InvalidSignature
        key.verify(signature, signed.encode(), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise WrongPC("The answer didn't come from this PC.") from None
    return sdp


class _LocalBridge(Bridge):
    """One connection to the local port, joined to a new data channel."""

    def __init__(self, channel: Any, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        super().__init__(channel, 0)
        self._pair = (reader, writer)
        self._opened = asyncio.Event()
        channel.on("open", self._opened.set)

    async def _open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
        waits = {asyncio.ensure_future(e.wait()) for e in (self._opened, self._closed)}
        await asyncio.wait(waits, timeout=CHANNEL_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        for wait in waits:
            wait.cancel()
        if self.channel.readyState == "open":
            return self._pair
        self._pair[1].close()
        return None


class Tunnel:
    """A way to one PC through the meeting point: open() gives a port on
    127.0.0.1 that leads to the PC's own port."""

    def __init__(
        self,
        meeting_point: str,
        pc_id: str,
        ca_sha256: str,
        token: str | None = None,
        key: str | None = None,
        link_key: str | None = None,
    ) -> None:
        self.url = f"{meeting_point_url(meeting_point)}/v1/pc/{pc_id}/app"
        self.ca = ca_sha256.lower()
        # Proves who made the offer, for a direct way: an app's sign-in, or
        # another of the owner's PCs (its sync key hash, see direct_role).
        self.key = token_hash(token) if token else key
        # What the PC lists to let this app in: its sign-in's or the PC's own
        # key, else (not signed in yet) the pairing link's key.
        self.entry = meeting_key(self.key or link_key or "")
        self.port = 0
        self._pc: Any = None
        self._server: asyncio.Server | None = None
        self._bridges: set[asyncio.Task] = set()
        self._closed = False
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="meeting-point", daemon=True).start()

    @property
    def working(self) -> bool:
        return not self._closed and self._pc is not None and self._pc.connectionState == "connected"

    def open(self) -> int:
        """Connects, or MeetingError (WrongPC for an answer from another PC)."""
        try:
            return asyncio.run_coroutine_threadsafe(self._start(), self._loop).result()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            asyncio.run_coroutine_threadsafe(self._stop(), self._loop).result(timeout=10)
        except Exception:
            log.debug("Closing the connection failed", exc_info=True)
        self._loop.call_soon_threadsafe(self._loop.stop)

    async def _start(self) -> int:
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidHandshake, InvalidStatus, WebSocketException

        try:
            async with asyncio.timeout(OPEN_SECONDS):
                async with connect(
                    self.url,
                    additional_headers={"Authorization": f"Bearer {self.entry}"},
                    user_agent_header=downloads.USER_AGENT,
                    max_size=MAX_MESSAGE,
                    logger=_SOCKET_LOG,
                ) as ws:
                    welcome = await _next(ws)
                    session = welcome.get("session")
                    if welcome.get("type") != "welcome" or not SESSION.fullmatch(str(session)):
                        raise MeetingError("The meeting point answered something unexpected.")
                    self._pc = pc = RTCPeerConnection(
                        RTCConfiguration(iceServers=_ice_servers(welcome.get("iceServers")))
                    )
                    # An offer needs a data channel; this one only shows WebRTC works.
                    probe = pc.createDataChannel("api")
                    opened = asyncio.Event()
                    probe.on("open", opened.set)
                    # aiortc gathers every candidate here, so they all go in the offer.
                    await pc.setLocalDescription(await pc.createOffer())
                    offer = pc.localDescription.sdp
                    message = {"type": "offer", "sdp": offer}
                    if self.key:
                        # Without it the PC answers with relay candidates only.
                        message["direct"] = direct_proof(self.key, offer)
                    await ws.send(json.dumps(message))
                    answer = await _next(ws)
                    while answer.get("type") != "answer":
                        answer = await _next(ws)
                    sdp = check_answer(answer, str(session), offer, self.ca)
                    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="answer"))
                    await opened.wait()
                probe.close()
        except InvalidStatus as exc:
            if exc.response.status_code == 401:
                raise MeetingError("This app isn't signed in to that PC.") from exc
            if exc.response.status_code == 429:
                raise MeetingError(
                    "Too many apps are connecting right now. Try again in a minute."
                ) from exc
            raise MeetingError("Can't reach the meeting point.") from exc
        except (TimeoutError, InvalidHandshake) as exc:
            raise MeetingError("The PC didn't answer through the meeting point.") from exc
        except MeetingError:
            raise
        except (OSError, WebSocketException) as exc:  # WebSocketException: it hung up
            raise MeetingError("Can't reach the meeting point.") from exc
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self.working or len(self._bridges) >= MAX_CHANNELS:
            writer.close()
            return
        task = asyncio.current_task()
        assert task is not None
        self._bridges.add(task)
        try:
            await _LocalBridge(self._pc.createDataChannel("api"), reader, writer).run()
        finally:
            self._bridges.discard(task)

    async def _stop(self) -> None:
        if self._server is not None:
            self._server.close()
        for task in list(self._bridges):
            task.cancel()
        if self._pc is not None:
            await self._pc.close()
