"""Apps reaching the agent through the meeting point. A fake meeting point
runs on 127.0.0.1 and a real WebRTC app (aiortc) talks to the agent through
it, with no STUN or TURN server, so nothing leaves this PC."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import secrets
import time
from types import SimpleNamespace

import pytest
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from agent import databridge, meetingpoint, pairing
from agent.config import SECRET_ENV_KEYS, ConfigError, meeting_point_url
from agent.databridge import Bridge
from agent.security.auth import meeting_key
from installer.setup_tool import read_env

PC_ID = "abcdefghijklmnopqrstuvwxyz"
SECRET = "S" * 43
USAGE = {
    "type": "usage",
    "connections": {"level": "ok", "used": 1, "limit": 200},
    "turn": None,
    "resetAt": "2026-12-05T00:00:00.000Z",
}


async def until(check, timeout: float = 15.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not (value := check()):
        assert asyncio.get_running_loop().time() < deadline, "timed out waiting"
        await asyncio.sleep(0.01)
    return value


class FakeMeetingPoint:
    """Checks the agent's path and secret, says today's usage, then passes
    messages between the test (playing the app) and the agent."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str | None]] = []
        self.refuse: int | None = None  # answer every connect with this HTTP status
        self.agent = None
        self.from_agent: asyncio.Queue = asyncio.Queue()

    async def start(self) -> None:
        from websockets.asyncio.server import serve

        quiet = logging.getLogger("tests.fake_meeting_point")
        quiet.setLevel(logging.WARNING)
        self.server = await serve(
            self._handler, "127.0.0.1", 0, process_request=self._check, logger=quiet
        )
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"

    def _check(self, connection, request):
        self.requests.append((request.path, request.headers.get("Authorization")))
        if self.refuse:
            return connection.respond(self.refuse, "No\n")
        return None

    async def _handler(self, ws) -> None:
        self.agent = ws
        await ws.send(json.dumps(USAGE))
        with contextlib.suppress(Exception):
            async for raw in ws:
                await self.from_agent.put(json.loads(raw))

    async def send(self, message: dict) -> None:
        await self.agent.send(json.dumps(message))

    async def next(self, kind: str, session: str | None = None) -> dict:
        async with asyncio.timeout(20):
            while True:
                message = await self.from_agent.get()
                if message["type"] == kind and session in (None, message.get("session")):
                    return message


@pytest.fixture
async def fake():
    meeting = FakeMeetingPoint()
    await meeting.start()
    yield meeting
    meeting.server.close()
    await meeting.server.wait_closed()


@pytest.fixture(scope="module")
def cert_dir(tmp_path_factory):
    """Made once: a new local CA (RSA 4096) takes a few seconds."""
    return tmp_path_factory.mktemp("certs")


class FakeAuth:
    """Sign-ins by proof: OWNER_PROOF is the owner's app, SAM_PROOF a moderator's."""

    def direct_role(self, offer, proof):
        return {OWNER_PROOF: "owner", SAM_PROOF: "helper"}.get(proof)


OWNER_PROOF, SAM_PROOF = "o" * 64, "s" * 64


@pytest.fixture
def make_agent(tmp_path, cert_dir, monkeypatch):
    monkeypatch.setenv(meetingpoint.PC_ID_ENV, PC_ID)
    monkeypatch.setenv(meetingpoint.SECRET_ENV, SECRET)

    def _make(url: str, port: int = 9):
        network = SimpleNamespace(
            meeting_point=url, port=port, host="127.0.0.1", relay=True, moderators_direct=False
        )
        config = SimpleNamespace(network=network, env_path=tmp_path / ".env", cert_dir=cert_dir)
        point = meetingpoint.MeetingPoint(SimpleNamespace(config=config, auth=FakeAuth()))
        return point

    return _make


@pytest.fixture
async def stopping():
    """Stops every meeting point a test started, even when it fails."""
    started = []
    yield started.append
    for point in started:
        await point.stop()


def new_session() -> str:
    return secrets.token_hex(16)


async def app_offer(label: str = "api", audio: bool = False):
    """A real app's peer connection with one data channel, offered."""
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    channel = pc.createDataChannel(label)
    if audio:
        pc.addTransceiver("audio")
    await pc.setLocalDescription(await pc.createOffer())
    return pc, channel


