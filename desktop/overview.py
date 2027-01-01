"""The Overview. Simple: Suggested actions, the setup checklist on a new
server, the owner's one Donate / No thanks card (agent/supportask.py), and
four cards (Server address, Last backup, Mods, Your world).
Technical: graphs, the console's last lines, details and mods.

Everything shown comes from the agent; a value it doesn't know is left out
or said to be unknown, never guessed.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from agent.ports import address

from .fixes import get_help, run_fix, sure
from .graphs import Graph
from .parts import Box, InfoDot
from .theme import SHARED
from .ui import Note, clock, content_page, label, push, refill
from .words import mode, text

if TYPE_CHECKING:
    from .window import MainWindow

NARROW = 680  # a Technical Overview narrower than this puts its graphs two by two
# The agent names pages its own way; these are the desktop's.
PAGE_FOR = {
    "overview": "Overview",
    "players": "Players and chat",
    "console": "Console",
    "backups": "Backups",
    "mods": "Mods",
    "schedules": "Schedules",
    "performance": "Performance",
    "settings": "Settings",
    "game-settings": "Settings",
    "app-settings": "PC settings",
    "tailscale": "Tailscale",  # the step, which Reconnect runs again
}
# The longer words behind a card's info dot, by a short name.
HINTS = {"address": "desktop.hint.address", "backup": "desktop.hint.backup"}


def card(
    title: str, hint: str | None = None, words: str = "", box: bool = True
) -> tuple[Box, QVBoxLayout]:
    """A raised box with a heading. ``hint`` puts an info dot next to the
    heading: a name from HINTS or the key of its words. ``words`` does the
    same with words that are already made. ``box=False`` leaves the box
    away (a list of rows that are boxes)."""
    frame = Box(raised=box)
    frame.setProperty("kind", "card")
    top = QHBoxLayout()
    heading = label(title, name="h2")
    heading.setWordWrap(False)  # a short title on one line, not squeezed by the dot
    top.addWidget(heading)
    if hint or words:
        top.addWidget(InfoDot(words or text(HINTS.get(hint or "", hint or ""))))
    top.addStretch()
    frame.column.addLayout(top)
    return frame, frame.column


def dot_of(frame: QFrame) -> InfoDot:
    """A card's info dot, to change its sentence later."""
    found = frame.findChild(InfoDot)
    assert found is not None
    return found


def title_of(frame: QFrame) -> QLabel:
    """A card's title, to change its words later."""
    found = frame.findChild(QLabel, "h2")
    assert found is not None
    return found


def line(words: QLabel, *buttons: QWidget) -> QHBoxLayout:
    """One row of a card: what it says on the left, its buttons on the right."""
    row = QHBoxLayout()
    row.addWidget(words, 1)
    for button in buttons:
        row.addWidget(button)
    return row


