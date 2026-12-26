"""Connecting to someone else's PC (a moderator's PC has no agent of its own).

The moderator pastes the link the owner gave them: the pairing link, or an
invite, which is the same link plus a one-time invite. A link with the
meeting point reaches the PC from anywhere, so nothing else is needed. Only
an older link that points at a Tailscale address needs Tailscale on this PC
too: then the window installs it (Tailscale's own signed setup, after a
click) and signs it in first, and the owner's Tailscale share link (it opens
in the browser to be accepted) goes in the same box. The link holds the PC's address, port and certificate fingerprint, never a
password, and the app checks the certificate before it sends anything
(AgentClient.reach). A newer link also holds the PC's id, its own CA, its
home Wi-Fi address and the meeting point, so the app can reach the PC from
anywhere (desktop/agent.py link_extras).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from . import theme
from .agent import AgentClient, AgentError, link_extras
from .pc import WindowsPC
from .ui import label, push
from .window import Task
from .words import text

SHARE_HOST = "login.tailscale.com"
POLL_MS = 3000  # asks Tailscale while the person signs in
TAILSCALE_RANGE = ipaddress.ip_network("100.64.0.0/10")


def read_link(link: str) -> dict[str, Any]:
    """The parts of a pairing or invite link, or AgentError in plain words."""
    parsed = urlparse(link.strip())
    query = parse_qs(parsed.query)
    fingerprint = (query.get("fp") or [""])[0].lower()
    try:
        port = parsed.port
    except ValueError:
        port = None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not port
        or query.get("pair") != ["1"]
        or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
    ):
        raise AgentError(text("desktop.connect.not_a_link"))
    try:
        extras = link_extras(query)
    except ValueError:
        raise AgentError(text("desktop.connect.not_a_link")) from None
    return {
        "host": parsed.hostname,
        "port": port,
        "fingerprint": fingerprint,
        "invite": (query.get("invite") or [""])[0] or None,
        "user": (query.get("user") or [""])[0] or None,
        "extras": extras,
        # What's kept to connect next time: the link without the invite.
        "pc_link": parsed._replace(
            query=urlencode(
                {"pair": 1, "fp": fingerprint, "api": (query.get("api") or [""])[0], **extras}
            )
        ).geturl(),
    }


def is_share_link(link: str) -> bool:
    """A Tailscale share link (https://login.tailscale.com/...)."""
    parsed = urlparse(link.strip())
    return parsed.scheme == "https" and parsed.hostname == SHARE_HOST


def needs_tailscale(found: dict[str, Any]) -> bool:
    """A link without the meeting point that points at a Tailscale address."""
    if "mp" in found["extras"]:
        return False
    host = found["host"].lower()
    try:
        return ipaddress.ip_address(host) in TAILSCALE_RANGE
    except ValueError:
        return host.endswith(".ts.net")


def agent_for(found: dict[str, Any], token: str | None = None) -> AgentClient:
    return AgentClient.connect(
        found["host"],
        found["port"],
        found["fingerprint"],
        extras=found["extras"],
        token=token,
        invite=found.get("invite"),
    )


class ConnectWindow(QWidget):
    """Paste a link; with an invite, choose a password too. ``connected`` is
    called with the agent once the PC answered with the right certificate."""

    def __init__(self, pc: WindowsPC, connected: Callable[[AgentClient], None]) -> None:
        super().__init__()
        self.pc, self.connected = pc, connected
        self.agent: AgentClient | None = None
        self.found: dict[str, Any] = {}
        self.pending: dict[str, Any] | None = None  # a link waiting for Tailscale
        self.tailscale_checked = False
        self._tasks: set[Task] = set()
        self.setWindowTitle(text("app.name"))
        self.setObjectName("desk")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        theme.load_fonts()
        dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self.setStyleSheet(theme.style_sheet(theme.tokens(dark, None), pc.text_scale()))
        self.resize(720, 520)
        sheet = QFrame()
        sheet.setObjectName("sheet")
        sheet.setFixedWidth(460)
        form = QVBoxLayout(sheet)
        form.setContentsMargins(28, 24, 28, 24)
        form.setSpacing(10)
        self.heading = label(text("desktop.connect.title"))
        self.heading.setObjectName("title")
        self.words = label(text("desktop.connect.words"))
        self.link = QLineEdit()
        self.link.setObjectName("link")
        self.link.setPlaceholderText(text("desktop.connect.link"))
        self.link.setAccessibleName(text("desktop.connect.link"))
        self.link.returnPressed.connect(self.go)
        self.username = QLineEdit()
        self.username.setObjectName("username")
        self.username.setReadOnly(True)
        self.username.setAccessibleName(text("login.username"))
        self.password = QLineEdit()
        self.password.setObjectName("password")
        self.again = QLineEdit()
        self.again.setObjectName("again")
        for field, words in (
            (self.password, "login.password"),
            (self.again, "desktop.connect.again"),
        ):
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(text(words))
            field.setAccessibleName(text(words))
        self.again.returnPressed.connect(self.go)
        self.problem = label(kind="problem")
        self.problem.hide()
        self.button = push(text("desktop.connect.connect"), "primary")
        self.action: Callable[[], None] = self.go
        self.button.clicked.connect(lambda: self.action())
        self.skip = push(text("desktop.tailscale.skip"))
        self.skip.clicked.connect(self.skip_tailscale)
        self.skip.hide()
        for widget in (
            self.heading,
            self.words,
            self.link,
            self.username,
            self.password,
            self.again,
            self.problem,
        ):
            form.addWidget(widget)
        buttons = QHBoxLayout()
        buttons.addWidget(self.button)
        buttons.addWidget(self.skip)
        buttons.addStretch()
        form.addLayout(buttons)
        for field in (self.username, self.password, self.again):
            field.hide()
        outer = QVBoxLayout(self)
        outer.addStretch()
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(sheet)
        row.addStretch()
        outer.addLayout(row)
        outer.addStretch()
        self.poll = QTimer(self)
        self.poll.setInterval(POLL_MS)
        self.poll.timeout.connect(self.check_tailscale)
        self.ask_for_link()

    # ---------------------------------------------- Tailscale, for older links
    def check_tailscale(self) -> None:
        self.run(self.pc.tailscale_state, self.tailscale_state, wait=False)

    def tailscale_state(self, state: dict) -> None:
        if self.pending is None:
            return  # a late answer after the window moved on (or after Skip)
        error = (state.get("error") or "").lower()
        if "in use by" in error or "another user" in error:
            # Someone else's Tailscale: never install, sign in or sign out over it.
            self.tailscale_checked = True
            self.pending = None
            self.ask_for_link()
            self.say(text("desktop.tailscale.other_user", why=state["error"]))
        elif state.get("connected"):
            self.tailscale_checked = True
            if self.poll.isActive():
                # Just set up: the owner's share must be accepted before the
                # PC shows up, so stop at the link box (the link stays in it).
                self.pending = None
                self.ask_for_link()
                self.words.setText(text("desktop.connect.tailscale_ready"))
            else:
                self.carry_on()
        elif not self.poll.isActive():
            # While signing in it moves on by itself.
            installed = state.get("cli_found")
            self.show_step(
                text("desktop.connect.tailscale_title"),
                text(
                    "desktop.tailscale.sign_in_words" if installed else "desktop.connect.tailscale"
                ),
                text("desktop.tailscale.sign_in" if installed else "desktop.tailscale.install"),
                self.sign_in if installed else self.install,
            )

    def show_step(self, heading: str, words: str, button: str, action: Callable[[], None]) -> None:
        self.heading.setText(heading)
        self.words.setText(words)
        self.button.setText(button)
        self.action = action
        self.link.hide()
        self.skip.show()

    def install(self) -> None:
        self.words.setText(text("desktop.tailscale.downloading"))
        self.run(self.pc.install_tailscale, lambda _r: self.sign_in())

    def sign_in(self) -> None:
        self.words.setText(text("desktop.tailscale.opening"))
        self.run(self.pc.tailscale_up, self.signing_in)

    def signing_in(self, page: str | None) -> None:
        if page:
            self.pc.open_link(page)
            self.show_step(
                text("desktop.connect.tailscale_title"),
                text("desktop.tailscale.waiting"),
                text("desktop.tailscale.open_again"),
                lambda: self.pc.open_link(page),
            )
        self.poll.start()
        self.check_tailscale()

    def skip_tailscale(self) -> None:
        self.say("")
        self.tailscale_checked = True
        self.carry_on()

    def carry_on(self) -> None:
        """Back to the link box, and on to the link that waited for Tailscale."""
        found, self.pending = self.pending, None
        self.ask_for_link()
        if found is not None:
            self.reach(found)

    def ask_for_link(self) -> None:
        self.poll.stop()
        self.heading.setText(text("desktop.connect.title"))
        self.words.setText(text("desktop.connect.words"))
        self.button.setText(text("desktop.connect.connect"))
        self.action = self.go
        self.skip.hide()
        self.link.show()
        self.link.setFocus()

    def say(self, problem: str) -> None:
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))

    def run(self, work: Callable[[], Any], done: Callable[[Any], None], wait: bool = True) -> None:
        """``wait``: the button waits for it (False: checking Tailscale)."""
        self.button.setEnabled(not wait)
        task = Task(work)
        self._tasks.add(task)

        def finish() -> None:
            self._tasks.discard(task)
            if wait:
                self.button.setEnabled(True)

        def on_done(result: Any) -> None:
            finish()
            done(result)

        def on_failed(exc: AgentError) -> None:
            finish()
            self.say(str(exc))

        task.signals.done.connect(on_done)
        task.signals.failed.connect(on_failed)
        QThreadPool.globalInstance().start(task)

    def go(self) -> None:
        self.say("")
        if self.agent is not None and self.found.get("invite"):
            self.join()
            return
        if is_share_link(self.link.text()):
            # The owner's Tailscale share: accepted in the browser, then the
            # pairing link or invite goes in the same box.
            self.pc.open_link(self.link.text().strip())
            self.link.clear()
            self.words.setText(text("desktop.connect.share_opened"))
            return
        try:
            found = read_link(self.link.text())
        except AgentError as exc:
            self.say(str(exc))
            return
        if needs_tailscale(found) and not self.tailscale_checked:
            self.pending = found
            self.words.setText(text("desktop.connect.checking"))
            self.check_tailscale()
            return
        self.reach(found)

    def reach(self, found: dict[str, Any]) -> None:
        def work() -> AgentClient:
            agent = agent_for(found)
            agent.health()  # reaches it and checks the certificate first
            if found["invite"]:
                found["user"] = agent.check_invite(found["invite"])["username"]
            return agent

        def reached(agent: AgentClient) -> None:
            self.found = found
            if found["invite"]:
                self.agent = agent
                self.choose_password()
            else:
                self.done(agent)

        self.run(work, reached)

    def choose_password(self) -> None:
        self.heading.setText(text("desktop.connect.join_title"))
        self.words.setText(text("desktop.connect.join_words", pc=self.found["host"]))
        self.link.hide()
        self.username.setText(self.found["user"] or "")
        for field in (self.username, self.password, self.again):
            field.show()
        self.button.setText(text("desktop.connect.join"))
        self.password.setFocus()

    def join(self) -> None:
        if self.password.text() != self.again.text():
            self.say(text("desktop.connect.no_match"))
            return
        agent, invite, password = self.agent, self.found["invite"], self.password.text()
        assert agent is not None
        device = self.pc.device_name()

        def work() -> AgentClient:
            agent.accept_invite(invite, password, device)
            return agent

        def joined(agent: AgentClient) -> None:
            assert agent.token is not None
            self.pc.save_sign_in(agent.place, agent.token)  # kept until signed out
            self.done(agent)

        self.run(work, joined)

    def done(self, agent: AgentClient) -> None:
        self.pc.set_setting("pc_link", self.found["pc_link"])
        self.close()
        self.connected(agent)
