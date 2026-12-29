"""The models more than one route file uses. A model only one route file
uses sits in that file, or in its own ``*_models.py`` where there are many.
FastAPI publishes them all in ``/api/openapi.json``.

Every answer is *open*: it lists the fields a client (the desktop app or a
phone app) may rely on, with their types, and lets through any others the
route adds. So a new field never needs a new model first. A listed field is
a promise: ``tests/test_api_contract.py`` compares the schema with the copy
saved at the last release and fails when a route or a listed field
disappears without having been marked deprecated first.

Every new route must declare a response model (the same test checks it).
Older routes without one are listed in ``tests/api_untyped_routes.txt``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class Job(Open):
    id: str
    kind: str
    title: str
    server_id: str | None = None
    state: str = Field(description="running, succeeded, failed or interrupted")
    step: str | None = None
    progress: float | None = Field(None, description="0 to 1; null when it can't be measured")
    message: str | None = None
    result: dict[str, Any] | None = None
    created_at: float | None = None
    finished_at: float | None = None


class GamePort(Open):
    port: int | None = None


class ServerRow(Open):
    id: str
    name: str
    color: str | None = None
    state: str
    label: str | None = Field(None, description="what every app shows: a state.* word")
    can: list[str] = Field(default_factory=list, description="the buttons the agent takes now")
    state_verified: bool | None = None
    uptime: float | None = None
    players_online: int | None = Field(None, description="null until it has been measured")
    players_verified: bool | None = None
    max_players: int | None = None
    minecraft_version: str | None = None
    type: str | None = None
    type_name: str | None = None
    default: bool | None = None
    position: int | None = Field(None, description="Place on All servers; null: never moved")
    group: str | None = Field(None, description="The heading it's under; empty: none")
    edition: str | None = Field(None, description="java or bedrock")
    capabilities: dict[str, bool] | None = Field(
        None, description="What this server's type can do; false means not applicable"
    )
    game_port: GamePort | None = None
    tps: float | None = Field(None, description="null until it has been measured")


class PlayerAction(Open):
    """A whitelist, op, kick, ban or unban sent to the server, and whether
    its console has confirmed it."""

    id: str
    kind: str = Field(description="whitelist_add, whitelist_remove, op, deop, kick, ban or pardon")
    name: str
    command: str
    sent_at: float
    state: str = Field(description="sent, done, unchanged, failed or no_answer")
    message: str | None = Field(None, description="The console line that answered")
    answered_at: float | None = None


class SafetyBackup(Open):
    id: int | None = None
    name: str


class Undo(Open):
    kind: str
    backup_id: int
    backup: str
    change_id: int | None = Field(
        None, description="Send it with /changes/undo, so only this change is undone"
    )


class Restored(Open):
    """A restore asked without ``confirm`` answers ``confirmation_required``
    and ``will_happen``; a confirmed one answers what was put back."""

    ok: bool | None = None
    confirmation_required: bool | None = None
    will_happen: list[str] | None = None
    backup: dict[str, Any] | None = None
    restored: str | None = None
    safety_backup: SafetyBackup | None = Field(
        None, description="The backup made just before; null when none was"
    )
    undo: Undo | None = None
    verified: bool | None = None
    job_id: str | None = None


class Ok(Open):
    ok: bool


class ModrinthHit(Open):
    project_id: str | None = None
    slug: str | None = None
    title: str | None = None
    description: str | None = None
    downloads: int | None = None
    icon_url: str | None = Field(None, description="Loaded by the client straight from Modrinth")
    page: str | None = None
    server_side: str | None = None
    client_side: str | None = None
    source: str | None = Field(None, description="modrinth, hangar or curseforge")
    source_name: str | None = None
    blocked: bool | None = Field(
        None, description="CurseForge: its author doesn't let other apps download it"
    )
    look_alike: str | None = Field(
        None, description="A far more downloaded result whose name is nearly the same"
    )
    minecraft_version: str | None = Field(None, description="The newest one it's made for")
    loaders: list[str] = Field([], description='"Fabric", "Quilt", "Forge", "NeoForge"')
    disclosures: list[str] = Field(
        [], description='Modrinth: what it told Modrinth it holds, "Shows ads"'
    )


class ModSearch(Open):
    hits: list[ModrinthHit]
    total: int | None = None
    problems: list[str] = Field([], description='"Hangar isn\'t available right now."')


class GameSettingsSaved(Open):
    ok: bool
    changed: dict[str, Any] = {}
    keys: list[str] = []
    nothing_changed: bool | None = None
    safety_backup: str | None = Field(None, description="The backup of the old file, by name")
    undo: Undo | None = None
    running: bool
    restart_needed: bool


class PaletteColor(Open):
    id: str
    name: str
    hex: str


class DuplicateStarted(Open):
    ok: bool
    job: Job


class ServerCreated(Open):
    """A brand-new server, set up and not started."""

    ok: bool
    server_id: str
    name: str
    directory: str
    port: int | None = None
    memory_mb: int | None = None
    job_id: str
    server: ServerRow
    next: str | None = None
    modpack: dict[str, Any] | None = Field(
        None, description="Only for a server made from a modpack"
    )


class QuestReward(BaseModel):
    kind: Literal[
        "role",
        "item",
        "xp",
        "level_xp",
        "money",
        "title",
        "trophy",
        "event_entry",
        "double_hour",
        "job_xp",
        "job_pay_boost",
        "claim_blocks",
        "skill_xp",
        "spell",
    ]
    role_id: str | None = Field(None, pattern=r"^\d{5,25}$")
    item: str | None = Field(None, max_length=100)
    count: int | None = Field(None, ge=1, le=64)
    levels: int | None = Field(None, ge=1, le=30)
    # Level XP up to 500, coins up to 10,000, job XP up to 100,000:
    # agent/quests/rules.py checks each, and only job XP may go past 10,000.
    amount: int | None = Field(None, ge=1, le=100_000)
    title: str | None = Field(None, max_length=40)
    boss: str | None = Field(None, max_length=40)
    event_id: int | None = Field(None, ge=1)
    job: str | None = Field(None, max_length=60)
    skill: str | None = Field(None, max_length=40)
    percent: int | None = Field(None, ge=10, le=100)
    minutes: int | None = Field(None, ge=5, le=120)

    @model_validator(mode="after")
    def job_xp_only_goes_past_10000(self) -> QuestReward:
        if self.kind != "job_xp" and (self.amount or 0) > 10_000:
            raise ValueError("amount can't be over 10,000")
        return self