class AskCard(QWidget):
    """The owner's one Donate / No thanks card (agent/supportask.py), on the
    Overview in both modes. The agent decides when it shows."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window_ = window
        frame, layout = card(text("desktop.ask.title"))
        layout.addWidget(label(text("desktop.ask.text"), "sub"))
        answers = QHBoxLayout()
        for answer, words, kind in (
            ("donate", "desktop.ask.donate", "tonal"),
            ("no_thanks", "desktop.ask.no", "plain"),
        ):
            choice = push(text(words), kind)
            choice.clicked.connect(lambda _=False, a=answer: self.answer(a))
            answers.addWidget(choice)
        answers.addStretch()
        layout.addLayout(answers)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.hide()

    def answer(self, answer: str) -> None:
        window = self.window_
        window.ask_answered = True
        window.show_ask({"show": False})
        if answer == "donate":
            links = json.loads((SHARED / "links.json").read_text(encoding="utf-8"))
            window.pc.open_link(links["sponsors"])
        window.run(lambda: window.agent.answer_support_ask(answer), window.show_ask)


class ProtectionCard(QWidget):
    """How the server is set up, read by the agent from its own files
    (agent/protection.py), worst first, each problem with its one-click fix.
    On the Overview in both modes; Technical shows the extra read-outs."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window_ = window
        self.sid = ""
        frame, layout = card(text("protect.title"))
        self.rows = QVBoxLayout()
        layout.addLayout(self.rows)
        self.note = Note()
        layout.addWidget(self.note)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.hide()

    def load(self, sid: str) -> None:
        self.sid = sid
        here = self.window_.still_on(sid)
        self.window_.run(
            lambda: self.window_.agent.protection(sid), here(self.show_lines), self.gone
        )

    def gone(self, _exc: Exception | None = None) -> None:
        self.hide()

    def show_lines(self, data: dict) -> None:
        rows: list[QWidget] = []
        for line in data.get("lines") or []:
            if line.get("technical") and not mode["technical"]:
                continue
            values = line.get("values") or {}
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 4, 0, 4)
            strong = line["level"] in ("worst", "problem")
            h.addWidget(label(text(line["words"], **values), "step" if strong else "sub"), 1)
            if line.get("fix"):
                fix = push(text(f"protect.fix.{line['fix']}", **values))
                fix.clicked.connect(lambda _=False, f=line["fix"], v=values: self.fix(f, v))
                h.addWidget(fix)
            for addon in line.get("addons") or []:
                add = push(text("desktop.protect.add", name=addon["name"]))
                if addon.get("small"):
                    add.setToolTip(text("desktop.protect.small", name=addon["name"]))
                add.clicked.connect(lambda _=False, a=addon: self.add(a))
                h.addWidget(add)
            if line["id"].startswith("anticheat_"):
                pick = push(text("desktop.protect.pick_anticheat"))
                pick.clicked.connect(lambda: self.window_.open_page("Mods"))
                h.addWidget(pick)
            if line.get("link"):
                go = push(text("desktop.protect.open_link"), "plain")
                go.clicked.connect(lambda _=False, u=line["link"]: self.window_.pc.open_link(u))
                h.addWidget(go)
            rows.append(row)
        refill(self.rows, rows)
        self.setVisible(bool(rows))

    def fix(self, fix: str, values: dict) -> None:
        window, sid = self.window_, self.sid
        if fix == "stop_and_close" and not window.confirm(
            text("protect.title"),
            text("desktop.protect.sure_stop"),
            text("protect.fix.stop_and_close"),
        ):
            return
        port = values.get("suggested") if fix == "change_port" else None

        def done(result: dict) -> None:
            if fix == "stop_and_close":
                if result.get("router"):
                    words = text("desktop.protect.stopped")
                elif result.get("router") is False:
                    words = text("desktop.protect.port_still_open")
                else:
                    words = text("desktop.protect.no_port")
            elif fix == "change_port":
                words = text("desktop.protect.port_changed", port=port)
            else:
                words = text("desktop.protect.done")
            undo = (lambda: window.move_change("undo")) if result.get("undo") else None
            self.note.say(words, undo)
            self.load(sid)

        window.run(
            lambda: window.agent.protection_fix(sid, fix, port),
            done,
            lambda exc: self.note.say(str(exc)),
        )

    def add(self, addon: dict) -> None:
        """The add-on's normal install, with its version check and Undo."""
        self.window_.install_addon(addon["project"])


class EvenGrid(QGridLayout):
    """Two equal columns: with an odd width left over, one column would get
    the spare pixel, so leave that pixel empty on the right instead."""

    def setGeometry(self, rect: QRect) -> None:
        if (rect.width() - self.horizontalSpacing()) % 2:
            rect = rect.adjusted(0, 0, -1, 0)
        super().setGeometry(rect)


