"""The pairing code: how a phone finds this PC.

One small format, shown as a QR code on the installer's last screen and on
the "Open on your phone" card in App settings. It is an ordinary link, so a
phone's camera opens it in the browser, and the phone app
reads the same link to pair:

    https://<address>:<port>/?pair=1&fp=<certificate SHA-256>&api=<API version>
        &id=<PC id>&ca=<CA SHA-256>&home=<home address>&key=<pairing key>

* ``address``: the full name the agent's certificate is for, else the PC's
  Tailscale name or address, else its home network address. Never guessed:
  when none is known, there is no code and the reason says why.
* ``fp``: the SHA-256 fingerprint of the agent's certificate, 64 hex
  digits, so an app can pin it instead of switching certificate checks off.
  A new certificate means a new code for apps that pin it.
* ``api``: ``agent.API_VERSION``.
* ``id``: this PC's id at the meeting point (agent/meetingpoint.py), so an
  app can reach it from anywhere. Only when the PC has one.
* ``ca``: the SHA-256 of this PC's own certificate authority, only when it
  signed the certificate. Apps that read it pin the CA and check the name
  ``<id>.commandblock.invalid`` on the certificate, so a renewed
  certificate needs no new scan.
* ``home``: this PC's address on the home network, which apps try first
  when they are on the same Wi-Fi. Only when it isn't the address already.

* ``key``: a pairing key the agent makes up and keeps only in memory. It
  lets a new app in through the meeting point for 30 minutes after the code
  was shown, and is a different one after that. Only on the codes made to
  be shown (``open_key``).

Apps that don't know ``id``, ``ca``, ``home`` or ``key`` skip them, so
``pair`` stays 1. It never holds the password or a sign-in.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from . import API_VERSION, appinfo
from .config import ConfigError, meeting_point_url
from .files import write_file
from .meetingpoint import PC_ID, known_pc_id
from .security.tls import fingerprint, local_ca_fingerprint

log = logging.getLogger("msc.pairing")

PAIRING_FILE = "pairing.json"
HOME_NETWORKS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")  # home Wi-Fi addresses

PAIRING_KEY_SECONDS = 30 * 60
PAIRING_KEY = re.compile(r"[A-Za-z0-9_-]{43}")
_pairing: dict[str, Any] = {"key": "", "until": 0.0}

# The home address the running agent listens on; empty in other programs.
_listening: list[str | None] = []


def listening_on_home(address: str | None) -> None:
    """Called by the agent once its sockets are open, so the link only ever
    offers a home address that answers."""
    _listening[:] = [address]


def pairing_key() -> str:
    """The key in the code shown now. Showing a code again keeps it for
    another 30 minutes; once it has run out the next code gets a new one."""
    now = time.time()
    if _pairing["until"] <= now:
        _pairing["key"] = secrets.token_urlsafe(32)
    _pairing["until"] = now + PAIRING_KEY_SECONDS
    return _pairing["key"]


def open_pairing_key() -> str | None:
    """The pairing key apps are let in with right now, or None."""
    return _pairing["key"] if _pairing["until"] > time.time() else None


def certificate_fingerprint(config) -> str | None:
    """The agent certificate's SHA-256, as 64 lowercase hex digits."""
    cert = config.tls_certificate if config.tls_enabled else None
    if cert is None or not cert.is_file():
        return None
    value = fingerprint(cert)
    return value.replace(":", "").lower() if value else None


def home_address() -> str | None:
    """This PC's private IPv4 address on the home network, or None."""
    if _listening:
        return _listening[0]
    from .wake import home_address as route_address

    address = route_address()
    if address is None:
        return None
    ip = ipaddress.ip_address(address)
    # Only the ranges apps take (link_extras), so the link is never refused.
    return address if any(ip in ipaddress.ip_network(net) for net in HOME_NETWORKS) else None


def _full_name(hostname: str) -> bool:
    """A name a phone can look up: not a bare PC name like DESKTOP-1, not
    localhost, and not the .invalid name only the apps check."""
    lowered = hostname.lower().rstrip(".")
    return "." in lowered and not lowered.endswith((".invalid", ".localhost"))


def _address(config, home: str | None) -> tuple[str | None, str]:
    hostname = config.tls_hostname
    if hostname and _full_name(hostname):
        return hostname, "the certificate's name"
    try:
        from .tailscale import tailscale_status

        status = tailscale_status()
        if status.get("dns_name"):
            return str(status["dns_name"]).rstrip("."), "this PC's Tailscale name"
        ipv4 = [a for a in status.get("addresses") or [] if ":" not in str(a)]
        if ipv4:
            return str(ipv4[0]), "this PC's Tailscale address"
    except Exception:
        log.warning("Could not read this PC's Tailscale address", exc_info=True)
    if home:
        return home, "this PC's home network address"
    return None, ""


