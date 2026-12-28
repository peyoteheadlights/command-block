"""What the routes in mods.py accept and answer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..models import Open, SafetyBackup, Undo

# How a mod change meets a running server: None (it must be stopped),
# "live" (PlugManX reloads the plugin) or "restart" (stop, change, start).
How = Literal["live", "restart"] | None


class ModInstallRequest(BaseModel):
    project: str = Field(max_length=100)
    version_id: str | None = Field(default=None, max_length=200)
    allow_replace: bool = False
    install_dependencies: bool = False
    how: How = None


class ModFileRequest(BaseModel):
    filename: str = Field(max_length=180)


class ModFileChangeRequest(ModFileRequest):
    how: How = None


class ModSideRequest(ModFileRequest):
    side: Literal["server", "players", "both"]


class PlayerOnlyOptionsRequest(BaseModel):
    backup: bool = True
    skip_listed: bool = False


class JarScanUndoRequest(BaseModel):
    id: str = Field(max_length=200)


class JarChangedOkRequest(BaseModel):
    filename: str | None = Field(default=None, max_length=180)  # None: every jar


class DeepScanRequest(BaseModel):
    scope: Literal["jar", "mods", "folder"]
    scanners: list[str] = Field(max_length=10)
    filename: str | None = Field(default=None, max_length=180)


class VirusTotalKeyRequest(BaseModel):
    key: str = Field(pattern=r"^\s*[A-Za-z0-9]{32,128}\s*$")


class DeepScanQuarantineRequest(BaseModel):
    root: Literal["server", "mods", "java"]
    path: str = Field(max_length=1000)


class JarScanOptionsRequest(BaseModel):
    weekly: bool | None = None
    on_change: bool | None = None
    before_start: bool | None = None
    ask_first: bool | None = None  # owner only
    update_hold_days: int | None = Field(default=None, ge=0, le=14)  # owner only


class DeepScanOptionsRequest(BaseModel):
    before_start: bool | None = None
    schedule: Literal["off", "daily", "weekly"] | None = None
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] | None = None


class ModUpdateRequest(ModFileRequest):
    # Modrinth's, "hangar:<id>" or a GitHub file's "owner/repo/<id>".
    version_id: str | None = Field(default=None, max_length=200)


class ModUpdateChangeRequest(ModUpdateRequest):
    how: How = None


class ModProjectRequest(BaseModel):
    project: str = Field(max_length=100)


class ModLinkRequest(BaseModel):
    url: str = Field(max_length=500)


class ModLinkAddRequest(BaseModel):
    version_id: str = Field(max_length=200)
    confirm: bool = False  # the "no site lists this file" warning was shown
    how: How = None


class UpdateAllRequest(BaseModel):
    """The ticked mods or plugins, each with the version the plan showed."""

    mods: list[ModUpdateRequest] = Field(min_length=1, max_length=200)


class CopyAddonsRequest(BaseModel):
    """The ticked add-ons on this server, and the server to copy them to."""

    target: str = Field(max_length=64)
    filenames: list[str] = Field(min_length=1, max_length=200)


class ModRollbackRequest(BaseModel):
    mod_id: str = Field(max_length=80)
    archive_path: str = Field(max_length=500)


class DependencyInstallRequest(BaseModel):
    mod_ids: list[str] | None = Field(default=None, max_length=50)


class ModIssue(Open):
    kind: str
    severity: str = Field(description="error, warn or info")
    detail: str


class ModUpdate(Open):
    """A newer version found on Modrinth at the last check."""

    mod_id: str
    latest_version: str
    version_id: str
    installed_version: str | None = None
    held_until: float | None = Field(
        None, description="Update hold: left out of Update all and the notices until then"
    )


class ModUpdates(Open):
    updates: list[dict[str, Any]] = Field(description="Newer versions found, as ModUpdate")
    checked_at: float | None = Field(None, description="null when never checked")


class Mod(Open):
    filename: str
    mod_id: str
    name: str
    version: str
    enabled: bool
    description: str | None = None
    size_bytes: int | None = None
    minecraft_range: str | None = None
    loader: str | None = None
    environment: str | None = None
    status: str | None = Field(None, description="ok, warn, error or disabled")
    issues: list[ModIssue] = []
    has_history: bool | None = None
    update_available: ModUpdate | None = None
    source: str | None = Field(
        None,
        description="modrinth, hangar, curseforge, github or file; null for a jar the app "
        "didn't add",
    )
    source_name: str | None = None
    checked_by: str | None = Field(
        None,
        description="The site that lists this file (Modrinth, Hangar, CurseForge); null: nobody",
    )
    checked_with: str | None = Field(
        None, description="sha1 for CurseForge, a weaker check than the other sites use"
    )
    added_by_you: bool | None = Field(
        None, description="On a linked modpack's server: not from the modpack. Null: not linked"
    )
    side: str | None = Field(None, description="server, players or both")
    side_from: str | None = Field(
        None,
        description="Where the mark came from: you, modpack, modrinth, curseforge, file, or "
        "unknown (nothing says; shown as Both, not sure)",
    )
    used_by: list[str] = Field(
        [], description="The Roleplay and Quests features that are on and use it, like Jobs"
    )


class ModProblem(ModIssue):
    mod: str | None = None
    filename: str | None = None


class NeedsYou(Open):
    """A CurseForge mod its author keeps from other apps: the owner opens
    its page, downloads it and drops the file in."""

    project: str
    version_id: str | None = None
    name: str | None = None
    filename: str | None = None
    page: str | None = Field(None, description="Its CurseForge page; null when not known now")


class FitRow(Open):
    mod_id: str
    name: str
    filename: str
    why: str = Field(description="What the mods or the site said, in plain words")


class FitChange(FitRow):
    from_: str = Field(alias="from", description="The installed version")
    to: str = Field(description="The version that fits")
    version_id: str = Field(description="Send with filename to /mods/update-all")


class ModFit(Open):
    """The "Still fit?" card: only what the mods and sites said, never a guess."""

    about: str = Field(description='What changed, e.g. "Create 6.0" or "Minecraft 1.21.4"')
    minecraft_version: str | None = None
    needs_change: list[FitChange] = Field(description="Ticked list for Change these")
    no_fit: list[FitRow] = Field(description="No version fits; Turn off is offered")
    cant_tell: list[FitRow] = Field(description="Nothing said either way")
    checked_at: float | None = None


class OverlapMod(Open):
    filename: str
    mod_id: str
    name: str
    version: str
    turn_off: bool = Field(
        description="Suggested to turn off: there is a pick and it isn't this one"
    )
    needed_by: str = Field(description="An installed mod that needs this one, '' when none")


class Overlap(Open):
    """The same mod twice, or add-ons that do the same job (agent/mods/overlap.py)."""

    kind: Literal["same_mod", "same_job", "site_says"]
    why: str
    keep: str = Field(description="The file to keep, '' when nothing says which")
    say: str = Field(description='"Keep 0.5.2, turn off 0.5.1" or "Keep the one you use"')
    mods: list[OverlapMod]


class LinkedModpackUpdate(Open):
    version_id: str = Field(description="Send to /modpack/update/preview")
    version: str


class LinkedModpack(Open):
    """The modpack this server came from (agent/linkedpack.py)."""

    name: str
    site: str = Field(description="Modrinth or CurseForge")
    version: str
    update: LinkedModpackUpdate | None = Field(None, description="Null: none known")
    checked_at: float | None = None
    added_by_you: int = Field(description="How many mods aren't from the modpack (kept)")


class PlayerFile(Open):
    """A file in the player-only folder: kept for the modpack, never loaded
    by the server."""

    filename: str
    name: str
    version: str = ""
    kind: str = Field(description="mod or pack (a resource pack or shader pack)")
    size_bytes: int
    mod_id: str | None = None
    changed: bool = Field(False, description="Not the file the app first saw (changed outside it)")
    missing: bool = Field(False, description="The app added it, but it's gone (Get it again)")
    site: str | None = Field(None, description="modrinth or curseforge when a site lists it")


class PlayerOnlyOptions(Open):
    backup: bool = Field(True, description="Back up the player-only folder")
    skip_listed: bool = Field(
        False, description="Leave out files Modrinth lists; got again by hash after a restore"
    )


class OddSetup(Open):
    filename: str
    text: str


class LiveReload(Open):
    ready: bool = Field(description="PlugManX can reload plugins on this server now")
    can_install: bool = Field(
        description="PlugManX isn't installed but has a build for this server"
    )
    reason: str | None = Field(None, description="Why it isn't ready, when that helps")
    allowed: bool = Field(description="This account may reload plugins on this server")


class ModList(Open):
    mods: list[Mod]
    player_only: list[PlayerFile] = Field(
        [], description="The player-only folder: Players-only mods, resource and shader packs"
    )
    player_only_options: PlayerOnlyOptions | None = None
    odd_setups: list[OddSetup] = Field(
        [], description="A mod needs one that sits on the other side"
    )
    needs_you: list[NeedsYou] = []
    problems: list[ModProblem] = []
    minecraft_version: str | None = Field(
        None, description="null until the server has started once"
    )
    server_state: str
    label: str | None = None
    can: list[str] = Field(default_factory=list, description="'change' while mods may change")
    updates_checked_at: float | None = None
    stored_separately: bool = Field(
        False, description="This server's jars are copies: its drive can't link to the shared store"
    )
    fit: ModFit | None = Field(None, description='The "Still fit?" card, null when nothing to show')
    modpack: LinkedModpack | None = Field(None, description="Null: not linked to a modpack")
    overlaps: list[Overlap] = []
    live_reload: LiveReload | None = None


class ModSideServer(Open):
    id: str
    name: str
    filename: str
    version: str | None = None
    side_from: str | None = Field(
        None, description="you, modpack, modrinth, curseforge, file or unknown; null: player-only"
    )
    enabled: bool = True


class ModSideRow(Open):
    name: str
    mod_id: str | None = None
    side: str = Field(description="server, players or both")
    servers: list[ModSideServer]


class ModSideNotRead(Open):
    id: str
    name: str
    detail: str


class ModSides(Open):
    mods: list[ModSideRow]
    not_read: list[ModSideNotRead] = []


class ModSideChanged(Open):
    ok: bool
    filename: str
    side: str
    moved: bool = Field(description="True: the file moved in or out of the mods folder")


class PlayerFileAdded(Open):
    ok: bool
    added: str
    kind: str


class ModChanged(Open):
    """Turning a mod or plugin on or off."""

    ok: bool
    mod: Mod
    changed: bool | None = None


class ModDependent(Open):
    name: str
    mod_id: str
    filename: str
    requires: str | None = None


class ModImpact(Open):
    """What else needs a mod, before it is removed."""

    dependents: list[ModDependent]
    warning: str | None = None


class ModRemoved(Open):
    ok: bool
    removed: dict[str, Any]
    trash: str | None = Field(None, description="Where the file was kept")


class JarScanRow(Open):
    filename: str
    name: str
    sha256: str
    checked_at: float | None = None
    sites: dict[str, str] = Field(
        {}, description="modrinth / curseforge: found, not_found or error; empty until asked"
    )
    findings: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    waiting: bool = Field(False, description="Goes to quarantine before the server next starts")
    changed_outside: bool = Field(
        False, description="New or different since the last check, and not changed by the app"
    )
    words: str
    values: dict[str, Any] = {}


class JarScanReport(Open):
    """The jar check: every jar, what was found and what is in quarantine."""

    checked_at: float | None = None
    looked_up_at: float | None = None
    weekly: bool
    on_change: bool
    before_start: bool = False
    ask_first: bool = False
    update_hold_days: int = 3
    checking: bool = False
    jars: list[JarScanRow]
    quarantine: list[dict[str, Any]]
    summary: dict[str, Any]


class DeepScanScanner(Open):
    id: str
    name: str
    words: str
    what: str
    speed: str
    took: dict[str, Any] | None = Field(
        None, description="seconds and files of its last run, or none before the first"
    )
    downloaded: dict[str, Any] | None = Field(
        None, description="YARA Forge only: tag, sha256 and when it was downloaded"
    )
    installed: bool = Field(True, description="false until a program is downloaded")
    available: bool = Field(
        True, description="false for a day after jNeedle's list couldn't be downloaded"
    )
    size: int | None = Field(None, description="bytes downloaded the first time it runs")
    key: bool | None = Field(None, description="VirusTotal only: whether a key is saved")


class DeepScanReport(Open):
    """The deep scan: its scanners, the running scan and the last results."""

    scanners: list[DeepScanScanner]
    antivirus: bool
    running: dict[str, Any] | None = None
    last: dict[str, Any] | None = None
    options: dict[str, Any] | None = Field(
        None, description="before_start, schedule (off/daily/weekly), time, day, next"
    )


class JarScanUndone(Open):
    ok: bool
    restored: str


class ModUpdated(Open):
    ok: bool
    updated: dict[str, Any]
    previous_version: str | None = None


class ModVersion(Open):
    """A copy of a mod kept on this server, which it can roll back to."""

    version: str | None = None
    filename: str
    archive_path: str
    created_at: float
    is_current: bool
    exists: bool = Field(description="False when the kept file has gone")


class ModVersions(Open):
    versions: list[ModVersion]


class ModRolledBack(Open):
    ok: bool
    restored: dict[str, Any]
    previous_version: str | None = None


class ModHistoryRow(Open):
    ts: float
    user: str | None = None
    action: str
    mod_id: str | None = None
    mod_name: str | None = None
    old_version: str | None = None
    new_version: str | None = None
    result: str = Field(description="ok or failed")
    detail: str | None = None


class ModHistory(Open):
    history: list[ModHistoryRow] = Field(description="Newest first")


class ModrinthFile(Open):
    filename: str | None = None
    size: int | None = None


class ModrinthDependency(Open):
    project_id: str | None = None
    type: str | None = Field(None, description="required, optional, incompatible or embedded")


class ModrinthVersion(Open):
    version_id: str | None = None
    version_number: str | None = None
    release_type: str | None = None
    game_versions: list[str] = []
    dependencies: list[ModrinthDependency] = []
    file: ModrinthFile | None = None


class ModrinthProject(Open):
    project_id: str | None = None
    slug: str | None = None
    title: str | None = None
    description: str | None = None
    license: str | None = None
    server_side: str | None = None
    client_side: str | None = None
    icon_url: str | None = None
    page: str | None = None


class ModProject(Open):
    """A Modrinth project and its versions that fit this server."""

    project: ModrinthProject
    versions: list[ModrinthVersion]
    installed: dict[str, Any] | None = None


class DependencyNeeded(Open):
    mod_id: str
    title: str | None = None
    installed: bool = False


class DependencyLink(Open):
    name: str | None = None
    url: str
    required: bool


class DependencyOptional(Open):
    name: str | None = None
    project: str


class ModInstalled(Open):
    ok: bool
    installed: dict[str, Any]
    dependencies_required: list[DependencyNeeded] = []
    dependencies_installed: list[dict[str, Any]] = []
    dependencies_links: list[DependencyLink] = Field(
        [], description="Needed plugins that aren't on Hangar: a link only, never downloaded"
    )
    dependencies_optional: list[DependencyOptional] = Field(
        [], description="Plugins it works with, listed but not added"
    )
    needs_you: list[NeedsYou] = Field([], description="Needed mods now under Needs you")
    checked_by: str | None = None
    checked_with: str | None = Field(None, description='"sha1" for CurseForge')


class DependencyItem(Open):
    mod_id: str
    name: str
    kind: str = Field(description="required or optional")
    platform: bool = Field(description="Minecraft, the loader or Java rather than a mod")
    status: str | None = None
    range_text: str | None = None
    reason: str | None = None
    modrinth: dict[str, Any] | None = Field(None, description="Its Modrinth page, when found")


class DependencyReport(Open):
    items: list[DependencyItem]
    missing_required: list[str] = []
    lookup_error: str | None = None


class PlannedDependency(Open):
    mod_id: str
    title: str | None = None
    version_number: str | None = None
    size: int | None = None
    page: str | None = None


class UnresolvableDependency(Open):
    mod_id: str
    name: str | None = None
    reason: str
    page: str | None = Field(None, description="A page to get it by hand, when known")


class DependencyPlan(Open):
    """What installing the missing ones would download. Nothing is yet."""

    items: list[PlannedDependency]
    unresolvable: list[UnresolvableDependency] = []


class DependencyResult(Open):
    title: str
    result: str = Field(description="installed, skipped or failed")
    detail: str | None = None
    version: str | None = None


class DependencyInstall(Open):
    results: list[DependencyResult]
    still_missing: list[dict[str, Any]] = []


class ModUploaded(Open):
    ok: bool
    installed: dict[str, Any]
    source: str | None = Field(
        None,
        description="modrinth, hangar or curseforge when a site lists it, else file or github",
    )
    checked_by: str | None = Field(None, description="null: nobody checked it")
    checked_with: str | None = Field(None, description='"sha1" for CurseForge')
    undo: Undo | None = None


class ModLinkFile(Open):
    version_id: str
    filename: str
    size: int | None = None
    checksum: bool = Field(description="GitHub lists its SHA-256, so the download is checked")


class ModLink(Open):
    """A pasted link: a GitHub release's files, or the browser-and-drop answer."""

    kind: str = Field(description="github or browser")
    message: str | None = None
    repo: str | None = None
    tag: str | None = None
    name: str | None = None
    prerelease: bool | None = None
    page: str | None = None
    files: list[ModLinkFile] = []