class SimpleOverview(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window_ = window
        self.row: dict = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)

        self.suggestions, layout = card(text("overview.recommendations"))
        self.suggestion_rows = QVBoxLayout()
        layout.addLayout(self.suggestion_rows)
        self.fixed = Note()  # what a fix button did
        layout.addWidget(self.fixed)
        column.addWidget(self.suggestions)

        self.checklist, layout = card(text("start.title"))
        self.progress = label(kind="sub")
        layout.addWidget(self.progress)
        self.checklist_rows = QVBoxLayout()
        layout.addLayout(self.checklist_rows)
        hide = push(text("start.hide"), "plain")
        hide.clicked.connect(self.hide_checklist)
        layout.addWidget(hide, 0, Qt.AlignmentFlag.AlignRight)
        self.checklist.hide()
        column.addWidget(self.checklist)

        self.ask = AskCard(window)
        column.addWidget(self.ask)
        self.protection = ProtectionCard(window)
        column.addWidget(self.protection)

        self.grid = grid = EvenGrid()
        grid.setSpacing(12)
        address, layout = card(text("desktop.card.address"), "address")
        self.address = label(name="h2")
        self.address.setProperty("kind", "address")
        self.address.setWordWrap(False)
        self.address_note = label(kind="sub")  # only when there is no address to show
        copy = push(text("join.copy"), "tonal")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.address.text()))
        self.copy = copy
        layout.addLayout(line(self.address, copy))
        layout.addWidget(self.address_note)
        layout.addStretch()

        backup, layout = card(text("overview.last_backup"), "backup")
        self.backup = label()
        self.backup_note = label(kind="sub")
        self.back_up = push(text("action.back_up_now"))
        self.back_up.clicked.connect(self.make_backup)
        see = push(text("desktop.backups.see"), "plain")
        see.clicked.connect(lambda: window.open_page("Backups"))
        layout.addLayout(line(self.backup, self.back_up, see))
        layout.addWidget(self.backup_note)
        layout.addStretch()

        mods, layout = card(text("page.mods"))
        self.mods_card = mods  # hidden for a type that takes no add-ons (Vanilla)
        self.mods_title = mods.findChild(QLabel, "h2")
        self.mods = label()
        open_mods = push(text("desktop.card.open_mods"))
        open_mods.clicked.connect(lambda: window.open_page("Mods"))
        layout.addLayout(line(self.mods, open_mods))
        layout.addStretch()

        world, layout = card(text("desktop.card.world"), "world.lead")
        restore = push(text("page.world"))
        restore.clicked.connect(lambda: window.open_page("Backups"))
        layout.addLayout(line(label(text("desktop.card.world_body")), restore))
        layout.addStretch()

        self.cards = [address, backup, mods, world]
        for i, frame in enumerate(self.cards):
            grid.addWidget(frame, i // 2, i % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        column.addStretch()

    def place_cards(self) -> None:
        """The cards two to a row; with one hidden (Vanilla has no Mods card)
        the last one takes the whole row, so there's no gap."""
        shown = [c for c in self.cards if not c.isHidden()]
        for frame in self.cards:
            self.grid.removeWidget(frame)
        for i, frame in enumerate(shown):
            last_alone = i == len(shown) - 1 and i % 2 == 0
            self.grid.addWidget(frame, i // 2, i % 2, 1, 2 if last_alone else 1)

    def even_cards(self) -> None:
        """All four cards as wide as the widest needs and as tall as the
        tallest, so a narrow window doesn't give one column more room."""
        shown = [c for c in self.cards if not c.isHidden()]
        widest = max(c.minimumSizeHint().width() for c in shown)
        tallest = max(max(c.sizeHint().height(), c.heightForWidth(c.width())) for c in shown)
        for frame in self.cards:
            frame.setMinimumWidth(widest)
            frame.setMinimumHeight(tallest)

    def resizeEvent(self, event) -> None:
        self.even_cards()
        super().resizeEvent(event)

    # ------------------------------------------------------------ filled from the agent
    def show_suggestions(self, data: dict) -> None:
        found = data.get("recommendations") or []
        rows: list[QWidget] = []
        for rec in found:
            line = QWidget()
            h = QHBoxLayout(line)
            h.setContentsMargins(0, 4, 0, 4)
            title = label(rec["title"], "step")
            # As wide as its words, and it wraps before the page scrolls sideways.
            title.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            h.addWidget(title)
            if rec.get("reason"):
                h.addWidget(InfoDot(rec["reason"]))
            h.addStretch(1)
            details = rec.get("details") or {}
            if rec["id"] == "crash":
                level = label(
                    text("desktop.fix.sure", level=sure(details.get("confidence"))), "sub"
                )
                level.setWordWrap(False)
                h.addWidget(level)
            action = rec.get("action") or {}
            help_only = rec["id"] == "crash" and not details.get("fix")
            if action.get("label") and not (help_only and self.window_.role not in (None, "owner")):
                fix = push(action["label"])
                fix.setProperty("suggestion", rec["id"])
                fix.clicked.connect(lambda _=False, r=rec: self.run_action(r))
                h.addWidget(fix)
            for verb, words_key in (("snooze", "rec.snooze"), ("dismiss", "rec.dismiss")):
                choice = push(text(words_key), "plain")
                choice.setToolTip(text(f"{words_key}_title"))
                choice.setAccessibleName(f"{text(words_key)}: {rec['title']}")
                choice.clicked.connect(
                    lambda _=False, r=rec["id"], v=verb: self.hide_suggestion(r, v)
                )
                h.addWidget(choice)
            rows.append(line)
        if not rows:
            running = self.row.get("state") == "ONLINE"
            rows = [
                label(
                    text(
                        "desktop.overview.best_running"
                        if running
                        else "desktop.overview.ready_to_start"
                    )
                )
            ]
        refill(self.suggestion_rows, rows)

    def say(self, words: str, undo: Callable[[], None] | None = None) -> None:
        self.fixed.say(words, undo)

    def run_action(self, rec: dict) -> None:
        action, details = rec.get("action") or {}, rec.get("details") or {}
        if details.get("fix"):
            run_fix(self.window_, self.row["id"], details["fix"], self.say)
        elif rec["id"] == "crash":
            get_help(self.window_, self.say)
        elif action.get("url"):
            self.window_.pc.open_link(action["url"])
        elif action.get("page") == "discord":
            self.window_.open_list("PC settings", "discord")
        elif action.get("page") in PAGE_FOR:
            self.window_.open_page(PAGE_FOR[action["page"]])

    def hide_suggestion(self, rec_id: str, verb: str) -> None:
        sid = self.row["id"]
        self.window_.run(
            lambda: self.window_.agent.suggestion(sid, rec_id, verb), self.show_suggestions
        )

    def show_checklist(self, data: dict) -> None:
        show = bool(data.get("show")) and not data.get("finished")
        self.checklist.setVisible(show)
        if not show:
            return
        self.progress.setText(text("start.progress", done=data["done"], total=data["total"]))
        rows: list[QWidget] = []
        for item in data.get("items") or []:
            evidence = item.get("evidence") or {}
            values: dict[str, str] = {
                "when": clock(evidence.get("created_at")),
                "name": evidence.get("name") or "",
            }
            line = QWidget()
            h = QHBoxLayout(line)
            h.setContentsMargins(0, 2, 0, 2)
            words = QVBoxLayout()
            title = text(f"start.{item['id']}")
            words.addWidget(label(("✓ " if item.get("done") else "") + title, "step"))
            words.addWidget(label(text(f"start.{item['evidence_key']}").format(**values), "sub"))
            h.addLayout(words, 1)
            if not item.get("done") and item.get("page") == "discord":
                go = push(text(f"start.{item['id']}_action"))
                go.clicked.connect(lambda: self.window_.open_list("PC settings", "discord"))
                h.addWidget(go)
            elif not item.get("done") and item.get("page") in PAGE_FOR:
                go = push(text(f"start.{item['id']}_action"))
                go.clicked.connect(
                    lambda _=False, p=PAGE_FOR[item["page"]]: self.window_.open_page(p)
                )
                h.addWidget(go)
            rows.append(line)
        refill(self.checklist_rows, rows)

    def hide_checklist(self) -> None:
        sid = self.row["id"]
        self.window_.run(lambda: self.window_.agent.dismiss_checklist(sid), self.show_checklist)

    def show_address(self, join: dict) -> None:
        java = join.get("java") or {}
        tailscale = java.get("tailscale") or {}
        host = java.get("shared") or address(
            (tailscale.get("dns_name") or "").rstrip(".") or tailscale.get("address") or "",
            java.get("port"),
        )
        self.address.setText(host or "")
        self.address.setVisible(bool(host))
        self.copy.setVisible(bool(host))
        self.address_note.setText("" if host else text("join.no_tailscale"))
        self.address_note.setVisible(not host)
        self.even_cards()

    def show_backups(self, data: dict) -> None:
        checked = [b for b in data.get("backups") or [] if b.get("status") == "ok"]
        if checked:
            newest = max(checked, key=lambda b: b.get("created_at") or 0)
            self.backup.setText(text("start.backup_done", when=clock(newest.get("created_at"))))
            self.backup_note.hide()
        else:
            self.backup.setText(text("backups.none"))
            self.backup_note.setText(text("backups.none_hint"))
            self.backup_note.show()
        self.back_up.setVisible(self.window_.may(self.row["id"], "backups.create"))
        self.even_cards()

    def make_backup(self) -> None:
        sid = self.row["id"]
        self.back_up.setEnabled(False)
        self.window_.run(
            lambda: self.window_.agent.back_up(sid),
            lambda _r: self.window_.load_server_parts(),
            self.backup_failed,
            lambda: self.back_up.setEnabled(True),
        )

    def backup_failed(self, exc: Exception) -> None:
        self.backup_note.setText(str(exc))
        self.backup_note.show()

    def show_mods(self, data: dict) -> None:
        assert self.mods_title is not None
        self.mods_title.setText(text(content_page(self.row) or "page.mods"))
        packs = "addons" in data  # a Bedrock server's add-ons
        count = len(data.get("addons" if packs else "mods") or [])
        kind = "addons.installed" if packs else "mods.installed"
        self.mods.setText(
            text(f"{kind}.one" if count == 1 else f"{kind}.other", count=count)
            if count
            else text("addons.none" if packs else "mods.none")
        )
        self.even_cards()


# ---------------------------------------------------------------- Technical
class TechnicalOverview(QWidget):
    """Graphs of TPS, MSPT, memory and CPU, the console's last lines, the
    details and the mods with versions. The graphs ask the agent for new
    samples only while they can be seen."""

    REFRESH_MS = 30_000  # the agent's samples are a minute apart

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window_ = window
        self.row: dict = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.ask = AskCard(window)
        column.addWidget(self.ask)
        self.protection = ProtectionCard(window)
        column.addWidget(self.protection)
        graphs, layout = card(text("page.performance", technical=True))
        self.graph_grid = QGridLayout()
        self.graph_grid.setSpacing(14)
        layout.addLayout(self.graph_grid)
        self.graphs: dict[str, Graph] = {}
        self.values: dict[str, QLabel] = {}
        self.graph_boxes: list[QWidget] = []
        for key, words, unit, top in (
            ("tps", "overview.speed", "", 20.0),
            ("mspt", "desktop.graph.mspt", "ms", 50.0),
            ("proc_ram_mb", "overview.memory", "GB", 4.0),
            ("cpu_percent", "overview.cpu", "%", 100.0),
        ):
            holder = QWidget()
            box = QVBoxLayout(holder)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(2)
            box.addWidget(label(text(words, technical=True), "sub"))
            value = label(kind="big")  # the number is the point, its label is small
            value.setWordWrap(False)
            box.addWidget(value)
            graph = Graph(text(words, technical=True), unit, top)
            box.addWidget(graph)
            self.graph_boxes.append(holder)
            self.graphs[key], self.values[key] = graph, value
        column.addWidget(graphs)

        lower = self.below = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        lower.setSpacing(12)
        console, layout = card(text("overview.recent_console", technical=True))
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setAccessibleName(text("overview.recent_console", technical=True))
        self.console.setMinimumHeight(180)
        layout.addWidget(self.console)
        open_console = push(text("overview.open_console", technical=True), "plain")
        open_console.clicked.connect(lambda: window.open_page("Console"))
        layout.addWidget(open_console, 0, Qt.AlignmentFlag.AlignRight)
        lower.addWidget(console, 1)
        side = QVBoxLayout()
        details, layout = card(text("overview.details", technical=True))
        self.details = QGridLayout()
        layout.addLayout(self.details)
        side.addWidget(details)
        mods, layout = card(text("page.mods", technical=True))
        self.mods_card = mods
        self.mods_title = mods.findChild(QLabel, "h2")
        self.mods = QVBoxLayout()
        layout.addLayout(self.mods)
        side.addWidget(mods)
        side.addStretch()
        lower.addLayout(side, 1)
        column.addLayout(lower)
        column.addStretch()
        self.timer = QTimer(self)
        self.timer.setInterval(self.REFRESH_MS)
        self.timer.timeout.connect(self.reload)
        self.columns = 0
        self.place()

    def place(self) -> None:
        """Four graphs in a row, or two by two with the console above the
        details where the page is narrow, so it never scrolls sideways."""
        columns = 4 if self.width() >= NARROW else 2
        if columns == self.columns:
            return
        self.columns = columns
        for i, holder in enumerate(self.graph_boxes):
            self.graph_grid.addWidget(holder, i // columns, i % columns)
        self.below.setDirection(
            QBoxLayout.Direction.LeftToRight if columns == 4 else QBoxLayout.Direction.TopToBottom
        )

    def minimumSizeHint(self) -> QSize:
        # Four graphs in a row must not keep the page wide: it is allowed
        # to get narrower, and then place() puts them two by two.
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), NARROW - 1), hint.height())

    def resizeEvent(self, event) -> None:
        self.place()
        super().resizeEvent(event)

    def showEvent(self, event) -> None:
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self.timer.stop()
        super().hideEvent(event)

    def reload(self) -> None:
        if self.isVisible() and not self.window().isMinimized():
            self.window_.load_technical()

    def style_graphs(self, look: dict[str, str]) -> None:
        colors = {
            "line": look["accent"],
            "text": look["text-secondary"],
            "border": look["border"],
            "plot": look["surface-sunken"],
        }
        for graph in self.graphs.values():
            graph.colors = colors
            graph.update()

    def show_performance(self, data: dict) -> None:
        series = data.get("series") or {}
        # Longer than this with no sample means the agent wasn't running.
        gap = max(float(series.get("bucket_seconds") or 60) * 2.5, data["sample_interval"] * 3)
        end = time.time()
        start = end - float(series.get("hours") or 1) * 3600
        points = series.get("points") or []
        limit = data.get("memory_limit_mb")
        if limit:
            self.graphs["proc_ram_mb"].top = limit / 1024
        current = data.get("current") or {}
        running = self.row.get("state") == "ONLINE"
        for key, graph in self.graphs.items():
            scale = 1 / 1024 if key == "proc_ram_mb" else 1  # MB to GB
            values = [(p["ts"], None if p.get(key) is None else p[key] * scale) for p in points]
            graph.show_points(values, start, end, gap)
            now = current.get(key)
            if now is not None:
                self.values[key].setText(graph.value(now * scale))
            elif key != "cpu_percent" and not running:
                self.values[key].setText(text("servers.not_running"))
            else:
                self.values[key].setText(text("overview.not_measured"))

    def show_unknown(self, _exc: Exception | None = None) -> None:
        """The agent can't be reached: no live value is shown, not even the
        last one it sent."""
        for value in self.values.values():
            value.setText(text("state.unknown"))
        for graph in self.graphs.values():
            graph.show_points([], 0, 0, 60)

    def show_status(self, status: dict) -> None:
        while self.details.count():
            old = self.details.takeAt(0).widget()
            if old is not None:
                old.setParent(None)
        port = (self.row.get("game_port") or {}).get("port")
        loader = status.get("loader_version") and (
            f"{status.get('loader_name') or ''} {status['loader_version']}".strip()
        )
        rows = [
            (text("overview.minecraft"), status.get("minecraft_version")),
            (status.get("loader_name") or text("overview.loader"), loader),
            (text("overview.java"), status.get("java_version")),
            (text("overview.port"), port),
        ]
        for i, (name, value) in enumerate(rows):
            self.details.addWidget(label(name, "sub"), i, 0)
            shown = label(str(value) if value else text("state.unknown"), "address")
            self.details.addWidget(shown, i, 1)

    def show_console(self, data: dict) -> None:
        lines = [line["raw"] for line in data.get("lines") or []]
        self.console.setPlainText("\n".join(lines) or text("console.empty_hint"))

    def show_mods(self, data: dict) -> None:
        assert self.mods_title is not None
        self.mods_title.setText(text(content_page(self.row) or "page.mods"))
        found = data.get("mods") or data.get("addons") or []
        rows: list[QWidget] = [
            label(f"{m.get('name') or m.get('filename')}  {m.get('version') or ''}".strip())
            for m in found
        ]
        refill(self.mods, rows or [label(text("mods.none"), "sub")])