def check_signature(answer: dict, session: str, offer: str, cert_dir) -> None:
    """What the app does: check the answer against its pinned CA, bound to its own offer."""
    cert = x509.load_pem_x509_certificate((cert_dir / "ca.crt").read_bytes())
    assert base64.b64decode(answer["ca"]) == cert.public_bytes(serialization.Encoding.DER)
    offer_hash = hashlib.sha256(offer.encode()).hexdigest()
    signed = f"commandblock-webrtc-v1\n{session}\n{offer_hash}\n{answer['sdp']}".encode()
    cert.public_key().verify(
        base64.b64decode(answer["signature"]), signed, padding.PKCS1v15(), hashes.SHA256()
    )


# ------------------------------------------------------------------- setting
@pytest.mark.parametrize(
    ("value", "url"),
    [
        ("", ""),
        ("https://cb-meet.example.workers.dev", "wss://cb-meet.example.workers.dev"),
        ("https://cb-meet.example.workers.dev/", "wss://cb-meet.example.workers.dev"),
        ("wss://meet.example.com:8443", "wss://meet.example.com:8443"),
        ("http://localhost:8787", "ws://localhost:8787"),
        ("ws://127.0.0.1:8787", "ws://127.0.0.1:8787"),
    ],
)
def test_meeting_point_setting_is_read(value, url):
    assert meeting_point_url(value) == url


@pytest.mark.parametrize(
    "value",
    [
        "http://meet.example.com",  # no TLS to anywhere but this PC
        "ftp://meet.example.com",
        "meet.example.com",
        "https://",
        "https://meet.example.com/v1/pc",
        "https://meet.example.com/?pc=1",
        "https://meet.example.com/#x",
        "https://me:pw@meet.example.com",
        "https://meet.example.com:99999",
    ],
)
def test_a_bad_meeting_point_setting_is_refused(value, make_config):
    with pytest.raises(ConfigError, match="network.meeting_point"):
        meeting_point_url(value)
    config = make_config(**{"network.meeting_point": value})
    with pytest.raises(ConfigError, match="network.meeting_point"):
        config.validate()


def test_the_meeting_point_is_off_by_default(config):
    assert config.network.meeting_point == ""
    point = meetingpoint.MeetingPoint(SimpleNamespace(config=config))
    point.start()
    assert point.status()["state"] == "off"


# ------------------------------------------------------------------ identity
def test_this_pcs_id_and_secret_are_made_once_and_kept(tmp_path, monkeypatch):
    monkeypatch.setenv(meetingpoint.PC_ID_ENV, "")
    monkeypatch.setenv(meetingpoint.SECRET_ENV, "")
    env = tmp_path / ".env"
    pc_id, secret = meetingpoint.identity(env)
    assert meetingpoint.PC_ID.fullmatch(pc_id)
    assert meetingpoint.SECRET.fullmatch(secret)
    saved = read_env(env)
    assert saved[meetingpoint.PC_ID_ENV] == pc_id
    assert saved[meetingpoint.SECRET_ENV] == secret
    assert meetingpoint.identity(env) == (pc_id, secret)
    # Both are secrets: never shown in the settings or in a support file.
    assert {meetingpoint.PC_ID_ENV, meetingpoint.SECRET_ENV} <= set(SECRET_ENV_KEYS)


def test_a_broken_id_makes_both_new(tmp_path, monkeypatch):
    monkeypatch.setenv(meetingpoint.PC_ID_ENV, "not-an-id")
    monkeypatch.setenv(meetingpoint.SECRET_ENV, SECRET)
    pc_id, secret = meetingpoint.identity(tmp_path / ".env")
    assert pc_id != "not-an-id"
    assert secret != SECRET


# ---------------------------------------------------------------- connection
async def test_the_agent_connects_with_its_secret_and_keeps_the_usage(fake, make_agent, stopping):
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: point.usage)
    assert fake.requests == [(f"/v1/pc/{PC_ID}/agent", f"Bearer {SECRET}")]
    assert point.status() == {
        "state": "connected",
        "usage": {k: USAGE[k] for k in ("connections", "turn", "resetAt")},
        "apps": 0,
    }
    await point.stop()
    assert point.status()["state"] == "off"