class UpdateAllRow(Open):
    mod_id: str
    name: str
    filename: str
    enabled: bool = Field(description="Turned-off ones are listed but not ticked first")
    installed_version: str
    latest_version: str
    version_id: str
    source: str | None = Field(None, description="The site the update comes from")
    saved: str | None = Field(
        None, description="How old the site's list was, when only its saved copy could be read"
    )
    held_until: float | None = Field(
        None, description="Update hold: Update all leaves it out until then; Update now doesn't"
    )


class UpdateAllUnchecked(Open):
    mod_id: str
    name: str
    filename: str
    reason: str


class UpdateAllPlan(Open):
    """What Update all would change, checked on Modrinth just now."""

    updates: list[UpdateAllRow]
    unchecked: list[UpdateAllUnchecked] = Field(
        description="Ones Modrinth couldn't be asked about, with the reason"
    )
    server_running: bool
    blocked_by: str | None = Field(None, description="The task holding the server, if any")
    checked_at: float | None = Field(None, description="When Modrinth last answered; null: never")


class UpdateAllDone(Open):
    mod_id: str
    name: str
    filename: str
    previous_version: str
    version: str


class UpdateAllResult(Open):
    ok: bool
    job_id: str
    updated: list[UpdateAllDone]
    held: list[str] = Field([], description="Names left out because of the update hold")
    safety_backup: SafetyBackup | None = Field(None, description="The one backup made first")
    undo: Undo | None = None


