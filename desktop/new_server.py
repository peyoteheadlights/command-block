"""The "+" tab, with three ways in:

- New server: which Minecraft, what it's for (plain vanilla, plugins or
  mods: the kinds that fit are marked Recommended), which kind (the
  comparison table, built from what each type says about itself), which
  version, its name, folder, color and memory, then Minecraft's rules.
  Nothing is downloaded before the box is ticked. In Technical the owner
  can also run their own server jar.
- From a modpack: the pack is read first (the same summary as importing
  one into a server), then a new server is made from it.
- A server I already have: bring a folder or zip in (it's read first, then
  copied, so the original stays as it is). In Technical it can also be put
  on the list where it is.

A new server opens once it's made. It is never started by itself."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .folders import can_choose, choose_folder
from .mods import find_pack, pack_lines
from .overview import card
from .parts import Segmented
from .ui import clock, field, label, notice, push, refill, size, swatches
from .words import has, mode, text

if TYPE_CHECKING:
    from .window import MainWindow

WAYS = ["add.way_new", "add.way_modpack", "add.way_have"]
GOALS = [
    ("vanilla", "new.goal_vanilla"),
    ("plugins", "new.goal_plugins"),
    ("mods", "new.goal_mods"),
]


def known(value: Any) -> bool:
    return value not in (None, "")


def hint_of(kind: dict) -> str:
    """A type's one line: a notes-file type brings its own."""
    return kind.get("hint") or text(f"types.{kind['id']}.hint")


