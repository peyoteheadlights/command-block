"""The Mods page, called Plugins or Add-ons by the server's type: the
installed list with Turn off, Update, Versions and Remove, "Needs you" (the
CurseForge mods to download by hand), the mods other mods need, Update all,
Modrinth search (and Hangar's on plugin servers, CurseForge's on mod
servers), a modpack import (from a file or found on CurseForge), .jar and
datapack files from this PC and GitHub release links, the suggestions
("For your players" in both modes; "Good to have" and "Often used with
your mods" in Technical), the live map's link, Copy to another server, each
add-on's guide and Edit settings (desktop/editor.py).
A Bedrock server's add-ons (behavior and resource packs) are on
their own page, AddonsPage. Changes wait until the server is stopped, as on
the agent; nothing here stops it without a click."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .agent import AgentError
from .anticheat_card import AntiCheatCard
from .deepscan import DeepScanCard, said
from .download_link import LinkCard
from .editor import GuideWindow, pick_file
from .farview_card import FarViewCard
from .fixes import install
from .make_modpack import MakeCard
from .modrinth_card import ModrinthCard
from .overview import card, dot_of, title_of
from .parts import IconButton, InfoDot, Row, Search, Segmented, Switch
from .ui import Page, clock, label, push, refill, size
from .words import mode, text

if TYPE_CHECKING:
    from .window import MainWindow

STATUS = {
    "ok": "mods.status_ok",
    "warn": "mods.status_warn",
    "error": "mods.status_error",
}
DEPENDENCY = ("missing_dependency", "dependency_version")
ATTENTION = ("missing", "incompatible", "disabled", "platform_incompatible")
PACK_FILES = (".mcpack", ".mcaddon", ".mctemplate")
SEARCH = 10  # results asked of Modrinth at a time
ACTIONS = (
    "install",
    "upload",
    "remove",
    "update",
    "rollback",
    "enable",
    "disable",
    "side",
    "players_add",
    "players_remove",
    "quarantine",
    "quarantine_undo",
)
# Server / Players / Both (agent/mods/sides.py): the mark's words, and where it came from.
SIDES = ("server", "players", "both")
PLUGINS = ("paper", "bukkit")
# Plugin servers' suggestion groups, in the order shown.
GROUPS = {
    "starter": "desktop.mods.group_starter",
    "protect": "desktop.mods.group_protect",
    "bedrock": "desktop.mods.group_bedrock",
    "maps": "desktop.mods.group_maps",
    "voice": "desktop.mods.group_voice",
}


def takes(row: dict, paths: list[str]) -> bool:
    """Whether these files, dropped on the window, are the server's add-ons:
    .jar mods or plugins and .zip datapacks, one .mrpack, or Bedrock packs."""
    kinds = {Path(p).suffix.lower() for p in paths}
    caps = row.get("capabilities") or {}
    if caps.get("addons"):
        return kinds <= set(PACK_FILES)
    if caps.get("mods"):
        return kinds <= {".jar", ".zip"} or (len(paths) == 1 and kinds == {".mrpack"})
    return False


def action(name: str) -> str:
    """A history row's action in words ("Turned off"), or as the agent wrote it."""
    key = f"mobile.content.action_{name}"
    return text(key) if name in ACTIONS else name


def pack_lines(pack: dict) -> list[str]:
    """What a modpack holds, read before anything is downloaded, and why it
    can't be imported when it can't."""
    name = f"{pack['name']} {pack.get('version') or ''}".strip()
    loader = " ".join(x for x in (pack.get("type_name"), pack.get("loader_version")) if x)
    lines = [
        f"{text('pack.name')}: {name}",
        f"{text('pack.minecraft')}: {pack.get('minecraft_version') or text('state.unknown')}",
        f"{text('pack.loader')}: {loader or text('state.unknown')}",
        f"{text('pack.files')}: "
        + text("pack.files_value", count=pack["download_count"], size=size(pack["download_bytes"])),
    ]
    refused = [
        f"{f['name']}: {f.get('reason') or ''}"
        for f in pack.get("files") or []
        if f["status"] == "refused"
    ]
    if pack.get("client_only"):
        lines.append(text("pack.client_only", names=", ".join(pack["client_only"])))
    if pack.get("needs_you"):
        lines.append(text("desktop.pack.needs_you", names=names(pack["needs_you"], "name")))
    if pack.get("skipped_overrides"):
        lines.append(text("pack.skipped_extras", names=", ".join(pack["skipped_overrides"])))
    if pack.get("plugins_to_get"):
        lines.append(text("pack.plugins_to_get", names=", ".join(pack["plugins_to_get"])))
    if pack.get("own_jars"):
        lines.append(text("pack.own_jars", names=", ".join(pack["own_jars"])))
    if not pack.get("can_import"):
        return [text("pack.cant_import"), *pack.get("problems", []), *refused]
    return lines + refused


def pack_choice(hit: dict) -> str:
    """One modpack search result on one line: site, loader and newest
    Minecraft version, downloads, and what Modrinth was told it holds."""
    made_for = " ".join([*(hit.get("loaders") or []), hit.get("minecraft_version") or ""]).strip()
    parts = [
        hit.get("title") or "",
        hit.get("source_name") or "",
        made_for,
    ]
    if hit.get("downloads") is not None:
        parts.append(text("pack.downloads", count=f"{hit['downloads']:,}"))
    if hit.get("server_side") == "unsupported":
        parts.append(text("pack.players_only"))
    parts += hit.get("disclosures") or []
    return "  ·  ".join(p for p in parts if p)


def find_pack(window: Any, query: str, server_id: str, say: Callable, read: Callable) -> None:
    """Search Modrinth and CurseForge modpacks, pick one, and read it like a
    file (``read`` gets what the agent read). Nothing changes on a server."""
    agent = window.agent

    def offer(found: dict) -> None:
        hits = found.get("hits") or []
        problems = " ".join(found.get("problems") or [])
        if not hits:
            say(" ".join([text("mods.nothing_found"), problems]).strip())
            return
        say(problems)
        picked = window.pick(
            text("pack.find"), text("pack.find_pick"), [pack_choice(h) for h in hits]
        )
        if picked is None:
            return
        hit = hits[picked]
        body = {"project": hit["project_id"], "server_id": server_id}
        site = "curseforge" if hit.get("source") == "curseforge" else "modrinth"
        say(text("pack.reading"))
        window.run(
            lambda: agent.call("POST", f"/modpacks/{site}", body, slow=True),
            read,
            lambda exc: say(str(exc)),
        )

    say(text("mods.searching"))
    window.run(
        lambda: agent.call("GET", f"/modpacks/search?q={quote(query)}&limit=10"),
        offer,
        lambda exc: say(str(exc)),
    )


def inset_row() -> tuple[QFrame, QHBoxLayout]:
    """One line of a card that is a box already: a tinted strip, no box."""
    row = QFrame()  # a QFrame draws the style sheet's background, a QWidget doesn't
    row.setProperty("kind", "row")
    h = QHBoxLayout(row)
    h.setContentsMargins(12, 8, 8, 8)
    return row, h


def names(items: list[dict], key: str = "title") -> str:
    return ", ".join(str(i.get(key) or i.get("name") or "") for i in items)


def held(update: dict) -> str:
    return text("mobile.content.update_all_held", when=clock(update["held_until"]))


class SharePage(Page):
    """What the modpack cards (make, download link, Modrinth) need from the
    page they sit on."""

    def may(self, permission: str) -> bool:
        return self.window_.may(self.row["id"], permission)

    def said(self, exc: Exception) -> None:
        self.say(str(exc))

    def run_here(
        self,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[AgentError], None] | None = None,
    ) -> None:
        here = self.window_.still_on(self.row["id"])
        self.window_.run(work, here(done), here(failed or self.said))