async def test_the_agent_connects_again_when_the_socket_drops(
    fake, make_agent, stopping, monkeypatch
):
    monkeypatch.setattr(meetingpoint, "FIRST_WAIT", 0.01)
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    await fake.agent.close(1001, "Going away")
    await until(lambda: len(fake.requests) == 2 and point.state == "connected")


@pytest.mark.parametrize(
    ("status", "state", "least_wait"),
    [(429, "cant_reach", meetingpoint.BUSY_WAIT), (401, "wrong_secret", meetingpoint.MAX_WAIT)],
)
async def test_a_refusal_waits_before_trying_again(
    status, state, least_wait, fake, make_agent, stopping, monkeypatch
):
    waits = []

    def uniform(low, high):
        waits.append(high)
        return 0.01

    monkeypatch.setattr(meetingpoint.random, "uniform", uniform)
    fake.refuse = status
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: waits)
    assert point.state == state
    assert waits[0] >= least_wait


async def test_a_newer_agent_with_this_id_is_shown(fake, make_agent, stopping, monkeypatch):
    waits = []
    monkeypatch.setattr(
        meetingpoint.random, "uniform", lambda low, high: waits.append(high) or 0.01
    )
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    await fake.agent.close(4000, "Replaced by a newer connection")
    await until(lambda: waits)
    assert point.state == "replaced"
    assert waits[0] == meetingpoint.MAX_WAIT


class Listed(FakeAuth):
    """Sign-ins and invites in force, and the owner's PCs (this one too)."""

    def __init__(self, digests):
        self.digests = digests
        self.records = SimpleNamespace(
            pc="this-pc",
            all=lambda kind: [
                {"key": "this-pc", "body": {"sync_key_hash": "t" * 64}},
                {"key": "other-pc", "body": {"sync_key_hash": "p" * 64}},
            ],
        )

    def meeting_digests(self):
        return list(self.digests)


def listed(*digests: str) -> list[str]:
    return sorted(hashlib.sha256(meeting_key(d).encode()).hexdigest() for d in digests)


async def test_the_meeting_point_is_told_which_apps_to_let_in(
    fake, make_agent, stopping, monkeypatch
):
    monkeypatch.setattr(meetingpoint, "KEYS_EVERY", 0.01)
    monkeypatch.setattr(pairing, "_pairing", {"key": "", "until": 0.0})
    point = make_agent(fake.url)
    auth = Listed(["d" * 64])
    point.core.auth = auth
    point.start()
    stopping(point)
    first = await fake.next("keys")
    assert first["hashes"] == listed("d" * 64, "p" * 64), "never this PC's own key"
    shown = pairing.pairing_key()
    auth.digests.append("i" * 64)
    assert (await fake.next("keys"))["hashes"] == listed("d" * 64, "i" * 64, "p" * 64, shown)


# ------------------------------------------------------------------ a real app
async def test_an_app_reaches_the_agent_through_a_data_channel(
    fake, make_agent, stopping, agent_http, cert_dir, caplog
):
    caplog.set_level(logging.DEBUG)
    point = make_agent(fake.url, agent_http.agent.port)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)

    # The channel's name can't send it anywhere but the agent's own port.
    pc, channel = await app_offer(label="127.0.0.1:22")
    got = bytearray()
    closed = asyncio.Event()
    channel.on("message", got.extend)
    channel.on("close", closed.set)
    session = new_session()
    offer = {"type": "offer", "session": session, "sdp": pc.localDescription.sdp}
    await fake.send({**offer, "iceServers": [], "direct": OWNER_PROOF})
    answer = await fake.next("answer", session)
    check_signature(answer, session, pc.localDescription.sdp, cert_dir)
    await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type="answer"))
    try:
        await until(lambda: channel.readyState == "open")
        await until(lambda: point.status()["apps"] == 1)
        channel.send(b"GET /api/health HTTP/1.1\r\nHost: agent\r\nConnection: close\r\n\r\n")
        async with asyncio.timeout(15):
            await closed.wait()
    finally:
        await pc.close()
    head, _, body = bytes(got).partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    assert json.loads(body)["ok"] is True

    # No offer, answer, candidate, PC id or secret reached the log.
    for secret_text in ("v=0", "candidate:", "a=fingerprint", PC_ID, SECRET):
        assert secret_text not in caplog.text


