"""Windows Firewall: let one game port in, for Diagnose server.

Only "Let port N through Windows Firewall", a risky change the owner picked
in a Diagnose run (house rule 2, its seventh exception). Adding or removing
the rule needs Administrator rights, so Windows asks first (the UAC prompt);
No there means the change wasn't made. Checking whether the rule is there
doesn't need them.

netsh.exe from System32 by its full path, with a fixed argument list and no
shell. The rule's name is made here from the server's id, the protocol and
the port, so nothing typed by anyone reaches netsh.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .winproc import NO_WINDOW, run_elevated

IS_WINDOWS = os.name == "nt"
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ELEVATED_WAIT_MS = 120_000  # the UAC prompt waits for the owner


class FirewallError(Exception):
    pass


def netsh() -> str:
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "netsh.exe")


def rule_name(server_id: str, protocol: str, port: int) -> str:
    if not SAFE_ID.match(server_id) or protocol not in ("tcp", "udp") or not 0 < port < 65536:
        raise FirewallError("That isn't a rule Command Block makes.")
    return f"CommandBlock-{server_id}-{protocol.upper()}-{port}"


def has_rule(name: str) -> bool:
    """True when a rule with this name is there already."""
    if not IS_WINDOWS:
        return False
    try:
        found = subprocess.run(
            [netsh(), "advfirewall", "firewall", "show", "rule", f"name={name}"],
            capture_output=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return found.returncode == 0


def add(name: str, protocol: str, port: int) -> None:
    _elevated(
        [
            "advfirewall",
            "firewall",
            "add",
            "rule",
            f"name={name}",
            "dir=in",
            "action=allow",
            f"protocol={protocol.upper()}",
            f"localport={int(port)}",
        ]
    )


def remove(name: str) -> None:
    _elevated(["advfirewall", "firewall", "delete", "rule", f"name={name}"])


def _elevated(arguments: list[str]) -> None:
    """Run netsh as Administrator (Windows asks) and wait for it."""
    if not IS_WINDOWS:
        raise FirewallError("The Windows Firewall is only on Windows.")
    code = run_elevated(netsh(), arguments, ELEVATED_WAIT_MS)
    if code is None:
        raise FirewallError("Windows didn't let it change the firewall (No at the prompt?).")
    if code != 0:
        raise FirewallError(f"netsh couldn't change the firewall (code {code}).")
