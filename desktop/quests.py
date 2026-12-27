"""The Roleplay and Quests page, in three parts. Quests: a guide box on how
quests work on this kind of server, one server's quests (made here, joined in
Discord), "done" claims to approve with their screenshot, "Let players suggest
quests" and the ideas players sent, the rewards not given yet (Technical) and
the Level roles of each Discord server it's set up in. Community events:
events and polls (desktop/events.py). Roleplay features: each feature with
what it does, turned on or off here (Manage mods too), greyed with the reason
where it can't run, and the Races and character cards of players. For the
owner and people with Manage quests; the agent checks that too."""

from __future__ import annotations

import base64
import html
import json
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .discord import levels_box
from .overview import card
from .parts import Row
from .ui import Page, clock, label, notice, push, refill
from .words import mode, text

if TYPE_CHECKING:
    from .window import MainWindow

REPEATS = ("once", "daily", "weekly", "monthly", "yearly")
NEEDS_GOAL = ("stat", "advancement", "items", "bounty", "boss", "job", "skill", "npc")
SHOT_WIDTH = 320  # the screenshot as shown; the full picture stays on the PC


def short(name: str) -> str:
    return name.removeprefix("minecraft:").replace("_", " ")


def task_words(q: dict) -> str:
    goal = q.get("goal") or ""
    if q["kind"] == "stat":
        section, _, name = goal.partition(" ")
        goal = f"{short(section)}: {short(name)}"
    return text(f"quests.task.{q['kind']}", count=q["count"], goal=short(goal))


def reward_words(r: dict, roles: dict[str, str], money: str = "Coins") -> str:
    """A reward in words; ``money`` is the owner's name for the coins."""
    return text(
        f"quests.reward.{r['kind']}",
        role=roles.get(r.get("role_id", ""), text("value.unknown")),
        item=short(r.get("item", "")),
        count=r.get("count", ""),
        levels=r.get("levels", ""),
        amount=r.get("amount", ""),
        title=r.get("title", ""),
        job=r.get("job", ""),
        skill=r.get("skill", ""),
        percent=r.get("percent", ""),
        minutes=r.get("minutes", ""),
        money=money,
    )


def card_html(made: dict) -> str:
    """The download card's words: one block per mod, with a bold line for
    the ones players must install too."""
    e = html.escape
    parts = [f"<p>{e(text('quests.card.body', name=made['name']))}</p>"]
    for mod in made.get("mods") or []:
        if mod.get("state") == "turn_on":
            facts = text("quests.card.turn_on")
        else:
            facts = text(
                "quests.card.facts",
                size=mod.get("size") or "",
                license=mod.get("license") or "",
                source=mod.get("source") or "",
                loaders=mod.get("loaders") or "",
            )
        block = f"<p><b>{e(mod['name'])}</b><br>{e(mod.get('sentence') or '')}<br>{e(facts)}"
        if mod.get("page"):
            block += f"<br>{e(mod['page'])}"
        if mod.get("players_need"):
            block += f"<br><b>{e(text('quests.card.players_need'))}</b>"
        if mod.get("java_only"):
            block += f"<br><b>{e(text('quests.card.java_only'))}</b>"
        parts.append(block + "</p>")
    if made.get("turns_on"):
        parts.append(f"<p>{e(text('quests.sets.turns_on', names=', '.join(made['turns_on'])))}</p>")
    for skipped in made.get("skipped") or []:
        parts.append(f"<p>{e(text('quests.sets.skipped', **skipped))}</p>")
    here = list(made.get("already_here") or [])
    if here:
        parts.append(f"<p>{e(text('quests.card.already_here', names=', '.join(here)))}</p>")
    return "".join(parts)


def swap_html(preview: dict, made: dict | None) -> str:
    """What the Mod used swap does to each player, then what pauses; the
    new mod's download card follows when it isn't here."""
    e = html.escape
    lines = [text("quests.swap.preview_body", backup=preview.get("backup") or "")]
    for p in preview.get("players") or []:
        line = text("quests.swap.player", player=p["player"], before=p["before"], after=p["after"])
        lines.append(line + (f" ({p['note']})" if p.get("note") else ""))
    lines += preview.get("notes") or []
    if preview.get("paused"):
        lines.append(text("quests.swap.paused", titles=", ".join(preview["paused"])))
    words = "".join(f"<p>{e(line)}</p>" for line in lines)
    return words + (card_html(made) if made else "")