@pytest.mark.parametrize(
    ("proof", "allowed", "home_ip"),
    [
        (OWNER_PROOF, False, True),
        (SAM_PROOF, True, True),
        (SAM_PROOF, False, False),  # a moderator never learns the home IP by default
        (None, True, False),  # a new invite or pairing: not signed in yet
        ("x" * 64, True, False),
    ],
)
async def test_only_the_owner_or_allowed_moderators_get_this_pcs_own_addresses(
    fake, make_agent, stopping, proof, allowed, home_ip
):
    point = make_agent(fake.url)
    point.core.config.network.moderators_direct = allowed
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, _ = await app_offer()
    session = new_session()
    offer = {"type": "offer", "session": session, "sdp": pc.localDescription.sdp, "iceServers": []}
    await fake.send({**offer, "direct": proof} if proof else offer)
    try:
        answer = await fake.next("answer", session)
    finally:
        await pc.close()
    assert ("typ host" in answer["sdp"]) is home_ip


async def test_a_tampered_answer_fails_the_signature_check(fake, make_agent, stopping, cert_dir):
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, _ = await app_offer()
    offer = pc.localDescription.sdp
    session = new_session()
    try:
        await fake.send({"type": "offer", "session": session, "sdp": offer})
        answer = await fake.next("answer", session)
    finally:
        await pc.close()
    check_signature(answer, session, offer, cert_dir)
    tampered = {**answer, "sdp": answer["sdp"].replace("a=", "a=x", 1)}
    with pytest.raises(InvalidSignature):
        check_signature(tampered, session, offer, cert_dir)
    with pytest.raises(InvalidSignature):
        check_signature(answer, new_session(), offer, cert_dir)
    # An answer made for someone else's offer fails too.
    with pytest.raises(InvalidSignature):
        check_signature(answer, session, offer.replace("a=", "a=x", 1), cert_dir)


async def test_an_offer_with_audio_or_video_is_refused(fake, make_agent, stopping):
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, _ = await app_offer(audio=True)
    session = new_session()
    try:
        await fake.send({"type": "offer", "session": session, "sdp": pc.localDescription.sdp})
        await fake.next("bye", session)
    finally:
        await pc.close()
    assert session not in point.sessions


# -------------------------------------------------------------------- limits
async def test_too_many_apps_waiting_get_a_bye(fake, make_agent, stopping, monkeypatch):
    monkeypatch.setattr(meetingpoint, "MAX_WAITING", 2)
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, _ = await app_offer()
    sessions = [new_session() for _ in range(3)]
    try:
        for session in sessions:
            await fake.send({"type": "offer", "session": session, "sdp": pc.localDescription.sdp})
        await fake.next("bye", sessions[2])
        assert sessions[2] not in point.sessions
        assert set(point.sessions) == set(sessions[:2])
    finally:
        await pc.close()


async def test_an_app_that_never_connects_is_dropped(fake, make_agent, stopping, monkeypatch):
    monkeypatch.setattr(meetingpoint, "WAITING_SECONDS", 0.2)
    monkeypatch.setattr(meetingpoint, "SWEEP_EVERY", 0.05)
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, _ = await app_offer()
    session = new_session()
    try:
        await fake.send({"type": "offer", "session": session, "sdp": pc.localDescription.sdp})
        await fake.next("answer", session)
        await fake.next("bye", session)
    finally:
        await pc.close()
    assert point.sessions == {}


async def test_a_connected_app_with_nothing_open_is_dropped(
    fake, make_agent, stopping, agent_http, monkeypatch
):
    monkeypatch.setattr(meetingpoint, "QUIET_SECONDS", 0.3)
    monkeypatch.setattr(meetingpoint, "SWEEP_EVERY", 0.05)
    point = make_agent(fake.url, agent_http.agent.port)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, channel = await app_offer()
    session = new_session()
    try:
        await fake.send(
            {
                "type": "offer",
                "session": session,
                "sdp": pc.localDescription.sdp,
                "direct": OWNER_PROOF,
            }
        )
        answer = await fake.next("answer", session)
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type="answer"))
        await until(lambda: channel.readyState == "open")
        await until(lambda: point.status()["apps"] == 1)
        channel.close()
        await fake.next("bye", session)
    finally:
        await pc.close()
    assert point.sessions == {}


