"""The setup window (installer/app): every screen, driven with a pretend
wizard, off-screen. Nothing on this machine is changed."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 is in requirements-dev")

from installer.app.demo import DemoWizard  # noqa: E402
from installer.app.text import TEXT  # noqa: E402
from installer.app.window import SetupWindow, Switch  # noqa: E402

QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QPushButton = QtWidgets.QPushButton


@pytest.fixture(autouse=True)
def close_setup_windows(qapp):
    """A pretend install left running would make the window refuse to close
    (with a message box) when a later test file closes every window."""
    yield
    for window in qapp.topLevelWidgets():
        if isinstance(window, SetupWindow):
            window.wizard.thread = None
            window.close()
            window.deleteLater()
    qapp.processEvents()


def make(qapp, monkeypatch, wizard=None, answers=None, **kwargs):
    window = SetupWindow(wizard or DemoWizard(**kwargs), dark=False)
    asked: list[str] = []
    replies = list(answers or [])

    def ask(text, yes, no):
        asked.append(text)
        return replies.pop(0) if replies else True

    monkeypatch.setattr(window, "ask", ask)
    opened: list[str] = []
    monkeypatch.setattr(window, "open_target", opened.append)
    window.asked = asked
    window.opened = opened
    window.show()
    qapp.processEvents()
    return window


def buttons(window):
    return {
        b.text(): b for b in window.findChildren(QPushButton) if b.isVisibleTo(window) and b.text()
    }


def press(window, text):
    found = buttons(window)
    assert text in found, f"no {text!r} button on {window.screen_name}: {sorted(found)}"
    assert found[text].isEnabled(), f"{text!r} is disabled on {window.screen_name}"
    found[text].click()


def shown_text(window):
    return " ".join(
        w.text() for w in window.findChildren(QLabel) if w.isVisibleTo(window) and w.text()
    )


def fields(window):
    return [e for e in window.findChildren(QLineEdit) if e.isVisibleTo(window)]


def test_new_install_with_a_server_folder(qapp, monkeypatch):
    window = make(qapp, monkeypatch, java=False)
    assert window.screen_name == "start"
    press(window, TEXT["next"])  # Run servers on this PC is picked
    assert window.screen_name == "new"
    press(window, TEXT["next"])
    assert window.screen_name == "servers"
    assert not buttons(window)[TEXT["next"]].isEnabled()  # no folder yet
    folder = fields(window)[0]
    folder.setText("C:\\Minecraft\\Survival")
    folder.editingFinished.emit()
    qapp.processEvents()
    assert "Looks like a Fabric server." in shown_text(window)
    assert window.answers["servers"][0]["name"] == "Survival"
    press(window, TEXT["next"])

    assert window.screen_name == "password"
    first, second = fields(window)
    first.setText("short")
    second.setText("short")
    press(window, TEXT["next"])
    assert window.screen_name == "password"
    assert TEXT["too_short"] in shown_text(window)
    first.setText("a long enough password")
    second.setText("a different password!")
    press(window, TEXT["next"])
    assert TEXT["no_match"] in shown_text(window)
    press(window, TEXT["show"])
    assert first.echoMode() == QLineEdit.EchoMode.Normal
    second.setText("a long enough password")
    press(window, TEXT["next"])

    assert window.screen_name == "java"  # this PC has Java 8 only
    press(window, TEXT["next"])
    assert window.screen_name == "kind"  # Full app is picked
    press(window, TEXT["next"])
    assert window.screen_name == "options"
    press(window, TEXT["next"])

    assert window.screen_name == "progress"
    body = window.wizard.started[0]
    assert body["agent_only"] is False
    assert body["password"] == "a long enough password"
    assert body["install_java"] == 21
    assert body["start_with_pc"] is True and body["allow_devices"] is True
    assert body["servers"] == [
        {"folder": "C:\\Minecraft\\Survival", "name": "Survival", "color": "blue", "type": "fabric"}
    ]
    assert "java_choice" not in body and "advanced_open" not in body


def test_a_wrong_folder_says_why_and_keeps_next_off(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    window.servers_screen()
    folder = fields(window)[0]
    folder.setText("C:\\missing")
    folder.editingFinished.emit()
    qapp.processEvents()
    assert "That folder isn't there" in shown_text(window)
    assert not buttons(window)[TEXT["next"]].isEnabled()


def test_no_to_the_older_copy_question_goes_back_to_the_folder(qapp, monkeypatch):
    window = make(qapp, monkeypatch, answers=[False, True])
    window.options_screen()
    press(window, "▸  " + TEXT["advanced"])
    folder = window.install_folder_field
    folder.setText("D:\\Apps\\Command Block")
    press(window, TEXT["next"])
    assert window.asked == [TEXT["older_here"]]
    assert window.screen_name == "options"  # No: nothing goes on
    assert folder.isVisibleTo(window)
    assert "program_dir" not in window.answers
    press(window, TEXT["next"])  # Yes, replace it
    assert window.screen_name == "progress"
    assert window.answers["program_dir"] == "D:\\Apps\\Command Block"


def test_none_yet_ends_on_open_command_block(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    window.path = "none"
    window.answers["servers"] = []
    window.run()
    window.wizard.advance(20)
    window.poll()
    assert window.screen_name == "done"
    assert "scan this code" in shown_text(window)
    press(window, TEXT["open_app"])
    assert window.wizard.apps_opened == 1 and window.opened == []  # the desktop app, not a web page


def test_the_last_screen_has_support_links_and_the_disclaimer(qapp, monkeypatch):
    import json

    from desktop.theme import SHARED

    links = json.loads((SHARED / "links.json").read_text(encoding="utf-8"))
    window = make(qapp, monkeypatch)
    window.path = "none"
    window.answers["servers"] = []
    window.run()
    window.wizard.advance(20)
    window.poll()
    assert "NOT AN OFFICIAL MINECRAFT PRODUCT" in shown_text(window)
    press(window, TEXT["sponsors"])
    press(window, TEXT["kofi"])
    assert window.opened == [links["sponsors"], links["kofi"]]


def test_the_first_screen_asks_run_servers_here_or_connect(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    assert window.screen_name == "start"
    assert TEXT["run_here"] in shown_text(window) and TEXT["connect"] in shown_text(window)
    [connect] = [
        r
        for r in window.findChildren(QtWidgets.QRadioButton)
        if r.accessibleName() == TEXT["connect"]
    ]
    connect.click()
    qapp.processEvents()
    press(window, TEXT["next"])
    # Only two choices: a desktop shortcut (on), open when Windows starts (off).
    assert window.screen_name == "connect_options"
    switches = {s.box.accessibleName(): s.box for s in window.findChildren(Switch)}
    assert switches[TEXT["desktop_shortcut"]].isChecked()
    assert not switches[TEXT["open_at_sign_in"]].isChecked()
    press(window, TEXT["install"])
    assert window.screen_name == "progress"
    body = window.wizard.started[0]
    assert body["connect_only"] is True
    assert body["desktop_shortcut"] is True and body["open_at_sign_in"] is False
    window.wizard.advance(20)
    window.poll()
    assert window.screen_name == "done"
    assert TEXT["done_connect_sub"] in shown_text(window)
    assert TEXT["disclaimer"] in shown_text(window)
    press(window, TEXT["open_app"])
    assert window.wizard.apps_opened == 1


def pick(window, qapp, name):
    [radio] = [r for r in window.findChildren(QtWidgets.QRadioButton) if r.accessibleName() == name]
    radio.click()
    qapp.processEvents()


def agent_only_to_options(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    window.path = "none"
    window.answers["servers"] = []
    window.kind_screen()
    assert TEXT["full_app"] in shown_text(window) and TEXT["agent_only_sub"] in shown_text(window)
    pick(window, qapp, TEXT["agent_only"])
    press(window, TEXT["next"])
    assert window.screen_name == "welcome"  # no app here to ask the first-run questions
    press(window, "I know what I'm doing")
    assert window.screen_name == "options"
    return window


def agent_only_to_tailscale(qapp, monkeypatch):
    """Tailscale is optional: asked for under Advanced."""
    window = agent_only_to_options(qapp, monkeypatch)
    switches = {s.box.accessibleName(): s.box for s in window.findChildren(Switch)}
    assert not switches[TEXT["use_tailscale"]].isChecked()  # off unless asked for
    switches[TEXT["use_tailscale"]].click()
    press(window, TEXT["next"])
    assert window.screen_name == "tailscale"
    return window


def test_agent_only_without_tailscale_still_ends_on_pairing(qapp, monkeypatch):
    window = agent_only_to_options(qapp, monkeypatch)
    press(window, TEXT["next"])
    assert window.screen_name == "progress"  # no Tailscale step by default
    assert window.wizard.tailscale_clicks == 0
    assert "use_tailscale" not in window.wizard.started[0]
    window.wizard.advance(20)
    window.poll()
    shown = shown_text(window)
    assert "scan this code" in shown  # the pairing QR code
    assert TEXT["ts_skipped"] not in shown


def test_agent_only_asks_the_two_first_run_questions(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    window.path = "none"
    window.answers.update(servers=[], agent_only=True)
    window.kind_screen()
    press(window, TEXT["next"])
    assert "only while this PC is on" in shown_text(window)
    press(window, TEXT["next"])
    assert "Pick one" in shown_text(window)  # nothing is guessed
    pick(window, qapp, "No")
    press(window, TEXT["next"])
    assert window.screen_name == "kinds"
    [plugins] = [b for b in window.findChildren(QtWidgets.QCheckBox) if b.text() == "With plugins"]
    plugins.click()
    press(window, TEXT["next"])
    assert window.screen_name == "who"
    press(window, TEXT["next"])
    assert window.screen_name == "who" and "Pick one" in shown_text(window)
    pick(window, qapp, "My kids and their friends")
    press(window, TEXT["next"])
    assert window.screen_name == "options"
    assert window.choices()["welcome"] == {
        "first_time": False,
        "kinds": ["plugins"],
        "played_by": "kids",
    }


def test_agent_only_connects_tailscale_then_ends_on_pairing(qapp, monkeypatch):
    window = agent_only_to_tailscale(qapp, monkeypatch)
    wizard = window.wizard
    assert TEXT["ts_intro"] in shown_text(window)
    assert wizard.tailscale_clicks == 0  # nothing runs before the click
    press(window, TEXT["ts_install"])
    assert wizard.tailscale_clicks == 1
    # The sign-in page opens in the browser once, and the screen waits.
    assert window.opened == ["https://login.tailscale.com/a/demo"]
    assert TEXT["ts_waiting"] in shown_text(window)
    assert TEXT["next"] not in buttons(window)  # not connected yet: no going on
    wizard.tailscale_state.update(connected=True, account="sam@example.com")
    window.show_tailscale()  # the timer's next ask
    assert "signed in as sam@example.com" in shown_text(window)
    assert window.opened == ["https://login.tailscale.com/a/demo"]
    press(window, TEXT["next"])
    assert window.screen_name == "progress"
    assert not window.tailscale_timer.isActive()
    body = wizard.started[0]
    assert body["agent_only"] is True and "tailscale_skipped" not in body
    wizard.advance(20)
    window.poll()
    assert window.screen_name == "done"
    shown = shown_text(window)
    assert TEXT["done_agent_only_sub"] in shown and "scan this code" in shown
    assert TEXT["on_other_pc"] in shown
    assert TEXT["open_app"] not in buttons(window)  # no app on this PC
    press(window, TEXT["copy_link"])
    assert TEXT["copied"] in buttons(window)
    assert "pair=1&fp=" in QtWidgets.QApplication.clipboard().text()  # the whole link
    assert TEXT["ts_skipped"] not in shown


def test_agent_only_can_skip_tailscale_and_is_told_how_to_finish(qapp, monkeypatch):
    window = agent_only_to_tailscale(qapp, monkeypatch)
    press(window, TEXT["ts_skip"])
    assert window.screen_name == "progress"
    window.wizard.advance(20)
    window.poll()
    assert TEXT["ts_skipped"] in shown_text(window)


def test_someone_elses_tailscale_is_used_as_it_is(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    window.wizard.tailscale_state.update(installed=True, error="in use by OTHER-PC\\kim")
    window.answers["agent_only"] = True
    window.tailscale_screen(window.options_screen)
    assert "used by another Windows user" in shown_text(window)
    assert TEXT["ts_sign_in"] not in buttons(window) and TEXT["ts_install"] not in buttons(window)
    press(window, TEXT["back"])
    assert window.screen_name == "options" and not window.tailscale_timer.isActive()


def test_running_setup_again_keeps_or_switches_agent_only(qapp, monkeypatch):
    found = [
        {
            "describe": "We found Command Block 1.1.0 with 2 servers.",
            "program_dir": "C:\\Program Files\\Command Block",
            "action": "repair",
            "refused": None,
            "agent_only": True,
        }
    ]
    window = make(qapp, monkeypatch, wizard=DemoWizard(found=found, players_online=0))
    assert window.screen_name == "found" and TEXT["kind_title"] in shown_text(window)
    pick(window, qapp, TEXT["full_app"])  # switching back to the full app
    press(window, TEXT["repair"])
    assert window.wizard.started[0]["agent_only"] is False
    # Kept Agent only: no Tailscale step, even with Tailscale not connected.
    window = make(qapp, monkeypatch, wizard=DemoWizard(found=found, players_online=0))
    press(window, TEXT["repair"])
    assert window.screen_name == "progress"
    assert window.wizard.started[0]["agent_only"] is True


def test_update_asks_only_when_players_are_online(qapp, monkeypatch):
    found = [
        {
            "describe": "We found Command Block 1.1.0 with 2 servers.",
            "program_dir": "C:\\Program Files\\Command Block",
            "action": "update",
            "refused": None,
        }
    ]
    window = make(
        qapp, monkeypatch, wizard=DemoWizard(found=found, players_online=3), answers=[False]
    )
    assert window.screen_name == "found"
    assert "with 2 servers" in window.title.text()
    press(window, TEXT["update"])
    assert window.asked == ["3 players are online. Update now or wait?"]
    assert window.wizard.started == []  # Wait
    press(window, TEXT["update"])
    assert window.wizard.started[0]["found"] == 0

    quiet = make(qapp, monkeypatch, wizard=DemoWizard(found=found, players_online=0))
    press(quiet, TEXT["update"])
    assert quiet.asked == []
    assert quiet.wizard.started

    # A running server whose players can't be counted is never taken as empty.
    unknown = make(
        qapp,
        monkeypatch,
        wizard=DemoWizard(found=found, players_online=None, running=1),
        answers=[False],
    )
    press(unknown, TEXT["update"])
    assert unknown.asked == [TEXT["players_unknown"]]
    assert unknown.wizard.started == []
    stopped = make(qapp, monkeypatch, wizard=DemoWizard(found=found, players_online=None))
    press(stopped, TEXT["update"])
    assert stopped.asked == []


def test_downgrade_is_one_sentence_and_close(qapp, monkeypatch):
    found = [
        {
            "describe": "We found Command Block 9.0.0 with 1 server.",
            "program_dir": "C:\\Program Files\\Command Block",
            "action": "refused",
            "refused": "A newer version (9.0.0) is installed, so this older one won't replace it.",
        }
    ]
    window = make(qapp, monkeypatch, wizard=DemoWizard(found=found))
    assert window.screen_name == "refused"
    assert "newer version" in shown_text(window)
    assert set(buttons(window)) == {TEXT["close"]}


def test_failed_update_says_it_was_put_back(qapp, monkeypatch):
    found = [{"describe": "x", "program_dir": "C:\\x", "action": "update", "refused": None}]
    window = make(qapp, monkeypatch, wizard=DemoWizard(found=found, fail_at=5))
    press(window, TEXT["update"])
    window.wizard.advance(5)
    window.poll()
    assert window.screen_name == "failed"
    text = shown_text(window)
    assert "The new version didn't start." in text
    assert TEXT["rolled_back"] in text
    assert "install-1.log" in text
    for name in (TEXT["open_log"], TEXT["copy_log"], TEXT["show_details"], TEXT["try_again"]):
        assert name in buttons(window)
    press(window, TEXT["copy_log"])
    assert QtWidgets.QApplication.clipboard().text().startswith('{"event"')
    press(window, TEXT["open_log"])
    assert window.opened[-1].endswith("install-1.log")
    press(window, TEXT["try_again"])
    assert len(window.wizard.started) == 2


def test_progress_bar_shows_only_real_numbers(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    window.run()
    bar = window.progress_bar
    assert bar.maximum() == 1000
    window.wizard.advance(1)  # the demo's step 1 has no known total
    window.poll()
    assert (bar.minimum(), bar.maximum()) == (0, 0)  # Qt's busy bar, no number


def test_the_window_waits_for_a_running_install(qapp, monkeypatch):
    window = make(qapp, monkeypatch)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    window.run()
    assert window.close() is False
    window.wizard.advance(20)
    window.poll()
    assert window.close() is True


def test_without_admin_rights_running_servers_starts_setup_again_with_them(qapp, monkeypatch):
    window = make(qapp, monkeypatch, admin=False)
    assert window.screen_name == "start"  # connecting only needs no rights
    window.wizard.relaunch_works = False  # the person said No to Windows
    press(window, TEXT["next"])
    assert window.wizard.relaunched == [True]
    assert window.screen_name == "not_admin" and TEXT["not_admin"] in shown_text(window)
    window.wizard.relaunch_works = True
    press(window, TEXT["try_again"])
    qapp.processEvents()
    assert window.wizard.relaunched == [True, True] and not window.isVisible()


def test_without_admin_rights_an_update_starts_setup_again_at_once(qapp, monkeypatch):
    found = [{"describe": "We found Command Block 1.1.0.", "action": "update", "refused": None}]
    window = make(qapp, monkeypatch, admin=False, found=found)
    assert window.wizard.relaunched == [False] and not window.isVisible()


def test_removing_a_copy_for_connecting_only_needs_no_admin(qapp, monkeypatch):
    wizard = DemoWizard(admin=False, uninstall=True)
    wizard.connect_install = True
    window = make(qapp, monkeypatch, wizard=wizard)
    assert window.screen_name == "remove" and wizard.relaunched == []
    assert TEXT["remove_connect_sub"] in shown_text(window)
    assert not [
        b
        for b in window.findChildren(QtWidgets.QAbstractButton)
        if b.text() == TEXT["remove_data"] and b.isVisibleTo(window)
    ]
    press(window, TEXT["remove_button"])
    assert "Tailscale is separate and stays installed." in shown_text(window)


def test_remove_keeps_data_unless_ticked(qapp, monkeypatch):
    window = make(qapp, monkeypatch, uninstall=True)
    assert window.screen_name == "remove"
    press(window, TEXT["remove_button"])
    assert window.wizard.removed == [False]
    assert "kept in C:\\ProgramData\\Command Block" in shown_text(window)

    ticked = make(qapp, monkeypatch, uninstall=True)
    box = next(
        b for b in ticked.findChildren(QtWidgets.QCheckBox) if b.text() == TEXT["remove_data"]
    )
    box.click()
    press(ticked, TEXT["remove_button"])
    assert ticked.wizard.removed == [True]


def test_update_can_give_ticked_servers_a_newer_java(qapp, monkeypatch):
    found = [
        {
            "describe": "We found Command Block 1.1.0 with 3 servers.",
            "program_dir": "C:\\Program Files\\Command Block",
            "action": "update",
            "refused": None,
            "servers": [
                {"id": "survival", "name": "Survival", "java": "java", "major": 17},
                {"id": "old", "name": "Old pack", "java": "C:\\jdk8\\bin\\java.exe", "major": 8},
                {"id": "broken", "name": "Broken", "java": "C:\\gone\\java.exe", "major": None},
                {"id": "new", "name": "New", "java": "java21", "major": 21},
            ],
        }
    ]
    window = make(qapp, monkeypatch, wizard=DemoWizard(found=found, java=False))
    # Opened, because one server's Java doesn't run; only that one is ticked.
    boxes = {
        b.text().split("  ")[0]: b
        for b in window.findChildren(QtWidgets.QCheckBox)
        if b.isVisibleTo(window)
    }
    assert set(boxes) == {"Survival", "Old pack", "Broken"}  # New already has 21
    assert [n for n, b in boxes.items() if b.isChecked()] == ["Broken"]
    assert "Install Java 21 from Adoptium" in shown_text(window)
    boxes["Survival"].click()
    press(window, TEXT["update"])
    body = window.wizard.started[0]
    assert body["java_servers"] == ["broken", "survival"]
    assert body["install_java"] == 21 and body["java_path"] is None


def test_update_with_working_java_folds_the_java_choice_away(qapp, monkeypatch):
    found = [
        {
            "describe": "x",
            "program_dir": "C:\\x",
            "action": "update",
            "refused": None,
            "servers": [{"id": "s", "name": "Survival", "java": "java", "major": 17}],
        }
    ]
    window = make(qapp, monkeypatch, wizard=DemoWizard(found=found))
    assert not [b for b in window.findChildren(QtWidgets.QCheckBox) if b.isVisibleTo(window)]
    press(window, TEXT["update"])
    body = window.wizard.started[0]
    assert body["java_servers"] == [] and body["install_java"] is None


def test_the_setup_window_has_the_desktop_apps_look():
    from pathlib import Path

    from installer import app

    for source in Path(app.__file__).parent.glob("*.py"):
        assert "styles.css" not in source.read_text(encoding="utf-8"), source.name