class RewardFields:
    """The reward templates' fields (a Discord role, an item, Minecraft XP,
    Level XP, and with ``money`` the Roleplay features' rewards), shared by
    the quest and event forms. ``form`` tells the two apart for screen
    readers. Roleplay rewards are quest rewards only, so the event form
    leaves ``money`` off."""

    def __init__(self, form: str = "", money: bool = False) -> None:
        self.role = QComboBox()
        self.item = QLineEdit()
        self.item.setPlaceholderText("diamond")
        self.item.setMaxLength(100)
        self.item_count = QSpinBox()
        self.item_count.setRange(1, 64)
        self.xp = QSpinBox()
        self.xp.setRange(0, 30)
        self.level_xp = QSpinBox()
        self.level_xp.setRange(0, 500)
        self.level_xp.setSingleStep(10)
        self.money = QSpinBox()
        self.money.setSingleStep(10)
        self.money.setEnabled(False)  # until Money is on in Roleplay features
        self.title = QLineEdit()
        self.title.setMaxLength(24)
        self.title.setPlaceholderText("Dragon Slayer")
        self.trophy = QComboBox()
        self.entry = QComboBox()
        self.double = QCheckBox(text("quests.reward_double"))
        self.job = QComboBox()
        self.job_xp = QSpinBox()
        self.job_xp.setRange(0, 100_000)
        self.job_xp.setSingleStep(100)
        self.boost = QSpinBox()  # 0 means no pay boost
        self.boost.setRange(0, 100)
        self.boost.setSingleStep(10)
        self.boost.setSuffix("%")
        self.boost_minutes = QSpinBox()
        self.boost_minutes.setRange(5, 120)
        self.boost_minutes.setValue(30)
        self.claim_blocks = QSpinBox()
        self.claim_blocks.setRange(0, 10_000)
        self.claim_blocks.setSingleStep(100)
        self.skill = QComboBox()
        self.skill_xp = QSpinBox()
        self.skill_xp.setRange(0, 10_000)
        self.skill_xp.setSingleStep(100)
        self.spell = QComboBox()
        jobs = (
            self.job,
            self.job_xp,
            self.boost,
            self.boost_minutes,
            self.claim_blocks,
            self.skill,
            self.skill_xp,
            self.spell,
        )
        for extra in (self.title, self.trophy, self.entry, self.double, *jobs):
            extra.setEnabled(False)  # until its feature is on
        fields: list[tuple[str, QWidget]] = [
            ("quests.reward_role", self.role),
            ("quests.reward_item", self.item),
            ("quests.reward_item_count", self.item_count),
            ("quests.reward_xp", self.xp),
            ("quests.reward_level_xp", self.level_xp),
        ]
        if money:
            fields += [
                ("quests.reward_money", self.money),
                ("quests.reward_title", self.title),
                ("quests.reward_trophy", self.trophy),
                ("quests.reward_entry", self.entry),
            ]
        self.grid = QGridLayout()
        for i, (key, widget) in enumerate(fields):
            widget.setAccessibleName(f"{text(key)}, {form}" if form else text(key))
            self.grid.addWidget(label(text(key), "sub"), 0, i)
            self.grid.addWidget(widget, 1, i)
            self.grid.setColumnStretch(i, 1)
        if money:
            self.double.setAccessibleName(text("quests.reward_double"))
            self.grid.addWidget(self.double, 2, 0, 1, len(fields))
            for i, (key, widget) in enumerate(
                (
                    ("quests.reward_job", self.job),
                    ("quests.reward_job_xp", self.job_xp),
                    ("quests.reward_job_boost", self.boost),
                    ("quests.reward_job_minutes", self.boost_minutes),
                    ("quests.reward_claim_blocks", self.claim_blocks),
                )
            ):
                widget.setAccessibleName(text(key))
                self.grid.addWidget(label(text(key), "sub"), 3, i)
                self.grid.addWidget(widget, 4, i)
            for i, (key, widget) in enumerate(
                (
                    ("quests.reward_skill", self.skill),
                    ("quests.reward_skill_xp", self.skill_xp),
                    ("quests.reward_spell", self.spell),
                )
            ):
                widget.setAccessibleName(text(key))
                self.grid.addWidget(label(text(key), "sub"), 5, i)
                self.grid.addWidget(widget, 6, i)

    def fill_roles(self, roles: dict[str, str], bot: bool) -> None:
        role = self.role.currentData()
        self.role.clear()
        self.role.addItem(text("quests.reward_none"), None)
        for rid, name in sorted(roles.items(), key=lambda x: x[1].lower()):
            self.role.addItem(name, rid)
        self.role.setCurrentIndex(max(self.role.findData(role), 0))
        self.role.setEnabled(bot)

    def fill_money(self, on: bool, top: int) -> None:
        """Coins can be picked only while Money is on; the agent checks it too."""
        self.money.setRange(0, top)
        self.money.setEnabled(on)
        if not on:
            self.money.setValue(0)

    def fill_extras(self, data: dict) -> None:
        """Titles, boss trophies and event rewards can be picked only while
        their feature is on; the agent checks it too."""
        on = {f["key"] for f in data.get("features") or [] if f["state"] == "on"}
        for box, rows, key in (
            (self.trophy, data.get("bosses") or [], "key"),
            (self.entry, data.get("entry_events") or [], "id"),
        ):
            picked = box.currentData()
            box.clear()
            box.addItem(text("quests.reward_none"), None)
            for row in rows:
                box.addItem(row.get("name") or row["title"], row[key])
            box.setCurrentIndex(max(box.findData(picked), 0))
        self.title.setEnabled("titles" in on)
        self.trophy.setEnabled("boss_events" in on)
        self.entry.setEnabled("events" in on)
        self.double.setEnabled("events" in on)
        picked = self.job.currentData()
        self.job.clear()
        for job in data.get("jobs") or []:
            self.job.addItem(job, job)
        self.job.setCurrentIndex(max(self.job.findData(picked), 0))
        jobs = "jobs" in on and bool(data.get("jobs"))
        self.job.setEnabled(jobs)
        self.job_xp.setEnabled(jobs)
        # JobsAddon (mods) has no pay boost; Jobs Reborn (plugins) has
        boost = jobs and data.get("guide") == "plugins"
        self.boost.setEnabled(boost)
        self.boost_minutes.setEnabled(boost)
        # Only GriefPrevention (plugins) takes bonus claim blocks from the console
        self.claim_blocks.setEnabled("land_claims" in on and data.get("guide") == "plugins")
        for box, rows in (
            (self.skill, data.get("skills") or []),
            (self.spell, data.get("spells") or []),
        ):
            picked = box.currentData()
            box.clear()
            if box is self.spell:
                box.addItem(text("quests.reward_none"), None)
            for row in rows:
                box.addItem(row, row)
            box.setCurrentIndex(max(box.findData(picked), 0))
        skills = "skills" in on and bool(data.get("skills"))
        self.skill.setEnabled(skills)
        self.skill_xp.setEnabled(skills)
        self.spell.setEnabled("magic" in on and bool(data.get("spells")))

    def values(self) -> list[dict[str, Any]]:
        rewards: list[dict[str, Any]] = []
        if self.role.currentData():
            rewards.append({"kind": "role", "role_id": self.role.currentData()})
        if self.item.text().strip():
            rewards.append(
                {"kind": "item", "item": self.item.text().strip(), "count": self.item_count.value()}
            )
        if self.xp.value():
            rewards.append({"kind": "xp", "levels": self.xp.value()})
        if self.level_xp.value():
            rewards.append({"kind": "level_xp", "amount": self.level_xp.value()})
        if self.money.isEnabled() and self.money.value():
            rewards.append({"kind": "money", "amount": self.money.value()})
        if self.title.isEnabled() and self.title.text().strip():
            rewards.append({"kind": "title", "title": self.title.text().strip()})
        if self.trophy.isEnabled() and self.trophy.currentData():
            rewards.append({"kind": "trophy", "boss": self.trophy.currentData()})
        if self.entry.isEnabled() and self.entry.currentData():
            rewards.append({"kind": "event_entry", "event_id": self.entry.currentData()})
        if self.double.isEnabled() and self.double.isChecked():
            rewards.append({"kind": "double_hour"})
        job = self.job.currentData()
        if self.job_xp.isEnabled() and job and self.job_xp.value():
            rewards.append({"kind": "job_xp", "job": job, "amount": self.job_xp.value()})
        if self.boost.isEnabled() and job and self.boost.value():
            rewards.append(
                {
                    "kind": "job_pay_boost",
                    "job": job,
                    "percent": self.boost.value(),
                    "minutes": self.boost_minutes.value(),
                }
            )
        if self.claim_blocks.isEnabled() and self.claim_blocks.value():
            rewards.append({"kind": "claim_blocks", "amount": self.claim_blocks.value()})
        skill = self.skill.currentData()
        if self.skill_xp.isEnabled() and skill and self.skill_xp.value():
            rewards.append({"kind": "skill_xp", "skill": skill, "amount": self.skill_xp.value()})
        if self.spell.isEnabled() and self.spell.currentData():
            rewards.append({"kind": "spell", "item": self.spell.currentData()})
        return rewards

    def clear(self) -> None:
        self.item.clear()
        self.title.clear()
        self.double.setChecked(False)
        for box in (self.trophy, self.entry, self.spell):
            box.setCurrentIndex(0)
        for spin in (
            self.xp,
            self.level_xp,
            self.money,
            self.job_xp,
            self.boost,
            self.claim_blocks,
            self.skill_xp,
        ):
            spin.setValue(0)