class Downloads(Open):
    count: int
    source: str = Field(description="The site the count comes from")
    read_at: float = Field(description="When it was read (a saved copy keeps its own date)")


class Suggestion(Open):
    project: str = Field(description="The id to send to /mods/install")
    name: str
    description: str | None = None
    kind: str = Field(description="performance, good_to_have or often_used_with")
    group: str = Field(description="Plugin servers: starter, protect, bedrock, maps, voice; or ''")
    changes_gameplay: bool
    technical_only: bool = Field(description="Alpha or beta build, or marked so: Technical only")
    release_type: str | None = None
    version: str | None = Field(None, description="The build that fits this server")
    place: str = Field(description="server, both (players need it too) or players")
    page: str | None = None
    downloads: Downloads | None = Field(None, description="null: the site gave no count")
    with_: list[str] = Field([], alias="with", description="often_used_with: what triggers it")


class SpeedUp(Open):
    """A performance suggestion: an add-on (as Suggestion), Paper's own
    settings ("settings", with "values" to save) or "change_type"."""

    kind: str
    name: str


class ForPlayers(Open):
    name: str
    page: str | None = None
    also_on_server: bool = Field(
        description="Installed here, and players need it in their game too"
    )


class MapLink(Open):
    id: str
    name: str
    port: int | None = None
    source: str = Field(description="Where the port number came from")
    link: str | None = Field(
        None, description="Over this PC's Tailscale address; null: see problem"
    )
    problem: str | None = None


