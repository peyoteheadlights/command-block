"""How the desktop app reaches the agent: the pairing link's extras, the
CA pin, the order it tries the ways in, and the meeting point bridge."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import http.server
import json
import secrets
import ssl
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from agent import meetingclient, meetingpoint
from agent.meetingpoint import pc_name
from agent.security import certs, tls
from agent.security.auth import direct_proof, meeting_key, token_hash
from desktop.agent import AgentClient, Unreachable, WrongCertificate, link_extras

from .test_meetingpoint import SECRET, USAGE, FakeMeetingPoint, until

PC_ID = "abcdefghijklmnopqrstuvwxyz"
NAME = pc_name(PC_ID)


def ca_pin(cert_dir: Path) -> str:
    der = ssl.PEM_cert_to_DER_cert((cert_dir / "ca.crt").read_text())
    return hashlib.sha256(der).hexdigest()


class HTTPSServer:
    """A tiny HTTPS server serving leaf + CA, like the agent."""

    def __init__(
        self, cert_dir: Path, names: list[str], host: str = "127.0.0.1", port: int = 0
    ) -> None:
        issued = certs.issue_server_certificate(cert_dir, names, ["127.0.0.1"])
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(issued["cert_path"], issued["key_path"])

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer((host, port), Answer)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def served(tmp_path):
    started = []

    def serve(
        cert_dir: Path = tmp_path, names=("localhost", NAME), host="127.0.0.1", port=0
    ) -> HTTPSServer:
        server = HTTPSServer(cert_dir, list(names), host, port)
        started.append(server)
        return server

    yield serve
    for server in started:
        server.close()


def get_ok(port: int, context: ssl.SSLContext) -> dict:
    import httpx

    with httpx.Client(verify=context, timeout=10) as client:
        return client.get(f"https://127.0.0.1:{port}/").json()


# ---------------------------------------------------------------- CA pin
def test_the_pcs_own_ca_is_trusted_and_a_renewed_certificate_still_works(served, tmp_path):
    first = served()
    pin = ca_pin(tmp_path)
    assert get_ok(first.port, tls.ca_pinned_context("127.0.0.1", first.port, pin, NAME)) == {
        "ok": True
    }
    renewed = served()  # same folder: a new certificate from the same CA
    assert get_ok(renewed.port, tls.ca_pinned_context("127.0.0.1", renewed.port, pin, NAME)) == {
        "ok": True
    }


def test_another_ca_is_refused(served, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    server = served(other)
    certs.create_ca(tmp_path)  # the CA the pairing link was made with
    with pytest.raises(tls.WrongCertificate):
        tls.ca_pinned_context("127.0.0.1", server.port, ca_pin(tmp_path), NAME)


def test_a_certificate_for_another_pc_is_refused(served, tmp_path):
    server = served(names=("localhost", pc_name("b" * 26)))
    with pytest.raises(tls.WrongCertificate):
        tls.ca_pinned_context("127.0.0.1", server.port, ca_pin(tmp_path), NAME)


# ---------------------------------------------------------------- the link's extras
GOOD = {"id": PC_ID, "ca": "AB" * 32, "home": "192.168.1.20", "mp": "https://meet.example.dev"}


def test_the_links_extras_are_read():
    extras = link_extras({k: [v] for k, v in GOOD.items()})
    assert extras == {**GOOD, "ca": "ab" * 32}
    assert link_extras({}) == {}, "an older link has none"


@pytest.mark.parametrize(
    "key, value",
    [
        ("id", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
        ("id", "short"),
        ("ca", "ab" * 31),
        ("ca", "zz" * 32),
        ("home", "8.8.8.8"),
        ("home", "127.0.0.1"),
        ("home", "0.0.0.0"),
        ("home", "192.0.2.1"),
        ("home", "255.255.255.255"),
        ("home", "fd00::1"),
        ("home", "pc.example.com"),
        ("mp", "http://meet.example.dev"),
        ("mp", "https://meet.example.dev/other/path"),
        ("mp", "javascript:alert(1)"),
        ("key", "short"),
    ],
)
def test_a_wrong_extra_is_refused(key, value):
    with pytest.raises(ValueError):
        link_extras({**{k: [v] for k, v in GOOD.items()}, key: [value]})


def test_the_saved_link_keeps_the_extras_but_never_the_invite():
    pytest.importorskip("PySide6.QtWidgets", reason="PySide6 is in requirements-dev")
    from desktop.agent import AgentError
    from desktop.connect import read_link

    query = "&".join(f"{k}={v}" for k, v in GOOD.items())
    found = read_link(f"https://pc.example.com:8443/?pair=1&fp={'c' * 64}&api=1&{query}&invite=t")
    assert found["extras"] == {**GOOD, "ca": "ab" * 32}
    saved = read_link(found["pc_link"])
    assert saved["extras"] == found["extras"] and saved["invite"] is None
    assert "invite" not in parse_qs(found["pc_link"].split("?", 1)[1])
    with pytest.raises(AgentError):
        read_link(f"https://pc.example.com:8443/?pair=1&fp={'c' * 64}&home=8.8.8.8")


# ---------------------------------------------------------------- the order of the ways
DEAD = "127.0.0.3"  # nothing listens there


def reach(host: str, port: int, cert_dir: Path, **extras: str) -> AgentClient:
    client = AgentClient.connect(
        host, port, None, extras={"id": PC_ID, "ca": ca_pin(cert_dir), **extras}
    )
    assert client.health() == {"ok": True}
    return client


def test_the_home_wifi_is_tried_first(served, tmp_path):
    server = served()
    client = reach("localhost", server.port, tmp_path, home="127.0.0.1")
    assert client.http.base_url.host == "127.0.0.1"


def test_a_pc_not_on_the_home_wifi_is_reached_on_its_address(served, tmp_path):
    server = served()
    client = reach("127.0.0.1", server.port, tmp_path, home=DEAD)
    assert client.http.base_url.host == "127.0.0.1"


def test_another_pc_on_the_home_address_doesnt_stop_the_next_way(served, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    server = served()
    served(other, host="127.0.0.2", port=server.port)  # another PC on that home Wi-Fi
    client = reach("127.0.0.1", server.port, tmp_path, home="127.0.0.2")
    assert client.http.base_url.host == "127.0.0.1"
    with pytest.raises(Unreachable):  # another network can have something on that address
        AgentClient.connect(
            DEAD,
            server.port,
            None,
            extras={"id": PC_ID, "ca": ca_pin(tmp_path), "home": "127.0.0.2"},
        ).health()
    with pytest.raises(WrongCertificate):  # with no other way, it's the last word
        AgentClient.connect(
            "127.0.0.2", server.port, None, extras={"id": PC_ID, "ca": ca_pin(tmp_path)}
        )


# ---------------------------------------------------------------- the meeting point
class MeetingPointWithApps(FakeMeetingPoint):
    """Also takes apps on /v1/pc/<id>/app and passes their messages to the
    agent and back, like the real meeting point."""

    def __init__(self) -> None:
        super().__init__()
        self.first: dict | None = None  # answer every app with only this
        self.tamper = None  # changes the agent's answer on its way to the app
        self.apps: dict = {}

    async def _handler(self, ws) -> None:
        if ws.request.path.endswith("/agent"):
            self.agent = ws
            await ws.send(json.dumps(USAGE))
            with contextlib.suppress(Exception):
                async for raw in ws:
                    message = json.loads(raw)
                    app = self.apps.get(message.get("session"))
                    if app is None:
                        continue
                    if self.tamper and message.get("type") == "answer":
                        message = self.tamper(message)
                    await app.send(json.dumps(message))
            return
        if self.first:
            await ws.send(json.dumps(self.first))
            return
        session = secrets.token_hex(16)
        self.apps[session] = ws
        await ws.send(json.dumps({"type": "welcome", "session": session, "iceServers": []}))
        try:
            with contextlib.suppress(Exception):
                async for raw in ws:
                    message = {**json.loads(raw), "session": session, "iceServers": []}
                    await self.send(message)
        finally:
            del self.apps[session]
            with contextlib.suppress(Exception):
                await self.send({"type": "bye", "session": session})


OWNER_TOKEN = "the owner's session token"


class OwnerOnly:
    """The agent's sign-ins, knowing only the owner's session."""

    def direct_role(self, offer: str, proof: str) -> str | None:
        return "owner" if proof == direct_proof(token_hash(OWNER_TOKEN), offer) else None


@pytest.fixture
async def far_pc(served, tmp_path, monkeypatch):
    """A PC only the meeting point can reach: its agent's port answers on
    127.0.0.1 here, but the app is given an address where nothing listens."""
    monkeypatch.setenv(meetingpoint.PC_ID_ENV, PC_ID)
    monkeypatch.setenv(meetingpoint.SECRET_ENV, SECRET)
    server = await asyncio.to_thread(served)
    meeting = MeetingPointWithApps()
    await meeting.start()
    network = SimpleNamespace(
        meeting_point=meeting.url,
        port=server.port,
        host="127.0.0.1",
        relay=True,
        moderators_direct=False,
    )
    config = SimpleNamespace(network=network, env_path=tmp_path / ".env", cert_dir=tmp_path)
    point = meetingpoint.MeetingPoint(SimpleNamespace(config=config, auth=OwnerOnly()))
    point.start()
    await until(lambda: point.state == "connected")
    extras = {"id": PC_ID, "ca": ca_pin(tmp_path), "mp": meeting.url}

    def connect(token: str | None = OWNER_TOKEN, invite: str | None = None) -> AgentClient:
        return AgentClient.connect(
            DEAD, server.port, None, extras=extras, token=token, invite=invite
        )

    yield SimpleNamespace(meeting=meeting, point=point, connect=connect)
    await point.stop()
    meeting.server.close()
    await meeting.server.wait_closed()


def calls(client: AgentClient) -> list:
    answers = [client.health() for _ in range(3)]  # one connection, then reused
    client.http.close()  # the next call opens a new data channel
    client.http = None
    answers.append(client.health())
    return answers


async def test_the_desktop_app_reaches_a_far_pc_through_the_meeting_point(far_pc):
    client = await asyncio.to_thread(far_pc.connect)
    try:
        assert await asyncio.to_thread(calls, client) == [{"ok": True}] * 4
        url = client.http.base_url
        assert (url.host, url.port) == ("127.0.0.1", client.tunnel.port)
        assert far_pc.point.status()["apps"] == 1, "one WebRTC connection for every call"
    finally:
        await asyncio.to_thread(client.tunnel.close)
    await until(lambda: far_pc.point.status()["apps"] == 0)


async def test_the_app_shows_the_meeting_point_its_key_never_its_sign_in(far_pc):
    client = await asyncio.to_thread(far_pc.connect)
    await asyncio.to_thread(client.tunnel.close)
    path, given = far_pc.meeting.requests[-1]
    assert path == f"/v1/pc/{PC_ID}/app"
    assert given == f"Bearer {meeting_key(token_hash(OWNER_TOKEN))}"
    # Not signed in yet: the pairing link's key; signed in, the sign-in's.
    link_key = "k" * 43
    for token, digest in ((None, link_key), (OWNER_TOKEN, token_hash(OWNER_TOKEN))):
        tunnel = meetingclient.Tunnel(
            far_pc.meeting.url, PC_ID, "ab" * 32, token, link_key=link_key
        )
        assert tunnel.entry == meeting_key(digest)


async def test_joining_with_an_invite_shows_the_invite_s_key(far_pc):
    invite = "i" * 40
    client = await asyncio.to_thread(far_pc.connect, None, invite)
    if client.tunnel is not None:
        await asyncio.to_thread(client.tunnel.close)
    assert far_pc.meeting.requests[-1][1] == f"Bearer {meeting_key(token_hash(invite))}"


async def test_a_refused_app_key_is_said_in_words(far_pc):
    far_pc.meeting.refuse = 401
    client = await asyncio.to_thread(far_pc.connect)
    with pytest.raises(Unreachable, match="isn't signed in"):
        await asyncio.to_thread(client.health)


async def test_an_app_that_isnt_signed_in_gets_no_direct_way(far_pc, monkeypatch):
    offers: list = []
    answer = far_pc.point._answer

    async def seen(session, sdp, ice, direct):
        offers.append(direct)
        await answer(session, sdp, ice, direct)

    monkeypatch.setattr(far_pc.point, "_answer", seen)
    monkeypatch.setattr(meetingclient, "OPEN_SECONDS", 3.0)
    client = await asyncio.to_thread(far_pc.connect, None)
    with pytest.raises(Unreachable):  # relay only, and this test has no TURN server
        await asyncio.to_thread(client.health)
    assert offers and not any(offers)  # every try without a sign-in
    offers.clear()
    client = await asyncio.to_thread(far_pc.connect)
    try:
        assert await asyncio.to_thread(client.health) == {"ok": True}
    finally:
        await asyncio.to_thread(client.tunnel.close)
    assert offers == [True]


async def test_an_answer_this_pc_didnt_sign_is_refused(far_pc):
    def changed(answer: dict) -> dict:
        return {**answer, "sdp": answer["sdp"].replace("a=", "a=x-", 1)}

    far_pc.meeting.tamper = changed
    with pytest.raises(WrongCertificate):
        await asyncio.to_thread(far_pc.connect)


@pytest.mark.parametrize(
    "first, words",
    [
        ({"type": "offline"}, "isn't connected right now"),
        ({"type": "paused", "until": "2026-12-05T00:00:00Z"}, "paused until"),
        ({"type": "paused"}, "paused for today"),
        ({"type": "busy"}, "Too many apps"),
        ({"type": "unknown_app"}, "doesn't know this app"),
        ({"type": "welcome", "session": "0" * 32, "iceServers": []}, "meeting point"),
    ],
)
async def test_the_meeting_points_refusals_are_said_in_words(far_pc, first, words):
    far_pc.meeting.first = first
    client = await asyncio.to_thread(far_pc.connect)
    with pytest.raises(Unreachable, match=words):
        await asyncio.to_thread(client.health)