class QuestsPage(Page):
    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.data: dict = {}
        self.suggestion: int | None = None  # the idea the form is making into a quest
        self.guide = QVBoxLayout()
        self.column.addLayout(self.guide)
        self.no_bot = label(text("quests.no_bot"), "sub")
        self.column.addWidget(self.no_bot)
        self.column.addWidget(label(text("quests.part.quests"), name="title"))
        self.listed, layout = card(text("quests.list"), box=False)
        self.rows = QVBoxLayout()
        layout.addLayout(self.rows)
        self.column.addWidget(self.listed)
        self.chains, layout = card(text("quests.chains"), box=False)
        self.chain_rows = QVBoxLayout()
        layout.addLayout(self.chain_rows)
        self.column.addWidget(self.chains)
        self.claims, layout = card(text("quests.claims"), box=False)
        self.claim_rows = QVBoxLayout()
        layout.addLayout(self.claim_rows)
        self.column.addWidget(self.claims)
        self.player_ideas = QCheckBox(text("quests.player_ideas"))
        self.player_ideas.clicked.connect(self.let_players_suggest)
        self.column.addWidget(self.player_ideas)
        self.ideas, layout = card(text("quests.ideas"), box=False)
        self.idea_rows = QVBoxLayout()
        layout.addLayout(self.idea_rows)
        self.column.addWidget(self.ideas)
        self.suggested, layout = card(text("quests.suggested"), box=False)
        layout.addWidget(label(text("quests.suggested_intro"), "sub"))
        self.suggested_rows = QVBoxLayout()
        layout.addLayout(self.suggested_rows)
        self.column.addWidget(self.suggested)
        self.book, layout = card(text("quests.book.title"), box=False)
        layout.addWidget(label(text("quests.book.intro"), "sub"))
        self.book_on = QCheckBox(text("quests.book.on"))
        self.book_on.clicked.connect(self.give_guide)
        layout.addWidget(self.book_on)
        self.book_why = label(kind="muted")
        layout.addWidget(self.book_why)
        self.book_rows = QVBoxLayout()
        layout.addLayout(self.book_rows)
        self.column.addWidget(self.book)
        self.form = self.new_quest_form()
        self.column.addWidget(self.form)
        self.waiting, layout = card(text("quests.rewards_waiting"))
        self.reward_rows = QVBoxLayout()
        layout.addLayout(self.reward_rows)
        self.column.addWidget(self.waiting)
        self.levels = QVBoxLayout()
        self.column.addLayout(self.levels)
        from .events import EventsPart  # it uses this file's reward fields

        self.column.addWidget(label(text("quests.part.events"), name="title"))
        self.events = EventsPart(self)
        for part in self.events.cards:
            self.column.addWidget(part)
        self.column.addWidget(label(text("quests.part.roleplay"), name="title"))
        self.features, layout = card(text("quests.features"), box=False)
        layout.addWidget(label(text("quests.sets.intro"), "sub"))
        self.set_buttons = QHBoxLayout()
        layout.addLayout(self.set_buttons)
        self.feature_rows = QVBoxLayout()
        layout.addLayout(self.feature_rows)
        self.column.addWidget(self.features)
        self.money_card = self.money_form()
        self.column.addWidget(self.money_card)
        self.boss_card = self.boss_form()
        self.column.addWidget(self.boss_card)
        self.race_card = self.race_form()
        self.column.addWidget(self.race_card)
        self.cards, layout = card(text("quests.cards.title"), box=False)
        self.card_rows = label(kind="muted")
        layout.addWidget(self.card_rows)
        self.column.addWidget(self.cards)
        self.titles, layout = card(text("quests.titles_held"), box=False)
        self.title_rows = label(kind="muted")
        layout.addWidget(self.title_rows)
        self.column.addWidget(self.titles)
        self.boards_card = self.boards_form()
        self.column.addWidget(self.boards_card)
        self.column.addStretch()

    def load(self) -> None:
        self.ask("GET", "/quests", self.show_quests)
        self.events.load()

    def let_players_suggest(self, on: bool) -> None:
        def failed(exc: Exception) -> None:
            self.player_ideas.setChecked(not on)
            self.window_.page_problem(exc)

        self.ask("PUT", "/quests/ideas", self.show_quests, failed, body={"on": on})

    def give_guide(self, on: bool) -> None:
        def failed(exc: Exception) -> None:
            self.book_on.setChecked(not on)
            self.window_.page_problem(exc)

        self.ask("PUT", "/quests/guide", self.show_quests, failed, body={"on": on})

    def show_book(self, data: dict) -> None:
        book = data.get("player_guide") or {}
        why = book.get("why_not")
        self.book_on.setChecked(bool(book.get("on")))
        self.book_on.setEnabled(not why or bool(book.get("on")))
        self.book_why.setText(why or "")
        self.book_why.setVisible(bool(why))
        rows = [self.book_section(s) for s in book.get("sections") or []]
        refill(self.book_rows, rows if book.get("on") else [])

    def book_section(self, s: dict) -> QWidget:
        """One section of the player guide: its words to edit, and a mark when a new
        or changed feature's words wait for the owner to look at them."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 8, 0, 0)
        column.addWidget(label(s["title"], "step"))
        if s.get("review"):
            column.addWidget(label(text("quests.book.review"), "sub"))
        words = QPlainTextEdit(s["text"])
        words.setAccessibleName(text("quests.book.words", title=s["title"]))
        words.setMinimumHeight(90)
        column.addWidget(words)
        line = QHBoxLayout()
        path = f"/quests/guide/sections/{s['key']}"
        save = push(text("quests.book.save"))
        save.setAccessibleName(f"{text('quests.book.save')}: {s['title']}")
        save.clicked.connect(
            lambda: self.ask("PUT", path, self.show_quests, body={"text": words.toPlainText()})
        )
        line.addWidget(save)
        if s.get("review"):
            fine = push(text("quests.book.fine"))
            fine.setAccessibleName(f"{text('quests.book.fine')}: {s['title']}")
            fine.clicked.connect(
                lambda: self.ask("PUT", path, self.show_quests, body={"text": None})
            )
            line.addWidget(fine)
        if s.get("edited"):
            reset = push(text("quests.book.reset"), "plain")
            reset.setAccessibleName(f"{text('quests.book.reset')}: {s['title']}")
            reset.clicked.connect(
                lambda: self.ask("PUT", path, self.show_quests, body={"text": ""})
            )
            line.addWidget(reset)
        line.addStretch()
        column.addLayout(line)
        return box

    def show_quests(self, data: dict) -> None:
        self.data = data
        roles = self.role_names()
        refill(self.guide, [self.guide_box(data)])
        self.no_bot.setVisible(not data.get("bot"))
        refill(
            self.rows,
            [self.quest_row(q, roles) for q in data.get("quests") or []]
            or [label(text("quests.none"), "sub")],
        )
        chains = data.get("chains") or []
        self.chains.setVisible(bool(chains))
        refill(self.chain_rows, [self.chain_line(c) for c in chains])
        claims = data.get("claims") or []
        self.claims.setVisible(bool(claims))
        refill(self.claim_rows, [self.claim_row(c) for c in claims])
        self.player_ideas.setChecked(bool(data.get("player_ideas")))
        ideas = data.get("suggestions") or []
        self.ideas.setVisible(bool(ideas))
        refill(self.idea_rows, [self.idea_row(s) for s in ideas])
        offered = data.get("suggested") or []
        self.suggested.setVisible(bool(offered))
        refill(self.suggested_rows, [self.suggested_row(s) for s in offered])
        self.show_book(data)
        owed = data.get("rewards") or []
        self.waiting.setVisible(bool(owed) and mode["technical"])
        refill(self.reward_rows, [self.reward_row(r, roles) for r in owed])
        self.fill_form_choices(roles)
        self.events.rewards.fill_roles(roles, bool(data.get("bot")))
        boxes: list[QWidget] = []
        for guild in data.get("guilds") or []:
            frame, layout = card(text("quests.levels", guild=guild["name"]))
            layout.addWidget(levels_box(guild, guild.get("roles") or [], self.save_levels(guild)))
            boxes.append(frame)
        refill(self.levels, boxes)
        features = data.get("features") or []
        locked = next((f["locked"] for f in features if f.get("locked")), None)
        refill(self.set_buttons, [self.set_button(s, locked) for s in data.get("sets") or []])
        refill(self.feature_rows, [self.feature_row(f) for f in features])
        self.show_money(data)
        self.show_bosses(data)
        self.show_races(data)
        self.show_boards(data.get("boards") or {})

    def guide_box(self, data: dict) -> QWidget:
        """The guide box "How quests work on this server", by the server's type, with
        Learn more (the longer help, shown in place) and Don't show again."""
        words = text(f"quests.guide.{data.get('guide') or 'vanilla'}")
        if data.get("crossplay"):
            words += " " + text("quests.guide.crossplay")
        box = notice("quests.guide.title", f"{text('quests.guide.title')}\n\n{words}")
        more = label(text("quests.guide.more"), "sub")
        more.hide()
        learn = push(text("help.learn_more"), "plain")
        learn.clicked.connect(lambda _=False: more.show())
        learn.clicked.connect(lambda _=False: learn.hide())
        column = cast(QVBoxLayout, box.layout())
        column.insertWidget(1, more)
        row = cast(QHBoxLayout, column.itemAt(column.count() - 1).layout())
        row.insertWidget(0, learn)
        return box

    def role_names(self) -> dict[str, str]:
        return {
            r["id"]: r["name"] for g in self.data.get("guilds") or [] for r in g.get("roles") or []
        }

    # ------------------------------------------------------------ rows
    def quest_row(self, q: dict, roles: dict[str, str]) -> QFrame:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        title = f"{q['id']}. {q['title']}"
        words.addWidget(label(title, "step"))
        parts = [task_words(q)]
        if q["repeat"] != "once":
            parts.append(text(f"quests.repeat.{q['repeat']}"))
        if q.get("ends_at"):
            parts.append(text("quests.until", time=clock(q["ends_at"] - 60)))
        if q.get("shared"):
            parts.insert(0, text("quests.server_goal"))
        if q.get("after_id"):
            parts.append(text("quests.starts_after_n", id=q["after_id"]))
            if q.get("choice"):
                parts.append(text("quests.one_path"))
        given = [reward_words(r, roles, self.coin_name()) for r in q.get("rewards") or []]
        parts.append(text("quests.rewards", rewards=", ".join(given) or text("quests.no_reward")))
        words.addWidget(label("  ·  ".join(parts), "sub"))
        if q.get("details"):
            words.addWidget(label(q["details"], "muted"))
        if q.get("story"):
            words.addWidget(label(text("quests.story_told", story=q["story"]), "muted"))
        if q.get("shared"):
            words.addWidget(self.goal_bar(q))
        members = q.get("members") or []
        done = [m["name"] or m["discord_id"] for m in members if m.get("finished_at")]
        going = [
            f"{m['name'] or m['discord_id']} {m['progress']}/{q['count']}"
            for m in members
            if not m.get("finished_at")
        ]
        line = text("quests.joined", n=q.get("joined", 0))
        if done:
            line += "  ·  " + text("quests.done_by", names=", ".join(done))
        if going and mode["technical"]:
            line += "  ·  " + ", ".join(going)
        if q.get("saved_at"):
            line += "  ·  " + text("quests.saved", time=clock(q["saved_at"]))
        words.addWidget(label(line, "muted"))
        if q.get("paused"):
            words.addWidget(label(q["paused"], "warn"))
        h.addLayout(words, 1)
        end = push(text("quests.end"))
        end.setAccessibleName(f"{text('quests.end')}: {q['title']}")
        end.clicked.connect(lambda _=False: self.end(q))
        h.addWidget(end, 0, Qt.AlignmentFlag.AlignTop)
        return row

    @staticmethod
    def goal_bar(q: dict) -> QProgressBar:
        """A server goal's total, shared by everyone who helped."""
        bar = QProgressBar()
        bar.setRange(0, q["count"])
        bar.setValue(q.get("total") or 0)
        bar.setFormat(
            text(
                "quests.together",
                total=q.get("total") or 0,
                count=q["count"],
                n=q.get("helpers", 0),
            )
        )
        bar.setAccessibleName(bar.format())
        return bar

    def chain_line(self, c: dict) -> QLabel:
        """One step of a chain, set in by how deep it is."""
        words = "    " * c["depth"] + ("↳ " if c["depth"] else "") + f"{c['id']}. {c['title']}"
        if c["choice"]:
            words += "  ·  " + text("quests.one_path")
        return label(words, "sub" if c["depth"] else "step")

    def feature_row(self, f: dict) -> QFrame:
        """A roleplay feature: what it does, then why it's greyed or locked."""
        row = Row()
        words = QVBoxLayout()
        state = text(f"quests.feature.{f['state']}")
        words.addWidget(label(f"{f['name']}  ·  {state}", "step"))
        words.addWidget(label(f["sentence"], "sub"))
        if mode["technical"]:
            made = text("quests.feature.built_in") if f["built_in"] else ", ".join(f["mods"])
            words.addWidget(label(made, "muted"))
        for why in (f.get("reason"), f.get("locked")):
            if why:
                words.addWidget(label(why, "muted"))
        row.line.addLayout(words, 1)
        key = "quests.feature.turn_off" if f["on"] else "quests.feature.turn_on"
        turn = push(text(key))
        turn.setAccessibleName(f"{text(key)}: {f['name']}")
        turn.setEnabled(not f.get("locked") and (f["on"] or f["state"] != "greyed"))
        turn.clicked.connect(lambda _=False: self.turn_feature(f))
        row.line.addWidget(turn, 0, Qt.AlignmentFlag.AlignTop)
        for option in f.get("options") or []:
            words.addWidget(self.option_line(f, option))
        swap = f.get("swap") or {}
        if f["on"] and (swap.get("to") or swap.get("not_moved")):
            words.addWidget(label(text("quests.swap.title"), "step"))
            if swap.get("uses"):
                words.addWidget(label(text("quests.swap.uses", name=swap["uses"]), "sub"))
            if swap.get("not_moved"):
                players = ", ".join(swap["not_moved"])
                words.addWidget(label(text("quests.swap.not_moved", players=players), "muted"))
            for to in swap.get("to") or []:
                move = push(text("quests.swap.move", name=to["name"]), "plain")
                move.setEnabled(not f.get("locked"))
                move.clicked.connect(lambda _=False, k=to["key"]: self.preview_swap(f, k))
                words.addWidget(move, 0, Qt.AlignmentFlag.AlignLeft)
        return row

    def set_button(self, starter: dict, locked: str | None) -> QPushButton:
        """A starter set: one click ticks its features, then each can be
        turned off on its own."""
        button = push(starter["name"], "plain")
        button.setAccessibleName(text("quests.sets.apply", name=starter["name"]))
        button.setToolTip(locked or f"{starter['sentence']}\n{', '.join(starter['features'])}")
        button.setEnabled(not locked)
        button.clicked.connect(
            lambda _=False: self.ask("POST", f"/quests/sets/{starter['key']}", self.turned)
        )
        return button

    def option_line(self, f: dict, option: dict) -> QWidget:
        """Another mod the feature can use: offered, greyed with what it
        needs, or in use. Use turns the feature on with it."""
        line = QWidget()
        h = QHBoxLayout(line)
        h.setContentsMargins(0, 0, 0, 0)
        state = text(f"quests.option.{option['state']}")
        said = f"{option['name']}  ·  {state}: {option['sentence']}"
        if option.get("reason"):
            said += f" {option['reason']}"
        h.addWidget(label(said, "sub"), 1)
        if option["state"] != "in_use":
            use = push(text("quests.option.use"), "plain")
            use.setAccessibleName(f"{text('quests.option.use')}: {option['name']}")
            use.setEnabled(not f.get("locked") and not f["on"] and option["state"] == "offered")
            use.clicked.connect(
                lambda _=False: self.ask(
                    "PUT",
                    f"/quests/features/{f['key']}",
                    self.turned,
                    body={"on": True, "mod": option["key"]},
                )
            )
            h.addWidget(use, 0, Qt.AlignmentFlag.AlignTop)
        return line

    def claim_row(self, c: dict) -> QFrame:
        row = Row()
        v = row.column
        v.addWidget(label(text("quests.claim", name=c["discord_name"], title=c["title"]), "step"))
        if c.get("note"):
            v.addWidget(label(c["note"], "sub"))
        picture = label()
        picture.hide()
        v.addWidget(picture)
        buttons = QHBoxLayout()
        for key, answer, kind in (
            ("quests.approve", "approve", "primary"),
            ("quests.refuse", "refuse", ""),
        ):
            button = push(text(key), kind)
            button.setAccessibleName(f"{text(key)}: {c['discord_name']}, {c['title']}")
            button.clicked.connect(lambda _=False, a=answer: self.answer(c, a))
            buttons.addWidget(button)
        if c.get("screenshot"):
            see = push(text("quests.see_screenshot"), "plain")
            see.setAccessibleName(f"{text('quests.see_screenshot')}: {c['discord_name']}")
            see.clicked.connect(lambda: self.show_screenshot(c, picture, see))
            buttons.addWidget(see)
        buttons.addStretch()
        v.addLayout(buttons)
        return row

    def idea_row(self, s: dict) -> QFrame:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        words.addWidget(label(s["title"], "step"))
        words.addWidget(
            label(text("quests.idea_from", name=s["discord_name"], details=s["details"]), "sub")
        )
        h.addLayout(words, 1)
        use = push(text("quests.make_it"))
        use.setAccessibleName(f"{text('quests.make_it')}: {s['title']}")
        use.clicked.connect(lambda: self.use_idea(s))
        no = push(text("quests.turn_down"))
        no.setAccessibleName(f"{text('quests.turn_down')}: {s['title']}")
        no.clicked.connect(
            lambda: self.ask("DELETE", f"/quests/suggestions/{s['id']}", self.show_quests)
        )
        h.addWidget(use, 0, Qt.AlignmentFlag.AlignTop)
        h.addWidget(no, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def suggested_row(self, s: dict) -> QFrame:
        row = Row()
        h = row.line
        words = QVBoxLayout()
        words.addWidget(label(s["title"], "step"))
        words.addWidget(
            label(text("quests.suggested_from", name=s["from"], details=s["details"]), "sub")
        )
        h.addLayout(words, 1)
        add = push(text("quests.add"))
        add.setAccessibleName(f"{text('quests.add')}: {s['title']}")
        add.clicked.connect(lambda: self.use_suggested(s))
        no = push(text("quests.dismiss"))
        no.setAccessibleName(f"{text('quests.dismiss')}: {s['title']}")
        no.clicked.connect(
            lambda: self.ask(
                "POST", "/quests/suggested/dismiss", self.show_quests, body={"key": s["key"]}
            )
        )
        h.addWidget(add, 0, Qt.AlignmentFlag.AlignTop)
        h.addWidget(no, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def coin_name(self) -> str:
        return (self.data.get("money") or {}).get("name") or "Coins"

    def reward_row(self, r: dict, roles: dict[str, str]) -> QWidget:
        words = f"{r['title']}: {reward_words(json.loads(r['value']), roles, self.coin_name())}"
        state = r["state"]
        words += f"  ·  {text(f'quests.reward_state.{state}')}"
        if r.get("answer"):
            words += f"  ·  {r['answer']}"
        return label(words, "sub")

    # ------------------------------------------------------------ the new quest form
    def new_quest_form(self) -> QFrame:
        frame, layout = card(text("quests.new"))
        grid = QGridLayout()
        self.title = QLineEdit()
        self.title.setMaxLength(80)
        self.details = QLineEdit()
        self.details.setMaxLength(300)
        self.kind = QComboBox()
        self.goal = QLineEdit()
        self.goal.setMaxLength(100)
        self.count = QSpinBox()
        self.count.setRange(1, 100_000)
        self.repeat = QComboBox()
        for key in REPEATS:
            self.repeat.addItem(text(f"quests.repeat_pick.{key}"), key)
        self.ends_on = QCheckBox(text("quests.last_day"))
        self.ends = QDateEdit(QDate.currentDate().addDays(7))
        self.ends.setCalendarPopup(True)
        self.ends.setMinimumDate(QDate.currentDate())
        self.ends.setEnabled(False)
        self.ends_on.toggled.connect(self.ends.setEnabled)
        self.goal_hint = label(kind="muted")
        self.after = QComboBox()
        self.story = QLineEdit()
        self.story.setMaxLength(300)
        self.choice = QCheckBox(text("quests.choice"))
        self.shared = QCheckBox(text("quests.shared"))
        self.shared.toggled.connect(self.after_changed)
        self.after.currentIndexChanged.connect(self.after_changed)
        fields: list[tuple[str, QWidget]] = [
            ("quests.title", self.title),
            ("quests.details", self.details),
            ("quests.kind", self.kind),
            ("quests.goal", self.goal),
            ("quests.count", self.count),
            ("quests.repeat", self.repeat),
            ("quests.starts_after", self.after),
            ("quests.story", self.story),
        ]
        for i, (key, widget) in enumerate(fields):
            widget.setAccessibleName(text(key))
            grid.addWidget(label(text(key), "sub"), (i // 2) * 2, i % 2)
            grid.addWidget(widget, (i // 2) * 2 + 1, i % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addWidget(self.goal_hint)
        when = QHBoxLayout()
        when.addWidget(self.ends_on)
        self.ends.setAccessibleName(text("quests.last_day"))
        when.addWidget(self.ends)
        when.addStretch()
        layout.addLayout(when)
        self.choice.setAccessibleName(text("quests.choice"))
        layout.addWidget(self.choice)
        layout.addWidget(label(text("quests.chain_hint"), "muted"))
        self.shared.setAccessibleName(text("quests.shared"))
        layout.addWidget(self.shared)
        layout.addWidget(label(text("quests.shared_hint"), "muted"))

        layout.addWidget(label(text("quests.rewards_title"), "step"))
        layout.addWidget(label(text("quests.rewards_hint"), "muted"))
        self.rewards = RewardFields(money=True)
        layout.addLayout(self.rewards.grid)
        self.problem = label(kind="problem")
        self.problem.hide()
        layout.addWidget(self.problem)
        self.make_button = push(text("quests.create"), "primary")
        self.make_button.clicked.connect(self.make)
        row = QHBoxLayout()
        row.addWidget(self.make_button)
        row.addStretch()
        layout.addLayout(row)
        self.kind.currentIndexChanged.connect(self.kind_changed)
        return frame

    def fill_form_choices(self, roles: dict[str, str]) -> None:
        kind = self.kind.currentData()
        self.kind.blockSignals(True)
        self.kind.clear()
        for key in self.data.get("kinds") or []:
            self.kind.addItem(text(f"quests.kind.{key}"), key)
        self.kind.setCurrentIndex(max(self.kind.findData(kind), 0))
        self.kind.blockSignals(False)
        self.rewards.fill_roles(roles, bool(self.data.get("bot")))
        self.kind_changed()
        after = self.after.currentData()
        self.after.blockSignals(True)
        self.after.clear()
        self.after.addItem(text("quests.starts_after_none"), None)
        for q in self.data.get("quests") or []:
            self.after.addItem(f"{q['id']}. {q['title']}", q["id"])
        self.after.setCurrentIndex(max(self.after.findData(after), 0))
        self.after.blockSignals(False)
        self.after_changed()

    def after_changed(self, _index: int = 0) -> None:
        """Story text and choice only go with a quest that starts after
        another; a server goal is open to everyone from the start."""
        chained = self.after.currentData() is not None
        self.story.setEnabled(chained)
        self.choice.setEnabled(chained)
        self.shared.setEnabled(not chained)
        self.after.setEnabled(not self.shared.isChecked())

    def kind_changed(self, _index: int = 0) -> None:
        kind = self.kind.currentData() or "playtime"
        self.goal.setEnabled(kind in NEEDS_GOAL)
        self.count.setEnabled(kind not in ("advancement", "approval", "town", "npc"))
        hint = text(f"quests.goal_hint.{kind}")
        names = self.data.get(f"{kind}s") if kind in ("job", "skill") else None
        if names:
            hint += " " + text(f"quests.goal_hint.{kind}_names", names=", ".join(names))
        if "stat" not in (self.data.get("kinds") or ["stat"]):
            hint += " " + text("quests.limited_kinds")
        self.goal_hint.setText(hint)

    def use_idea(self, s: dict) -> None:
        self.suggestion = s["id"]
        self.title.setText(s["title"])
        self.details.setText(s["details"])
        self.title.setFocus()
        self.ensureWidgetVisible(self.form)

    def use_suggested(self, s: dict) -> None:
        """Fills the form; nothing is made until Create."""
        self.suggestion = None
        self.title.setText(s["title"])
        self.details.setText(s["details"])
        self.kind.setCurrentIndex(max(self.kind.findData(s["kind"]), 0))
        self.goal.setText(s["goal"])
        self.count.setValue(s["count"])
        self.repeat.setCurrentIndex(max(self.repeat.findData(s["repeat"]), 0))
        self.title.setFocus()
        self.ensureWidgetVisible(self.form)

    def make(self) -> None:
        body: dict[str, Any] = {
            "title": self.title.text(),
            "details": self.details.text(),
            "kind": self.kind.currentData(),
            "goal": self.goal.text() if self.goal.isEnabled() else "",
            "count": self.count.value(),
            "repeat": self.repeat.currentData(),
            "ends": self.ends.date().toString("yyyy-MM-dd") if self.ends_on.isChecked() else None,
            "rewards": self.rewards.values(),
            "suggestion_id": self.suggestion,
            "after": self.after.currentData(),
            "story": self.story.text() if self.story.isEnabled() else "",
            "choice": self.choice.isEnabled() and self.choice.isChecked(),
            "shared": self.shared.isEnabled() and self.shared.isChecked(),
        }

        def done(data: dict) -> None:
            self.problem.hide()
            self.suggestion = None
            for box in (self.title, self.details, self.goal, self.story):
                box.clear()
            self.rewards.clear()
            self.ends_on.setChecked(False)
            self.choice.setChecked(False)
            self.shared.setChecked(False)
            self.say(text("quests.made"))
            self.show_quests(data)

        def failed(exc: Exception) -> None:
            self.problem.setText(str(exc))
            self.problem.show()

        self.ask("POST", "/quests", done, failed, body=body)

    # ------------------------------------------------------------ buttons
    def end(self, q: dict) -> None:
        if self.window_.confirm(
            text("quests.end_title", title=q["title"]), text("quests.end_body"), text("quests.end")
        ):
            self.ask("DELETE", f"/quests/{q['id']}", self.show_quests)

    def turn_feature(self, f: dict) -> None:
        """Off pauses its quests, so that one asks first."""
        if f["on"] and not self.window_.confirm(
            text("quests.feature.off_title", name=f["name"]),
            text("quests.feature.off_body"),
            text("quests.feature.turn_off"),
        ):
            return
        self.ask("PUT", f"/quests/features/{f['key']}", self.turned, body={"on": not f["on"]})

    def turned(self, data: dict) -> None:
        """A feature that needs mods answers with a card of what it would
        download: nothing is downloaded until Install is pressed."""
        self.show_quests(data)
        made = data.get("card")
        if data.get("skipped"):
            self.say("\n".join(text("quests.sets.skipped", **s) for s in data["skipped"]))
        if not made:
            return
        if made.get("problem"):
            self.say(made["problem"])
            return
        if self.window_.confirm(
            text("quests.card.title", name=made["name"]),
            card_html(made),
            text("quests.card.install"),
        ):
            what = f"sets/{made['set']}" if made.get("set") else f"features/{made['feature']}"
            self.ask(
                "POST",
                f"/quests/{what}/install",
                self.show_quests,
                body={"card": made["id"]},
            )

    def preview_swap(self, f: dict, to: str | None) -> None:
        """Mod used: the agent first shows what happens to each player's
        data (and the new mod's download card); nothing moves until Move."""
        path = f"/quests/features/{f['key']}/swap"

        def shown(data: dict) -> None:
            self.show_quests(data)
            preview, made = data["preview"], data.get("card")
            if made and made.get("problem"):
                self.say(made["problem"])
                return
            if not self.window_.confirm(
                text(
                    "quests.swap.preview_title",
                    feature=preview["feature"],
                    to=preview["to"],
                    **{"from": preview["from"]},
                ),
                swap_html(preview, made),
                text("quests.swap.confirm"),
            ):
                return
            body = {"mod": to, "card": made["id"] if made else None, "confirm": True}
            self.ask("POST", path, swapped, body=body, slow=True)

        def swapped(data: dict) -> None:
            self.show_quests(data)
            done = data["swapped"]
            self.say(
                text("quests.swap.done", to=done["to"], moved=done["moved"], again=done["again"])
            )

        self.ask("POST", path, shown, body={"mod": to, "confirm": False})

    # ------------------------------------------------------------ Money
    def money_form(self) -> QFrame:
        """Money's settings: where the money is kept, the coins' name, the
        daily cap on coins from quests, and the coin shop. Shown while Money
        is on. Once an economy plugin keeps the money, the built-in coins'
        name and shop are gone."""
        frame, layout = card(text("quests.money.title"))
        self.money_kept = label(kind="sub")
        layout.addWidget(self.money_kept)
        where = QHBoxLayout()
        self.money_source = QComboBox()
        self.money_source.setAccessibleName(text("quests.money.source"))
        self.money_move = push(text("quests.money.move"))
        self.money_move.clicked.connect(self.move_money)
        where.addWidget(self.money_source, 1)
        where.addWidget(self.money_move)
        layout.addLayout(where)
        self.money_where = QVBoxLayout()
        layout.addLayout(self.money_where)
        grid = QGridLayout()
        self.money_name = QLineEdit()
        self.money_name.setMaxLength(16)
        self.money_name.setPlaceholderText("Gold")
        self.money_cap = QSpinBox()
        self.money_cap.setSingleStep(50)
        for i, (key, widget) in enumerate(
            (("quests.money.name", self.money_name), ("quests.money.daily_cap", self.money_cap))
        ):
            widget.setAccessibleName(text(key))
            heading = label(text(key), "sub")
            if widget is self.money_name:
                self.money_name_label = heading
            grid.addWidget(heading, 0, i)
            grid.addWidget(widget, 1, i)
            grid.setColumnStretch(i, 1)
        layout.addLayout(grid)
        self.money_notes = QVBoxLayout()
        layout.addLayout(self.money_notes)
        self.money_shop = QCheckBox(text("quests.money.shop"))
        layout.addWidget(self.money_shop)
        self.money_items = label(kind="muted")
        layout.addWidget(self.money_items)
        self.money_problem = label(kind="problem")
        self.money_problem.hide()
        layout.addWidget(self.money_problem)
        save = push(text("quests.money.save"), "primary")
        save.clicked.connect(self.save_money)
        row = QHBoxLayout()
        row.addWidget(save)
        row.addStretch()
        layout.addLayout(row)
        frame.hide()
        return frame

    def show_money(self, data: dict) -> None:
        money = data.get("money") or {}
        on = any(f["key"] == "money" and f["state"] == "on" for f in data.get("features") or [])
        self.rewards.fill_money(on, money.get("max_reward", 0))
        self.rewards.fill_extras(data)
        self.money_card.setVisible(on and bool(money))
        if not money:
            return
        self.money_name.setText(money["name"])
        self.money_name.setEnabled(not money.get("rename_locked"))
        self.money_cap.setRange(1, money.get("max_cap", 100_000))
        self.money_cap.setValue(money["daily_cap"])
        self.money_shop.setChecked(money["shop"])
        self.money_shop.setEnabled(not money.get("shop_reason"))
        refill(
            self.money_notes,
            [
                label(why, "muted")
                for why in (money.get("rename_locked"), money.get("shop_reason"))
                if why
            ],
        )
        items = ", ".join(
            text("quests.money.item", count=i["count"], item=short(i["item"]), price=i["price"])
            for i in money.get("shop_items") or []
        )
        self.money_items.setText(text("quests.money.items", items=items, name=money["name"]))
        self.show_economy(data.get("economy") or {})

    def show_economy(self, economy: dict) -> None:
        """Built-in coins, or the economy plugin that keeps the money: the
        coins' name and shop only exist for the built-in coins."""
        sources = economy.get("sources") or []
        kept = next((e for e in sources if e["key"] == economy.get("source")), None)
        coin_only = (self.money_name_label, self.money_name, self.money_shop, self.money_items)
        for widget in coin_only:
            widget.setVisible(kept is None)
        self.money_kept.setText(
            text("quests.money.kept_in", name=kept["name"])
            if kept
            else text("quests.money.kept_coins")
        )
        self.money_kept.setVisible(bool(sources))
        ready = [e for e in sources if not e.get("reason")] if kept is None else []
        self.money_source.clear()
        for e in ready:
            self.money_source.addItem(e["name"], e)
        self.money_source.setVisible(bool(ready))
        self.money_move.setVisible(bool(ready))
        notes = [] if kept else [e["reason"] for e in sources if e.get("reason")]
        if kept:
            notes.append(kept["sentence"])
            if economy.get("left"):
                notes.append(text("quests.money.left", players=", ".join(economy["left"])))
            if economy.get("check"):
                notes.append(
                    text(
                        "quests.money.check", players=", ".join(economy["check"]), name=kept["name"]
                    )
                )
        refill(self.money_where, [label(n, "muted") for n in notes])

    def move_money(self) -> None:
        """Always asks first, in every mode: the coins leave the scoreboard."""
        picked = self.money_source.currentData()
        if not picked or not self.window_.confirm(
            text("quests.money.move_title", name=picked["name"]),
            text("quests.money.move_body", name=picked["name"]),
            text("quests.money.move"),
        ):
            return

        def done(data: dict) -> None:
            self.money_problem.hide()
            moved = data.get("moved") or {}
            self.say(text("quests.money.moved", count=moved.get("moved", 0), name=picked["name"]))
            self.show_quests(data)

        def failed(exc: Exception) -> None:
            self.money_problem.setText(str(exc))
            self.money_problem.show()

        body = {"source": picked["key"], "confirm": True}
        self.ask("POST", "/quests/money/source", done, failed, body=body)

    def save_money(self) -> None:
        body = {
            "name": self.money_name.text(),
            "daily_cap": self.money_cap.value(),
            "shop": self.money_shop.isChecked(),
        }

        def done(data: dict) -> None:
            self.money_problem.hide()
            self.say(text("quests.money.saved"))
            self.show_quests(data)

        def failed(exc: Exception) -> None:
            self.money_problem.setText(str(exc))
            self.money_problem.show()

        self.ask("PUT", "/quests/money", done, failed, body=body)

    # ------------------------------------------------------------ Boss events and titles
    def boss_form(self) -> QFrame:
        """Summons a boss from the fixed list next to an online player.
        Shown while Boss events is on."""
        frame, layout = card(text("quests.boss.title"))
        row = QHBoxLayout()
        self.boss = QComboBox()
        self.boss.setAccessibleName(text("quests.boss.pick"))
        self.boss_player = QLineEdit()
        self.boss_player.setMaxLength(16)
        self.boss_player.setPlaceholderText("Steve")
        self.boss_player.setAccessibleName(text("quests.boss.player"))
        summon = push(text("quests.boss.summon"), "primary")
        summon.clicked.connect(self.summon_boss)
        for widget in (self.boss, self.boss_player, summon):
            row.addWidget(widget)
        layout.addLayout(row)
        self.boss_said = label(kind="muted")
        layout.addWidget(self.boss_said)
        frame.hide()
        return frame

    def show_bosses(self, data: dict) -> None:
        on = {f["key"] for f in data.get("features") or [] if f["state"] == "on"}
        self.boss_card.setVisible("boss_events" in on)
        picked = self.boss.currentData()
        self.boss.clear()
        for boss in data.get("bosses") or []:
            self.boss.addItem(boss["name"], boss["key"])
        self.boss.setCurrentIndex(max(self.boss.findData(picked), 0))
        held = data.get("titles") or []
        self.titles.setVisible(bool(held))
        self.title_rows.setText(
            "\n".join(text("quests.title_held", title=t["title"], player=t["player"]) for t in held)
        )

    def summon_boss(self) -> None:
        def done(data: dict) -> None:
            self.boss_said.setText(data.get("said") or "")
            self.show_quests(data)

        def failed(exc: Exception) -> None:
            self.boss_said.setText(str(exc))

        body = {"boss": self.boss.currentData(), "player": self.boss_player.text()}
        self.ask("POST", "/quests/bosses", done, failed, body=body)

    # ------------------------------------------------------------ Leaderboards and seasons
    def boards_form(self) -> QFrame:
        """The top 10 of each board this season, the board settings, and
        End season. Works on every server, so always shown."""
        frame, layout = card(text("quests.boards.title"))
        self.boards_season = label(kind="sub")
        layout.addWidget(self.boards_season)
        self.board_rows = QVBoxLayout()
        layout.addLayout(self.board_rows)
        self.boards_names = QCheckBox(text("quests.boards.names"))
        layout.addWidget(self.boards_names)
        grid = QGridLayout()
        self.boards_sidebar = QComboBox()
        self.boards_seasons = QComboBox()
        self.boards_seasons.addItem(text("quests.boards.manual"), "manual")
        self.boards_seasons.addItem(text("quests.boards.monthly"), "monthly")
        for i, (key, widget) in enumerate(
            (
                ("quests.boards.sidebar", self.boards_sidebar),
                ("quests.boards.seasons", self.boards_seasons),
            )
        ):
            widget.setAccessibleName(text(key))
            grid.addWidget(label(text(key), "sub"), 0, i)
            grid.addWidget(widget, 1, i)
            grid.setColumnStretch(i, 1)
        layout.addLayout(grid)
        self.boards_notes = QVBoxLayout()
        layout.addLayout(self.boards_notes)
        self.boards_past = label(kind="muted")
        layout.addWidget(self.boards_past)
        self.boards_problem = label(kind="problem")
        self.boards_problem.hide()
        layout.addWidget(self.boards_problem)
        save = push(text("quests.boards.save"), "primary")
        save.clicked.connect(self.save_boards)
        end = push(text("quests.boards.end"))
        end.clicked.connect(self.end_season)
        row = QHBoxLayout()
        row.addWidget(save)
        row.addWidget(end)
        row.addStretch()
        layout.addLayout(row)
        frame.hide()
        return frame

    def show_boards(self, boards: dict) -> None:
        self.boards_card.setVisible(bool(boards))
        if not boards:
            return
        self.boards_season.setText(
            text("quests.boards.season", number=boards["season"], since=clock(boards["started_at"]))
        )
        rows = []
        for b in boards["boards"]:
            top = ", ".join(
                text("quests.boards.place", place=r["place"], player=r["player"], value=r["value"])
                for r in b["top"]
            )
            words = b["reason"] or top or text("quests.boards.empty")
            rows.append(label(f"{b['name']}: {words}", "muted" if b["reason"] else "sub"))
        refill(self.board_rows, rows)
        self.boards_names.setChecked(boards["names"])
        self.boards_seasons.setCurrentIndex(max(self.boards_seasons.findData(boards["seasons"]), 0))
        self.boards_sidebar.clear()
        self.boards_sidebar.addItem(text("quests.boards.sidebar_off"), "")
        for b in boards["boards"]:
            if not b["reason"]:
                self.boards_sidebar.addItem(b["name"], b["key"])
        self.boards_sidebar.setCurrentIndex(max(self.boards_sidebar.findData(boards["sidebar"]), 0))
        self.boards_sidebar.setEnabled(not boards.get("sidebar_reason"))
        refill(
            self.boards_notes,
            [label(boards["sidebar_reason"], "muted")] if boards.get("sidebar_reason") else [],
        )
        past = [
            text(
                "quests.boards.past",
                number=p["number"],
                winners=", ".join(f"{w['player']} ({w['title']})" for w in p["winners"])
                or text("quests.boards.no_winners"),
            )
            for p in boards.get("past") or []
        ]
        self.boards_past.setText("\n".join(past))
        self.boards_past.setVisible(bool(past))

    def save_boards(self) -> None:
        body = {
            "names": self.boards_names.isChecked(),
            "sidebar": self.boards_sidebar.currentData() or "",
            "seasons": self.boards_seasons.currentData(),
        }
        self.ask_boards("PUT", "/quests/boards", body, text("quests.boards.saved"))

    def end_season(self) -> None:
        """Always asks first: titles are given and the boards start again."""
        if not self.window_.confirm(
            text("quests.boards.end_title"),
            text("quests.boards.end_body"),
            text("quests.boards.end"),
        ):
            return
        self.ask_boards(
            "POST", "/quests/boards/season", {"confirm": True}, text("quests.boards.ended")
        )

    def ask_boards(self, method: str, path: str, body: dict, said: str) -> None:
        def done(data: dict) -> None:
            self.boards_problem.hide()
            self.say(said)
            self.show_quests(data)

        def failed(exc: Exception) -> None:
            self.boards_problem.setText(str(exc))
            self.boards_problem.show()

        self.ask(method, path, done, failed, body=body)

    # ------------------------------------------------------------ Races and character cards
    def race_form(self) -> QFrame:
        """The races: each one's name and stat changes (in percent), Add
        race, Name tag only, and who picked what with Reset. Shown while
        Races is on."""
        frame, layout = card(text("quests.races.title"))
        self.race_note = label(kind="muted")
        layout.addWidget(self.race_note)
        self.race_grid = QGridLayout()
        layout.addLayout(self.race_grid)
        self.race_inputs: list[tuple[str | None, QLineEdit, dict[str, QSpinBox]]] = []
        self.race_tag_only = QCheckBox(text("quests.races.name_tag_only"))
        layout.addWidget(self.race_tag_only)
        self.race_problem = label(kind="problem")
        self.race_problem.hide()
        layout.addWidget(self.race_problem)
        row = QHBoxLayout()
        self.race_add = push(text("quests.races.add"), "plain")
        self.race_add.clicked.connect(
            lambda: self.race_line({"key": None, "name": "", "stats": {}})
        )
        save = push(text("quests.races.save"), "primary")
        save.clicked.connect(self.save_races)
        row.addWidget(save)
        row.addWidget(self.race_add)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(label(text("quests.races.picks"), "sub"))
        self.pick_rows = QVBoxLayout()
        layout.addLayout(self.pick_rows)
        frame.hide()
        return frame

    def show_races(self, data: dict) -> None:
        on = {f["key"] for f in data.get("features") or [] if f["state"] == "on"}
        races = data.get("races") or {}
        self.race_card.setVisible("races" in on and bool(races))
        cards = [c for c in data.get("cards") or [] if c["name"] or c["class"] or c["story"]]
        self.cards.setVisible("character_cards" in on and bool(cards))
        self.card_rows.setText(
            "\n".join(
                text(
                    "quests.cards.row",
                    player=c["player"],
                    name=c["name"] or "-",
                    role=c["class"] or "-",
                    story=c["story"],
                )
                for c in cards
            )
        )
        if not races:
            return
        self.race_stats = races["stats"]
        self.race_most = races["most"]
        self.race_note.setText(races.get("note") or "")
        self.race_note.setVisible(bool(races.get("note")))
        while self.race_grid.count():
            old = self.race_grid.takeAt(0).widget()
            if old is not None:
                old.setParent(None)
        self.race_grid.addWidget(label(text("quests.races.name"), "sub"), 0, 0)
        for i, stat in enumerate(self.race_stats, start=1):
            self.race_grid.addWidget(label(stat["name"], "sub"), 0, i)
        self.race_inputs = []
        for race in races["races"]:
            self.race_line(race)
        self.race_tag_only.setChecked(races["name_tag_only"])
        self.race_problem.hide()
        refill(
            self.pick_rows,
            [self.pick_row(p, races["races"]) for p in races["picks"]]
            or [label(text("quests.races.no_picks"), "muted")],
        )

    def race_line(self, race: dict) -> None:
        """One race in the grid: its name, then a percent box for each stat."""
        if len(self.race_inputs) >= 12:
            return
        line = len(self.race_inputs) + 1
        name = QLineEdit(race["name"])
        name.setMaxLength(20)
        name.setPlaceholderText(text("quests.races.new_name"))
        name.setAccessibleName(text("quests.races.name"))
        self.race_grid.addWidget(name, line, 0)
        boxes: dict[str, QSpinBox] = {}
        for i, stat in enumerate(self.race_stats, start=1):
            box = QSpinBox()
            box.setRange(-self.race_most, self.race_most)
            box.setSuffix("%")
            box.setValue(race["stats"].get(stat["key"], 0))
            box.setAccessibleName(
                f"{race['name'] or text('quests.races.new_name')}: {stat['name']}"
            )
            self.race_grid.addWidget(box, line, i)
            boxes[stat["key"]] = box
        self.race_inputs.append((race["key"], name, boxes))
        self.race_add.setEnabled(len(self.race_inputs) < 12)

    def pick_row(self, pick: dict, races: list[dict]) -> QFrame:
        row = Row()
        race = next((r["name"] for r in races if r["key"] == pick["race"]), pick["race"])
        row.line.addWidget(label(text("quests.races.pick", player=pick["player"], race=race)))
        row.line.addStretch()
        reset = push(text("quests.races.reset"), "plain")
        reset.setAccessibleName(f"{text('quests.races.reset')}: {pick['player']}")
        reset.clicked.connect(
            lambda: self.ask("DELETE", f"/quests/races/picks/{pick['uuid']}", self.show_quests)
        )
        row.line.addWidget(reset)
        return row

    def save_races(self) -> None:
        body = {
            "races": [
                {
                    "key": key,
                    "name": name.text(),
                    "stats": {k: box.value() for k, box in boxes.items() if box.value()},
                }
                for key, name, boxes in self.race_inputs
                if key or name.text().strip()  # an empty new line is left out
            ],
            "name_tag_only": self.race_tag_only.isChecked(),
        }

        def done(data: dict) -> None:
            self.say(text("quests.races.saved"))
            self.show_quests(data)

        def failed(exc: Exception) -> None:
            self.race_problem.setText(str(exc))
            self.race_problem.show()

        self.ask("PUT", "/quests/races", done, failed, body=body)

    def answer(self, c: dict, answer: str) -> None:
        self.ask("POST", f"/quests/claims/{c['id']}", self.show_quests, body={"answer": answer})

    def show_screenshot(self, c: dict, picture, see) -> None:
        def shown(found: dict) -> None:
            image = QPixmap()
            image.loadFromData(base64.b64decode(found["image"]))
            if image.isNull():
                picture.setText(text("quests.screenshot_unreadable"))
            else:
                picture.setPixmap(
                    image.scaledToWidth(
                        min(SHOT_WIDTH, image.width()), Qt.TransformationMode.SmoothTransformation
                    )
                )
            picture.show()
            see.hide()

        self.ask("GET", f"/quests/claims/{c['id']}/screenshot", shown)

    def saved(self) -> None:
        self.say(text("discord.levels_saved"))
        self.load()

    def save_levels(self, guild: dict):
        def save(body: dict) -> None:
            agent = self.window_.agent
            self.window_.run(
                lambda: agent.call("PUT", f"/discord/guilds/{guild['id']}/levels", body),
                lambda _r: self.saved(),
                self.window_.page_problem,
            )

        return save
