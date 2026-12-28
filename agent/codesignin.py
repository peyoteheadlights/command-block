"""Signing in with a code the owner types on a web page (Microsoft's device
code). agent/microsoft.py and agent/headlessmc.py each say how theirs runs."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

SIGN_IN_TIME = 15 * 60.0  # a code is good for 15 minutes


class CodeSignIn:
    code_wait: float  # how long the code may take to arrive
    no_answer: str  # what the owner reads when it doesn't
    problems: tuple[type[Exception], ...]  # errors written for people

    def __init__(self) -> None:
        # The sign-in being typed in: {"code", "url"} or {"error"}.
        self.pending: dict[str, Any] | None = None
        self._task: asyncio.Task | None = None

    def status(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _wait_for_owner(self, answered: Callable[[], None]) -> None:
        """Do the sign-in. Sets ``pending`` to the code, then to None once the
        owner typed it in, or to an error, and calls ``answered`` each time."""
        raise NotImplementedError

    async def sign_in(self) -> dict[str, Any]:
        """Start a sign-in and answer once there is a code to type in (or it
        failed). It keeps waiting for the owner in the background."""
        if self._task and not self._task.done() and (self.pending or {}).get("code"):
            return self.status()  # the code on screen is still good
        self.cancel()
        self.pending = {}
        got_code = asyncio.Event()

        async def go() -> None:
            try:
                await asyncio.wait_for(self._wait_for_owner(got_code.set), SIGN_IN_TIME)
            except TimeoutError:
                self.pending = {"error": "The code ran out before it was typed in. Try again."}
            except self.problems as exc:
                self.pending = {"error": str(exc)}
            if self.pending == {} or (self.pending or {}).get("code"):
                self.pending = {"error": "The sign-in stopped before it finished. Try again."}
            got_code.set()

        self._task = asyncio.create_task(go())
        try:
            await asyncio.wait_for(got_code.wait(), self.code_wait)
        except TimeoutError:
            self.cancel()
            self.pending = {"error": self.no_answer}
        return self.status()

    def cancel(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        self.pending = None