class ModsPage(SharePage):
    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.data: dict = {}
        self.guides: dict[str, dict] = {}  # by the add-on's file name
        self.query = ""
        self.offset = 0
        self.searches = 0  # the newest search, so an older answer is dropped

        self.stop_row = QWidget()
        h = QHBoxLayout(self.stop_row)
        h.setContentsMargins(0, 0, 0, 0)
        self.stop_words = label(kind="problem")
        self.stop = push(text("action.stop"))
        self.stop.clicked.connect(lambda: window.server_action(self.row["id"], "stop"))
        h.addWidget(self.stop_words, 1)
        h.addWidget(self.stop)
        self.column.addWidget(self.stop_row)
        self.problems = label(kind="problem")
        self.column.addWidget(self.problems)
        # Its jars are copies: the server folder's drive can't link to the store.
        self.separate = label(text("mods.stored_separately"), "sub")
        self.column.addWidget(self.separate)

        # The modpack this server came from: Modpack update and Unlink
        # (agent/linkedpack.py).
        self.linked_card, layout = card(text("linked.title"))
        self.linked_words = label(kind="sub")
        self.linked_update = push(text("linked.update"), "primary")
        self.linked_update.clicked.connect(self.preview_pack_update)
        self.linked_unlink = push(text("linked.unlink"), "plain")
        self.linked_unlink.clicked.connect(self.unlink_pack)
        self.linked_buttons = QWidget()
        line = QHBoxLayout(self.linked_buttons)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.linked_update)
        line.addWidget(self.linked_unlink)
        line.addStretch()
        layout.addWidget(self.linked_words)
        layout.addWidget(self.linked_buttons)
        self.column.addWidget(self.linked_card)
        # Still fit?: after a mod or version change, the mods that need a
        # different version (ticked, run as one Update all), the ones with
        # none and the ones nothing said about (agent/mods/fit.py).
        self.fit_card, layout = card(text("fit.title"))
        self.fit_words = label(kind="sub")
        self.fit_rows = QVBoxLayout()
        self.fit_ticks: list[tuple[QCheckBox, dict]] = []
        self.fit_change = push(text("fit.change"), "primary")
        self.fit_change.clicked.connect(self.change_fit)
        hide = push(text("fit.hide"), "plain")
        hide.clicked.connect(
            lambda: self.ask("POST", "/mods/fit/hide", lambda _r: self.changed(), self.said)
        )
        self.fit_buttons = QWidget()
        line = QHBoxLayout(self.fit_buttons)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.fit_change)
        line.addWidget(hide)
        line.addStretch()
        layout.addWidget(self.fit_words)
        layout.addLayout(self.fit_rows)
        layout.addWidget(self.fit_buttons)
        self.column.addWidget(self.fit_card)

        # The same mod twice, or mods that do the same job, with which one
        # to turn off when the facts say (agent/mods/overlap.py).
        self.same_card, layout = card(text("same.title"))
        self.same_rows = QVBoxLayout()
        layout.addLayout(self.same_rows)
        self.column.addWidget(self.same_card)

        # CurseForge mods whose authors keep them from other apps: their
        # page, and the window takes the file when it's dropped.
        self.needs_you_card, layout = card("", box=False)
        self.needs_you_words = label(kind="sub")
        self.needs_you_rows = QVBoxLayout()
        layout.addWidget(self.needs_you_words)
        layout.addLayout(self.needs_you_rows)
        self.column.addWidget(self.needs_you_card)

        self.missing_card, layout = card("")
        self.missing_words = label(kind="sub")
        self.missing_rows = QVBoxLayout()
        self.install_missing = push("", "primary")
        self.install_missing.clicked.connect(self.plan_missing)
        layout.addWidget(self.missing_words)
        layout.addLayout(self.missing_rows)
        line = QHBoxLayout()
        line.addWidget(self.install_missing)
        line.addStretch()
        layout.addLayout(line)
        self.column.addWidget(self.missing_card)

        # The list has no box of its own: each mod is one.
        self.list_card, layout = card("", box=False)
        self.needs = label(kind="sub")
        buttons = QHBoxLayout()
        self.update_all = push("", "tonal")
        self.update_all.clicked.connect(self.plan_update_all)
        # Dashed: files can also be dropped on the window (the dot says so).
        self.add_file = push("", "dashed")
        self.add_file.clicked.connect(self.pick_jar)
        self.drop_hint = InfoDot("")
        self.copy = push("")
        self.copy.clicked.connect(self.copy_to)
        self.maps = QHBoxLayout()
        buttons.addWidget(self.update_all)
        buttons.addWidget(self.add_file)
        buttons.addWidget(self.drop_hint)
        buttons.addWidget(self.copy)
        buttons.addLayout(self.maps)
        buttons.addStretch()
        self.link_row = QWidget()
        line = QHBoxLayout(self.link_row)
        line.setContentsMargins(0, 0, 0, 0)
        self.link_box = QLineEdit()
        self.link_box.setMaxLength(500)
        self.link_box.returnPressed.connect(self.read_link)
        self.read = push("")
        self.read.clicked.connect(self.read_link)
        line.addWidget(self.link_box, 1)
        line.addWidget(self.read)
        # Server / Players / Both filter, and the same marks on every server.
        self.side_filter = "all"
        self.everywhere_found: dict | None = None
        self.sides_row = QWidget()
        line = QHBoxLayout(self.sides_row)
        line.setContentsMargins(0, 0, 0, 0)
        self.filters = Segmented(
            [(k, text(f"sides.{k}")) for k in ("all", *SIDES)], "all", self.pick_side
        )
        self.everywhere = Switch(text("sides.all_servers"))
        self.everywhere.toggled.connect(lambda _on: self.show_rows())
        self.everywhere_words = label(text("sides.all_servers"), "sub")
        line.addWidget(self.filters)
        line.addStretch()
        line.addWidget(self.everywhere_words)
        line.addWidget(self.everywhere)
        self.rows = QVBoxLayout()
        layout.addWidget(self.needs)
        layout.addLayout(buttons)
        layout.addWidget(self.link_row)
        layout.addWidget(self.sides_row)
        layout.addLayout(self.rows)
        self.column.addWidget(self.list_card)

        # Server / Players / Both: mods that need one on the other side, and
        # the player-only folder the server never loads (agent/mods/sides.py).
        self.odd = label(kind="problem")
        self.column.addWidget(self.odd)
        self.player_only_card, layout = card(
            text("sides.players_title"), "sides.players_intro", box=False
        )
        self.player_only_rows = QVBoxLayout()
        layout.addLayout(self.player_only_rows)
        self.add_for_players = push(text("sides.players_add"))
        self.add_for_players.clicked.connect(self.pick_for_players)
        line = QHBoxLayout()
        line.addWidget(self.add_for_players)
        line.addStretch()
        layout.addLayout(line)
        # Two backup options for the folder (owner's server settings).
        self.back_up_players = QCheckBox(text("sides.option_backup"))
        self.skip_listed = QCheckBox(text("sides.option_skip_listed"))
        for box in (self.back_up_players, self.skip_listed):
            box.clicked.connect(self.save_player_options)
            layout.addWidget(box)
        self.column.addWidget(self.player_only_card)

        # What friends add to their own game; never put on the server.
        self.players_card, layout = card("", "desktop.mods.for_players_intro")
        self.players_rows = QVBoxLayout()
        layout.addLayout(self.players_rows)
        self.column.addWidget(self.players_card)

        # Technical: the hand-checked lists, each checked against this server.
        self.ideas_card, layout = card("", box=False)
        self.ideas_rows = QVBoxLayout()
        layout.addLayout(self.ideas_rows)
        self.column.addWidget(self.ideas_card)

        # No Search button: Enter in the field searches.
        self.search_card, layout = card("", words=" ", box=False)
        self.search_hint = dot_of(self.search_card)
        line = QHBoxLayout()
        self.search_box = Search("")
        self.search_box.setMaxLength(100)
        self.search_box.returnPressed.connect(self.search)
        line.addWidget(self.search_box, 1)
        self.hits_widget = QWidget()
        self.hits = QVBoxLayout(self.hits_widget)
        self.hits.setContentsMargins(0, 0, 0, 0)
        self.more = push("", "plain")
        self.more.clicked.connect(lambda: self.search(more=True))
        layout.addLayout(line)
        layout.addWidget(self.hits_widget)
        layout.addWidget(self.more)
        self.column.addWidget(self.search_card)

        self.pack_card, layout = card("", "pack.into_intro")
        choose = push("")
        choose.clicked.connect(self.pick_pack)
        layout.addWidget(choose)
        line = QHBoxLayout()
        self.pack_box = QLineEdit()
        self.pack_box.setMaxLength(100)
        self.pack_box.returnPressed.connect(self.find_pack)
        find = push("")
        find.clicked.connect(self.find_pack)
        line.addWidget(self.pack_box, 1)
        line.addWidget(find)
        layout.addLayout(line)
        self.column.addWidget(self.pack_card)

        # The anti-cheat picker (the Protection card's anti-cheat line opens it).
        self.anticheat_card = AntiCheatCard(self)
        self.column.addWidget(self.anticheat_card.frame)
        # Make a modpack from this server and share it.
        self.make_card = MakeCard(self)
        self.column.addWidget(self.make_card.frame)
        # The download link and the server resource pack.
        self.link_card = LinkCard(self)
        self.column.addWidget(self.link_card.frame)
        # Sign in with Modrinth and put the modpack on it.
        self.modrinth_card = ModrinthCard(self)
        self.column.addWidget(self.modrinth_card.frame)
        # Far view: Off / Distant Horizons / Voxy, and the night load.
        self.farview_card = FarViewCard(self)
        self.column.addWidget(self.farview_card.frame)

        self.checks_card, layout = card(text("mods.about_checks"))
        self.checks = label(kind="sub")
        layout.addWidget(self.checks)
        self.column.addWidget(self.checks_card)

        self.scan_card, layout = card("")
        scan_intro = label(kind="sub")
        self.scan_summary = label(kind="sub")
        self.scan_rows = QVBoxLayout()
        self.quarantine = QVBoxLayout()
        self.scan_again = push("")
        self.scan_again.clicked.connect(self.scan_jars)
        self.weekly = QCheckBox()
        self.weekly.clicked.connect(lambda on: self.scan_options(weekly=on))
        self.on_change = QCheckBox()
        self.on_change.clicked.connect(lambda on: self.scan_options(on_change=on))
        self.before_start = QCheckBox()
        self.before_start.clicked.connect(lambda on: self.scan_options(before_start=on))
        self.ask_first = QCheckBox()
        self.ask_first.clicked.connect(lambda on: self.scan_options(ask_first=on))
        self.hold_label = label("", "sub")
        self.hold_days = QSpinBox()
        self.hold_days.setRange(0, 14)
        self.hold_days.setKeyboardTracking(False)  # one save after typing, not per key
        self.hold_days.valueChanged.connect(lambda days: self.scan_options(update_hold_days=days))
        # Hidden until the scan settings arrive, so it never shows 0 days first.
        self.hold_label.hide()
        self.hold_days.hide()
        layout.addWidget(scan_intro)
        layout.addWidget(self.scan_summary)
        layout.addLayout(self.scan_rows)
        layout.addLayout(self.quarantine)
        for control in (
            self.scan_again,
            self.weekly,
            self.on_change,
            self.before_start,
            self.ask_first,
            self.hold_label,
            self.hold_days,
        ):
            layout.addWidget(control)
        self.column.addWidget(self.scan_card)
        self.deep = DeepScanCard(self)
        self.column.addWidget(self.deep.frame)

        self.history_card, layout = card("")
        self.history = QVBoxLayout()
        layout.addLayout(self.history)
        self.column.addWidget(self.history_card)
        self.column.addStretch()
        for hidden in (
            self.stop_row,
            self.problems,
            self.needs_you_card,
            self.linked_card,
            self.odd,
            self.player_only_card,
            self.fit_card,
            self.same_card,
            self.missing_card,
            self.more,
            self.copy,
            self.players_card,
            self.ideas_card,
        ):
            hidden.hide()
        # Words that differ between Simple and Technical, set again on each load.
        self.wording: list[tuple[Callable[[str], None], str]] = [
            (title_of(self.missing_card).setText, "deps.title"),
            (self.update_all.setText, "mobile.content.update_all"),
            (self.add_file.setText, "mobile.content.add_file"),
            (self.link_box.setPlaceholderText, "desktop.mods.link_placeholder"),
            (self.link_box.setAccessibleName, "desktop.mods.link_placeholder"),
            (self.read.setText, "desktop.mods.link_read"),
            (self.drop_hint.say, "desktop.mods.drop"),
            (title_of(self.search_card).setText, "mobile.content.search_title"),
            (self.search_box.setPlaceholderText, "mods.search_placeholder"),
            (self.search_box.setAccessibleName, "mods.search_label"),
            (self.more.setText, "mobile.content.more"),
            (title_of(self.pack_card).setText, "pack.into_title"),
            (dot_of(self.pack_card).say, "pack.into_intro"),
            (choose.setText, "mobile.content.modpack_choose"),
            (self.pack_box.setPlaceholderText, "pack.find_placeholder"),
            (self.pack_box.setAccessibleName, "pack.find_placeholder"),
            (find.setText, "pack.find"),
            (title_of(self.needs_you_card).setText, "desktop.mods.needs_you"),
            (self.needs_you_words.setText, "desktop.mods.needs_you_intro"),
            (title_of(self.history_card).setText, "mods.change_history"),
            (title_of(self.scan_card).setText, "jarscan.title"),
            (scan_intro.setText, "jarscan.intro"),
            (self.scan_again.setText, "jarscan.check_again"),
            (self.weekly.setText, "jarscan.weekly"),
            (self.on_change.setText, "jarscan.on_change"),
            (self.before_start.setText, "jarscan.before_start"),
            (self.ask_first.setText, "jarscan.ask_first"),
            (self.hold_label.setText, "jarscan.hold_days"),
            (self.copy.setText, "desktop.mods.copy"),
            (title_of(self.players_card).setText, "desktop.mods.for_players"),
            (dot_of(self.players_card).say, "desktop.mods.for_players_intro"),
            (dot_of(self.player_only_card).say, "sides.players_intro"),
            (title_of(self.ideas_card).setText, "desktop.mods.good_to_have"),
            (self.everywhere_words.setText, "sides.all_servers"),
            *((b.setText, f"sides.{k}") for k, b in self.filters.buttons.items()),
        ]

    # ------------------------------------------------------------ loading
    @property
    def can_change(self) -> bool:
        """Mods change only while the server is stopped, and only for an
        account allowed to; until /mods answers, the state isn't known."""
        return self.may("mods.manage") and "change" in (self.data.get("can") or [])

    def running_ways(self, mod: dict | None = None) -> list[str]:
        """How a change can be made while the server runs: "live" reloads
        plugins with PlugManX (Technical mode only), "restart" warns players,
        stops, changes and starts. Empty when it is stopped or not allowed."""
        if self.can_change or not self.may("mods.manage"):
            return []
        ways = []
        reload = self.data.get("live_reload") or {}
        mine = mod is None or (
            mod.get("loader") != "paper" and (mod.get("mod_id") or "").lower() != "plugmanx"
        )
        if mode["technical"] and reload.get("ready") and reload.get("allowed") and mine:
            ways.append("live")
        if "stop" in (self.data.get("can") or []) and self.may("server.control"):
            ways.append("restart")
        return ways

    def way(self, mod: dict | None = None) -> str | bool | None:
        """None when the server is stopped (the usual change), else "live" or
        "restart" as picked, or False when cancelled."""
        if self.can_change:
            return None
        ways = self.running_ways(mod)
        if "live" in ways:
            box = QMessageBox(
                QMessageBox.Icon.Warning,
                text("mods.live.title"),
                text("mods.live.warning"),
                parent=self.window_,
            )
            live = box.addButton(text("mods.live.reload"), QMessageBox.ButtonRole.AcceptRole)
            restart = None
            if "restart" in ways:
                restart = box.addButton(text("mods.live.restart"), QMessageBox.ButtonRole.YesRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is live:
                return "live"
            if restart is None or box.clickedButton() is not restart:
                return False
        elif "restart" not in ways:
            return None  # the agent says "stop the server first"
        return "restart" if self.window_.restart_countdown() else False

    def ran(self, result: dict) -> list[str]:
        """What a live or restart change adds to its toast."""
        words = [result["loaded_detail"]] if result.get("loaded_detail") else []
        if result.get("server_started") is False:
            words.append(text("mods.live.not_started"))
        return words

    def load(self) -> None:
        for set_words, key in self.wording:
            set_words(text(key))
        self.data = {}
        self.query, self.offset = "", 0
        self.searches += 1
        self.search_box.clear()
        refill(self.hits, [])
        self.more.hide()
        manage = self.may("mods.manage")
        for widget in (self.search_card, self.add_file, self.update_all, self.link_row):
            widget.setVisible(manage)
        caps = self.row.get("capabilities") or {}
        if caps.get("hangar"):
            title_of(self.search_card).setText(text("desktop.mods.search_both"))
        if caps.get("curseforge"):
            title_of(self.search_card).setText(text("desktop.mods.search_curseforge"))
        self.link_box.clear()
        self.pack_card.setVisible(manage and self.may("settings.server"))
        self.checks_card.setVisible(mode["technical"])
        self.missing_card.hide()
        self.needs.setText(text("deps.checking"))
        self.after_change()
        technical = "true" if mode["technical"] else "false"
        self.ask(
            "GET",
            f"/suggestions?technical={technical}",
            self.show_ideas,
            lambda _e: None,
            slow=True,
        )
        self.guides = {}
        self.ask("GET", "/guides", self.show_guides, lambda _e: None)
        self.deep.load()
        self.targets: list[dict] = []
        self.copy.hide()
        if manage:
            self.ask("GET", "/mods/copy", self.show_targets, lambda _e: None)

    def show_guides(self, found: dict) -> None:
        self.guides = {g["filename"]: g for g in found.get("guides") or []}
        if self.data:
            self.show_list(self.data)

    def changed(self) -> None:
        # The feed says something changed: the list, not Modrinth's names.
        self.ask("GET", "/mods", self.show_list)
        self.ask("GET", "/mods/history?limit=15", self.show_history, lambda _e: None)
        self.ask("GET", "/mods/scan", self.show_scan, lambda _e: None)

    def after_change(self) -> None:
        self.changed()
        self.ask("GET", "/mods/dependencies", self.show_needs, self.needs_failed, slow=True)

    def show_list(self, data: dict) -> None:
        self.data = data
        mods = data.get("mods") or []
        plugins = self.row.get("content") == "plugins"
        title_of(self.list_card).setText(
            f"{text('page.plugins')} · {len(mods)}"
            if plugins
            else text(
                "mods.installed.one" if len(mods) == 1 else "mods.installed.other", count=len(mods)
            )
        )
        can = data.get("can") or []
        reload = data.get("live_reload") or {}
        self.stop_words.setText(
            " ".join(
                [text("mobile.content.stop_first")]
                + ([text("mods.live.or_restart")] if "restart" in self.running_ways() else [])
                + (
                    [reload["reason"]]
                    if mode["technical"] and reload.get("can_install") and reload.get("reason")
                    else []
                )
            )
        )
        # Off but busy (a restore, say) isn't "stop it first".
        off = data.get("label") in ("offline", "crashed")
        self.stop_row.setVisible("change" not in can and not off and self.may("mods.manage"))
        self.stop.setVisible("stop" in can and self.may("server.control"))
        others = [
            p["detail"] for p in data.get("problems") or [] if p.get("kind") not in DEPENDENCY
        ]
        self.problems.setText(
            "\n".join(
                [
                    text(
                        "mods.problems.one" if len(others) == 1 else "mods.problems.other",
                        count=len(others),
                    )
                ]
                + [f"• {p}" for p in others[:6]]
            )
        )
        self.problems.setVisible(bool(others))
        self.separate.setVisible(data.get("stored_separately") is True)
        # The search results' Install buttons too: the server may have stopped since.
        for button in [
            self.add_file,
            self.read,
            self.install_missing,
            *self.hits_widget.findChildren(QPushButton),
        ]:
            button.setEnabled(self.can_change or bool(self.running_ways()))
        self.update_all_ready()
        self.show_linked(data.get("modpack"))
        self.make_card.show(self.row)
        self.link_card.show(self.row)
        self.modrinth_card.show(self.row)
        self.anticheat_card.show(self.row)
        self.farview_card.show(self.row)
        self.show_sides(data)
        self.show_fit(data.get("fit"))
        self.show_same(data.get("overlaps") or [])
        needs = data.get("needs_you") or []
        self.needs_you_card.setVisible(bool(needs))
        refill(self.needs_you_rows, [self.need_row(n) for n in needs])
        # Plugins only ever run on the server, so the filter is for mods.
        self.sides_row.setVisible(not plugins)
        self.show_rows()
        self.search_hint.say(
            text(
                "mobile.content.search_hint",
                type=self.row.get("type_name") or text("state.unknown"),
                version=data.get("minecraft_version") or text("state.unknown"),
            )
        )
        limits = " ".join(data.get("limitations") or [])
        self.checks.setText(
            f"{data.get('claim') or ''}. {data.get('claim_note') or ''}\n\n"
            + text("mods.limits", limits=limits)
        )

    def mod_row(self, mod: dict) -> QWidget:  # noqa: C901
        row = Row()
        h = row.line
        manage = self.may("mods.manage")
        newer = mod.get("update_available")
        words = QVBoxLayout()
        words.addWidget(label(mod.get("name") or mod["filename"], "step"))
        status = STATUS.get(mod.get("status") or "", "state.unknown")
        version = mod.get("version") or text("state.unknown")
        # The version it has and the one it can get: 0.12.1 → 0.13.0
        parts = [f"{version} → {newer['latest_version']}" if newer else version]
        if mod.get("enabled"):
            parts.append(text(status))
        elif not manage:  # with a switch on the row, the switch says it is off
            parts.append(text("mods.status_off"))
        if mode["technical"]:
            parts += [mod.get("mod_id"), mod.get("minecraft_range"), mod.get("source_name")]
        words.addWidget(label("  ·  ".join(p for p in parts if p), "sub"))
        if mod.get("source") in ("file", "github"):
            words.addWidget(label(text("desktop.mods.not_checked"), "muted"))
        elif mod.get("checked_with") == "sha1":
            words.addWidget(label(text("desktop.mods.checked_sha1"), "muted"))
        if mod.get("added_by_you"):
            words.addWidget(label(text("linked.added_by_you"), "muted"))
        if mod.get("used_by"):
            words.addWidget(
                label(text("mods.used_by_roleplay", names=", ".join(mod["used_by"])), "muted")
            )
        side = self.side_words(mod)
        if side:
            words.addWidget(label(side, "muted"))
        for issue in (mod.get("issues") or [])[:2]:
            words.addWidget(
                label(issue["detail"], "problem" if issue.get("severity") == "error" else "sub")
            )
        if newer and newer.get("held_until"):
            words.addWidget(
                label(text("mods.update_held", when=clock(newer["held_until"])), "muted")
            )
        h.addLayout(words, 1)
        name = mod.get("name") or mod["filename"]
        if manage:
            if newer:
                update = IconButton("update", text("mods.update"), "accent")
                update.setAccessibleName(f"{text('mods.update')}: {name}")
                update.setEnabled(self.can_change or bool(self.running_ways(mod)))
                update.clicked.connect(lambda: self.update_mod(mod))
                h.addWidget(update)
            # The switch turns the mod on or off at once, like the button did.
            on = bool(mod.get("enabled"))
            turn = Switch(f"{text('mods.turn_off' if on else 'mods.turn_on')}: {name}")
            turn.setChecked(on)
            turn.setEnabled(self.can_change or bool(self.running_ways(mod)))
            turn.toggled.connect(lambda now: self.turn(mod, now))
            h.addWidget(turn)
        guide = self.guides.get(mod["filename"])
        if guide:
            read = push(text("desktop.guide.open"), "plain")
            read.setAccessibleName(f"{read.text()}: {name}")
            read.clicked.connect(lambda: GuideWindow(self, guide).open())
            h.addWidget(read)
        if manage:
            remove = IconButton("remove", text("mods.remove"), "danger")
            remove.setAccessibleName(f"{text('mods.remove')}: {name}")
            remove.setEnabled(self.can_change or bool(self.running_ways(mod)))
            remove.clicked.connect(lambda: self.remove(mod))
            h.addWidget(remove)
        more = IconButton("more", text("desktop.more"))
        more.setAccessibleName(f"{text('desktop.more')}: {name}")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        actions: list[tuple[str, Callable[[], None]]] = []
        if mod.get("mod_id"):
            actions.append(("mobile.content.versions", lambda: self.versions(mod)))
        if self.may("mods.manage"):
            actions.append(
                ("desktop.files.edit_settings", lambda: pick_file(self, mod["filename"], name))
            )
        if self.may("mods.manage") and mod.get("side") and mod.get("loader") not in PLUGINS:
            for side in SIDES:
                # Players moves the jar out of the mods folder: the server must be
                # stopped. Offered even when it's marked Players: it's still in mods.
                if side == "players" and self.can_change or side not in (mod["side"], "players"):
                    actions.append((f"sides.mark_{side}", partial(self.mark, mod, side)))
        for key, do in actions:
            menu.addAction(text(key)).triggered.connect(lambda _=False, d=do: d())
        more.setMenu(menu)
        more.setVisible(bool(actions))
        h.addWidget(more)
        return row

    def need_row(self, need: dict) -> QWidget:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        name = need.get("name") or need.get("filename") or ""
        words.addWidget(label(name, "step"))
        words.addWidget(
            label(text("desktop.mods.needs_you_file", file=need.get("filename")), "sub")
        )
        h.addLayout(words, 1)
        if need.get("page"):
            open_it = push(text("desktop.mods.open_curseforge"), "primary")
            open_it.setAccessibleName(f"{open_it.text()}: {name}")
            open_it.clicked.connect(lambda: self.window_.pc.open_link(need["page"]))
            h.addWidget(open_it)
        if self.may("mods.manage"):
            drop = push(text("desktop.mods.needs_you_remove"), "plain")
            drop.setAccessibleName(f"{drop.text()}: {name}")
            drop.clicked.connect(
                lambda: self.ask(
                    "POST",
                    "/mods/needs-you/dismiss",
                    lambda _r: self.changed(),
                    self.said,
                    body={"project": need["project"]},
                )
            )
            h.addWidget(drop)
        return row

    def show_history(self, data: dict) -> None:
        rows = []
        for h in (data.get("history") or [])[:15]:
            change = ""
            if h.get("old_version") or h.get("new_version"):
                change = f"  {h.get('old_version') or '-'} → {h.get('new_version') or '-'}"
            result = (
                "" if h.get("result") == "ok" else f"  ·  {text('mobile.content.result_failed')}"
            )
            rows.append(
                label(
                    f"{clock(h.get('ts'))}  ·  {h.get('user') or '-'}  ·  {action(h['action'])}  "
                    f"{h.get('mod_name') or h.get('mod_id') or ''}{change}{result}",
                    "sub",
                )
            )
        refill(self.history, rows or [label(text("mods.no_history"), "sub")])

    # ------------------------------------------------------------ jar check
    def show_scan(self, report: dict) -> None:
        manage = self.may("mods.manage")
        summary = report.get("summary") or {}
        self.scan_summary.setText(
            text("jarscan.summary", when=clock(report["checked_at"]), **summary)
            if report.get("checked_at")
            else text("jarscan.not_yet")
        )
        rows: list[QWidget] = []
        for jar in report.get("jars") or []:
            lines = [f"{jar['filename']}: {text(jar['words'], **jar.get('values') or {})}"]
            lines += [said(f) for f in (jar.get("findings") or []) + (jar.get("notes") or [])]
            if not jar.get("changed_outside"):
                rows.append(label("\n".join(lines), "sub"))
                continue
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            lines.append(text("jarscan.changed"))
            h.addWidget(label("\n".join(lines), "problem"), 1)
            if manage:
                ok = push(text("jarscan.changed_ok"), "plain")
                ok.setAccessibleName(f"{ok.text()}: {jar['filename']}")
                ok.clicked.connect(lambda _=False, name=jar["filename"]: self.said_ok(name))
                h.addWidget(ok)
            rows.append(row)
        refill(self.scan_rows, rows)
        self.deep.jars([jar["filename"] for jar in report.get("jars") or []])
        rows = []
        if report.get("quarantine"):
            rows.append(label(text("jarscan.quarantine")))
        for item in report.get("quarantine") or []:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            found = "\n".join(said(f) for f in item.get("findings") or [])
            when = text("jarscan.quarantined", when=clock(item.get("at")))
            h.addWidget(label(f"{item['filename']}\n{found}\n{when}", "sub"), 1)
            if manage:
                back = push(text("jarscan.undo"), "plain")
                back.setAccessibleName(f"{back.text()}: {item['filename']}")
                back.clicked.connect(lambda _=False, i=item: self.put_back(i))
                h.addWidget(back)
            rows.append(row)
        refill(self.quarantine, rows)
        self.scan_again.setVisible(manage)
        boxes = (
            (self.weekly, "weekly"),
            (self.on_change, "on_change"),
            (self.before_start, "before_start"),
            (self.ask_first, "ask_first"),
        )
        for box, key in boxes:
            box.setChecked(bool(report.get(key)))
            box.setVisible(manage)
        # Only the owner can turn off the automatic stop or change the update hold.
        owner = manage and self.window_.role in (None, "owner")
        self.ask_first.setVisible(owner)
        self.hold_days.blockSignals(True)
        self.hold_days.setValue(int(report.get("update_hold_days", 3)))
        self.hold_days.blockSignals(False)
        self.hold_label.setVisible(owner)
        self.hold_days.setVisible(owner)

    def scan_jars(self) -> None:
        self.scan_summary.setText(text("jarscan.checking"))
        self.ask("POST", "/mods/scan", self.scanned, self.said, slow=True)

    def scanned(self, report: dict) -> None:
        self.show_scan(report)
        self.changed()

    def said_ok(self, filename: str) -> None:
        body = {"filename": filename}
        self.ask("POST", "/mods/scan/changed", self.show_scan, self.said, body=body)

    def scan_options(self, **change: bool | int) -> None:
        self.ask("POST", "/mods/scan/options", self.show_scan, self.said, body=change)

    def put_back(self, item: dict) -> None:
        def done(_r: dict) -> None:
            self.say(text("jarscan.undone", name=item["filename"]))
            self.changed()

        self.ask("POST", "/mods/scan/undo", done, self.said, body={"id": item["id"]})

    # ------------------------------------------------------------ what mods need
    def show_needs(self, report: dict) -> None:
        items = report.get("items") or []
        attention = [
            i for i in items if i.get("kind") == "required" and i.get("status") in ATTENTION
        ]
        missing = [i for i in attention if i.get("status") == "missing"]
        lookup = report.get("lookup_error") or ""
        self.needs.setText(lookup or ("" if attention else text("deps.all_ok")))
        self.needs.setVisible(bool(self.needs.text()))
        self.missing_card.setVisible(bool(attention))
        count = len(missing)
        self.missing_words.setText(
            text("deps.missing.one" if count == 1 else "deps.missing.other", count=count)
            if count
            else text("deps.problems")
        )
        rows = []
        for item in attention:
            needed_by = ", ".join(dict.fromkeys(r["name"] for r in item.get("required_by") or []))
            status = f"deps.status_{item['status']}"
            facts = [text("deps.required_by", names=needed_by)]
            if item.get("range_text"):
                facts.append(text("deps.version", range=item["range_text"]))
            if item.get("reason"):
                facts.append(item["reason"])
            rows.append(label(f"{item['name']}  ·  {text(status)}  ·  {' '.join(facts)}"))
        refill(self.missing_rows, rows)
        self.install_missing.setText(text("deps.install_missing", n=count))
        self.install_missing.setVisible(bool(count) and self.may("mods.manage"))
        self.install_missing.setEnabled(self.can_change)

    def needs_failed(self, exc: Exception) -> None:
        self.needs.setText(f"{text('deps.check_failed')} {exc}")
        self.needs.show()

    def plan_missing(self) -> None:
        sid = self.row["id"]

        def refresh() -> None:  # once the install has answered, if still on this server
            if self.window_.server_id == sid:
                self.after_change()

        self.say(text("deps.planning"))
        self.ask(
            "POST",
            "/mods/dependencies/plan",
            lambda plan: install(self.window_, sid, plan, self.say, refresh),
            self.said,
            body={},
            slow=True,
        )

    # ------------------------------------------------------------ one mod
    def turn(self, mod: dict, on: bool) -> None:
        how = self.way(mod)
        if how is False:
            self.changed()  # the list again, so the switch shows what is true
            return

        def done(result: dict) -> None:
            now = result["mod"]
            name = now.get("name") or now["filename"]
            self.say(
                " ".join(
                    [text("mods.turned_on" if on else "mods.turned_off", name=name)]
                    + self.ran(result)
                ),
                None if how else lambda: self.turn(now, not on),
            )
            self.after_change()

        def refused(exc: Exception) -> None:
            self.said(exc)
            self.changed()  # the list again, so the switch shows what is true

        self.ask(
            "POST",
            "/mods/enable" if on else "/mods/disable",
            done,
            refused,
            body={"filename": mod["filename"], "how": how},
        )

    def update_mod(self, mod: dict) -> None:
        newer = mod["update_available"]
        name = mod.get("name") or mod["filename"]
        if not self.window_.confirm(
            text("mods.update_title", name=name),
            f"{mod.get('version')} → {newer['latest_version']}\n\n{text('mods.update_archived')}",
            text("mods.update"),
        ):
            return
        how = self.way(mod)
        if how is False:
            return

        def done(result: dict) -> None:
            if how:
                self.say(
                    " ".join(
                        [text("mods.updated_toast", version=result["updated"]["version"])]
                        + self.ran(result)
                    )
                )
                self.after_change()
                return
            back = {
                "mod_id": result["updated"]["mod_id"],
                "archive_path": result["rollback_archive"],
            }
            self.say(
                text("mods.updated_toast", version=result["updated"]["version"]),
                lambda: self.ask(
                    "POST",
                    "/mods/rollback",
                    lambda r: self.rolled_back(r),
                    self.said,
                    body=back,
                ),
            )
            self.after_change()

        self.say(text("mobile.content.working"))
        self.ask(
            "POST",
            "/mods/update",
            done,
            self.said,
            body={"filename": mod["filename"], "version_id": newer["version_id"], "how": how},
            slow=True,
        )

    def rolled_back(self, result: dict) -> None:
        self.say(text("mods.rolled_back", version=result["restored"].get("version")))
        self.after_change()

    def versions(self, mod: dict) -> None:
        name = mod.get("name") or mod["filename"]

        def choose(data: dict) -> None:
            kept = [v for v in data.get("versions") or [] if not v["is_current"] and v["exists"]]
            if not kept:
                self.say(text("mods.no_versions"))
                return
            if not self.can_change:
                lines = [f"{v.get('version') or '-'}  ·  {clock(v['created_at'])}" for v in kept]
                self.say(f"{text('mods.versions_title', name=name)}: {', '.join(lines)}")
                return
            picked = self.window_.pick(
                text("mods.versions_title", name=name),
                text("mods.rollback_body"),
                [f"{v.get('version') or '-'}  ·  {clock(v['created_at'])}" for v in kept],
            )
            if picked is None:
                return
            v = kept[picked]
            self.ask(
                "POST",
                "/mods/rollback",
                self.rolled_back,
                self.said,
                body={"mod_id": mod["mod_id"], "archive_path": v["archive_path"]},
            )

        self.ask("GET", f"/mods/versions/{quote(mod['mod_id'], safe='')}", choose, self.said)

    def remove(self, mod: dict) -> None:
        name = mod.get("name") or mod["filename"]

        def ask_first(impact: dict) -> None:
            lines = [impact["warning"]] if impact.get("warning") else []
            lines += [
                text("mods.needed_by", name=d["name"], requires=d.get("requires") or "")
                for d in impact.get("dependents") or []
            ] or [text("mods.not_needed")]
            lines.append(text("mods.remove_kept"))
            if not self.window_.confirm(
                text("mods.remove_title", name=name), "\n\n".join(lines), text("mods.remove")
            ):
                return
            how = self.way(mod)
            if how is False:
                return

            def done(result: dict) -> None:
                self.say(" ".join([text("mods.removed_toast", name=name)] + self.ran(result)))
                self.after_change()

            self.ask(
                "POST",
                "/mods/remove",
                done,
                self.said,
                body={"filename": mod["filename"], "how": how},
            )

        self.ask("GET", f"/mods/impact?filename={quote(mod['filename'])}", ask_first, self.said)

    # ------------------------------------------------------------ Server / Players / Both
    def side_words(self, mod: dict) -> str:
        """ "For: Both (not sure)" under a mod; nothing for plugins, which
        only ever run on the server."""
        side = mod.get("side")
        if not side or mod.get("loader") in PLUGINS:
            return ""
        words = text("sides.for", side=text(f"sides.{side}"))
        source = mod.get("side_from")
        if source in ("you", "unknown", "modpack", "file"):
            words += " " + text(f"sides.from_{source}")
        elif source:
            site = {"modrinth": "Modrinth", "curseforge": "CurseForge"}.get(source, source)
            words += " " + text("sides.from_site", site=site)
        return words

    def pick_side(self, side: str) -> None:
        self.side_filter = side
        self.show_rows(ask_again=False)

    def show_rows(self, ask_again: bool = True) -> None:
        """This server's mods, or with "On all servers" every server's,
        narrowed to the side picked."""
        if self.everywhere.isChecked() and not self.sides_row.isHidden():
            if self.everywhere_found and not ask_again:
                self.show_everywhere(self.everywhere_found)
                return
            refill(self.rows, [label(text("mobile.common.loading"), "sub")])
            window = self.window_
            here = window.still_on(self.row["id"])
            window.run(
                lambda: window.agent.call("GET", "/mod-sides"),
                here(self.show_everywhere),
                here(self.said),
            )
            return
        mods = self.data.get("mods") or []
        shown = [m for m in mods if self.side_filter in ("all", m.get("side"))]
        refill(
            self.rows,
            [self.mod_row(m) for m in shown]
            or (
                [label(text("sides.none_filtered"), "sub")]
                if mods
                else [label(text("mods.none"), "step"), label(text("mods.none_hint"), "sub")]
            ),
        )

    def show_everywhere(self, found: dict) -> None:
        self.everywhere_found = found
        shown = [r for r in found.get("mods") or [] if self.side_filter in ("all", r["side"])]
        problems = [
            label(text("sides.not_read", name=n["name"], reason=n["detail"]), "problem")
            for n in found.get("not_read") or []
        ]
        refill(
            self.rows,
            [*problems, *(self.everywhere_row(r) for r in shown)]
            or [label(text("sides.none_filtered"), "sub")],
        )

    def everywhere_row(self, item: dict) -> QWidget:
        """One mod with one mark: "For: Server · On: Survival, Creative"."""
        row = Row()
        words = QVBoxLayout()
        words.addWidget(label(item["name"], "step"))
        on = ", ".join(
            s["name"] + (" " + text("sides.not_sure") if s.get("side_from") == "unknown" else "")
            for s in item["servers"]
        )
        side = text("sides.for", side=text(f"sides.{item['side']}"))
        words.addWidget(label(f"{side}  ·  {text('sides.on_servers', servers=on)}", "sub"))
        row.line.addLayout(words, 1)
        return row

    def show_sides(self, data: dict) -> None:
        odd = [o["text"] for o in data.get("odd_setups") or []]
        self.odd.setText("\n".join([text("sides.odd_title"), *(f"• {t}" for t in odd[:6])]))
        self.odd.setVisible(bool(odd))
        files = data.get("player_only") or []
        manage = self.may("mods.manage")
        self.player_only_card.setVisible(bool(files) or manage)
        self.add_for_players.setVisible(manage)
        self.add_for_players.setEnabled(manage)
        chosen = data.get("player_only_options") or {}
        for box, key in ((self.back_up_players, "backup"), (self.skip_listed, "skip_listed")):
            box.setChecked(bool(chosen.get(key, key == "backup")))
            box.setVisible(self.may("settings.server"))
        self.skip_listed.setEnabled(self.back_up_players.isChecked())
        refill(
            self.player_only_rows,
            [self.player_only_row(f) for f in files] or [label(text("sides.players_none"), "sub")],
        )

    def player_only_row(self, item: dict) -> QWidget:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        name = item.get("name") or item["filename"]
        words.addWidget(label(name, "step"))
        kind = text("sides.kind_mod" if item.get("kind") == "mod" else "sides.kind_pack")
        words.addWidget(
            label(
                "  ·  ".join(p for p in (item.get("version"), kind, item["filename"]) if p), "sub"
            )
        )
        if item.get("changed"):
            words.addWidget(label(text("sides.changed"), "problem"))
        if item.get("missing"):
            words.addWidget(label(text("sides.missing"), "problem"))
        h.addLayout(words, 1)
        if item.get("missing"):
            if self.may("mods.manage") and item.get("site") == "modrinth":
                again = push(text("sides.get_again"), "primary")
                again.setAccessibleName(f"{again.text()}: {name}")
                again.clicked.connect(lambda: self.fetch_for_players(item))
                h.addWidget(again)
            return row
        mods_server = self.row.get("content") == "mods"
        if self.may("mods.manage") and item.get("kind") == "mod" and mods_server:
            back = push(text("sides.move_to_server"), "plain")
            back.setAccessibleName(f"{back.text()}: {name}")
            back.setEnabled(self.can_change)
            back.clicked.connect(lambda: self.mark(item, "both"))
            h.addWidget(back)
        if self.may("mods.manage"):
            drop = push(text("mods.remove"), "plain")
            drop.setAccessibleName(f"{drop.text()}: {name}")
            drop.clicked.connect(lambda: self.remove_for_players(item))
            h.addWidget(drop)
        return row

    def mark(self, mod: dict, side: str) -> None:
        name = mod.get("name") or mod["filename"]

        def done(_result: dict) -> None:
            self.say(text(f"sides.marked_{side}", name=name))
            self.after_change()

        self.ask(
            "POST",
            "/mods/side",
            done,
            self.said,
            body={"filename": mod["filename"], "side": side},
        )

    def pick_for_players(self) -> None:
        path = self.window_.pc.pick_file(
            text("sides.players_add"), f"{text('sides.players_title')} (*.jar *.zip)"
        )
        if path:
            self.add_for_players_file(path)

    def add_for_players_file(self, path: str, sure: bool = False) -> None:
        sid, agent = self.row["id"], self.window_.agent
        name = Path(path).name

        def failed(exc: AgentError) -> None:
            if exc.problems.get("confirm") and not sure:
                if self.sure_unknown(name, exc.problems):
                    self.add_for_players_file(path, sure=True)
                return
            self.say(f"{name}: {exc}")

        def done(_result: dict) -> None:
            self.say(text("sides.players_added", name=name))
            self.changed()

        self.say(text("mobile.content.reading"))
        self.run_here(
            lambda: agent.upload(
                f"/servers/{sid}/mods/player-only/upload?confirm={str(sure).lower()}", path
            ),
            done,
            failed,
        )

    def fetch_for_players(self, item: dict) -> None:
        name = item.get("name") or item["filename"]

        def done(_result: dict) -> None:
            self.say(text("sides.players_added", name=name))
            self.changed()

        self.ask(
            "POST",
            "/mods/player-only/fetch",
            done,
            self.said,
            body={"filename": item["filename"]},
            slow=True,
        )

    def save_player_options(self) -> None:
        self.skip_listed.setEnabled(self.back_up_players.isChecked())
        self.ask(
            "POST",
            "/mods/player-only/options",
            lambda _r: self.say(text("sides.options_saved")),
            self.said,
            body={
                "backup": self.back_up_players.isChecked(),
                "skip_listed": self.skip_listed.isChecked(),
            },
        )

    def remove_for_players(self, item: dict) -> None:
        name = item.get("name") or item["filename"]
        if self.window_.confirm(
            text("sides.remove_title", name=name), text("sides.remove_body"), text("mods.remove")
        ):
            self.ask(
                "POST",
                "/mods/player-only/remove",
                lambda _r: self.changed(),
                self.said,
                body={"filename": item["filename"]},
            )

    # ------------------------------------------------------------ linked modpack
    def show_linked(self, pack: dict | None) -> None:
        self.linked_card.setVisible(bool(pack))
        if not pack:
            return
        lines = [text("linked.from", name=pack["name"], version=pack["version"], site=pack["site"])]
        update = pack.get("update")
        if update:
            lines.append(
                text("linked.update_ready", version=update["version"])
                if update.get("version")
                else text("linked.update_ready_unnamed")
            )
        count = pack.get("added_by_you") or 0
        if count:
            lines.append(
                text("linked.yours.one" if count == 1 else "linked.yours.other", count=count)
            )
        self.linked_words.setText("\n".join(lines))
        self.linked_buttons.setVisible(self.may("mods.manage"))
        self.linked_update.setVisible(bool(update) and self.may("settings.server"))
        self.linked_update.setEnabled(self.can_change)
        self.linked_unlink.setEnabled(self.can_change)

    def preview_pack_update(self) -> None:
        """Get the new version and show what changes before anything does."""
        version_id = ((self.data.get("modpack") or {}).get("update") or {}).get("version_id")
        self.linked_update.setEnabled(False)
        self.say(text("linked.getting"))
        self.ask(
            "POST",
            "/modpack/update/preview",
            self.confirm_pack_update,
            self.said,
            body={"version_id": version_id},
            always=lambda: self.linked_update.setEnabled(self.can_change),
            slow=True,
        )

    def confirm_pack_update(self, read: dict) -> None:
        pack, token, changes = read["pack"], read["token"], read["changes"]
        agent = self.window_.agent

        def forget() -> None:  # the downloaded version, when it isn't used
            self.window_.run(
                lambda: agent.call("DELETE", f"/modpacks/{token}"), lambda _r: None, lambda _e: None
            )

        if changes.get("problems"):
            self.say("\n".join([text("pack.cant_import"), *changes["problems"]]))
            forget()
            return
        lines = []
        newer = [f"{n['from']} → {n['to']}" for n in changes.get("newer") or []]
        for key, items in (
            ("linked.newer", newer),
            ("linked.added", changes.get("added")),
            ("linked.removed", changes.get("removed")),
            ("linked.kept", changes.get("added_by_you")),
            ("linked.configs", changes.get("configs_changed_by_you")),
            ("pack.own_jars", changes.get("new_own_jars")),
        ):
            if items:
                lines.append(text(key, names=", ".join(items)))
        steps = [text("pack.step_stop"), text("linked.step_one_backup")]
        if changes.get("version_change"):
            steps.append(
                text(
                    "pack.step_version",
                    type=pack.get("type_name"),
                    version=pack.get("minecraft_version"),
                )
            )
        body = "\n".join(lines) + "\n\n" + "\n".join(f"• {s}" for s in steps)
        title = text(
            "linked.update_title", name=pack["name"], version=changes.get("to_version") or ""
        )
        self.say("")
        if changes.get("configs_changed_by_you"):
            ticked = self.window_.tick(
                title, body, [(text("linked.use_pack_configs"), False)], text("linked.update")
            )
            if ticked is None:
                forget()
                return
            use_pack_configs = bool(ticked)
        elif self.window_.confirm(title, body, text("linked.update")):
            use_pack_configs = False
        else:
            forget()
            return

        def done(result: dict) -> None:
            self.say(
                text("linked.updated", name=pack["name"], version=changes.get("to_version") or ""),
                (lambda: self.window_.move_change("undo")) if result.get("undo") else None,
            )
            self.window_.load_server_parts()

        def failed(exc: Exception) -> None:
            self.said(exc)
            forget()

        self.say(text("linked.updating"))
        self.ask(
            "POST",
            "/modpack/update",
            done,
            failed,
            body={
                "token": token,
                "use_pack_configs": use_pack_configs,
                "confirm": True,
                # The list was in the question just answered.
                "own_jars": bool(changes.get("new_own_jars")),
            },
            always=self.after_change,
            slow=True,
        )

    def unlink_pack(self) -> None:
        name = (self.data.get("modpack") or {}).get("name") or ""
        if self.window_.confirm(
            text("linked.unlink_title", name=name),
            text("linked.unlink_body"),
            text("linked.unlink"),
        ):
            self.ask("DELETE", "/modpack/link", lambda _r: self.changed(), self.said)

    # ------------------------------------------------------------ Still fit?
    def show_fit(self, fit: dict | None) -> None:
        self.fit_card.setVisible(bool(fit))
        if not fit:
            return
        word = "plugin" if self.row.get("content") == "plugins" else "mod"
        count = len(fit.get("needs_change") or [])
        self.fit_words.setText(
            text(
                "fit.lead.one" if count == 1 else "fit.lead.other",
                count=count,
                word=word,
                about=fit.get("about") or "",
            )
            if count
            else text("fit.lead_none", word=word, about=fit.get("about") or "")
        )
        rows: list[QWidget] = []
        self.fit_ticks = []
        for item in fit.get("needs_change") or []:
            tick = QCheckBox(f"{item['name']}   {item['from']} → {item['to']}")
            tick.setChecked(True)
            tick.setEnabled(self.can_change)
            self.fit_ticks.append((tick, item))
            rows += [tick, label(item["why"], "sub")]
        for key, items in (("fit.no_fit", "no_fit"), ("fit.cant_tell", "cant_tell")):
            if fit.get(items):
                rows.append(label(text(key), "step"))
            for item in fit.get(items) or []:
                rows.append(self.fit_row(item, off=items == "no_fit"))
        refill(self.fit_rows, rows)
        self.fit_buttons.setVisible(self.may("mods.manage"))
        self.fit_change.setVisible(bool(count))
        self.fit_change.setEnabled(self.can_change)

    def fit_row(self, item: dict, off: bool) -> QWidget:
        row, h = inset_row()
        words = QVBoxLayout()
        words.addWidget(label(item["name"], "step"))
        words.addWidget(label(item["why"], "sub"))
        h.addLayout(words, 1)
        if off and self.may("mods.manage"):
            turn = push(text("mods.turn_off"))
            turn.setAccessibleName(f"{turn.text()}: {item['name']}")
            turn.setEnabled(self.can_change)
            turn.clicked.connect(lambda: self.turn(item, False))
            h.addWidget(turn)
        return row

    # ------------------------------------------------------------ same job
    def show_same(self, overlaps: list[dict]) -> None:
        self.same_card.setVisible(bool(overlaps))
        rows: list[QWidget] = []
        for item in overlaps:
            rows += [label(item["say"], "step"), label(item["why"], "sub")]
            for mod in item["mods"]:
                # With a pick, Turn off on the others; without one, on each
                # that no other mod needs, so the owner keeps the one they use.
                if not self.may("mods.manage") or mod["needed_by"]:
                    continue
                if item["keep"] and not mod["turn_off"]:
                    continue
                rows.append(self.same_row(mod, main=bool(item["keep"])))
        refill(self.same_rows, rows)

    def same_row(self, mod: dict, main: bool) -> QWidget:
        row, h = inset_row()
        h.addWidget(label(f"{mod['name']} {mod['version']}", "step"), 1)
        turn = push(text("mods.turn_off"), "primary" if main else "")
        turn.setAccessibleName(f"{turn.text()}: {mod['name']} {mod['version']}")
        turn.setEnabled(self.can_change)
        turn.clicked.connect(lambda: self.turn(mod, False))
        h.addWidget(turn)
        return row

    def change_fit(self) -> None:
        wanted = [
            {"filename": item["filename"], "version_id": item["version_id"]}
            for tick, item in self.fit_ticks
            if tick.isChecked()
        ]
        if wanted:
            self.fit_change.setEnabled(False)
            self.run_update_all(wanted)

    # ------------------------------------------------------------ Update all
    def update_all_ready(self) -> None:
        self.update_all.setEnabled(
            self.can_change and bool(self.data.get("mods")) and not self.busy("update_all")
        )

    def plan_update_all(self) -> None:
        """Greyed out from the press until it's over: asked, cancelled or done."""
        self.update_all.setEnabled(False)
        self.say(text("mobile.content.checking"))

        def failed(exc: Exception) -> None:
            self.said(exc)
            self.update_all_ready()

        self.ask(
            "GET", "/mods/update-all", self.confirm_update_all, failed, slow=True, busy="update_all"
        )

    def confirm_update_all(self, plan: dict) -> None:
        updates = plan.get("updates") or []
        unchecked = [
            text("mobile.content.update_all_unchecked", name=u["name"], reason=u["reason"])
            for u in plan.get("unchecked") or []
        ]
        if not updates:
            # Never "up to date" while something couldn't be checked just now.
            self.say("\n".join(unchecked or [text("mobile.content.update_all_none")]))
            self.update_all_ready()
            return
        self.say("")
        choices = [
            (
                f"{u['name']}   {u['installed_version']} → {u['latest_version']}"
                + ("" if u["enabled"] else f"   ({text('mobile.content.update_all_off')})")
                + (f"   ({u['saved']})" if u.get("saved") else "")
                + (f"   ({held(u)})" if u.get("held_until") else ""),
                bool(u["enabled"]) and not u.get("held_until"),
            )
            for u in updates
        ]
        ticked = self.window_.tick(
            text("mobile.content.update_all"),
            "\n\n".join([text("mobile.content.update_all_lead"), *unchecked]),
            choices,
            text("mods.update"),
            # A held one is listed but can't be ticked; Update now skips the wait.
            locked={i for i, u in enumerate(updates) if u.get("held_until")},
        )
        if not ticked:
            self.update_all_ready()
            return
        self.run_update_all(
            [
                {"filename": updates[i]["filename"], "version_id": updates[i]["version_id"]}
                for i in ticked
            ]
        )

    def run_update_all(self, wanted: list[dict]) -> None:
        """One Update all for ``wanted``: one backup first, one Undo after."""

        def done(result: dict) -> None:
            count = len(result.get("updated") or [])
            backup = (result.get("safety_backup") or {}).get("name") or text("state.unknown")
            self.say(
                text(
                    "mobile.content.update_all_done.one"
                    if count == 1
                    else "mobile.content.update_all_done.other",
                    count=count,
                    backup=backup,
                )
                + (
                    "\n" + text("mobile.content.update_all_held_done", names=", ".join(left))
                    if (left := result.get("held"))
                    else ""
                ),
                (lambda: self.window_.move_change("undo")) if result.get("undo") else None,
            )
            self.window_.load_server_parts()

        self.say(text("mobile.content.working"))
        self.ask(
            "POST",
            "/mods/update-all",
            done,
            self.said,
            body={"mods": wanted},
            always=self.after_change,
            slow=True,
            busy="update_all",
        )

    # ------------------------------------------------------------ Modrinth
    def search(self, more: bool = False) -> None:
        self.searches += 1
        mine = self.searches
        if not more:
            self.query, self.offset = self.search_box.text().strip(), 0
            refill(self.hits, [label(text("mods.searching"), "sub")])
        self.more.hide()
        offset = self.offset

        def found(data: dict) -> None:
            if mine != self.searches:
                return  # another search (or another server) since
            hits = data.get("hits") or []
            if not more:
                refill(self.hits, [label(p, "problem") for p in data.get("problems") or []])
            for hit in hits:
                self.hits.addWidget(self.hit_row(hit))
            if not more and not hits:
                self.hits.addWidget(label(text("mods.nothing_found"), "sub"))
            self.offset = offset + len(hits)
            self.more.setVisible(len(hits) == SEARCH and self.offset < (data.get("total") or 0))

        self.ask(
            "GET",
            f"/mods/search?q={quote(self.query)}&limit={SEARCH}&offset={offset}",
            found,
            lambda exc: refill(self.hits, [label(str(exc), "problem")]),
        )

    def hit_row(self, hit: dict) -> QWidget:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        title = hit.get("title") or hit.get("slug") or ""
        words.addWidget(label(title, "step"))
        words.addWidget(label((hit.get("description") or "")[:140], "sub"))
        if hit.get("downloads") is not None:
            count = f"{hit['downloads']:,}"
            words.addWidget(
                label(
                    text("desktop.mods.downloads_on", count=count, site=hit["source_name"])
                    if hit.get("source_name")
                    else text("mobile.content.downloads", count=count),
                    "muted",
                )
            )
        if hit.get("look_alike"):
            words.addWidget(
                label(text("desktop.mods.look_alike", name=hit["look_alike"]), "problem")
            )
        h.addLayout(words, 1)
        if hit.get("blocked"):
            # Its author keeps it from other apps: its page, never a download.
            words.addWidget(label(text("desktop.mods.blocked_hint"), "sub"))
            if hit.get("page"):
                open_it = push(text("desktop.mods.open_curseforge"))
                open_it.setAccessibleName(f"{open_it.text()}: {title}")
                open_it.clicked.connect(lambda: self.window_.pc.open_link(hit["page"]))
                h.addWidget(open_it)
            return row
        get = push(text("mods.install"))
        get.setAccessibleName(f"{text('mods.install')}: {title}")
        get.setEnabled(self.can_change)
        get.setToolTip("" if self.can_change else text("mods.stop_first"))
        get.clicked.connect(lambda: self.install_hit(hit))
        h.addWidget(get)
        return row

    def install_hit(self, hit: dict) -> None:
        slug = hit.get("slug") or hit.get("project_id") or ""

        def ask_first(detail: dict) -> None:
            versions = detail.get("versions") or []
            if not versions:
                self.say(text("mods.no_build"))
                return
            latest, project = versions[0], detail["project"]
            lines = [
                text(
                    "mods.install_what",
                    name=project.get("title"),
                    version=latest.get("version_number"),
                ),
                text("mods.install_size", size=size((latest.get("file") or {}).get("size"))),
                text(
                    "mods.install_minecraft", versions=", ".join(latest.get("game_versions") or [])
                ),
            ]
            if mode["technical"]:
                lines += [
                    text("mods.install_file", file=(latest.get("file") or {}).get("filename")),
                    text("mods.install_side", side=project.get("server_side")),
                    text(
                        "mods.install_licence",
                        licence=project.get("license") or text("state.unknown"),
                    ),
                ]
            hangar = slug.startswith("hangar:")
            checked = {"hangar": "desktop.mods.checked_hangar"}
            checked["curseforge"] = "desktop.mods.checked_curseforge"
            lines.append(text(checked.get(slug.partition(":")[0], "mods.install_checked")))
            deps = latest.get("dependencies") or []
            # Hangar's needs that live elsewhere are only ever a link to click.
            lines += [
                text("desktop.mods.needs_link", name=d.get("name"), url=d["url"])
                for d in deps
                if d.get("type") == "required" and d.get("url") and not d.get("project_id")
            ]
            optional = [d.get("name") for d in deps if hangar and d.get("type") == "optional"]
            if optional:
                lines.append(text("desktop.mods.works_with", names=", ".join(map(str, optional))))
            needed = [d for d in deps if d.get("type") == "required" and d.get("project_id")]
            body = "\n".join(lines)
            if needed:
                count = len(needed)
                ticked = self.window_.tick(
                    text("mods.install_title"),
                    body,
                    [
                        (
                            text(
                                "mods.install_deps.one"
                                if count == 1
                                else "mods.install_deps.other",
                                count=count,
                            ),
                            True,
                        )
                    ],
                    text("mods.install_confirm"),
                )
                if ticked is None:
                    return
                with_needed = bool(ticked)
            else:
                if not self.window_.confirm(
                    text("mods.install_title"), body, text("mods.install_confirm")
                ):
                    return
                with_needed = False
            how = self.way()
            if how is False:
                return

            def done(result: dict) -> None:
                got = result["installed"]
                words = [
                    text("mods.installed_toast", name=got.get("name"), version=got.get("version"))
                ]
                if any(not d.get("installed") for d in result.get("dependencies_required") or []):
                    words.append(text("mods.deps_missing"))
                if result.get("needs_you"):
                    words.append(text("desktop.mods.needs_you_added"))
                self.say(" ".join(words + self.ran(result)))
                self.after_change()

            self.say(text("mobile.content.working"))
            self.ask(
                "POST",
                "/mods/install",
                done,
                self.said,
                body={
                    "project": slug,
                    "version_id": latest.get("version_id"),
                    "install_dependencies": with_needed,
                    "how": how,
                },
                slow=True,
            )

        self.ask("GET", f"/mods/project/{quote(slug, safe='')}", ask_first, self.said, slow=True)

    # ------------------------------------------------------------ suggestions
    def show_ideas(self, found: dict) -> None:
        maps = found.get("maps") or []
        shown: list[QWidget] = []
        for item in maps:
            if item.get("link"):
                button = push(text("desktop.mods.map", name=item["name"]))
                button.setToolTip(item["link"])
                button.clicked.connect(lambda _=False, u=item["link"]: self.window_.pc.open_link(u))
                shown.append(button)
            else:
                shown.append(label(f"{item['name']}: {item.get('problem') or ''}", "muted"))
        refill(self.maps, shown)
        players = found.get("for_your_players") or []
        refill(self.players_rows, [self.player_row(p) for p in players])
        self.players_card.setVisible(bool(players))
        rows: list[QWidget] = [
            label(line, "muted") for line in (found.get("problem"), found.get("stale")) if line
        ]
        plugins = self.row.get("content") == "plugins"
        good = found.get("good_to_have") or []
        groups = [g for g in GROUPS if any(i["group"] == g for i in good)] if plugins else []
        for group in groups:
            rows.append(label(text(GROUPS[group]), "step"))
            rows += [self.idea_row(i) for i in good if i["group"] == group]
        rows += [self.idea_row(i) for i in good if i["group"] not in groups]
        with_yours = found.get("often_used_with") or []
        if with_yours:
            rows.append(label(text("desktop.mods.often_used_with"), "step"))
            rows += [self.idea_row(i) for i in with_yours]
        refill(self.ideas_rows, rows)
        self.ideas_card.setVisible(mode["technical"] and len(rows) > 0)

    def idea_row(self, item: dict) -> QWidget:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        words.addWidget(label(item["name"], "step"))
        words.addWidget(label((item.get("description") or "")[:140], "sub"))
        facts = [
            text(
                "desktop.mods.changes_gameplay"
                if item["changes_gameplay"]
                else "desktop.mods.same_gameplay"
            )
        ]
        if item["place"] == "both":
            facts.append(text("desktop.mods.players_too"))
        if item.get("release_type") and item["release_type"] != "release":
            facts.append(item["release_type"])
        count = item.get("downloads")
        if count:
            facts.append(
                text(
                    "desktop.mods.downloads_read",
                    count=f"{count['count']:,}",
                    site=count["source"],
                    when=clock(count["read_at"]),
                )
            )
        words.addWidget(label("  ·  ".join(facts), "muted"))
        h.addLayout(words, 1)
        if self.may("mods.manage"):
            add = push(text("desktop.typechange.add"))
            add.setAccessibleName(f"{add.text()}: {item['name']}")
            add.setEnabled(self.can_change)
            add.setToolTip("" if self.can_change else text("mods.stop_first"))
            add.clicked.connect(
                lambda: self.install_hit({"slug": item["project"], "title": item["name"]})
            )
            h.addWidget(add)
        return row

    def player_row(self, item: dict) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        words = QVBoxLayout()
        words.addWidget(label(item["name"], "step"))
        words.addWidget(
            label(
                text(
                    "desktop.mods.players_also"
                    if item.get("also_on_server")
                    else "desktop.mods.players_only"
                ),
                "sub",
            )
        )
        h.addLayout(words, 1)
        if item.get("page"):
            page = push(text("desktop.mods.open_page"))
            page.setAccessibleName(f"{page.text()}: {item['name']}")
            page.clicked.connect(lambda: self.window_.pc.open_link(item["page"]))
            h.addWidget(page)
        return row

    # ------------------------------------------------------------ copy to another server
    def show_targets(self, found: dict) -> None:
        self.targets = found.get("targets") or []
        self.copy.setVisible(bool(self.targets) and bool(self.data.get("mods")))

    def copy_to(self) -> None:
        mods = self.data.get("mods") or []
        names = [t["name"] for t in self.targets]
        picked = self.window_.pick(
            text("desktop.mods.copy"), text("desktop.mods.copy_where"), names
        )
        if picked is None:
            return
        target = self.targets[picked]
        ticked = self.window_.tick(
            text("desktop.mods.copy"),
            text("desktop.mods.copy_which", server=target["name"]),
            [(m.get("name") or m["filename"], False) for m in mods],
            text("desktop.mods.copy_check"),
        )
        if not ticked:
            return
        body = {"target": target["id"], "filenames": [mods[i]["filename"] for i in ticked]}

        def confirm(plan: dict) -> None:
            coming = "\n".join(f"  {c['name']} {c.get('version') or ''}" for c in plan["coming"])
            cant = "\n".join(f"  {c['name']}: {c['why']}" for c in plan["cant_come"])
            lines = [text("desktop.mods.copy_coming", server=target["name"]), coming or "  -"]
            if cant:
                lines += ["", text("desktop.mods.copy_cant"), cant]
            if plan.get("settings_note"):
                lines += ["", plan["settings_note"]]
            if not plan["coming"]:
                self.window_.confirm(
                    text("desktop.mods.copy"), "\n".join(lines), text("action.close")
                )
                return
            lines += ["", text("desktop.mods.copy_backup", server=target["name"])]
            if self.window_.confirm(
                text("desktop.mods.copy"), "\n".join(lines), text("desktop.mods.copy_go")
            ):
                self.say(text("mobile.content.working"))
                self.ask("POST", "/mods/copy", copied, self.said, body=body, slow=True)

        def copied(result: dict) -> None:
            agent, sid = self.window_.agent, target["id"]
            # Only this copy: if someone changed the target since, nothing is undone.
            change_id = (result.get("undo") or {}).get("change_id")
            self.say(
                text("desktop.mods.copy_done", count=len(result["copied"]), server=target["name"]),
                None
                if change_id is None
                else lambda: self.window_.run(
                    lambda: agent.on(
                        sid, "POST", "/changes/undo", {"change_id": change_id}, slow=True
                    ),
                    lambda _r: self.say(text("desktop.fix.undone")),
                    self.said,
                ),
            )

        self.ask("POST", "/mods/copy/check", confirm, self.said, body=body, slow=True)

    # ------------------------------------------------------------ files from this PC
    def sure_unknown(self, name: str, problems: dict) -> bool:
        """A jar no site lists: the agent's warning and its hash, then the person decides."""
        body = f"{name}\n\n{problems['confirm']}"
        if problems.get("sha512"):
            body += "\n\n" + text("desktop.mods.unknown_hash", hash=problems["sha512"])
        return self.window_.confirm(
            text("desktop.mods.unknown_title"), body, text("desktop.mods.unknown_add")
        )

    def take(self, paths: list[str]) -> None:
        """Files dropped on the window: .jar files, or one modpack."""
        if paths[0].lower().endswith(".mrpack"):
            self.bring_pack(paths[0])
        else:
            self.add_files(paths)

    def pick_jar(self) -> None:
        path = self.window_.pc.pick_file(
            text("mobile.content.add_file"), f"{text('page.mods')} (*.jar *.zip)"
        )
        if path:
            self.add_files([path])

    def add_files(
        self, paths: list[str], added: list[dict] | None = None, sure=False, how=None
    ) -> None:
        """One file at a time, so a file no site lists can be asked about.
        No check here: a drop opens the page before /mods answers, and the
        agent says "stop the server first" itself. A running server is asked
        about once, for the .jar files; a datapack is added and /reload sent."""
        added = added or []
        if not paths:
            self.added(added)
            return
        if how is None and added == [] and any(p.lower().endswith(".jar") for p in paths):
            how = self.way()
            if how is False:
                return
        sid, agent = self.row["id"], self.window_.agent
        path, rest = paths[0], paths[1:]
        url = f"/servers/{sid}/mods/upload?confirm={str(sure).lower()}"
        if how and path.lower().endswith(".jar"):
            url += f"&how={how}"

        def failed(exc: AgentError) -> None:
            if exc.problems.get("confirm") and not sure:
                if self.sure_unknown(Path(path).name, exc.problems):
                    self.add_files(paths, added, sure=True, how=how)
                else:
                    self.add_files(rest, added, how=how)
                return
            self.added(added, f"{Path(path).name}: {exc}")  # the ones before it stay added

        self.say(text("mobile.content.reading"))
        self.run_here(
            lambda: agent.upload(url, path),
            lambda result: self.add_files(rest, [*added, result], how=how),
            failed,
        )

    def added(self, results: list[dict], problem: str = "") -> None:
        """What was added from files or a link, and Undo for the last one."""
        jars = [r["installed"] for r in results if r["installed"].get("kind") != "datapack"]
        words = [text("mobile.content.added", name=names(jars, "name"))] if jars else []
        words += [
            text("desktop.mods.datapack_added", name=r["installed"]["name"])
            for r in results
            if r["installed"].get("kind") == "datapack" and not r.get("loaded_detail")
        ]
        words += [
            text("desktop.mods.datapack_reloaded", name=r["installed"]["name"])
            for r in results
            if r["installed"].get("kind") == "datapack" and r.get("loaded_detail")
        ]
        for r in results:
            if r["installed"].get("kind") != "datapack":
                words += self.ran(r)
        if any(not r.get("checked_by") for r in results):
            words.append(f"{text('desktop.mods.not_checked')}.")
        undo = results[-1].get("undo") if results else None
        self.say(
            " ".join([*words, problem]),
            (lambda: self.window_.move_change("undo")) if undo and not problem else None,
        )
        self.after_change()

    def read_link(self) -> None:
        url = self.link_box.text().strip()
        if not url:
            return

        def offer(read: dict) -> None:
            if read["kind"] != "github":
                self.say(read.get("message") or "")
                return
            files = read.get("files") or []
            if not files:
                self.say(text("desktop.mods.link_none"))
                return
            picked = self.window_.pick(
                text("desktop.mods.link_pick", name=read.get("name") or read.get("repo")),
                text("desktop.mods.link_pick_body"),
                [f"{f['filename']}  ·  {size(f.get('size'))}" for f in files],
            )
            if picked is None:
                return
            version_id = files[picked]["version_id"]
            how = self.way()
            if how is False:
                return

            def failed(exc: Exception) -> None:
                problems = getattr(exc, "problems", {})
                if not problems.get("confirm"):
                    self.said(exc)
                elif self.sure_unknown(files[picked]["filename"], problems):
                    send(True)
                else:
                    self.say("")

            def send(sure: bool) -> None:
                self.say(text("mobile.content.working"))
                self.ask(
                    "POST",
                    "/mods/link/add",
                    lambda result: self.added([result]),
                    failed,
                    body={"version_id": version_id, "confirm": sure, "how": how},
                    slow=True,
                )

            send(False)

        self.ask("POST", "/mods/link", offer, self.said, body={"url": url}, slow=True)

    def pick_pack(self) -> None:
        path = self.window_.pc.pick_file(
            text("pack.into_title"), f"{text('pack.choose')} (*.mrpack *.zip)"
        )
        if path:
            self.bring_pack(path)

    def bring_pack(self, path: str) -> None:
        """Read the pack first; nothing is downloaded or changed until Import."""
        sid, agent = self.row["id"], self.window_.agent
        self.say(text("pack.reading"))
        self.run_here(
            lambda: agent.upload(f"/modpacks/inspect?server_id={quote(sid)}", path),
            self.confirm_pack,
        )

    def find_pack(self) -> None:
        """A modpack by name: pick one, then it's read like a file."""
        query = self.pack_box.text().strip()
        if query:
            find_pack(self.window_, query, self.row["id"], self.say, self.confirm_pack)

    def confirm_pack(self, read: dict) -> None:
        pack, token, into = read["pack"], read["token"], read.get("into") or {}
        agent = self.window_.agent

        def forget() -> None:  # the uploaded pack, when it isn't imported
            self.window_.run(
                lambda: agent.call("DELETE", f"/modpacks/{token}"), lambda _r: None, lambda _e: None
            )

        lines = pack_lines(pack)
        if not pack.get("can_import"):
            self.say("\n".join(lines))
            forget()
            return
        steps = [text("pack.step_stop"), text("pack.step_backup")]
        if into.get("version_change"):
            steps.append(
                text(
                    "pack.step_version",
                    type=pack.get("type_name"),
                    version=pack.get("minecraft_version"),
                )
            )
        steps += [text("pack.step_aside"), text("pack.step_files", count=pack["download_count"])]
        body = "\n".join(lines) + "\n\n" + "\n".join(f"• {s}" for s in steps)
        self.say("")
        if not self.window_.confirm(
            text("pack.import_title", name=pack["name"]), body, text("pack.import")
        ):
            forget()
            return

        def done(result: dict) -> None:
            self.say(
                text("pack.imported", name=pack["name"]),
                (lambda: self.window_.move_change("undo")) if result.get("undo") else None,
            )
            self.after_change()
            self.window_.load_server_parts()

        self.say(text("pack.importing"))

        def failed(exc: Exception) -> None:
            self.said(exc)
            forget()

        # The own jars were listed in the question just answered.
        payload = {"token": token, "confirm": True, "own_jars": bool(pack.get("own_jars"))}
        self.ask("POST", "/modpack", done, failed, body=payload, slow=True)


class VanillaModsPage(SharePage):
    """A vanilla server's Mods tab. Vanilla runs no mods, but its owner can
    still make a modpack (the world and settings), and sees that Required to
    join needs Fabric."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.fabric = label(text("make.required_vanilla"), "sub")
        self.column.addWidget(self.fabric)
        self.change = push(text("make.change_type"))
        self.change.clicked.connect(lambda: window.open_page("Settings"))
        line = QHBoxLayout()
        line.addWidget(self.change)
        line.addStretch()
        self.column.addLayout(line)
        # The same cards as the full Mods page: making a modpack, then its
        # download link and Modrinth upload.
        self.make_card = MakeCard(self)
        self.link_card = LinkCard(self)
        self.modrinth_card = ModrinthCard(self)
        for one in (self.make_card, self.link_card, self.modrinth_card):
            self.column.addWidget(one.frame)
        self.column.addStretch()

    def load(self) -> None:
        self.fabric.setText(text("make.required_vanilla"))
        self.change.setVisible(self.may("settings.server"))
        for one in (self.make_card, self.link_card, self.modrinth_card):
            one.show(self.row)


class AddonsPage(Page):
    """A Bedrock server's behavior and resource packs. The agent checks each
    file before anything is written and turns the pack on in the world; the
    server reads its packs when it starts."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.state = label(kind="sub")
        self.column.addWidget(self.state)
        # Bedrock's own "Required to join" (texturepack-required).
        self.required = QCheckBox()
        self.required.clicked.connect(self.set_required)
        required_hint = label(kind="sub")
        self.column.addWidget(self.required)
        self.column.addWidget(required_hint)
        self.list_card, layout = card("", box=False)
        self.rows = QVBoxLayout()
        layout.addLayout(self.rows)
        self.column.addWidget(self.list_card)
        self.add_card, layout = card("")
        lead, choose, drop_hint = label(kind="sub"), push(""), label(kind="sub")
        choose.clicked.connect(self.pick)
        for widget in (lead, choose, drop_hint):
            layout.addWidget(widget)
        self.wording: list[tuple[Callable[[str], None], str]] = [
            (self.required.setText, "make.required"),
            (required_hint.setText, "addons.required_hint"),
            (title_of(self.add_card).setText, "addons.add_title"),
            (lead.setText, "addons.add_lead"),
            (choose.setText, "addons.choose"),
            (drop_hint.setText, "desktop.mods.drop_packs"),
        ]
        self.column.addWidget(self.add_card)
        self.column.addStretch()
        self.world = False

    def load(self) -> None:
        for set_words, key in self.wording:
            set_words(text(key))
        manage = self.window_.may(self.row["id"], "mods.manage")
        self.add_card.setVisible(manage)
        self.required.setEnabled(manage)
        self.ask("GET", "/addons", self.show_packs)

    def show_packs(self, data: dict) -> None:
        packs = data.get("addons") or []
        self.world = bool(data.get("world"))
        self.required.setChecked(bool(data.get("required")))
        notes = []
        if data.get("running"):
            notes.append(text("addons.running"))
        if not self.world:
            notes.append(text("addons.no_world"))
        self.state.setText("\n".join(notes))
        self.state.setVisible(bool(notes))
        title_of(self.list_card).setText(
            text(
                "addons.installed.one" if len(packs) == 1 else "addons.installed.other",
                count=len(packs),
            )
        )
        refill(
            self.rows,
            [self.pack_row(p) for p in packs]
            or [label(text("addons.none"), "step"), label(text("addons.none_hint"), "sub")],
        )

    def pack_row(self, pack: dict) -> QWidget:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        words.addWidget(label(pack["name"], "step"))
        kind = text(
            "addons.kind_resource" if pack.get("kind") == "resource" else "addons.kind_behavior"
        )
        manage = self.window_.may(self.row["id"], "mods.manage")
        parts = [kind, pack.get("version")]
        if not manage:  # with a switch on the row, the switch says it
            parts.append(text("addons.on" if pack.get("enabled") else "addons.off"))
        words.addWidget(label("  ·  ".join(p for p in parts if p), "sub"))
        if pack.get("description"):
            words.addWidget(label(pack["description"], "sub"))
        if mode["technical"]:
            words.addWidget(label(f"{pack['uuid']}  ·  {pack.get('folder')}", "muted"))
        h.addLayout(words, 1)
        if manage:
            on = bool(pack.get("enabled"))
            turn = Switch(f"{text('addons.turn_off' if on else 'addons.turn_on')}: {pack['name']}")
            turn.setChecked(on)
            turn.setEnabled(self.world)
            turn.toggled.connect(lambda now: self.turn(pack, now))
            remove = IconButton("remove", text("addons.remove"), "danger")
            remove.setAccessibleName(f"{text('addons.remove')}: {pack['name']}")
            remove.clicked.connect(lambda: self.remove(pack))
            h.addWidget(turn)
            h.addWidget(remove)
        return row

    def done(self, words: str, result: dict) -> None:
        self.say(f"{words} {text('addons.restart')}" if result.get("restart_needed") else words)
        self.load()

    def refused(self, exc: Exception) -> None:
        self.say(str(exc))
        self.load()  # the list again, so the switch shows what is true

    def set_required(self, on: bool) -> None:
        self.ask(
            "PUT",
            "/addons/required",
            lambda r: self.done(text("addons.required_on" if on else "addons.required_off"), r),
            self.refused,
            body={"required": on},
        )

    def turn(self, pack: dict, on: bool) -> None:
        self.ask(
            "PUT",
            f"/addons/{pack['uuid']}",
            lambda r: self.done(
                text("addons.turned_on" if on else "addons.turned_off", name=pack["name"]), r
            ),
            self.refused,
            body={"enabled": on},
        )

    def remove(self, pack: dict) -> None:
        if not self.window_.confirm(
            text("addons.remove_title", name=pack["name"]),
            text("addons.remove_body"),
            text("addons.remove"),
        ):
            return
        self.ask(
            "DELETE",
            f"/addons/{pack['uuid']}",
            lambda r: self.done(text("addons.removed", name=pack["name"]), r),
            lambda exc: self.say(str(exc)),
        )

    def pick(self) -> None:
        kinds = f"{text('page.addons')} ({' '.join('*' + s for s in PACK_FILES)})"
        path = self.window_.pc.pick_file(text("addons.add_title"), kinds)
        if path:
            self.take([path])

    def take(self, paths: list[str]) -> None:
        sid, agent = self.row["id"], self.window_.agent

        def send() -> tuple[list[dict], bool, str]:
            packs: list[dict] = []
            restart = False
            for path in paths:
                try:
                    answer = agent.upload(f"/servers/{sid}/addons/upload", path)
                except AgentError as exc:  # the ones before it stay added
                    return packs, restart, f"{Path(path).name}: {exc}"
                packs += answer.get("installed") or []
                restart = restart or bool(answer.get("restart_needed"))
            return packs, restart, ""

        def sent(result: tuple[list[dict], bool, str]) -> None:
            packs, restart, problem = result
            words = [text("addons.installed_done", name=names(packs, "name"))] if packs else []
            self.done(" ".join([*words, problem]), {"restart_needed": restart and bool(packs)})

        here = self.window_.still_on(sid)
        self.say(text("addons.installing"))
        self.window_.run(send, here(sent), here(lambda exc: self.say(str(exc))))
