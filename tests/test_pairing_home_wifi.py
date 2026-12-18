"""Apps pin this PC's own certificate authority (CA) and can connect on the
home Wi-Fi: the pairing link's extra parts, the PC name on the certificate,
setup's certificate and firewall checks, and the home network listener."""

from __future__ import annotations

import hashlib
import socket
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509

from agent import pairing
from agent.main import listen_sockets
from agent.meetingpoint import pc_name
from agent.security import certs
from agent.security.tls import inspect_certificate, local_ca_fingerprint
from installer import setup_tool

PC_ID = "abcdefghijklmnopqrstuvwxyz"
HOME = "192.168.1.20"


def _ca_sha256(path: Path) -> str:
    ca = x509.load_pem_x509_certificate(path.read_bytes())
    return hashlib.sha256(ca.public_bytes(encoding=_der())).hexdigest()


def _der():
    from cryptography.hazmat.primitives.serialization import Encoding

    return Encoding.DER


@pytest.fixture
def https(config, monkeypatch):
    """HTTPS on, a certificate from the local CA, no Tailscale."""
    certs.issue_server_certificate(config.cert_dir, ["pc.example.com"], [])
    monkeypatch.setattr(type(config), "tls_enabled", property(lambda self: True))
    monkeypatch.setattr("agent.tailscale.tailscale_binary", lambda: None)
    monkeypatch.setattr(pairing, "home_address", lambda: HOME)
    return config


def _params(code) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(code["url"]).query).items()}


# ---------------------------------------------------------------- C1 the PC name
def test_the_pc_name_goes_on_the_certificate_last(config, monkeypatch):
    monkeypatch.setattr("agent.tailscale.tailscale_binary", lambda: None)
    report = certs.provision(
        config.cert_dir, extra_hostnames=["pc.example.com"], pc_name=pc_name(PC_ID)
    )
    result = report["result"]
    assert result["hostnames"][0] == "pc.example.com"
    assert result["hostnames"][-1] == f"{PC_ID}.commandblock.invalid"
    info = inspect_certificate(result["cert_path"], result["key_path"])
    assert info.covers(pc_name(PC_ID)) is True
    assert info.subject.startswith("CN=pc.example.com,")  # the first name is the common name


# ---------------------------------------------------------------- C3 the link
def test_the_link_keeps_pair_1_and_adds_the_pc_id_ca_and_home_address(https, monkeypatch):
    monkeypatch.setattr(type(https), "tls_hostname", property(lambda self: "pc.example.com"))
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    code = pairing.pairing_code(https)
    assert code["ok"] is True, code["reason"]
    params = _params(code)
    assert params["pair"] == "1" and params["fp"] == code["fingerprint"]
    assert params["id"] == PC_ID == code["pc_id"]
    assert params["ca"] == _ca_sha256(https.cert_dir / "ca.crt") == code["ca_fingerprint"]
    assert params["home"] == HOME == code["home_address"]
    assert urlsplit(code["url"]).hostname == "pc.example.com"
    assert "MCSC_RELAY_SECRET" not in code["url"]


def test_the_link_names_the_meeting_point_only_when_it_is_set(https, monkeypatch):
    monkeypatch.setattr(type(https), "tls_hostname", property(lambda self: "pc.example.com"))
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    assert "mp" not in _params(pairing.pairing_code(https))
    https.set("network.meeting_point", "https://meet.example.workers.dev")
    assert _params(pairing.pairing_code(https))["mp"] == "https://meet.example.workers.dev"
    monkeypatch.delenv("MCSC_RELAY_PC_ID")
    assert "mp" not in _params(pairing.pairing_code(https)), "no use without the PC's id"


def test_only_a_shown_code_carries_the_pairing_key_and_it_runs_out(https, monkeypatch):
    monkeypatch.setattr(type(https), "tls_hostname", property(lambda self: "pc.example.com"))
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    https.set("network.meeting_point", "https://meet.example.workers.dev")
    now = [1000.0]
    monkeypatch.setattr(pairing.time, "time", lambda: now[0])
    monkeypatch.setattr(pairing, "_pairing", {"key": "", "until": 0.0})
    assert "key" not in _params(pairing.pairing_code(https))
    assert pairing.open_pairing_key() is None, "nothing shown, no app let in"
    key = _params(pairing.pairing_code(https, open_key=True))["key"]
    assert pairing.link_extras({"key": [key]}) == {"key": key}
    now[0] += pairing.PAIRING_KEY_SECONDS - 1
    assert _params(pairing.pairing_code(https, open_key=True))["key"] == key, "shown again: kept"
    now[0] += pairing.PAIRING_KEY_SECONDS - 1
    assert pairing.open_pairing_key() == key
    now[0] += 2
    assert pairing.open_pairing_key() is None
    assert _params(pairing.pairing_code(https, open_key=True))["key"] != key