def link_extras(query: dict[str, list[str]]) -> dict[str, str]:
    """The pairing link's optional parts (a parsed query string): ``id``
    (the PC at the meeting point), ``ca`` (the SHA-256 of the PC's own CA),
    ``home`` (its home Wi-Fi address), ``mp`` (the meeting point) and
    ``key`` (a pairing key). ValueError when one is there but isn't right."""
    extras = {k: (query.get(k) or [""])[0] for k in ("id", "ca", "home", "mp", "key")}
    extras["ca"] = extras["ca"].lower()
    extras = {k: v for k, v in extras.items() if v}
    if "id" in extras and not PC_ID.fullmatch(extras["id"]):
        raise ValueError("id")
    if "ca" in extras and not re.fullmatch(r"[0-9a-f]{64}", extras["ca"]):
        raise ValueError("ca")
    if "key" in extras and not PAIRING_KEY.fullmatch(extras["key"]):
        raise ValueError("key")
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


def pairing_code(config, open_key: bool = False) -> dict[str, Any]:
    """The code, its parts and its QR squares, or why there isn't one.
    ``open_key``: it is going to be shown, so it carries the pairing key."""
    port = config.network.port
    fp = certificate_fingerprint(config)
    home = home_address()
    address, source = _address(config, home)
    pc_id = known_pc_id()
    ca = local_ca_fingerprint(config.tls_certificate, config.tls_ca_certificate) if fp else None
    home = home if home != address else None
    base: dict[str, Any] = {
        "ok": False,
        "address": address,
        "address_source": source or None,
        "port": port,
        "fingerprint": fp,
        "api_version": API_VERSION,
        "pc_id": pc_id,
        "ca_fingerprint": ca,
        "home_address": home,
        "url": None,
        "address_url": None,
        "qr": None,
        "reason": None,
    }
    if not config.tls_enabled:
        base["reason"] = "HTTPS is turned off, so a phone can't connect safely."
        return base
    if fp is None:
        base["reason"] = "The agent's certificate couldn't be read."
        return base
    if address is None:
        base["reason"] = (
            "This PC's address isn't known yet. Connect it to your home network or sign in "
            "to Tailscale on the PC, then open this again."
        )
        return base
    address_url = f"https://{address}:{port}/"
    params: dict[str, Any] = {"pair": 1, "fp": fp, "api": API_VERSION}
    params.update((k, v) for k, v in (("id", pc_id), ("ca", ca), ("home", home)) if v)
    if pc_id and ca and config.network.relay and config.network.meeting_point.strip():
        # Where an app finds this PC from anywhere; it needs the id and the CA to check it.
        params["mp"] = config.network.meeting_point.strip()
        if open_key:
            params["key"] = pairing_key()
    url = address_url + "?" + urlencode(params)
    base.update(ok=True, url=url, address_url=address_url, qr=qr_rows(url))
    return base


def pairing_file(config) -> Path:
    """Next to config.yaml: that folder never moves (the data folder can),
    and the person the agent runs as can read it."""
    return (config.source.parent if config.source else appinfo.settings_dir()) / PAIRING_FILE


def write_pairing_file(config) -> None:
    """Save the code (without the QR squares) so the desktop app on this PC
    finds the port and the certificate to check. Rewritten each time the
    agent starts, which is also when the port, the certificate or the
    address can change."""
    code = {k: v for k, v in pairing_code(config).items() if k != "qr"}
    code["tls"] = config.tls_enabled
    write_file(pairing_file(config), json.dumps(code, indent=2))


def invite_code(config, token: str, username: str) -> dict[str, Any]:
    """The pairing code with a moderator's invite added: the same link, so
    it finds the PC and checks its certificate the same way, plus the
    one-time ``invite`` and the ``user`` it is for. Only the phone app reads
    the invite; a browser shows "Open this with Command Block"."""
    code = pairing_code(config)
    if not code["ok"]:
        return code
    url = code["url"] + "&" + urlencode({"invite": token, "user": username})
    return {**code, "url": url, "qr": qr_rows(url)}


def qr_rows(text: str) -> list[str]:
    """The QR code as rows of 0 and 1 (1 is a dark square), with no quiet
    border. The apps draw it square by square, black on white, so
    phone cameras read it in dark mode too, and no picture markup from the
    server is ever put into the page."""
    import segno

    code = segno.make(text, error="m")
    return ["".join("1" if cell else "0" for cell in row) for row in code.matrix]