class Suggestions(Open):
    """The add-ons and performance pages' suggestions, checked against this
    server. Nothing here is installed by itself."""

    type: str
    minecraft_version: str | None = None
    problem: str | None = Field(None, description="Why nothing could be checked")
    read_at: float | None = None
    stale: str | None = Field(None, description="A saved copy was used: how old, which site")
    good_to_have: list[Suggestion]
    often_used_with: list[Suggestion]
    performance: list[SpeedUp]
    performance_reason: dict[str, Any] | None = Field(
        None, description="{why: lag or memory, evidence}; null: nothing measured, no speed-ups"
    )
    for_your_players: list[ForPlayers]
    maps: list[MapLink]


class CopyTarget(Open):
    id: str
    name: str
    type: str


class CopyTargets(Open):
    targets: list[CopyTarget] = Field(description="Other servers with add-ons you may change")


class CopyItem(Open):
    filename: str
    name: str
    project: str | None = None
    version: str | None = None
    settings: list[str] = []


class CantCome(Open):
    filename: str
    name: str
    why: str


class CopyCheck(Open):
    target: str
    minecraft_version: str
    coming: list[CopyItem]
    cant_come: list[CantCome]
    settings_note: str | None = None


class CopyDone(Open):
    ok: bool
    job_id: str
    copied: list[CopyItem]
    cant_come: list[CantCome]
    settings_note: str | None = None
    safety_backup: SafetyBackup | None = Field(None, description="The one backup made first")
    undo: Undo | None = None