class NewServerScreen(QScrollArea):
    NAME = "New server"

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window_ = window
        self.options: dict = {}
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(12)
        column.addWidget(label(text("page.add_server"), name="title"))
        ways = QHBoxLayout()
        self.panels = QStackedWidget()
        self.ways = Segmented(
            [(str(i), text(words)) for i, words in enumerate(WAYS)],
            "0",
            lambda key: self.panels.setCurrentIndex(int(key)),
        )
        ways.addWidget(self.ways)
        ways.addStretch()
        column.addLayout(ways)
        self.said = label(kind="problem")
        self.said.hide()
        column.addWidget(self.said)
        self.new_panel = QWidget()
        self.steps = QVBoxLayout(self.new_panel)
        self.steps.setContentsMargins(0, 0, 0, 0)
        self.steps.setSpacing(12)
        self.pack_panel = QWidget()
        self.pack_column = QVBoxLayout(self.pack_panel)
        self.pack_column.setContentsMargins(0, 0, 0, 0)
        self.have_panel = QWidget()
        self.have_column = QVBoxLayout(self.have_panel)
        self.have_column.setContentsMargins(0, 0, 0, 0)
        for panel in (self.new_panel, self.pack_panel, self.have_panel):
            self.panels.addWidget(panel)
        column.addWidget(self.panels)
        column.addStretch()
        self.setWidget(body)

    def load(self) -> None:
        """Each time the tab opens: a fresh start, with the PC's choices."""
        self.said.hide()
        self.ways.choose("0")
        self.panels.setCurrentIndex(0)
        for layout in (self.steps, self.pack_column, self.have_column):
            refill(layout, [])
        self.window_.run(
            lambda: self.window_.agent.call("GET", "/new-server/options"), self.show, self.failed
        )

    def failed(self, exc: Exception) -> None:
        self.said.setText(str(exc))
        self.said.show()

    def show(self, options: dict) -> None:  # type: ignore[override]
        self.options = options
        self.choice: dict = {
            "type": None,
            "minecraft": None,
            "loader": None,
            "color": options["color"],
        }
        self.goal: str | None = None
        self.advice: dict | None = None
        refill(self.steps, [self.edition_card(), self.goal_card()])
        self.kinds_slot = QVBoxLayout()
        self.version_slot = QVBoxLayout()
        self.details_slot = QVBoxLayout()
        for slot in (self.kinds_slot, self.version_slot, self.details_slot):
            self.steps.addLayout(slot)
        refill(self.kinds_slot, [self.kinds_card()])
        if mode["technical"] and self.window_.agent.place == "this PC":
            self.steps.addWidget(self.custom_card())
        refill(self.pack_column, [self.pack_card()])
        refill(
            self.have_column,
            [self.bring_card()]
            + ([self.have_card()] if mode["technical"] else [])
            + ([self.back_card()] if self.window_.agent.place == "this PC" else []),
        )

    # ------------------------------------------------------------ helpers
    def folder_field(self, words: str, hint: str, placeholder: str) -> tuple[QWidget, QLineEdit]:
        """A folder box with Browse, which looks through the server's PC's
        folders (desktop/folders.py)."""
        box = QLineEdit()
        box.setMaxLength(400)
        box.setPlaceholderText(placeholder)
        if not can_choose(self.window_):
            return field(words, box, hint), box
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(box, 1)
        browse = push(text("desktop.browse"))
        browse.clicked.connect(
            lambda: choose_folder(self.window_, words, box.text().strip(), box.setText)
        )
        h.addWidget(browse)
        made = field(words, row, hint)
        box.setAccessibleName(words)
        return made, box

    def colors(self) -> QWidget:
        return swatches(
            self.options["palette"],
            self.choice["color"],
            lambda c: self.choice.__setitem__("color", c),
        )

    def java_link(self) -> QWidget:
        link = push(text("new.java_get"), "plain")
        link.clicked.connect(
            lambda: self.window_.pc.open_link(self.options.get("java_download") or "")
        )
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(link)
        h.addStretch()
        return row

    def created(self, result: dict, words: str) -> None:
        notes = [words]
        if result.get("verified") is False:
            notes.append(text("new.unverified"))
        self.window_.open_new(result["server_id"], " ".join(notes))

    # ------------------------------------------------------------ new server
    def edition_card(self) -> QFrame:
        frame, layout = card(text("new.step_edition"))
        self.java = QRadioButton(f"{text('new.java')}: {text('new.java_hint')}")
        bedrock = QRadioButton(f"{text('new.bedrock')}: {text('new.bedrock_hint')}")
        self.java.setChecked(True)
        layout.addWidget(self.java)
        layout.addWidget(bedrock)
        self.java.toggled.connect(self.edition_changed)
        return frame

    def edition_changed(self, java: bool) -> None:
        self.kinds.setVisible(java)
        self.goals.setVisible(java)
        refill(self.version_slot, [])
        refill(self.details_slot, [])
        self.choice["type"] = None
        if not java:
            found = next((t for t in self.options["types"] if t.get("edition") == "bedrock"), None)
            if found:
                self.choose(found)

    def goal_card(self) -> QFrame:
        """What the server is for. The agent says which kinds fit, so the
        phone apps and the first-run setup recommend the same."""
        self.goals, layout = card(text("new.step_goal"))
        layout.addWidget(label(text("new.goal_hint"), "sub"))
        row = QHBoxLayout()
        for goal, words in GOALS:
            button = QRadioButton(text(words))
            button.toggled.connect(lambda on, g=goal: self.pick_goal(g) if on else None)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        return self.goals

    def pick_goal(self, goal: str) -> None:
        self.goal = goal
        technical = "true" if mode["technical"] else "false"
        window = self.window_
        kind = self.choice.get("type")
        window.run(
            lambda: window.agent.call(
                "GET", f"/server-types/recommend?goal={goal}&technical={technical}"
            ),
            lambda advice: self.show_advice(advice, goal, kind),
            self.failed,
        )

    def show_advice(self, advice: dict, goal: str, kind: str | None) -> None:
        if self.goal != goal or self.choice.get("type") != kind:
            return  # another goal or a kind was picked while asking: an old answer
        self.advice = advice
        self.choice.update(type=None, minecraft=None, loader=None)
        refill(self.kinds_slot, [self.kinds_card()])
        refill(self.version_slot, [])
        refill(self.details_slot, [])

    def kinds_card(self) -> QFrame:
        """The comparison table of the Java kinds: it describes, and never
        claims a number nobody measured. Leaf and Purpur only in Technical."""
        self.kinds, layout = card(text("new.step_kind"))
        layout.addWidget(label(text("new.kind_hint"), "sub"))
        recommended = (
            set(self.advice["recommended"]) if self.advice else {self.options["recommended"]}
        )
        columns = [
            (
                "new.col_kind",
                lambda t: (
                    t["name"]
                    + (f"  ({text('new.recommended')})" if t["id"] in recommended else "")
                    + "\n"
                    + hint_of(t)
                ),
            ),
            (
                "new.col_best_for",
                lambda t: text(f"types.{t['id']}.best") if has(f"types.{t['id']}.best") else "",
            ),
            (
                "new.col_content",
                lambda t: (
                    text(
                        "new.content_plugins"
                        if t.get("content") == "plugins"
                        else "new.content_mods"
                    )
                    if t.get("content")
                    else text("new.content_none")
                ),
            ),
            ("new.col_modrinth", lambda t: text("value.yes" if t.get("modrinth") else "value.no")),
            (
                "new.col_crossplay",
                lambda t: text("value.yes" if t.get("crossplay") else "value.no"),
            ),
            ("new.col_ease", lambda t: text(f"new.ease_{t['ease']}")),
        ]
        if mode["technical"]:
            columns += [
                ("new.col_loader", lambda t: t.get("loader_name") or text("new.content_none")),
                ("new.col_metadata", lambda t: ", ".join(t.get("metadata_files") or []) or "-"),
                ("new.col_source", lambda t: t.get("version_source") or "-"),
            ]
        table = QGridLayout()
        table.setHorizontalSpacing(14)
        table.setVerticalSpacing(8)
        for col, (words, _cell) in enumerate(columns):
            table.addWidget(label(text(words), "muted"), 0, col)
        self.choose_buttons: dict[str, QPushButton] = {}
        java = [
            t
            for t in self.options["types"]
            if t.get("edition") != "bedrock" and (mode["technical"] or not t.get("technical_only"))
        ]
        for row, kind in enumerate(java, start=1):
            for col, (_words, cell) in enumerate(columns):
                table.addWidget(label(cell(kind), "step" if col == 0 else ""), row, col)
            button = push(text("new.choose"))
            button.setAccessibleName(f"{text('new.choose')} {kind['name']}")
            button.clicked.connect(lambda _=False, k=kind: self.choose(k))
            self.choose_buttons[kind["id"]] = button
            table.addWidget(button, row, len(columns))
        for col in range(1, len(columns)):
            table.setColumnStretch(col, 1)
        layout.addLayout(table)
        if not self.advice:
            name = next((t["name"] for t in self.options["types"] if t["id"] in recommended), "")
            layout.addWidget(label(text("new.rec_why", name=name), "sub"))
        self.kinds.setVisible(self.java.isChecked())
        return self.kinds

    def choose(self, kind: dict) -> None:
        self.choice.update(type=kind, minecraft=None, loader=None)
        for kind_id, button in self.choose_buttons.items():
            picked = kind_id == kind["id"]
            button.setText(text("new.chosen" if picked else "new.choose"))
            button.setProperty("kind", "primary" if picked else "")
            button.setStyle(button.style())
        refill(self.version_slot, [label(text("status.loading"), "sub")])
        refill(self.details_slot, [])
        window = self.window_
        window.run(
            lambda: window.agent.call("GET", f"/server-types/{kind['id']}/versions"),
            lambda payload: self.show_versions(kind, payload),
            lambda exc: refill(self.version_slot, [label(str(exc), "problem")]),
        )

    def show_versions(self, kind: dict, payload: dict) -> None:
        if self.choice["type"] is not kind:
            return  # another kind was chosen meanwhile
        frame, layout = card(text("new.step_version"))
        # This kind's tips: always with tips on, else once when it's new to them.
        tip = "bedrock" if kind.get("edition") == "bedrock" else kind.get("content") or "vanilla"
        if tip in self.options.get("kind_tips", []):
            layout.addWidget(notice(f"tip.kind.{tip}"))
        self.spawns: QCheckBox | None = None
        if self.goal == "vanilla" and kind["id"] in (self.advice or {}).get("warn", []):
            layout.addWidget(
                notice("new.farms_warning", text("new.farms_warning", name=kind["name"]))
            )
            if mode["technical"]:
                self.spawns = QCheckBox(text("new.vanilla_spawns"))
                layout.addWidget(self.spawns)
                layout.addWidget(label(text("spawns.hint"), "sub"))
        if kind.get("never_recommended"):
            layout.addWidget(
                notice("new.fork_warning", text("new.fork_warning", name=kind["name"]))
            )
        if payload.get("latest_only"):
            layout.addWidget(label(text("new.bedrock_versions"), "sub"))
        if payload.get("source_problem"):
            layout.addWidget(label(payload["source_problem"], "problem"))
        versions, loaders = QComboBox(), QComboBox()
        versions.setObjectName("newVersion")
        snapshots = QCheckBox(text("new.show_snapshots"))
        java_note = label(kind="problem")
        java_note.hide()
        layout.addWidget(
            field(
                text("new.version"),
                versions,
                text("new.version_hint", source=payload.get("type_name") or ""),
            )
        )
        if payload.get("snapshots"):
            layout.addWidget(snapshots)
        loader_box = field(
            text("new.loader_version", loader=payload.get("loader_name") or ""),
            loaders,
            text("new.loader_hint"),
        )
        loader_box.setVisible(bool(payload.get("picks_loader")) and mode["technical"])
        layout.addWidget(loader_box)
        layout.addWidget(java_note)
        get_java = self.java_link()
        get_java.hide()
        layout.addWidget(get_java)
        listed = payload.get("versions") or []

        def picked() -> None:
            entry: dict = next((v for v in listed if v["minecraft"] == versions.currentData()), {})
            loaders.clear()
            for loader in entry.get("loaders") or []:
                loaders.addItem(loader, loader)
            self.choice.update(minecraft=versions.currentData(), loader=loaders.currentData())
            have = (self.options.get("java") or {}).get("version_major")
            need = entry.get("java_required")
            old = have is not None and need is not None and have < need
            java_note.setVisible(bool(old))
            get_java.setVisible(bool(old))
            if old:
                java_note.setText(
                    text("new.java_old", version=entry["minecraft"], need=need, have=have)
                )

        def fill() -> None:
            versions.clear()
            for v in listed:
                if v["stable"] or snapshots.isChecked():
                    words = (
                        v["minecraft"]
                        if v["stable"]
                        else text("new.snapshot_option", version=v["minecraft"])
                    )
                    versions.addItem(words, v["minecraft"])
            versions.setCurrentIndex(max(0, versions.findData(payload.get("latest_stable"))))
            picked()

        versions.currentIndexChanged.connect(lambda _i: picked())
        loaders.currentIndexChanged.connect(
            lambda _i: self.choice.update(loader=loaders.currentData())
        )
        snapshots.toggled.connect(lambda _on: fill())
        fill()
        refill(self.version_slot, [frame])
        refill(self.details_slot, [self.details_card(kind), self.rules_card(kind)])

    def details_card(self, kind: dict) -> QFrame:
        frame, layout = card(text("new.step_details"))
        self.name = QLineEdit()
        self.name.setMaxLength(60)
        self.name.setObjectName("newName")
        folder, self.folder = self.folder_field(
            text("new.folder"), text("new.folder_hint"), "C:\\Minecraft\\Survival"
        )
        row = QHBoxLayout()
        row.addWidget(field(text("add.name"), self.name), 1)
        row.addWidget(folder, 1)
        layout.addLayout(row)
        layout.addWidget(label(text("serverset.color"), "sub"))
        layout.addWidget(self.colors())
        self.memory: QSpinBox | None = None
        if kind.get("edition") == "bedrock":
            port = (self.options.get("bedrock") or {}).get("port")
            layout.addWidget(
                label(
                    text("new.bedrock_port_hint", port=port)
                    if known(port)
                    else text("new.bedrock_no_port"),
                    "sub",
                )
            )
        else:
            self.memory = QSpinBox()
            self.memory.setRange(1024, self.options.get("total_mb") or 65536)
            self.memory.setSingleStep(512)
            self.memory.setSuffix(" MB")
            self.memory.setValue(self.options.get("memory_mb") or 2048)
            layout.addWidget(
                field(text("new.memory"), self.memory, self.options.get("memory_reason") or "")
            )
            layout.addWidget(label(text("new.port_hint", port=self.options.get("port")), "muted"))
        layout.addWidget(self.who_box())
        # Technical: a throwaway server for trying builds (agent/testserver.py).
        self.test = QCheckBox(text("test.make"))
        self.test.setVisible(mode["technical"])
        layout.addWidget(self.test)
        if mode["technical"]:
            layout.addWidget(label(text("test.make_hint"), "sub"))
        return frame

    def who_box(self) -> QWidget:
        """ "Who's this server for?", from this PC's first-run answer. A few
        friends or kids: the whitelist goes on, with their names."""
        from .welcome import PLAYED_BY

        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        self.who = QComboBox()
        self.who.setObjectName("newPlayedBy")
        self.who.addItem(text("welcome.for_unset"), "")
        for value, words in PLAYED_BY:
            self.who.addItem(text(words), value)
        self.who.setCurrentIndex(max(0, self.who.findData(self.options.get("played_by") or "")))
        column.addWidget(field(text("welcome.who_question"), self.who))
        self.names = QLineEdit()
        self.names.setObjectName("newPlayers")
        self.names.setPlaceholderText(text("new.players_placeholder"))
        names = field(text("new.players"), self.names, text("new.players_hint"))
        column.addWidget(names)

        def shown() -> None:
            names.setVisible(self.who.currentData() in ("friends", "kids"))

        self.who.currentIndexChanged.connect(lambda _i: shown())
        shown()
        return box

    def players(self) -> list[str]:
        if self.who.currentData() not in ("friends", "kids"):
            return []
        return [n.strip() for n in self.names.text().replace(";", ",").split(",") if n.strip()]

    def rules_card(self, kind: dict) -> QFrame:
        """Minecraft's rules (and for Bedrock, Mojang's Privacy Policy too)."""
        bedrock = kind.get("edition") == "bedrock"
        frame, layout = card(text("new.step_rules"))
        layout.addWidget(
            label(text("new.bedrock_terms_intro" if bedrock else "new.eula_intro"), "sub")
        )
        links = QHBoxLayout()
        terms = self.options.get("bedrock") or {}
        pages = [
            ("new.eula_link", terms.get("eula_url") if bedrock else self.options.get("eula_url"))
        ]
        if bedrock:
            pages.append(("new.privacy_link", terms.get("privacy_url")))
        for words, url in pages:
            link = push(text(words), "plain")
            link.clicked.connect(lambda _=False, u=url: self.window_.pc.open_link(u or ""))
            links.addWidget(link)
        links.addStretch()
        layout.addLayout(links)
        self.eula = QCheckBox(text("new.bedrock_tick" if bedrock else "new.eula_tick"))
        self.eula.setObjectName("newEula")
        layout.addWidget(self.eula)
        java = self.options.get("java") or {}
        if not bedrock and java and not known(java.get("version_major")):
            layout.addWidget(label(text("new.java_unknown"), "problem"))
            layout.addWidget(self.java_link())
        row = QHBoxLayout()
        create = push(text("new.create"), "primary")
        said = label(text("new.create_hint"), "sub")
        row.addWidget(create)
        row.addWidget(said, 1)
        layout.addLayout(row)

        def make() -> None:
            name, folder = self.name.text().strip(), self.folder.text().strip()
            if not self.choice["minecraft"]:
                said.setText(text("new.need_version"))
            elif not name or not folder:
                said.setText(text("add.need_name_and_folder"))
            elif not self.eula.isChecked():
                said.setText(text("new.need_bedrock_terms" if bedrock else "new.need_eula"))
            else:
                create.setEnabled(False)
                said.setText(text("new.creating"))
                body = {
                    "name": name,
                    "directory": folder,
                    "type": kind["id"],
                    "minecraft_version": self.choice["minecraft"],
                    "loader_version": self.choice["loader"],
                    "memory_mb": self.memory.value() if self.memory else None,
                    "color": self.choice["color"],
                    "vanilla_spawns": bool(self.spawns and self.spawns.isChecked()),
                    "eula_accepted": True,
                    "test": self.test.isChecked(),
                    "played_by": self.who.currentData(),
                    "players": self.players(),
                }
                window = self.window_
                window.run(
                    lambda: window.agent.call("POST", "/new-server", body, slow=True),
                    lambda result: self.created(result, text("new.created", name=result["name"])),
                    lambda exc: said.setText(str(exc)),
                    lambda: create.setEnabled(True),
                )

        create.clicked.connect(make)
        return frame

    # ------------------------------------------------------------ your own jar
    def custom_card(self) -> QFrame:
        """Technical, on the agent's own PC: a new server that runs the
        owner's own jar. The agent refuses it for anyone but the owner."""
        frame, layout = card(text("custom.title"))
        layout.addWidget(label(text("custom.intro"), "sub"))
        jar = QLineEdit()
        jar.setReadOnly(True)
        choose = push(text("custom.choose_jar"))
        choose.clicked.connect(
            lambda: jar.setText(
                self.window_.pc.pick_file(text("custom.jar"), f"{text('custom.jar')} (*.jar)")
                or jar.text()
            )
        )
        pick = QHBoxLayout()
        pick.addWidget(jar, 1)
        pick.addWidget(choose)
        holder = QWidget()
        holder.setLayout(pick)
        bases = QComboBox()
        for kind in self.options["types"]:
            if kind.get("edition") != "bedrock":
                bases.addItem(kind["name"], kind["id"])
        bases.setCurrentIndex(max(0, bases.findData("paper")))
        row = QHBoxLayout()
        row.addWidget(field(text("custom.jar"), holder), 2)
        row.addWidget(field(text("custom.based_on"), bases), 1)
        layout.addLayout(row)
        name = QLineEdit()
        name.setMaxLength(60)
        folder, folder_box = self.folder_field(
            text("new.folder"), text("new.folder_hint"), "C:\\Minecraft\\MyFork"
        )
        row = QHBoxLayout()
        row.addWidget(field(text("add.name"), name), 1)
        row.addWidget(folder, 1)
        layout.addLayout(row)
        layout.addWidget(notice("custom.warning"))
        trust = QCheckBox(text("custom.trust"))
        eula = QCheckBox(text("new.eula_tick"))
        layout.addWidget(trust)
        layout.addWidget(eula)
        create = push(text("new.create"), "primary")
        said = label(kind="sub")
        buttons = QHBoxLayout()
        buttons.addWidget(create)
        buttons.addWidget(said, 1)
        layout.addLayout(buttons)

        def make() -> None:
            if not jar.text():
                said.setText(text("custom.need_jar"))
            elif not name.text().strip() or not folder_box.text().strip():
                said.setText(text("add.need_name_and_folder"))
            elif not trust.isChecked():
                said.setText(text("custom.need_trust"))
            elif not eula.isChecked():
                said.setText(text("new.need_eula"))
            else:
                create.setEnabled(False)
                said.setText(text("new.creating"))
                body = {
                    "name": name.text().strip(),
                    "directory": folder_box.text().strip(),
                    "jar": jar.text(),
                    "based_on": bases.currentData(),
                    "color": self.choice["color"],
                    "trusted": True,
                    "eula_accepted": True,
                }
                window = self.window_
                window.run(
                    lambda: window.agent.call("POST", "/new-server/custom-jar", body, slow=True),
                    lambda result: self.created(result, text("new.created", name=result["name"])),
                    lambda exc: said.setText(str(exc)),
                    lambda: create.setEnabled(True),
                )

        create.clicked.connect(make)
        return frame

    # ------------------------------------------------------------ bring a server in
    def bring_card(self) -> QFrame:
        """A folder or zip is read first and what was found is shown; only
        then is it copied (as a job), so the original never changes."""
        frame, layout = card(text("bring.title"))
        layout.addWidget(label(text("bring.intro"), "sub"))
        path = QLineEdit()
        path.setMaxLength(400)
        path.setPlaceholderText("C:\\Downloads\\MyServer.zip")
        row = QHBoxLayout()
        row.addWidget(path, 1)
        if can_choose(self.window_):
            folder = push(text("bring.pick_folder"))
            folder.clicked.connect(
                lambda: choose_folder(
                    self.window_, text("bring.path"), path.text().strip(), path.setText
                )
            )
            row.addWidget(folder)
        if self.window_.agent.place == "this PC":
            pc = self.window_.pc
            zipped = push(text("bring.pick_zip"))
            zipped.clicked.connect(
                lambda: path.setText(pc.pick_file(text("bring.path"), "Zip (*.zip)") or path.text())
            )
            row.addWidget(zipped)
        read = push(text("bring.read"), "primary")
        row.addWidget(read)
        layout.addWidget(label(text("bring.path"), "sub"))
        layout.addLayout(row)
        self.bring_slot = QVBoxLayout()
        layout.addLayout(self.bring_slot)

        def read_it() -> None:
            if not path.text().strip():
                return
            refill(self.bring_slot, [label(text("bring.reading"), "sub")])
            window = self.window_
            window.run(
                lambda: window.agent.call("POST", "/bring-in/read", {"path": path.text().strip()}),
                self.show_found,
                lambda exc: refill(self.bring_slot, [label(str(exc), "problem")]),
            )

        read.clicked.connect(read_it)
        return frame

    def show_found(self, found: dict) -> None:
        shown = [label(text("bring.found", summary=found["summary"]), "step")]
        if found.get("minecraft"):
            shown.append(label(text("bring.from_files"), "sub"))
        if found.get("needs_install"):
            shown.append(label(text("bring.needs_install", name=found["type_name"]), "sub"))
        if found.get("problem"):
            refill(self.bring_slot, [*shown, label(found["problem"], "problem")])
            return
        custom = found.get("type") is None
        if custom and not mode["technical"]:
            refill(self.bring_slot, [*shown, label(text("bring.unknown_simple"), "problem")])
            return
        form = QWidget()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 0, 0)
        bases, jars, trust = QComboBox(), QComboBox(), QCheckBox(text("custom.trust"))
        if custom:
            layout.addWidget(label(text("bring.unknown"), "notice"))
            for kind in self.options["types"]:
                if kind.get("edition") != "bedrock":
                    bases.addItem(kind["name"], kind["id"])
            for jar in found.get("jars") or []:
                jars.addItem(jar, jar)
            jars.setCurrentIndex(max(0, jars.findData(found.get("jar"))))
            row = QHBoxLayout()
            row.addWidget(field(text("custom.based_on"), bases), 1)
            row.addWidget(field(text("bring.which_jar"), jars), 1)
            layout.addLayout(row)
            layout.addWidget(notice("custom.warning"))
            layout.addWidget(trust)
        name = QLineEdit(Path(found["path"]).stem[:60])
        name.setMaxLength(60)
        folder, folder_box = self.folder_field(
            text("bring.folder"), text("bring.folder_hint"), "C:\\Minecraft\\Survival"
        )
        row = QHBoxLayout()
        row.addWidget(field(text("add.name"), name), 1)
        row.addWidget(folder, 1)
        layout.addLayout(row)
        go = push(text("bring.button"), "primary")
        said = label(kind="sub")
        buttons = QHBoxLayout()
        buttons.addWidget(go)
        buttons.addWidget(said, 1)
        layout.addLayout(buttons)

        def start() -> None:
            if not name.text().strip() or not folder_box.text().strip():
                said.setText(text("add.need_name_and_folder"))
                return
            if custom and not trust.isChecked():
                said.setText(text("custom.need_trust"))
                return
            go.setEnabled(False)
            body = {
                "path": found["path"],
                "name": name.text().strip(),
                "directory": folder_box.text().strip(),
                **(
                    {"based_on": bases.currentData(), "jar": jars.currentData(), "trusted": True}
                    if custom
                    else {}
                ),
            }
            window = self.window_
            window.run(
                lambda: window.agent.call("POST", "/bring-in", body),
                lambda _r: said.setText(text("bring.started", name=body["name"])),
                lambda exc: said.setText(str(exc)),
                lambda: go.setEnabled(True),
            )

        go.clicked.connect(start)
        refill(self.bring_slot, [*shown, form])

    # ------------------------------------------------------------ from backup copies
    def back_card(self) -> QFrame:
        """On a new PC: the servers in the off-PC backup folder, each rebuilt
        from its newest copy. The folder is only read."""
        frame, layout = card(text("back.title"))
        layout.addWidget(label(text("back.intro"), "sub"))
        folder, box = self.folder_field(text("back.folder"), "", "E:\\Backups")
        layout.addWidget(folder)
        read = push(text("bring.read"), "primary")
        row = QHBoxLayout()
        row.addWidget(read)
        row.addStretch()
        layout.addLayout(row)
        self.back_slot = QVBoxLayout()
        layout.addLayout(self.back_slot)

        def read_it() -> None:
            if not box.text().strip():
                return
            refill(self.back_slot, [label(text("bring.reading"), "sub")])
            window = self.window_
            window.run(
                lambda: window.agent.call(
                    "POST", "/bring-back/read", {"folder": box.text().strip()}
                ),
                lambda found: self.show_backed_up(box.text().strip(), found["servers"]),
                lambda exc: refill(self.back_slot, [label(str(exc), "problem")]),
            )

        read.clicked.connect(read_it)
        return frame

    def show_backed_up(self, source: str, servers: list[dict]) -> None:
        shown: list[QWidget] = []
        picks: list[tuple[dict, QCheckBox, QLineEdit | None]] = []
        for s in servers:
            tick = QCheckBox(s["name"])
            parts = [
                " ".join(x for x in (s.get("type_name"), s.get("minecraft")) if x),
                text("back.newest", when=clock(s["backup_at"]), size=size(s["size_bytes"])),
            ]
            shown.append(tick)
            words = s.get("problem") or "  ·  ".join(p for p in parts if p)
            if s.get("here") and not s.get("problem"):
                words += "  ·  " + text("back.here")
            shown.append(label(words, "problem" if s.get("problem") else "sub"))
            version: QLineEdit | None = None
            if s.get("problem"):
                tick.setEnabled(False)
            else:
                tick.setChecked(not s.get("here"))
                if not s.get("minecraft"):
                    version = QLineEdit()
                    version.setMaxLength(64)
                    version.setPlaceholderText(text("back.version"))
                    version.setAccessibleName(text("back.version"))
                    shown.append(version)
            picks.append((s, tick, version))
        place, place_box = self.folder_field(
            text("back.where"), text("back.where_hint"), "C:\\Minecraft"
        )
        shown.append(place)
        eula = QCheckBox(text("new.eula_tick"))
        link = push(text("new.eula_link"), "plain")
        link.clicked.connect(lambda: self.window_.pc.open_link(self.options.get("eula_url") or ""))
        shown += [link, eula]
        go = push(text("back.button"), "primary")
        said = label(kind="sub")
        buttons = QWidget()
        h = QHBoxLayout(buttons)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(go)
        h.addWidget(said, 1)
        shown.append(buttons)

        def start() -> None:
            chosen = [(s, v) for s, tick, v in picks if tick.isChecked()]
            parent = place_box.text().strip()
            if not chosen or not parent:
                said.setText(text("back.need_pick"))
                return
            if not eula.isChecked():
                said.setText(text("new.need_eula"))
                return
            go.setEnabled(False)
            for s, version in chosen:
                bring(
                    {
                        "folder": source,
                        "server": s["id"],
                        "name": s["name"],
                        "directory": str(Path(parent) / s["name"]),
                        "minecraft_version": version.text().strip() if version else None,
                        "eula_accepted": True,
                    }
                )

        def bring(body: dict) -> None:
            window = self.window_
            window.run(
                lambda: window.agent.call("POST", "/bring-back", body),
                lambda _r: said.setText(text("bring.started", name=body["name"])),
                lambda exc: said.setText(str(exc)),
                lambda: go.setEnabled(True),
            )

        go.clicked.connect(start)
        refill(self.back_slot, shown)

    # ------------------------------------------------------------ from a modpack
    def pack_card(self) -> QFrame:
        frame, layout = card(text("pack.new_title"))
        layout.addWidget(label(text("pack.new_intro"), "sub"))
        choose = push(text("pack.choose"), "primary")
        row = QHBoxLayout()
        row.addWidget(choose)
        row.addStretch()
        layout.addLayout(row)
        line = QHBoxLayout()
        self.pack_box = QLineEdit()
        self.pack_box.setMaxLength(100)
        self.pack_box.setPlaceholderText(text("pack.find_placeholder"))
        self.pack_box.setAccessibleName(text("pack.find_placeholder"))
        find = push(text("pack.find"))
        line.addWidget(self.pack_box, 1)
        line.addWidget(find)
        layout.addLayout(line)
        self.pack_slot = QVBoxLayout()
        layout.addLayout(self.pack_slot)
        choose.clicked.connect(self.pick_pack)
        find.clicked.connect(self.find_pack)
        self.pack_box.returnPressed.connect(self.find_pack)
        return frame

    def find_pack(self) -> None:
        """A modpack from Modrinth or CurseForge by name, read like a file."""
        query = self.pack_box.text().strip()
        if query:
            find_pack(self.window_, query, "", self.say_pack, self.show_pack)

    def say_pack(self, words: str) -> None:
        refill(self.pack_slot, [label(words, "sub")] if words else [])

    def take(self, paths: list[str]) -> None:
        """A modpack dropped on the "+" tab."""
        self.ways.choose("1")
        self.panels.setCurrentIndex(1)
        self.read_pack(paths[0])

    def pick_pack(self) -> None:
        path = self.window_.pc.pick_file(
            text("pack.new_title"), f"{text('pack.choose')} (*.mrpack)"
        )
        if path:
            self.read_pack(path)

    def read_pack(self, path: str) -> None:
        refill(self.pack_slot, [label(text("pack.reading"), "sub")])
        window = self.window_
        window.run(
            lambda: window.agent.upload("/modpacks/inspect", path),
            self.show_pack,
            lambda exc: refill(self.pack_slot, [label(str(exc), "problem")]),
        )

    def show_pack(self, read: dict) -> None:
        pack, token, window = read["pack"], read["token"], self.window_
        shown = [label(line, "sub") for line in pack_lines(pack)]
        if not pack.get("can_import"):
            window.run(
                lambda: window.agent.call("DELETE", f"/modpacks/{token}"),
                lambda _r: None,
                lambda _e: None,
            )
            refill(self.pack_slot, shown)
            return
        form = QWidget()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 0, 0)
        name = QLineEdit(pack["name"][:60])
        name.setMaxLength(60)
        name.setObjectName("packName")
        folder, folder_box = self.folder_field(
            text("pack.folder"), text("pack.folder_hint"), "C:\\Minecraft\\Modpack"
        )
        row = QHBoxLayout()
        row.addWidget(field(text("add.name"), name), 1)
        row.addWidget(folder, 1)
        layout.addLayout(row)
        eula = QCheckBox(text("pack.eula"))
        eula.setObjectName("packEula")
        read_them = push(text("pack.eula_link"), "plain")
        read_them.clicked.connect(lambda: window.pc.open_link(self.options.get("eula_url") or ""))
        tick = QHBoxLayout()
        tick.addWidget(eula)
        tick.addWidget(read_them)
        tick.addStretch()
        layout.addLayout(tick)
        create = push(text("pack.create"), "primary")
        said = label(text("pack.create_hint"), "sub")
        buttons = QHBoxLayout()
        buttons.addWidget(create)
        buttons.addWidget(said, 1)
        layout.addLayout(buttons)

        def make() -> None:
            if not name.text().strip() or not folder_box.text().strip():
                said.setText(text("add.need_name_and_folder"))
                return
            if not eula.isChecked():
                said.setText(text("pack.need_eula"))
                return
            create.setEnabled(False)
            said.setText(text("pack.creating"))
            body = {
                "name": name.text().strip(),
                "directory": folder_box.text().strip(),
                "eula_accepted": True,
                # Its own jars are listed above the Create button.
                "own_jars": bool(pack.get("own_jars")),
            }
            window.run(
                lambda: window.agent.call("POST", f"/modpacks/{token}/new-server", body, slow=True),
                lambda result: self.created(result, text("pack.created", name=result["name"])),
                lambda exc: said.setText(str(exc)),
                lambda: create.setEnabled(True),
            )

        create.clicked.connect(make)
        refill(self.pack_slot, [*shown, form])

    # ------------------------------------------------------------ already on this PC
    def have_card(self) -> QFrame:
        frame, layout = card(text("add.existing"))
        layout.addWidget(label(text("add.existing_hint"), "sub"))
        name = QLineEdit()
        name.setMaxLength(60)
        name.setObjectName("haveName")
        folder, folder_box = self.folder_field(text("add.folder"), "", "C:\\Minecraft\\Creative")
        row = QHBoxLayout()
        row.addWidget(field(text("add.name"), name), 1)
        row.addWidget(folder, 1)
        layout.addLayout(row)
        kinds = QComboBox()
        for kind in self.options["types"]:
            kinds.addItem(kind["name"], kind["id"])
        kinds.setCurrentIndex(max(0, kinds.findData("fabric")))
        layout.addWidget(field(text("add.kind"), kinds, text("add.kind_hint")))
        layout.addWidget(label(text("serverset.color"), "sub"))
        layout.addWidget(self.colors())
        jar = QLineEdit()
        jar.setMaxLength(180)
        jar.setPlaceholderText("fabric-server-launch.jar")
        if mode["technical"]:
            layout.addWidget(field(text("add.jar"), jar, text("add.jar_hint")))
        buttons = QHBoxLayout()
        add = push(text("add.submit"), "primary")
        said = label(kind="sub")
        buttons.addWidget(add)
        buttons.addWidget(said, 1)
        layout.addLayout(buttons)

        def add_it() -> None:
            if not name.text().strip() or not folder_box.text().strip():
                said.setText(text("add.need_name_and_folder"))
                return
            add.setEnabled(False)
            said.setText(text("add.adding"))
            body = {
                "name": name.text().strip(),
                "directory": folder_box.text().strip(),
                "jar": jar.text().strip(),
                "type": kinds.currentData(),
                "color": self.choice["color"],
            }
            window = self.window_

            def done(result: dict) -> None:
                words = [
                    text("add.added", name=result["server"]["name"]),
                    *(result.get("warnings") or []),
                ]
                window.open_new(result["server"]["id"], " ".join(words))

            window.run(
                lambda: window.agent.call("POST", "/servers", body),
                done,
                lambda exc: said.setText(str(exc)),
                lambda: add.setEnabled(True),
            )

        add.clicked.connect(add_it)
        return frame