def test_a_wrong_pairing_key_is_refused():
    for key in ("short", "a" * 42 + "!", "a" * 44):
        with pytest.raises(ValueError):
            pairing.link_extras({"key": [key]})


def test_no_pc_id_in_the_link_until_the_pc_has_one(https, monkeypatch):
    monkeypatch.delenv("MCSC_RELAY_PC_ID", raising=False)
    code = pairing.pairing_code(https)
    assert "id" not in _params(code) and code["pc_id"] is None
    monkeypatch.setenv("MCSC_RELAY_PC_ID", "not-a-pc-id")
    assert "id" not in _params(pairing.pairing_code(https))


def test_an_id_without_a_working_secret_is_not_used(https, monkeypatch):
    # identity() makes a new id and secret then, so this id is about to change.
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "broken")
    assert "id" not in _params(pairing.pairing_code(https))


def test_no_ca_pin_for_a_certificate_another_ca_signed(https, tmp_path, monkeypatch):
    other = certs.issue_server_certificate(tmp_path / "other", ["pc.example.com"], [])
    https.set("tls.certificate", other["cert_path"])
    https.set("tls.private_key", other["key_path"])
    code = pairing.pairing_code(https)
    assert code["ok"] is True
    assert "ca" not in _params(code) and code["ca_fingerprint"] is None
    assert local_ca_fingerprint(other["cert_path"], other["ca_path"]) is not None


def test_the_home_address_is_used_when_there_is_no_name_to_look_up(https, monkeypatch):
    # A bare PC name, as setup writes without Tailscale, can't be looked up by a phone.
    monkeypatch.setattr(type(https), "tls_hostname", property(lambda self: "DESKTOP-1"))
    code = pairing.pairing_code(https)
    assert code["ok"] is True, code["reason"]
    assert code["address"] == HOME
    assert code["address_url"] == f"https://{HOME}:{https.network.port}/"
    assert "home" not in _params(code), "the address already is the home address"


def test_no_code_when_no_address_is_known(https, monkeypatch):
    monkeypatch.setattr(pairing, "home_address", lambda: None)
    code = pairing.pairing_code(https)
    assert code["ok"] is False and code["url"] is None
    assert "home network" in code["reason"]


@pytest.mark.parametrize(
    "route, expected",
    [("10.0.0.5", "10.0.0.5"), ("169.254.3.4", None), ("8.8.8.8", None), (None, None)],
)
def test_only_a_private_home_address_counts(monkeypatch, route, expected):
    monkeypatch.setattr("agent.wake.home_address", lambda: route)
    assert pairing.home_address() == expected


def test_the_pairing_file_keeps_no_secret(https, monkeypatch):
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    pairing.write_pairing_file(https)
    text = pairing.pairing_file(https).read_text(encoding="utf-8")
    assert PC_ID in text and "s" * 43 not in text


# ---------------------------------------------------------------- C2 setup
def _setup_ctx(tmp_path, config, mode="setup"):
    return setup_tool.Context(
        mode=mode,
        root=tmp_path,
        interactive=False,
        say=lambda _: None,
        config_file=config.source,
        env_file=tmp_path / ".env",
    )


@pytest.fixture
def setup_config(config, tmp_path, monkeypatch):
    monkeypatch.setattr("agent.tailscale.tailscale_binary", lambda: None)
    config.set("tls.enabled", True)
    config.set("tls.hostname", "")
    config.save()
    return config


def _reload(ctx):
    return setup_tool._load_config(ctx)


def test_setup_makes_a_local_ca_certificate_with_the_pc_name(setup_config, tmp_path):
    ctx = _setup_ctx(tmp_path, setup_config)
    step = setup_tool.step_certificate(ctx)
    assert step.status == "OK" and step.detail.startswith("created"), step.detail
    env = setup_tool.read_env(tmp_path / ".env")
    pc_id = env["MCSC_RELAY_PC_ID"]
    assert env["MCSC_RELAY_SECRET"]
    config = _reload(ctx)
    assert inspect_certificate(config.tls_certificate).covers(pc_name(pc_id)) is True
    assert local_ca_fingerprint(config.tls_certificate, config.tls_ca_certificate)
    assert config.tls_hostname and not config.tls_hostname.endswith(".invalid")

    before = config.tls_certificate.read_bytes()
    again = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config))
    assert again.detail.startswith("existing certificate kept"), again.detail
    assert config.tls_certificate.read_bytes() == before