async def test_a_bye_ends_only_an_app_that_hasnt_connected_yet(
    fake, make_agent, stopping, agent_http
):
    """The meeting point says bye whenever the app's socket closes, and it
    closes within two minutes even when WebRTC works, so that bye must not
    cut off a connected app."""
    point = make_agent(fake.url, agent_http.agent.port)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, channel = await app_offer()
    waiting_pc, _ = await app_offer()
    session, waiting = new_session(), new_session()
    try:
        await fake.send(
            {
                "type": "offer",
                "session": session,
                "sdp": pc.localDescription.sdp,
                "direct": OWNER_PROOF,
            }
        )
        answer = await fake.next("answer", session)
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type="answer"))
        await until(lambda: channel.readyState == "open")
        await until(lambda: point.status()["apps"] == 1)
        await fake.send({"type": "bye", "session": session})
        sdp = waiting_pc.localDescription.sdp
        await fake.send({"type": "offer", "session": waiting, "sdp": sdp})
        await fake.next("answer", waiting)
        await fake.send({"type": "bye", "session": waiting})
        await until(lambda: waiting not in point.sessions)
        assert point.sessions[session].connected
        assert channel.readyState == "open"
    finally:
        await pc.close()
        await waiting_pc.close()


async def test_candidates_past_the_limit_are_ignored(fake, make_agent, stopping):
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: fake.agent)
    pc, _ = await app_offer()
    session = new_session()
    try:
        offer = {"type": "offer", "session": session, "sdp": pc.localDescription.sdp}
        await fake.send({**offer, "direct": OWNER_PROOF})
        await fake.next("answer", session)
        # Not real candidates, so nothing is sent anywhere; each still counts.
        for _ in range(meetingpoint.MAX_CANDIDATES + 6):
            await fake.send({"type": "candidate", "session": session, "candidate": "nope"})
        await until(lambda: point.sessions[session].candidates == meetingpoint.MAX_CANDIDATES)
    finally:
        await pc.close()


def test_only_candidates_with_an_ip_address_are_used():
    line = "candidate:1 1 udp 2122260223 {} 54321 typ host"
    assert meetingpoint._candidate({"candidate": line.format("192.168.1.5")}) is not None
    # A name.local would make this PC ask the home network for it.
    assert meetingpoint._candidate({"candidate": line.format("abc.local")}) is None


# ------------------------------------------------------------ start and stop
async def test_an_ipv6_host_keeps_the_meeting_point_off(make_agent, caplog):
    point = make_agent("ws://127.0.0.1:9")
    point.core.config.network.host = "::1"
    point.start()
    assert point.status()["state"] == "off"
    assert "IPv4" in caplog.text


async def test_a_broken_signing_key_is_shown_and_stops_cleanly(
    fake, make_agent, stopping, monkeypatch
):
    def broken(cert_dir):
        raise OSError("ca.key can't be read")

    monkeypatch.setattr(meetingpoint, "Signer", broken)
    point = make_agent(fake.url)
    point.start()
    stopping(point)
    await until(lambda: point.state == "broken")
    assert fake.requests == []
    await point.stop()
    assert point.state == "off"


# ----------------------------------------------------------------- the bridge
class FakeChannel:
    """Just enough of an aiortc data channel for the bridge."""

    readyState = "open"
    bufferedAmount = 0

    def __init__(self):
        self.handlers = {}
        self.sent = bytearray()
        self.closed = False

    def on(self, name, handler):
        self.handlers[name] = handler

    def send(self, data):
        self.sent.extend(data)

    def close(self):
        if not self.closed:
            self.closed = True
            self.handlers["close"]()


async def test_the_bridge_connects_from_its_own_loopback_address():
    peers = []

    async def answer(reader, writer):
        peers.append(writer.get_extra_info("peername")[0])
        writer.write(b"hi")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    channel = FakeChannel()
    try:
        async with asyncio.timeout(5):
            await Bridge(channel, port).run()
    finally:
        server.close()
    # Not 127.0.0.1, so the installer's PC-only sign-in refuses it and a
    # remote app's failed sign-ins don't lock out the desktop app.
    assert peers == [databridge.FROM] == ["127.0.0.2"]
    assert bytes(channel.sent) == b"hi"
    assert channel.closed


