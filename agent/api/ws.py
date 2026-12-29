"""The /ws live stream.

Authentication happens in the **first message**, not the query string, so the
token never lands in a proxy log or browser history:

    client -> {"type": "auth", "token": "..."}
    server -> {"type": "ready", ...}

The auth message may name the server the page is showing ("server_id");
the ready message then carries that server's status and console. Every
event carries the ``server_id`` it is about (null for the agent itself), and
the page filters to the server it shows: one connection serves every server.
Each connection owns a bounded queue; if a phone on a bad connection cannot
keep up, its oldest events are dropped rather than the agent stalling.

Client messages are actions with a declared permission (WS_ACTIONS in
agent/security/permissions.py); anything else is ignored.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..core import AgentCore, ServerContext
from ..events import OWNER_ONLY_EVENTS, Event
from ..security.auth import AuthError, Principal
from ..security.permissions import (
    CONSOLE_READ,
    WS_ACTIONS,
    can_see_server,
    check,
    may_get_alert,
    on_server,
)

log = logging.getLogger("msc.ws")

# Event types only the page showing that server needs.
PAGE_ONLY = frozenset({"console", "metrics", "chat"})
CONSOLE_EVENTS = frozenset({"console", "chat"})

ws_router = APIRouter()

AUTH_TIMEOUT = 10.0
HEARTBEAT = 25.0
QUEUE_SIZE = 400

NO_SERVERS = "Your account can't use any server."


async def _send(ws: WebSocket, payload: dict[str, Any]) -> None:
    await ws.send_text(json.dumps(payload, default=str))


async def _refuse(ws: WebSocket, message: str) -> None:
    await _send(ws, {"type": "error", "message": message})
    await ws.close(code=1008)


async def _sign_in(
    ws: WebSocket, core: AgentCore, client_ip: str
) -> tuple[dict[str, Any], Principal] | None:
    """The first message and who sent it; None when the socket was refused
    or is gone."""
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=AUTH_TIMEOUT)
        message = json.loads(raw)
        if message.get("type") != "auth" or not message.get("token"):
            raise AuthError("Sign in before sending anything else.")
        return message, core.auth.authenticate(str(message["token"]), source_ip=client_ip)
    except (TimeoutError, json.JSONDecodeError, KeyError, TypeError):
        await _refuse(ws, "Authentication failed")
    except AuthError as exc:
        await _refuse(ws, exc.message)
    except WebSocketDisconnect:
        pass
    return None


class Connection:
    """One signed-in page: what it may hear, and the three loops it runs."""

    def __init__(
        self, ws: WebSocket, core: AgentCore, token: str, client_ip: str, principal: Principal
    ) -> None:
        self.ws = ws
        self.core = core
        self.token = token
        self.client_ip = client_ip
        # Who is signed in, read again at every heartbeat: the owner can change
        # which servers a helper may use while their page is open.
        self.principal = principal
        # The server this page shows. Console lines and metrics samples of the
        # other servers are not sent at all: a phone that falls behind drops its
        # oldest messages, and those must never push out another server's crash.
        self.watching = ""

    def visible_servers(self) -> list[ServerContext]:
        return [
            ctx
            for ctx in self.core.servers.values()
            if can_see_server(self.principal, ctx.server_id)
        ]

    def server_for(self, message: dict[str, Any]) -> ServerContext | None:
        """The server a message is about; the first one this account may see
        if it names none (or names one it may not see)."""
        ctx = self.core.servers.get(str(message.get("server_id") or ""))
        if ctx is not None and can_see_server(self.principal, ctx.server_id):
            return ctx
        allowed = self.visible_servers()
        return allowed[0] if allowed else None

    def accept(self, event: Event) -> bool:
        """Whether this page gets an event."""
        if event.server_id is not None and not can_see_server(self.principal, event.server_id):
            return False  # a helper limited to other servers hears nothing of this one
        if event.type in OWNER_ONLY_EVENTS and not self.principal.is_owner:
            return False
        if event.type == "alert" and not self._accept_alert(event):
            return False
        if event.type in CONSOLE_EVENTS and event.server_id is not None:
            # The console and chat need more than seeing the server.
            if CONSOLE_READ not in on_server(self.principal, event.server_id):
                return False
        if event.type in PAGE_ONLY and event.server_id is not None:
            return event.server_id == self.watching
        return True

    def _accept_alert(self, event: Event) -> bool:
        if event.server_id is None and not self.principal.is_owner:
            return False  # alerts about the PC itself are the owner's, as in /api/alerts
        kind = (event.data or {}).get("event")
        if not may_get_alert(self.principal, kind, event.server_id):
            return False  # this alert needs a permission they don't have there
        # The device may have chosen not to get these.
        return self.core.notifier.device_wants(self.principal.token_hash, str(kind))

    async def send_ready(self, selected: ServerContext, visible: list[ServerContext]) -> None:
        await _send(
            self.ws,
            {
                "type": "ready",
                "user": self.principal.user,
                "server_id": selected.server_id,
                "servers": [ctx.summary() for ctx in visible],
                "status": selected.status(),
                "console": [line.to_dict() for line in selected.server.console.tail(200)]
                if CONSOLE_READ in on_server(self.principal, selected.server_id)
                else [],
                "ts": time.time(),
            },
        )

    async def pump(self, queue: asyncio.Queue[Event]) -> None:
        while True:
            event = await queue.get()
            # The event is nested, not spread: spreading it let the event's
            # own "type" ("console", "state", ...) overwrite "event", so the
            # client never recognised a single live update.
            await _send(self.ws, {"type": "event", "event": event.to_dict()})

    async def heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT)
            # A session signed out since (a password reset on the PC,
            # "sign out everywhere", a removed helper) ends here too.
            try:
                self.principal = self.core.auth.authenticate(self.token, source_ip=self.client_ip)
            except AuthError as exc:
                await _refuse(self.ws, exc.message)
                return
            if not self.visible_servers():
                await _refuse(self.ws, NO_SERVERS)
                return
            await _send(self.ws, {"type": "ping", "ts": time.time()})

    async def receive(self) -> None:
        # The socket is read-only for control purposes: the only client
        # messages acted on are a console tail request and a status
        # request. Actions go through the authenticated REST API, which
        # audits them.
        while True:
            raw = await self.ws.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("type") in WS_ACTIONS:
                await self._answer(message)

    async def _answer(self, message: dict[str, Any]) -> None:
        kind = message["type"]
        ctx = self.server_for(message)
        if ctx is None:
            return
        try:
            check(self.principal, WS_ACTIONS[kind], ctx.server_id)
        except AuthError as exc:
            # Not "error": that one means the session ended.
            await _send(self.ws, {"type": "denied", "action": kind, "message": exc.message})
            return
        # Asking for a named server's console or status means the page
        # now shows that server.
        if ctx.server_id == message.get("server_id"):
            self.watching = ctx.server_id
        if kind == "tail":
            count = min(int(message.get("lines", 100) or 100), 500)
            lines = [line.to_dict() for line in ctx.server.console.tail(count)]
            await _send(
                self.ws, {"type": "console_tail", "server_id": ctx.server_id, "lines": lines}
            )
        elif kind == "status":
            await _send(
                self.ws, {"type": "status", "server_id": ctx.server_id, "status": ctx.status()}
            )

    async def run(self, queue: asyncio.Queue[Event]) -> None:
        """The three loops, until one of them fails or all have ended."""
        loops = (self.pump(queue), self.heartbeat(), self.receive())
        tasks = [asyncio.create_task(loop) for loop in loops]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for task in done:
            error = task.exception()
            if error and not isinstance(error, WebSocketDisconnect):
                log.debug("websocket task ended: %s", error)


@ws_router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    core: AgentCore | None = getattr(ws.app.state, "core", None)
    if core is None:  # pragma: no cover
        await ws.close(code=1013)
        return

    # Same-origin check: a browser sends Origin on websocket handshakes, and
    # cross-site JS cannot forge it. This blocks a malicious page in another
    # tab from opening a socket to the agent.
    origin = ws.headers.get("origin")
    allowed = [str(o) for o in core.config.network.allowed_origins]
    if origin and allowed and origin not in allowed:
        await ws.close(code=1008)
        return

    await ws.accept()
    client_ip = ws.client.host if ws.client else "unknown"
    signed_in = await _sign_in(ws, core, client_ip)
    if signed_in is None:
        return
    message, principal = signed_in

    page = Connection(ws, core, str(message["token"]), client_ip, principal)
    visible = page.visible_servers()
    if not visible:
        await _refuse(ws, NO_SERVERS)
        return
    selected = page.server_for(message) or visible[0]
    page.watching = selected.server_id

    queue = core.bus.queue(maxsize=QUEUE_SIZE, accept=page.accept)
    core.db.audit("websocket_open", user=principal.user, source_ip=client_ip)
    try:
        await page.send_ready(selected, visible)
        await page.run(queue)
    except WebSocketDisconnect:
        pass
    except Exception:  # pragma: no cover
        log.exception("websocket error")
    finally:
        core.bus.release(queue)
        try:
            await ws.close()
        except Exception:
            log.debug("The page's socket was already closed", exc_info=True)