def test_a_certificate_without_the_pc_name_is_made_again(setup_config, tmp_path, monkeypatch):
    old = certs.issue_server_certificate(setup_config.cert_dir, ["pc.example.com"], [])
    setup_config.set("tls.certificate", old["cert_path"])
    setup_config.set("tls.private_key", old["key_path"])
    setup_config.save()
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)

    check = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config, mode="check"))
    assert check.status == "FAIL" and "name for the apps" in check.detail

    step = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config))
    assert step.detail.startswith("created"), step.detail
    config = _reload(_setup_ctx(tmp_path, setup_config))
    assert inspect_certificate(config.tls_certificate).covers(pc_name(PC_ID)) is True


def test_a_certificate_from_another_ca_is_made_again(setup_config, tmp_path, monkeypatch):
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    # Like a Tailscale certificate: valid, the right name, but not our CA.
    other = certs.issue_server_certificate(
        tmp_path / "other", ["pc.example.com", pc_name(PC_ID)], []
    )
    setup_config.set("tls.certificate", other["cert_path"])
    setup_config.set("tls.private_key", other["key_path"])
    setup_config.set("tls.ca_certificate", "")
    setup_config.save()
    check = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config, mode="check"))
    assert check.status == "FAIL" and "certificate authority" in check.detail
    step = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config))
    assert step.detail.startswith("created"), step.detail
    config = _reload(_setup_ctx(tmp_path, setup_config))
    assert local_ca_fingerprint(config.tls_certificate, config.tls_ca_certificate)


def test_setup_never_asks_tailscale_for_a_certificate(setup_config, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agent.tailscale.tailscale_status",
        lambda: {"connected": True, "dns_name": "pc.tail1.ts.net", "addresses": ["100.64.0.9"]},
    )

    def no(*_a, **_k):
        raise AssertionError("asked Tailscale for a certificate")

    monkeypatch.setattr(certs, "request_tailscale_certificate", no)
    step = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config))
    assert step.status == "OK", step.detail
    assert _reload(_setup_ctx(tmp_path, setup_config)).tls_hostname == "pc.tail1.ts.net"


def test_check_mode_never_makes_a_pc_id(setup_config, tmp_path, monkeypatch):
    monkeypatch.delenv("MCSC_RELAY_PC_ID", raising=False)
    step = setup_tool.step_certificate(_setup_ctx(tmp_path, setup_config, mode="check"))
    assert step.status == "FAIL"
    assert not (tmp_path / ".env").exists()


# ---------------------------------------------------------------- C4 listener
def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _close(sockets):
    for s in sockets:
        s.close()


def test_the_home_address_also_listens():
    # 127.0.0.3 stands in for the home address: bindable, but not 127.0.0.1.
    port = _free_port()
    sockets = listen_sockets("127.0.0.1", port, address_ready=True, home="127.0.0.3")
    try:
        assert sorted(s.getsockname() for s in sockets) == [
            ("127.0.0.1", port),
            ("127.0.0.3", port),
        ]
    finally:
        _close(sockets)


def test_a_home_address_that_cant_be_used_is_skipped():
    port = _free_port()
    sockets = listen_sockets("127.0.0.1", port, address_ready=True, home="203.0.113.77")
    try:
        assert [s.getsockname() for s in sockets] == [("127.0.0.1", port)]
    finally:
        _close(sockets)


def test_every_interface_gets_no_extra_home_socket():
    port = _free_port()
    sockets = listen_sockets("0.0.0.0", port, address_ready=True, home="127.0.0.3")
    try:
        assert [s.getsockname() for s in sockets] == [("0.0.0.0", port)]
    finally:
        _close(sockets)


def test_the_agent_listens_at_home_only_with_https():
    text = Path("agent/main.py").read_text(encoding="utf-8")
    assert "home = pairing.home_address() if ssl_files else None" in text


# ---------------------------------------------------------------- C5 firewall
SCRIPT = Path(__file__).resolve().parent.parent / "installer" / "firewall.ps1"