async def test_a_quiet_bridge_is_closed(monkeypatch):
    monkeypatch.setattr(databridge, "IDLE_SECONDS", 0.05)
    monkeypatch.setattr(databridge, "CHECK_EVERY", 0.01)

    async def silent(reader, writer):
        await reader.read()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    channel = FakeChannel()
    try:
        async with asyncio.timeout(5):
            await Bridge(channel, port).run()
    finally:
        server.close()
    assert channel.closed


async def test_relay_off_keeps_the_meeting_point_off(make_agent):
    point = make_agent("ws://127.0.0.1:9")
    point.core.config.network.relay = False
    point.start()
    assert point.status()["state"] == "off"


# ------------------------------------------------------------ G3 cap alerts
class Bus:
    def __init__(self) -> None:
        self.events = []

    async def publish(self, event) -> None:
        self.events.append(event)


def usage(connections: str, turn: str | None = None, reset="2026-12-05T00:00:00.000Z"):
    return json.dumps(
        {
            "type": "usage",
            "connections": {"level": connections, "used": 1, "limit": 200},
            "turn": None if turn is None else {"level": turn, "usedBytes": 1, "limitBytes": 2},
            "resetAt": reset,
        }
    )


def told(point) -> list[tuple[str, str]]:
    return [(e.type, e.message) for e in point.core.bus.events]


async def test_the_owner_is_told_at_80_and_100_percent_once_each(make_agent):
    point = make_agent("ws://127.0.0.1:9")
    point.core.bus = Bus()
    await point._handle(usage("ok"))  # 79%
    assert told(point) == []
    await point._handle(usage("warn"))  # 80%
    await point._handle(usage("warn"))
    [(kind, message)] = told(point)
    assert kind == "relay_usage" and "80%" in message
    await point._handle(usage("paused"))  # 100%
    await point._handle(usage("paused"))
    kind, message = told(point)[1]
    reset = meetingpoint.local_time("2026-12-05T00:00:00.000Z")
    assert kind == "relay_paused"
    assert message == f"Outside connections are paused until {reset}. Home Wi-Fi still works."
    assert len(told(point)) == 2
    # A new day starts the count again.
    await point._handle(usage("warn", reset="2026-12-06T00:00:00.000Z"))
    assert len(told(point)) == 3


async def test_the_backup_relay_running_out_has_its_own_words(make_agent):
    point = make_agent("ws://127.0.0.1:9")
    point.core.bus = Bus()
    await point._handle(usage("ok", turn="paused"))
    [(kind, message)] = told(point)
    assert kind == "relay_paused" and "Home Wi-Fi still works" in message
    assert "Outside connections are paused" not in message  # direct ones still work


def test_the_reset_time_is_this_pcs_own_clock():
    # Windows has no time.tzset, so compare with what the C clock says for the
    # same moment (2026-12-05 00:00 UTC) in whatever zone this PC is in.
    expected = time.strftime("%H:%M", time.localtime(1_796_428_800))
    assert meetingpoint.local_time("2026-12-05T00:00:00.000Z") == expected
    assert meetingpoint.local_time("not a time") is None
    assert meetingpoint.local_time(None) is None


async def test_an_unreadable_reset_time_isnt_guessed(make_agent):
    point = make_agent("ws://127.0.0.1:9")
    point.core.bus = Bus()
    await point._handle(usage("paused", reset="soon"))
    [(_kind, message)] = told(point)
    assert message == "Outside connections are paused for today. Home Wi-Fi still works."


async def test_cant_reach_the_meeting_point_is_told_once_after_ten_minutes(make_agent):
    point = make_agent("ws://127.0.0.1:9")
    point.core.bus = Bus()
    point.state = "cant_reach"
    await point._watch_outage(now=1000.0)
    await point._watch_outage(now=1000.0 + 599)
    assert told(point) == []
    await point._watch_outage(now=1000.0 + 601)
    await point._watch_outage(now=1000.0 + 900)
    assert [kind for kind, _ in told(point)] == ["meeting_point_down"]
    point.state = "connected"  # back: the next outage is told again
    await point._watch_outage(now=2000.0)
    point.state = "cant_reach"
    await point._watch_outage(now=2001.0)
    await point._watch_outage(now=2700.0)
    assert len(told(point)) == 2
