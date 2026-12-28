"""Sign in with Microsoft, so Diagnose server can join with the owner's own
account: online-mode Java servers need a Java account, Bedrock servers and
Bedrock players through Geyser an Xbox account. One sign-in covers both.

It is a device code, like signing in on a game console: the desktop app shows
a short code and the owner types it on Microsoft's page. The test player
(bot/join.js, with the prismarine-auth library) talks to Microsoft. What it
gets back, the tokens that let it log in again without a new code, is kept
only on this PC, encrypted for the agent's Windows account (DPAPI,
``microsoft.bin``), and handed to the test player on stdin for each join. It
is never sent to Firebase, Discord or the phones, and no API answer holds it.
Sign out deletes it. Owner only (``microsoft.account``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import joinbot
from .codesignin import SIGN_IN_TIME, CodeSignIn
from .security.records import read_secrets, write_secrets

log = logging.getLogger("msc.microsoft")

KEY_FILE = "microsoft.bin"


class Microsoft(CodeSignIn):
    code_wait = 30.0  # how long Microsoft may take to hand out a code
    no_answer = "Microsoft didn't answer. Check this PC's internet and try again."
    problems = (joinbot.BotError,)

    def __init__(self, data_dir: Path) -> None:
        super().__init__()
        self.path = Path(data_dir) / KEY_FILE

    def account(self) -> dict[str, Any] | None:
        """The saved sign-in, to hand to the test player, or None."""
        saved = read_secrets(self.path)
        try:
            cache = json.loads(saved["cache"])
        except (KeyError, ValueError):
            return None
        return cache if isinstance(cache, dict) else None

    def names(self) -> dict[str, str | None]:
        """The Java name and Xbox gamertag the sign-in has (either can be
        missing: an account may own only one of the two games)."""
        saved = read_secrets(self.path)
        return {"java": saved.get("java") or None, "gamertag": saved.get("gamertag") or None}

    def keep(self, cache: dict[str, Any]) -> None:
        """A join renewed the sign-in. Not saved again after Sign out."""
        saved = read_secrets(self.path)
        if saved.get("cache"):
            write_secrets(self.path, {**saved, "cache": json.dumps(cache)})

    def status(self) -> dict[str, Any]:
        names = self.names() if self.account() is not None else {"java": None, "gamertag": None}
        pending = self.pending or {}
        return {
            "signed_in": self.account() is not None,
            "java_name": names["java"],
            "gamertag": names["gamertag"],
            "code": pending.get("code"),
            "url": pending.get("url"),
            "error": pending.get("error"),
        }

    async def _wait_for_owner(self, answered: Callable[[], None]) -> None:
        """The test player asks Microsoft for the code, waits for the owner,
        and the sign-in is saved when they're done."""
        cache: dict[str, Any] = {}

        def line(found: dict[str, Any]) -> None:
            nonlocal cache
            if isinstance(found.get("cache"), dict):
                cache = found["cache"]
            elif found.get("code"):
                self.pending = {"code": str(found["code"]), "url": str(found.get("url") or "")}
                answered()
            elif found.get("signed_in") is True and cache:
                write_secrets(
                    self.path,
                    {
                        "cache": json.dumps(cache),
                        "java": str(found.get("java") or ""),
                        "gamertag": str(found.get("gamertag") or ""),
                    },
                )
                self.pending = None
                answered()
            elif "signed_in" in found:
                self.pending = {"error": _why(str(found.get("error") or ""))}
                answered()

        await joinbot.run({"do": "signin"}, line, SIGN_IN_TIME)

    def sign_out(self) -> None:
        self.cancel()
        self.path.unlink(missing_ok=True)


def _why(error: str) -> str:
    if "fetch failed" in error:
        return "Couldn't reach Microsoft from this PC. Check its internet and try again."
    return f"Microsoft said no: {error}" if error else "The sign-in didn't finish. Try again."
