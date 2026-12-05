"""Choosing a folder on the server's PC.

On the server's PC itself this is Windows' own folder box. From another PC
that box would show the wrong PC's folders, so a small window looks through
the agent's folders instead (GET /api/folders, owner only, agent/filebrowse.py),
like the phone apps do: the drives and shortcuts first, then double-click
into folders and press "Use this folder". Technical mode can type a path, which
the agent checks the same way. The feature that gets the folder still checks
it again when it is saved.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import quote

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from .agent import AgentError
from .ui import label, push
from .words import mode, text

if TYPE_CHECKING:
    from .window import MainWindow


def can_choose(window: MainWindow) -> bool:
    """Windows' box on the server's PC; elsewhere only the owner may look
    through the PC's folders (the agent refuses everyone else)."""
    return window.agent.place == "this PC" or window.role in (None, "owner")


def choose_folder(
    window: MainWindow, title: str, start: str | None, picked: Callable[[str], None]
) -> None:
    """Ask for a folder on the server's PC; ``picked`` gets it, nothing
    happens when they cancel."""
    if window.agent.place == "this PC":
        found = window.pc.pick_folder(title)
        if found:
            picked(found)
        return
    dialog = FolderDialog(window, title, start, picked)
    dialog.open()


class FolderDialog(QDialog):
    def __init__(
        self, window: MainWindow, title: str, start: str | None, picked: Callable[[str], None]
    ) -> None:
        super().__init__(window)
        self.window_ = window
        self.picked = picked
        self.listing: dict | None = None
        self.asked = 0  # only the newest answer is shown
        self.setWindowTitle(title)
        self.resize(460, 520)
        column = QVBoxLayout(self)
        self.problem = label(kind="problem")
        self.problem.hide()
        column.addWidget(self.problem)
        top = QHBoxLayout()
        self.up = push(text("folders.up"), "plain")
        self.up.setEnabled(False)
        self.up.clicked.connect(lambda: self.open_folder(self.parent_folder()))
        self.where = label(text("mobile.common.loading"), "address")
        top.addWidget(self.up)
        top.addWidget(self.where, 1)
        column.addLayout(top)
        # Like the Files card: double-click (or Enter) opens a folder.
        self.listed = QListWidget()
        self.listed.setAccessibleName(title)
        self.listed.itemActivated.connect(
            lambda item: self.open_folder(item.data(Qt.ItemDataRole.UserRole))
        )
        self.listed.itemSelectionChanged.connect(self.show_use)
        column.addWidget(self.listed, 1)
        self.said = label(kind="sub")
        column.addWidget(self.said)
        self.typed = QLineEdit()
        self.typed.setMaxLength(400)
        self.typed.setPlaceholderText(text("mobile.folders.type_path"))
        self.typed.setAccessibleName(text("mobile.folders.type_path"))
        self.typed.returnPressed.connect(lambda: self.go(self.typed.text().strip()))
        go = push(text("mobile.folders.open"))
        go.clicked.connect(lambda: self.go(self.typed.text().strip()))
        typing = QHBoxLayout()
        typing.addWidget(self.typed, 1)
        typing.addWidget(go)
        if mode["technical"]:
            column.addLayout(typing)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.use = buttons.addButton(text("folders.choose"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.use.setEnabled(False)
        buttons.accepted.connect(self.choose)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)
        self.open_folder(start or None, first=True)

    def go(self, path: str) -> None:
        if path:
            self.open_folder(path)

    def open_folder(self, path: str | None, first: bool = False) -> None:
        """Lists ``path`` (None: the drives and shortcuts). A refused folder
        keeps the last listing, with the agent's reason above it; a refused
        starting folder shows the drives instead."""
        self.use.setEnabled(False)
        self.asked += 1
        mine = self.asked
        asked = "/folders" + (f"?path={quote(path, safe='')}" if path else "")

        def done(listing: dict) -> None:
            if mine == self.asked:
                self.show_listing(listing)

        def failed(exc: AgentError) -> None:
            if mine != self.asked:
                return
            self.problem.setText(str(exc))
            self.problem.show()
            if first and path:
                self.open_folder(None)
            elif self.listing is not None:
                self.show_use()

        self.window_.run(lambda: self.window_.agent.call("GET", asked), done, failed)

    def show_listing(self, listing: dict) -> None:
        self.listing = listing
        if listing.get("path") is not None:
            self.problem.hide()
        top = listing.get("path") is None
        self.where.setText(listing.get("path") or text("folders.this_pc"))
        # From a drive's root, up goes back to the drives.
        self.up.setEnabled(not top)
        self.listed.clear()
        if top:
            for drive in listing.get("drives") or []:
                self.row(text("folders.drive", name=drive["name"]), drive["path"])
            for shortcut in listing.get("shortcuts") or []:
                self.row(text(f"folders.{shortcut['key']}"), shortcut["path"])
        else:
            for folder in listing.get("folders") or []:
                name = folder["name"]
                if folder.get("world"):
                    name += f"  ·  {text('folders.world')}"
                self.row(name, folder["path"])
        notes = []
        if not top and not listing.get("folders"):
            notes.append(text("folders.empty"))
        if listing.get("truncated"):
            notes.append(text("folders.truncated"))
        self.said.setText("\n".join(notes))
        self.said.setVisible(bool(notes))
        self.show_use()

    def parent_folder(self) -> str | None:
        return self.listing.get("parent") if self.listing else None

    def row(self, words: str, path: str) -> None:
        item = QListWidgetItem(words)
        item.setData(Qt.ItemDataRole.UserRole, path)
        self.listed.addItem(item)

    def chosen(self) -> str | None:
        """The folder picked in the list, else the folder being shown."""
        picked = self.listed.selectedItems()
        if picked:
            return picked[0].data(Qt.ItemDataRole.UserRole)
        return (self.listing or {}).get("path")

    def show_use(self) -> None:
        self.use.setEnabled(self.chosen() is not None)

    def choose(self) -> None:
        path = self.chosen()
        if path:
            self.accept()
            self.picked(path)
