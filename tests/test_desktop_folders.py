"""Choosing a folder on the server's PC from another PC (desktop/folders.py):
the window looks through the agent's folders like the phone apps do, against
the real agent."""

from __future__ import annotations

from pathlib import Path

import pytest

from .test_desktop_app import (
    button,
    on_all_servers,
    open_server,
    open_window,
    shown_text,
    sign_in,
    wait_for,
)
from .test_desktop_pages import open_page

QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 is in requirements-dev")


def the_dialog(qapp, window):
    from desktop.folders import FolderDialog

    wait_for(qapp, lambda: window.findChild(FolderDialog) is not None)
    dialog = window.findChild(FolderDialog)
    wait_for(qapp, lambda: dialog.listing is not None)
    return dialog


def listing_shows(dialog, path: Path) -> bool:
    return dialog.listing is not None and dialog.listing.get("path") == str(path)


def click(qapp, dialog, words: str) -> None:
    """Rows are shown a moment after a listing arrives, as for a person."""
    wait_for(
        qapp, lambda: any(b.text() == words and b.isVisibleTo(dialog) for b in buttons(dialog))
    )
    button(dialog, words).click()


def buttons(dialog):
    return dialog.findChildren(QtWidgets.QPushButton)


def open_row(qapp, dialog, words: str) -> None:
    """Double-clicks a drive or folder in the list, as a person would."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    def item():
        found = dialog.listed.findItems(words, Qt.MatchFlag.MatchExactly)
        return found[0] if found and dialog.listed.isVisibleTo(dialog) else None

    wait_for(qapp, lambda: item() is not None)
    spot = dialog.listed.visualItemRect(item()).center()
    QTest.mouseClick(dialog.listed.viewport(), Qt.MouseButton.LeftButton, pos=spot)
    QTest.mouseDClick(dialog.listed.viewport(), Qt.MouseButton.LeftButton, pos=spot)


def walk_to(qapp, dialog, path: Path, start: Path | None = None) -> None:
    """Clicks a drive in the drives list, then clicks down to ``path`` one
    folder at a time from ``start``. The list shows at most 500 folders, and
    the shared pytest folder above ``start`` can hold more than that, so
    the walk jumps to ``start`` (a folder the test made) instead of clicking
    through it."""
    from desktop.words import text

    if dialog.listing.get("path") is not None:
        dialog.open_folder(None)
        wait_for(qapp, lambda: dialog.listing.get("path") is None)
    name = next(d["name"] for d in dialog.listing["drives"] if d["path"] == path.anchor)
    open_row(qapp, dialog, text("folders.drive", name=name))
    here = Path(path.anchor)
    wait_for(qapp, lambda: listing_shows(dialog, here))
    if start is not None:
        dialog.open_folder(str(start))
        here = start
        wait_for(qapp, lambda: listing_shows(dialog, here))
    for part in path.relative_to(here).parts:
        open_row(qapp, dialog, part)
        here = here / part
        wait_for(qapp, lambda h=here: listing_shows(dialog, h))


def another_pc(qapp, agent_http, server="Survival"):
    window = open_window(qapp, agent_http)
    window.agent.place = "100.64.0.7"  # reaching the agent over Tailscale
    sign_in(qapp, window)
    wait_for(qapp, lambda: window.screen_name == "All servers" and server in shown_text(window))
    return window


def test_on_another_pc_the_second_copy_folder_is_chosen_from_the_servers_pc(
    qapp, agent_http, tmp_path
):
    usb = tmp_path / "USB"
    usb.mkdir()
    window = another_pc(qapp, agent_http)
    open_server(qapp, window, "Survival")
    page = open_page(qapp, window, "Backups")
    wait_for(qapp, lambda: "Off. Backups are only on this PC." in shown_text(page))
    assert window.pc.picker_titles == []
    page.choose.click()
    dialog = the_dialog(qapp, window)
    assert dialog.windowTitle() == "Where should the second copies go?"
    assert "This PC" in dialog.where.text()
    assert not button(dialog, "Use this folder").isEnabled(), "the drives aren't a folder"
    walk_to(qapp, dialog, usb, start=tmp_path)
    assert window.pc.picker_titles == [], "Windows' own box shows the wrong PC"
    button(dialog, "Use this folder").click()
    wait_for(qapp, lambda: "New backups are also copied to" in shown_text(page))
    assert str(usb) in shown_text(page)


def test_up_one_folder_goes_back_and_a_drives_root_goes_back_to_the_drives(
    qapp, agent_http, tmp_path
):
    window = another_pc(qapp, agent_http)
    open_server(qapp, window, "Survival")
    page = open_page(qapp, window, "Backups")
    wait_for(qapp, lambda: page.choose.isVisibleTo(page))
    page.choose.click()
    inner = tmp_path / "Inner"
    inner.mkdir()
    dialog = the_dialog(qapp, window)
    walk_to(qapp, dialog, inner, start=tmp_path)
    click(qapp, dialog, "Up one folder")
    wait_for(qapp, lambda: listing_shows(dialog, tmp_path))
    walk_to(qapp, dialog, Path(tmp_path.anchor))
    click(qapp, dialog, "Up one folder")
    wait_for(qapp, lambda: dialog.listing.get("path") is None)
    assert "This PC" in dialog.where.text()


def test_a_folder_the_agent_refuses_keeps_the_last_list_and_says_why(qapp, agent_http, tmp_path):
    window = another_pc(qapp, agent_http)
    window.set_mode(True)  # Technical can type a path
    open_server(qapp, window, "Survival")
    page = open_page(qapp, window, "Backups")
    wait_for(qapp, lambda: page.choose.isVisibleTo(page))
    page.choose.click()
    inner = tmp_path / "Inner"
    inner.mkdir()
    dialog = the_dialog(qapp, window)
    walk_to(qapp, dialog, inner, start=tmp_path)
    dialog.typed.setText(str(inner / "not-there"))
    button(dialog, "Go").click()
    wait_for(qapp, lambda: dialog.problem.isVisibleTo(dialog))
    assert dialog.problem.text()
    assert listing_shows(dialog, inner)
    assert button(dialog, "Select").isEnabled()


def test_a_starting_folder_the_agent_refuses_opens_the_drives(qapp, agent_http, tmp_path):
    from desktop.folders import FolderDialog

    window = another_pc(qapp, agent_http)
    picked: list[str] = []
    dialog = FolderDialog(window, "Pick", str(tmp_path / "gone"), picked.append)
    wait_for(qapp, lambda: dialog.listing is not None)
    assert dialog.listing.get("path") is None
    assert dialog.problem.text()
    dialog.choose()  # nothing to use at the drives
    assert picked == []


def test_on_another_pc_a_server_already_there_is_found_with_browse(qapp, agent_http, tmp_path):
    from .conftest import make_server_folder

    folder = make_server_folder(tmp_path / "Old", port=25570)
    window = open_window(qapp, agent_http)
    window.agent.place = "100.64.0.7"
    sign_in(qapp, window)
    on_all_servers(qapp, window)
    binder = window.findChild(QtWidgets.QTabBar, "binder")
    binder.setCurrentIndex(binder.count() - 1)
    screen = window.new_server
    wait_for(
        qapp, lambda: window.screen_name == "New server" and "Which kind" in shown_text(screen)
    )
    button(screen, "Server I already have").click()
    assert not [
        b
        for b in screen.findChildren(QtWidgets.QPushButton)
        if b.text() == "Choose a zip" and b.isVisibleTo(screen)
    ], "a zip on this PC isn't on the server's PC"
    button(screen, "Choose a folder").click()
    dialog = the_dialog(qapp, window)
    walk_to(qapp, dialog, folder, start=tmp_path)
    button(dialog, "Use this folder").click()
    box = next(b for b in screen.findChildren(QtWidgets.QLineEdit) if b.text() == str(folder))
    assert box.isVisibleTo(screen)
    assert window.pc.picker_titles == []


def test_a_late_answer_never_replaces_the_folder_clicked_after_it(
    qapp, agent_http, monkeypatch, tmp_path
):
    from desktop.folders import FolderDialog

    window = another_pc(qapp, agent_http)
    answers = []
    monkeypatch.setattr(window, "run", lambda work, done, failed=None: answers.append(done))
    dialog = FolderDialog(window, "Pick", None, lambda _p: None)
    dialog.open_folder(str(tmp_path))
    dialog.open_folder(str(tmp_path.parent))
    newer = {"path": str(tmp_path.parent), "parent": None, "folders": []}
    answers[2](newer)  # the folder clicked last answers first
    answers[1]({"path": str(tmp_path), "parent": None, "folders": []})
    assert dialog.listing == newer


def test_a_folder_picked_in_the_list_is_used_without_opening_it(qapp, agent_http, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from desktop.folders import FolderDialog

    drive = tmp_path / "Drive"
    (drive / "USB").mkdir(parents=True)
    window = another_pc(qapp, agent_http)
    picked: list[str] = []
    dialog = FolderDialog(window, "Pick", str(drive), picked.append)
    dialog.show()
    wait_for(qapp, lambda: listing_shows(dialog, drive) and dialog.listed.count() == 1)
    row = dialog.listed.item(0)
    spot = dialog.listed.visualItemRect(row).center()
    QTest.mouseClick(dialog.listed.viewport(), Qt.MouseButton.LeftButton, pos=spot)
    button(dialog, "Use this folder").click()
    assert picked == [str(drive / "USB")]
