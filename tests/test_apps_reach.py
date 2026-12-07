"""The owner's "How apps reach this PC" setting: Relay (the meeting point),
Tailscale, both, or home network only. Tailscale and the meeting point are
faked, so nothing leaves this PC."""

from __future__ import annotations

from agent import tailscale_watch

from .conftest import PASSWORD
from .test_tailscale_step import tailscale_says


def signed_in(client):
    token = client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    client.headers["Authorization"] = f"Bearer {token.json()['token']}"
    return client


def test_relay_is_on_by_default_and_tailscale_off(client):
    state = signed_in(client).get("/api/apps-reach").json()
    assert state["relay"] is True and state["tailscale"] is False
    assert state["meeting_point_set"] is False  # no address saved: nothing to reach yet
    assert state["state"] == "off" and state["usage"] is None


def test_turning_relay_off_and_on_saves_and_stops_the_meeting_point(client, monkeypatch):
    signed_in(client)
    core = client.app.state.core
    calls = []
    monkeypatch.setattr(core.meeting_point, "start", lambda: calls.append("start"))

    async def stop():
        calls.append("stop")

    monkeypatch.setattr(core.meeting_point, "stop", stop)
    state = client.put("/api/apps-reach", json={"relay": False}).json()
    assert state["relay"] is False and core.config.network.relay is False
    assert "relay: false" in core.config.source.read_text(encoding="utf-8")
    client.put("/api/apps-reach", json={"relay": True})
    assert calls == ["stop", "start"]
    assert core.config.network.relay is True
    entries = [e["action"] for e in client.get("/api/security/audit").json()["entries"]]
    assert entries.count("apps_reach") == 2


def test_turning_tailscale_on_starts_the_move(client, monkeypatch):
    signed_in(client)
    core = client.app.state.core
    core.request_restart = lambda: None
    tailscale_says(monkeypatch, connected=True)
    state = client.put("/api/apps-reach", json={"tailscale": True}).json()
    assert core.config.network.host == "100.101.102.103"
    assert state["tailscale"] is True and state["relay"] is True  # both can be on


def test_turning_tailscale_off_goes_back_to_this_pc_only(client, monkeypatch):
    signed_in(client)
    core = client.app.state.core
    restarts = []
    core.request_restart = lambda: restarts.append(True)
    core.config.set("network.host", "100.101.102.103")
    asked = []
    monkeypatch.setattr(
        tailscale_watch, "tailscale_status", lambda: asked.append(1) or {"cli_found": False}
    )
    state = client.put("/api/apps-reach", json={"tailscale": False}).json()
    assert core.config.network.host == "127.0.0.1"
    assert "100.101.102.103" not in core.config.source.read_text(encoding="utf-8")
    assert restarts == [True] and state["tailscale"] is False
    client.portal.call(core.tailscale.tick)
    assert asked == []  # no more Tailscale checks every minute


def test_tailscale_off_when_it_was_never_on_changes_nothing(client):
    signed_in(client)
    core = client.app.state.core
    restarts = []
    core.request_restart = lambda: restarts.append(True)
    core.config.set("network.host", "192.168.1.20")  # set by hand, not Tailscale's
    client.put("/api/apps-reach", json={"tailscale": False})
    assert core.config.network.host == "192.168.1.20" and restarts == []


def test_only_the_owner_changes_it(client):
    assert client.get("/api/apps-reach").status_code == 401
    assert client.put("/api/apps-reach", json={"relay": False}).status_code == 401


def _diagnose(config, monkeypatch):
    from agent import diagnostics

    asked = []
    monkeypatch.setattr(
        diagnostics, "tailscale_status", lambda: asked.append(1) or {"cli_found": False}
    )
    report = diagnostics.run_diagnostics(config)
    return report.sections, asked


def test_diagnose_skips_tailscale_unless_the_agent_listens_on_it(config, monkeypatch):
    sections, asked = _diagnose(config, monkeypatch)
    assert [c.status for c in sections["Tailscale"]] == ["SKIP"]
    assert asked == []  # the tailscale command is not run at all
    config.set("network.host", "100.101.102.103")
    sections, asked = _diagnose(config, monkeypatch)
    assert asked == [1]


def test_diagnose_says_whether_the_meeting_point_is_on(config, monkeypatch):
    def line():
        return _diagnose(config, monkeypatch)[0]["Meeting point"][0]

    assert line().status == "WARN"  # Relay on, but no address saved
    config.set("network.meeting_point", "https://meet.example")
    assert line().status == "OK"
    config.set("network.relay", False)
    assert line().status == "SKIP"


def test_an_app_cant_turn_off_the_road_it_came_in_on(client):
    from fastapi.testclient import TestClient

    signed_in(client)
    for came, body in (("127.0.0.2", {"relay": False}), ("100.70.1.2", {"tailscale": False})):
        far = TestClient(client.app, client=(came, 5000))
        far.headers["Authorization"] = client.headers["Authorization"]
        assert far.put("/api/apps-reach", json=body).status_code == 409
    assert client.app.state.core.config.network.relay is True


def test_moderators_direct_is_off_by_default_and_saved_when_turned_on(client):
    signed_in(client)
    core = client.app.state.core
    assert client.get("/api/apps-reach").json()["moderators_direct"] is False
    state = client.put("/api/apps-reach", json={"moderators_direct": True}).json()
    assert state["moderators_direct"] is True and core.config.network.moderators_direct is True
    assert "moderators_direct: true" in core.config.source.read_text(encoding="utf-8")
    details = [e["detail"] for e in client.get("/api/security/audit").json()["entries"]]
    assert "moderators direct on" in details
