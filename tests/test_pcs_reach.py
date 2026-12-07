"""How one of the owner's PCs reaches another: home Wi-Fi, the address,
then the meeting point, with the PC's own key for the direct way."""

from __future__ import annotations

import socket
import time

import pytest

from agent.security.auth import direct_proof
from agent.yourpcs import Ways

from .test_desktop_reach import DEAD, PC_ID, ca_pin, far_pc, served  # noqa: F401

KEY = "ab" * 32  # the account's sync key hash, known to every PC of the owner


class OwnersPCs:
    """The agent's sign-ins, knowing only the PCs of this account."""

    def direct_role(self, offer: str, proof: str) -> str | None:
        return "pc" if proof == direct_proof(KEY, offer) else None


async def test_a_far_pc_is_reached_through_the_meeting_point_and_the_way_is_kept(
    far_pc,  # noqa: F811 (the fixture imported above)
    tmp_path,
    monkeypatch,
):
    offers: list = []
    answer = far_pc.point._answer

    async def seen(session, sdp, ice, direct):
        offers.append(direct)
        await answer(session, sdp, ice, direct)

    monkeypatch.setattr(far_pc.point, "_answer", seen)
    far_pc.point.core.auth = OwnersPCs()
    ways = Ways(lambda: KEY)
    port = far_pc.point.core.config.network.port
    where = {
        "address": DEAD,
        "port": port,
        "fingerprint": "0" * 64,
        "extras": {"id": PC_ID, "ca": ca_pin(tmp_path), "mp": far_pc.meeting.url},
    }
    try:
        first = await ways.reach(where)
        again = await ways.reach(where)
        assert first[:2] == again[:2] and first[0] == "127.0.0.1" and first[1] != port
        assert offers == [True], "the PC's key gets the direct way, opened once"
        assert far_pc.point.status()["apps"] == 1
    finally:
        await ways.close()


async def test_a_pc_with_no_way_left_says_so(tmp_path):
    with pytest.raises(OSError):
        await Ways(lambda: KEY).reach({"address": DEAD, "port": 9, "fingerprint": "0" * 64}, 1)


async def test_a_home_address_that_never_answers_doesnt_slow_the_address(
    served,  # noqa: F811 (the fixture imported above)
    tmp_path,
):
    server = served()
    silent = socket.create_server(("127.0.0.4", server.port))  # takes the connection, never answers
    try:
        where = {
            "address": "127.0.0.1",
            "port": server.port,
            "fingerprint": "0" * 64,
            "extras": {"id": PC_ID, "ca": ca_pin(tmp_path), "home": "127.0.0.4"},
        }
        started = time.monotonic()
        host, _, _ = await Ways(lambda: KEY).reach(where, 2)
        assert host == "127.0.0.1"
        assert time.monotonic() - started < 1, "the address doesn't wait for the home address"
    finally:
        silent.close()