def test_the_home_rule_is_private_networks_local_subnet_and_the_agent_port_only():
    text = SCRIPT.read_text(encoding="utf-8")
    block = text[text.index("-DisplayName $HomeName `") :]
    block = block[: block.index("Out-Null")]
    assert "-RemoteAddress LocalSubnet" in block
    assert "-Profile Private " in block + " "
    assert "-LocalPort $Port " in block and "$RedirectPort" not in block
    remove = text[text.index("if ($Remove)") : text.index("exit 0")]
    assert "$HomeName" in remove
    assert text.count("Remove-NetFirewallRule -DisplayName $HomeName") == 2


@pytest.fixture
def windows(monkeypatch, tmp_path, config):
    monkeypatch.setattr(setup_tool, "IS_WINDOWS", True)
    monkeypatch.setattr("installer.autostart.is_admin", lambda: True)
    ran = []
    monkeypatch.setattr(
        setup_tool, "_run_powershell", lambda args, timeout=60: (ran.append(args), (0, ""))[1]
    )
    ctx = _setup_ctx(tmp_path, config)
    return ctx, ran


def test_setup_keeps_the_rules_when_both_are_right(windows, monkeypatch):
    ctx, ran = windows
    monkeypatch.setattr(setup_tool, "firewall_rule_scope", lambda: "100.64.0.0/255.192.0.0")
    monkeypatch.setattr(setup_tool, "home_rule_scope", lambda: "Private|LocalSubnet")
    step = setup_tool.step_firewall(ctx)
    assert step.status == "OK" and "kept" in step.detail
    assert ran == []


@pytest.mark.parametrize("home", [None, "Any|LocalSubnet", "Private|Any"])
def test_setup_makes_the_rules_again_when_the_home_rule_is_missing_or_wide(
    windows, monkeypatch, home
):
    ctx, ran = windows
    monkeypatch.setattr(setup_tool, "firewall_rule_scope", lambda: "100.64.0.0/255.192.0.0")
    monkeypatch.setattr(setup_tool, "home_rule_scope", lambda: home)
    step = setup_tool.step_firewall(ctx)
    assert step.status == "OK" and "created" in step.detail
    assert any(str(SCRIPT.name) in " ".join(args) for args in ran)


def test_the_tailscale_rule_missing_is_said_when_the_home_rule_is_right(windows, monkeypatch):
    ctx, _ = windows
    ctx.mode = "check"
    monkeypatch.setattr(setup_tool, "firewall_rule_scope", lambda: None)
    monkeypatch.setattr(setup_tool, "home_rule_scope", lambda: "Private|LocalSubnet")
    step = setup_tool.step_firewall(ctx)
    assert step.status == "FAIL" and step.detail == "no rule for the agent port"


# ---------------------------------------------------------------- make_certs
def test_make_certs_uses_the_local_ca_once_the_pc_has_an_id(config, monkeypatch, capsys):
    from installer import make_certs

    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    monkeypatch.setattr(make_certs, "tailscale_status", lambda: {"cli_found": False})
    monkeypatch.setattr("agent.tailscale.tailscale_binary", lambda: "tailscale")
    asked = []
    monkeypatch.setattr(
        certs, "request_tailscale_certificate", lambda *a, **k: asked.append(a) or {}
    )
    assert make_certs.main(["--config", str(config.source), "--renew"]) == 0
    assert asked == []
    out = capsys.readouterr().out
    assert "Strategy: local certificate authority" in out and pc_name(PC_ID) in out


def test_the_link_offers_only_the_home_address_the_agent_listens_on(monkeypatch):
    monkeypatch.setattr("agent.wake.home_address", lambda: HOME)
    monkeypatch.setattr(pairing, "_listening", [])
    assert pairing.home_address() == HOME, "other programs look it up"
    pairing.listening_on_home(None)
    assert pairing.home_address() is None, "the agent couldn't listen there"
    pairing.listening_on_home("192.168.1.30")
    assert pairing.home_address() == "192.168.1.30"


def test_relay_off_drops_the_meeting_point_from_the_link(https, monkeypatch):
    monkeypatch.setattr(type(https), "tls_hostname", property(lambda self: "pc.example.com"))
    monkeypatch.setenv("MCSC_RELAY_PC_ID", PC_ID)
    monkeypatch.setenv("MCSC_RELAY_SECRET", "s" * 43)
    https.set("network.meeting_point", "https://meet.example.workers.dev")
    https.set("network.relay", False)
    assert "mp" not in _params(pairing.pairing_code(https))
