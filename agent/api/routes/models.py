"""Request bodies accepted by the API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class OneTimeSignInRequest(BaseModel):
    code: str = Field(max_length=128)
    device: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    label: str = Field(default="", max_length=80)
    # "Keep me signed in on this device", and what to call the device on
    # the Security page (the phone app sends its name; else label is used).
    remember: bool = False
    device: str = Field(default="", max_length=80)
    # Only the phone apps (phone) and the desktop app (app) send these: their
    # kept sign-in lasts until signed out. Any other sign-in ends after
    # remember_days.
    phone: bool = False
    app: bool = False


class CommandRequest(BaseModel):
    command: str = Field(max_length=512)
    confirm: bool = False


class CommandButton(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    command: str = Field(min_length=1, max_length=512)


class CommandButtonsRequest(BaseModel):
    buttons: list[CommandButton] = Field(max_length=12)


class StopRequest(BaseModel):
    timeout: float | None = Field(default=None, ge=1, le=1800)
    force: bool = False


class BackupRequest(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    includes: list[str] | None = None
    note: str | None = Field(default=None, max_length=300)


class RestoreRequest(BaseModel):
    confirm: bool = False
    start_after: bool = False


class KeepRequest(BaseModel):
    keep: bool = True


class CleanupRequest(BaseModel):
    paths: list[str] = Field(max_length=500)


class CleanupBatchRequest(BaseModel):
    batch: str | None = Field(default=None, max_length=40)


class UndoRequest(BaseModel):
    start_after: bool = False
    # The change the person was shown; refused if it is no longer the newest.
    change_id: int | None = None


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


class ScheduleRequest(BaseModel):
    name: str = Field(max_length=80)
    task: str = Field(max_length=32)
    kind: str = Field(max_length=16)
    expr: str = Field(max_length=32)
    payload: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class SettingsRequest(BaseModel):
    updates: dict[str, Any]


class SeparateWindowsUserRequest(BaseModel):
    on: bool


class MaintenanceRequest(BaseModel):
    enabled: bool


class DependencyInstallRequest(BaseModel):
    mod_ids: list[str] | None = Field(default=None, max_length=50)


class TpsCommandRequest(BaseModel):
    command: str = Field(max_length=100, description='"auto", "off", or a Minecraft command')


class ServerAddRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    # The folder that already holds the Minecraft server. Checked by
    # agent.security.paths.check_server_folder before anything is saved.
    directory: str = Field(min_length=1, max_length=400)
    # The server jar inside that folder. Empty: fabric-server-launch.jar or
    # server.jar, whichever is there.
    jar: str = Field(default="", max_length=180)
    # What kind of server is in the folder. Empty: Fabric, as before
    # server types existed.
    type: str | None = Field(default=None, max_length=32)
    id: str | None = Field(default=None, max_length=64)
    # A palette id or "#RRGGBB". Empty: the next color no server uses.
    color: str | None = Field(default=None, max_length=16)


class ServerSettingsRequest(BaseModel):
    updates: dict[str, Any]


class ServerOrderRequest(BaseModel):
    ids: list[str] = Field(max_length=500, description="Server ids, first to last")


class ServerIdsRequest(BaseModel):
    ids: list[str] | None = Field(
        default=None, max_length=500, description="Only these servers; null: all of them"
    )


class ServerGroupRequest(BaseModel):
    group: str = Field(max_length=40, description="The heading it goes under; empty: none")


class GameRulesRequest(BaseModel):
    rules: dict[str, bool | int] = Field(default_factory=dict, max_length=200)
    preset: str | None = Field(default=None, max_length=40)


class ServerColorRequest(BaseModel):
    color: str = Field(max_length=16, description='A palette id such as "teal", or "#RRGGBB"')


class PreferencesRequest(BaseModel):
    mode: Literal["simple", "technical"] | None = None
    theme: Literal["system", "light", "dark", "graphite", "contrast"] | None = None
    tips: Literal["on", "off"] | None = None


class WelcomeRequest(BaseModel):
    # None: "I know what I'm doing".
    first_time: bool | None = None
    kinds: list[Literal["vanilla", "mods", "plugins", "bedrock"]] = Field(
        default_factory=list, max_length=4
    )
    played_by: Literal["", "friends", "kids", "community"] = ""
    # False (PC settings): change the answers only, not the mode and tips.
    set_defaults: bool = True


class HideRequest(BaseModel):
    # A warning's or tip's words key, like "new.farms_warning".
    key: str = Field(pattern=r"^[a-z0-9_.]{1,80}$")


class RecommendationActionRequest(BaseModel):
    action: Literal["dismiss", "snooze", "restore"]


class VersionChangeRequest(BaseModel):
    # Empty: keep the type this server already is.
    type: str | None = Field(default=None, max_length=32)
    minecraft_version: str = Field(min_length=1, max_length=64)
    # The loader or build version, where the type picks one separately.
    loader_version: str | None = Field(default=None, max_length=64)
    confirm: bool = False
    start_after: bool = False


class TypeChangeRequest(BaseModel):
    type: str = Field(min_length=1, max_length=32)
    # Simple mode offers only Vanilla to and from Fabric and Paper.
    technical: bool = False
    # "Stop and change": the server is stopped for the change.
    stop_first: bool = False
    confirm: bool = False


class ConvertRequest(BaseModel):
    """Bedrock to Java or back with Chunker, as a new server."""

    type: str = Field(min_length=1, max_length=32)
    minecraft_version: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=60)
    directory: str = Field(min_length=1, max_length=400)
    eula_accepted: bool = False
    # The owner ticked "I understand what doesn't come along".
    understood: bool = False


class CreateServerRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    # The folder to create. Must be empty or not exist yet; checked by
    # agent.security.paths.check_new_server_folder.
    directory: str = Field(min_length=1, max_length=400)
    type: str = Field(max_length=32)
    minecraft_version: str = Field(min_length=1, max_length=64)
    loader_version: str | None = Field(default=None, max_length=64)
    memory_mb: int | None = Field(default=None, ge=512, le=65536)
    # A palette id or "#RRGGBB". Empty: the next color no server uses.
    color: str | None = Field(default=None, max_length=16)
    # Technical, Paper and its forks: write the vanilla spawn settings.
    vanilla_spawns: bool = False
    # True only when the person ticked the box themselves. The agent never
    # accepts Minecraft's rules on their behalf.
    eula_accepted: bool = False
    # A Test server (agent/testserver.py).
    test: bool = False
    # "Who's this server for?"; null takes this PC's first-run answer.
    played_by: Literal["", "friends", "kids", "community"] | None = None
    # Friends' names for the whitelist (friends or kids only), added on first start.
    players: list[str] = Field(default_factory=list, max_length=50)


class CustomServerRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    directory: str = Field(min_length=1, max_length=400)
    # The owner's server jar on this PC.
    jar: str = Field(min_length=1, max_length=400)
    based_on: str = Field(max_length=32)
    memory_mb: int | None = Field(default=None, ge=1024, le=65536)
    color: str | None = Field(default=None, max_length=16)
    eula_accepted: bool = False
    # True only when the owner ticked "I trust this jar" themselves.
    trusted: bool = False


class ReplaceJarRequest(BaseModel):
    jar: str = Field(min_length=1, max_length=400)


class BringInReadRequest(BaseModel):
    # A server folder or .zip on this PC. Read only, never changed.
    path: str = Field(min_length=1, max_length=400)


class BringInRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    name: str = Field(min_length=1, max_length=60)
    # The new, empty folder it is copied into.
    directory: str = Field(min_length=1, max_length=400)
    # Only for a kind the app can't tell: what it's based on, which jar in
    # it is the server, and the owner's own "I trust this jar" tick.
    based_on: str | None = Field(default=None, max_length=32)
    jar: str | None = Field(default=None, max_length=180)
    trusted: bool = False


class AddonToggleRequest(BaseModel):
    enabled: bool


class AddonRequiredRequest(BaseModel):
    required: bool


class BedrockTermsRequest(BaseModel):
    # True only when the person ticked the box themselves.
    accepted: bool


class CrossplayRequest(BaseModel):
    enabled: bool
    # The UDP port Bedrock players use. Empty: the port manager picks a free one.
    port: int | None = Field(default=None, ge=1, le=65535)


class ConsoleFriendsRequest(BaseModel):
    enabled: bool
    # True only after the person read the risks and said yes.
    accept_risks: bool = False


class GameSettingsRequest(BaseModel):
    values: dict[str, Any] = Field(max_length=40)


class GameSettingsRawRequest(BaseModel):
    text: str = Field(max_length=256 * 1024)


class ServerIconRequest(BaseModel):
    png: str = Field(min_length=1, max_length=360 * 1024, description="The PNG, in base64")


class PlayerActionRequest(BaseModel):
    action: Literal["whitelist_add", "whitelist_remove", "op", "deop", "kick", "ban", "pardon"]
    name: str = Field(min_length=1, max_length=32)
    reason: str | None = Field(default=None, max_length=100)
    confirm: bool = False


class NewSeasonRequest(BaseModel):
    # Empty: Minecraft picks a random seed.
    seed: str = Field(default="", max_length=32)
    # Tell Discord (and the other alert channels).
    announce: bool = True
    confirm: bool = False


class BackupFolderRequest(BaseModel):
    folder: str = Field(min_length=1, max_length=400)


class BringBackRequest(BaseModel):
    folder: str = Field(min_length=1, max_length=400)
    server: str = Field(min_length=1, max_length=64)  # its id there
    name: str = Field(min_length=1, max_length=60)
    directory: str = Field(min_length=1, max_length=400)
    # Only when its copies don't say which version it ran.
    minecraft_version: str | None = Field(default=None, max_length=64)
    eula_accepted: bool = False


class DuplicateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    directory: str = Field(min_length=1, max_length=400)
    world: Literal["copy", "fresh"]
    # Make the copy a Test server.
    test: bool = False
    # Open an old season: the world comes from this season backup.
    # A backup to make the new server from (Restore as a new server).
    from_backup: int | None = None


class ModpackNewRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    directory: str = Field(min_length=1, max_length=400)
    memory_mb: int | None = Field(default=None, ge=512, le=65536)
    color: str | None = Field(default=None, max_length=16)
    # True only when the person ticked the box themselves.
    eula_accepted: bool = False
    # True only when the person was shown the pack's own jars and said yes.
    own_jars: bool = False


class CurseForgeModpackRequest(BaseModel):
    project: str = Field(max_length=40, description='"curseforge:<id>"')
    server_id: str = Field(default="", max_length=64)


class ModrinthModpackRequest(BaseModel):
    project: str = Field(pattern=r"^[A-Za-z0-9_.\-]{1,64}$", description="Modrinth id or slug")
    server_id: str = Field(default="", max_length=64)


class ModpackIntoRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32)
    confirm: bool = False
    # True only when the person was shown the pack's own jars and said yes.
    own_jars: bool = False


class ModpackPreviewRequest(BaseModel):
    version_id: str | None = Field(
        default=None, pattern=r"^[\w:.-]{1,80}$", description="Null: the newest"
    )


class ModpackUpdateRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32)
    use_pack_configs: bool = False
    confirm: bool = False
    # True only when the person was shown the pack's own jars and said yes.
    own_jars: bool = False


class ModpackChatLine(BaseModel):
    """The line players without the modpack see when it isn't required."""

    on: bool = True
    text: str = Field(min_length=1, max_length=300)


class ModpackOnOff(BaseModel):
    on: bool = False


class ModpackTitleButton(BaseModel):
    on: bool = False
    address: str = Field(default="", max_length=260)


class ModpackFlavorText(BaseModel):
    on: bool = False
    text: str = Field(default="", max_length=60)


class ModpackTitleScreen(BaseModel):
    """The Companion's title screen (agent/titlescreen.py)."""

    button: ModpackTitleButton = Field(default_factory=ModpackTitleButton)
    flavor_text: ModpackFlavorText = Field(default_factory=ModpackFlavorText)
    background: ModpackOnOff = Field(default_factory=ModpackOnOff)


class ModpackMakeRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=32)
    # On by default: friends get a smaller file without the server's mods.
    leave_out_server_only: bool = True
    configs: list[str] = Field(default_factory=list, max_length=2000)
    # For a plugin or plain server: the loader players' mods are for.
    players_loader: str = Field(default="fabric", pattern=r"^[a-z]{1,16}$")
    # Needs the Companion mod on the server (agent/companion.py).
    required: bool = False
    chat_line: ModpackChatLine | None = None
    title_screen: ModpackTitleScreen | None = None


class ModpackPostRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32)


class DownloadLinkRequest(BaseModel):
    on: bool


class ResourcePackRequest(BaseModel):
    """An outside link (with the site's SHA-1, if it gives one), or just
    "Players must accept the resource pack" when ``url`` is left out."""

    url: str | None = Field(default=None, max_length=1000)
    sha1: str = Field(default="", max_length=40)
    required: bool = False


class ModrinthSignInRequest(BaseModel):
    """``pc<port>``: the desktop app waits on 127.0.0.1:<port> of its own
    computer. ``phone``: the phone app opens mcsc://modrinth."""

    return_to: str = Field(pattern=r"^(pc[1-9][0-9]{0,4}|phone)$")


class ModrinthFinishRequest(BaseModel):
    code: str = Field(max_length=200)
    state: str = Field(max_length=200)


class ModrinthUploadRequest(BaseModel):
    """``slug`` and ``summary`` only the first time (the project is made)."""

    slug: str = Field(default="", max_length=64)
    summary: str = Field(default="", max_length=256)


class ModrinthJarRequest(BaseModel):
    path: str = Field(max_length=500)
    slug: str = Field(max_length=64)
    summary: str = Field(max_length=256)


class ModrinthServerProjectRequest(BaseModel):
    link: str = Field(default="", max_length=200)


class ChatRequest(BaseModel):
    message: str = Field(max_length=220)


class WorldUndoRequest(BaseModel):
    backup_id: int
    confirm: bool = False


class AlertsReadRequest(BaseModel):
    up_to: int = Field(ge=0)


class AppPhoneRequest(BaseModel):
    # The phone's address on Google's push service (FCM), or on Apple's
    # (APNs: hex, as it goes in the address the agent sends to).
    token: str = Field(min_length=20, max_length=4096, pattern=r"^[A-Za-z0-9_:\-]+$")
    platform: Literal["android", "ios"]
    label: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def _apple_address(self) -> AppPhoneRequest:
        if self.platform == "ios" and not all(c in "0123456789abcdefABCDEF" for c in self.token):
            raise ValueError("An iPhone's push address is hex.")
        return self


class DeviceAlertsRequest(BaseModel):
    own: bool
    events: list[str] = Field(default_factory=list, max_length=100)


class ShareKeyRequest(BaseModel):
    kind: Literal["oauth", "token"]
    secret: str = Field(min_length=10, max_length=300)
    client_id: str | None = Field(default=None, max_length=100)


class AppsReachRequest(BaseModel):
    relay: bool | None = None
    tailscale: bool | None = None
    moderators_direct: bool | None = None


class WakeSetupRequest(BaseModel):
    on: bool | None = None
    router_url: str | None = Field(default=None, max_length=300)


class WakeHelperRequest(BaseModel):
    address: str = Field(max_length=45)
    port: int = Field(ge=1024, le=65535)


class AccountCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    # Left out: the moderator chooses it with the invite the answer carries.
    password: str | None = Field(default=None, min_length=1, max_length=256)
    # The server ids this moderator may use; None means every server, now
    # and later.
    servers: list[str] | None = None
    # What they may do on each of those servers; None is "Look after it".
    permissions: list[str] | None = None


class AccountUpdateRequest(BaseModel):
    # Every server, now and later (True), or only the servers given
    # permissions (False). Left out: as it is.
    all_servers: bool | None = None
    # The older form: limit the moderator to these servers, keeping what
    # they had on each.
    servers: list[str] | None = None
    # The permissions on each named server ("Save for this server", "Save
    # for…", "Apply to all"); an empty list hides that server.
    grants: dict[str, list[str]] | None = None
    # What an "All servers" moderator gets on the servers not named, and on
    # each new server.
    new_server: list[str] | None = None
    # A new password, which signs the helper out everywhere.
    password: str | None = Field(default=None, max_length=256)
    # PC-wide permissions ("Start the agent"); left out: as they are.
    pc: list[str] | None = None


class InviteRequest(BaseModel):
    # Also clear the password they have and sign them out ("Reset password").
    forget_password: bool = False


class InviteCheckRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class InviteAcceptRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    password: str = Field(max_length=256)
    # The phone's name, shown with the other signed-in devices.
    device: str = Field(default="", max_length=80)


class PasswordChangeRequest(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


class WorldFolderRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)


class WorldImportRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32)
    confirm: bool = False


class OffsiteRequest(BaseModel):
    # The folder for the second copies; empty turns them off.
    directory: str = Field(default="", max_length=400)


class MemoryRequest(BaseModel):
    memory_mb: int = Field(ge=512, le=1024 * 1024)


class ExportRequest(BaseModel):
    worlds: bool = False
    backups: bool = False
    # Passwords and keys only go in encrypted, with this passphrase.
    secrets: bool = False
    passphrase: str | None = Field(default=None, max_length=256)
    # A folder on the PC to save the file in (the phones' Export everything).
    folder: str | None = Field(default=None, max_length=1024)


class HelpBundleRequest(BaseModel):
    confirm: bool = False


class SupportAskAnswer(BaseModel):
    answer: Literal["donate", "no_thanks"]


class DiscordToken(BaseModel):
    # A bot token is three dot-separated parts of base64; never logged.
    token: str = Field(
        min_length=50,
        max_length=120,
        pattern=r"^[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+$",
    )


class DiscordProfile(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=32)
    # A PNG or JPEG as base64, or "logo" for the Command Block logo.
    avatar: str | None = Field(None, max_length=11_000_000)


class DiscordSetup(BaseModel):
    servers: list[str] = Field(min_length=1, max_length=50)


class DiscordTie(BaseModel):
    kind: Literal["alerts", "quests", "levels", "events", "chat", "status", "console"]
    server_id: str = Field(default="", max_length=100)  # "survival@<pc>" on another PC
    channel_id: str | None = Field(None, pattern=r"^\d{1,25}$")


class DiscordRoleGrants(BaseModel):
    role_name: str = Field(default="", max_length=100)
    grants: dict[str, list[str]] = Field(max_length=50)


class DiscordLevelRole(BaseModel):
    level: int = Field(ge=1, le=1000)
    role_id: str = Field(pattern=r"^\d{1,25}$")


class DiscordStoreRole(BaseModel):
    rank: str = Field(pattern=r"^[a-z]{1,20}$")  # a Store rank id (agent/store.py)
    role_id: str = Field(pattern=r"^\d{1,25}$")


class DiscordLevelSettings(BaseModel):
    announce: bool = True
    # 0 (Monday) to 6 (Sunday); null: no weekly leaderboard.
    leaderboard_day: int | None = Field(None, ge=0, le=6)
    # Left out: the Level roles stay as they are.
    roles: list[DiscordLevelRole] | None = Field(None, max_length=20)
    # Left out: the Store rank roles stay as they are.
    store_roles: list[DiscordStoreRole] | None = Field(None, max_length=10)


class DiscordAddress(BaseModel):
    server_id: str = Field(max_length=100)
    # A name or address and maybe a port, as friends type it into Minecraft.
    address: str | None = Field(None, max_length=253, pattern=r"^[A-Za-z0-9.\-]+(:\d{1,5})?$")


class StartRequestAnswer(BaseModel):
    answer: Literal["start", "no"]


class WhitelistAnswer(BaseModel):
    answer: Literal["approve", "refuse"]


class AddressAnswer(BaseModel):
    answer: Literal["allow", "ignore"]


class DiscordGuildOptions(BaseModel):
    # Left out: stays as it is.
    remove_on_leave: bool | None = None
    reminders: Literal["ping", "private"] | None = None


class DiscordLinkAnswer(BaseModel):
    answer: Literal["approve", "refuse"]
    uuid: str | None = Field(None, max_length=64)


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
    # agent/quests.py checks each, and only job XP may go past 10,000.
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


class NewQuest(BaseModel):
    title: str = Field(max_length=200)
    details: str = Field("", max_length=600)
    kind: Literal[
        "stat",
        "advancement",
        "playtime",
        "joins",
        "items",
        "approval",
        "streak",
        "bounty",
        "boss",
        "event",
        "card",
        "job",
        "claims",
        "sales",
        "town",
        "skill",
        "spells",
        "npc",
        "dungeon",
    ]
    goal: str = Field("", max_length=100)
    count: int = Field(1, ge=1, le=100_000)
    repeat: Literal["once", "daily", "weekly", "monthly", "yearly"] = "once"
    ends: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    rewards: list[QuestReward] = Field(default_factory=list, max_length=5)
    # A chain: opens for a player once they finished this quest.
    after: int | None = Field(None, ge=1)
    story: str = Field("", max_length=600)
    choice: bool = False
    # A server goal: everyone online adds to one total.
    shared: bool = False
    # Made from a member's /quest suggest: that idea is answered and removed.
    suggestion_id: int | None = None


class PlayerIdeas(BaseModel):
    # "Let players suggest quests".
    on: bool


class GuideTurn(BaseModel):
    on: bool


class GuideSection(BaseModel):
    # None: mark the section read as it is. Empty: Command Block's text again.
    # Checked again in agent/playerguide.py (SECTION_MAX).
    text: str | None = Field(None, max_length=2000)


class SuggestedDismiss(BaseModel):
    # A suggested quest's key ("kind|goal") from the quests page.
    key: str = Field(max_length=300)


class FeatureTurn(BaseModel):
    on: bool
    # Which option to use, for a feature that has more than one (like
    # Origins for Races); left out keeps the feature's own.
    mod: str | None = Field(None, max_length=40)


class FeatureInstall(BaseModel):
    card: str = Field(max_length=40)


class FeatureSwap(BaseModel):
    # mod: the option key to swap to, or null for the feature's own. Without
    # confirm only the preview comes back; card: the download card's id when
    # the preview had one.
    mod: str | None = Field(None, max_length=40)
    card: str | None = Field(None, max_length=40)
    confirm: bool = False


class MoneySettings(BaseModel):
    # Left out: stays as it is. agent/coins.py checks each value.
    name: str | None = Field(None, max_length=40)
    daily_cap: int | None = None
    shop: bool | None = None


class BoardSettings(BaseModel):
    # Left out: stays as it is. agent/leaderboards.py checks each value.
    names: bool | None = None
    sidebar: str | None = Field(None, max_length=20)
    seasons: str | None = Field(None, max_length=20)


class SeasonEnd(BaseModel):
    # The apps ask first in every mode; without confirm nothing ends.
    confirm: bool = False


class MoneySource(BaseModel):
    # The apps ask first in every mode; without confirm nothing moves.
    source: str = Field(max_length=40)
    confirm: bool = False


class RaceIn(BaseModel):
    # No key: a new race. agent/characters.py checks each value.
    key: str | None = Field(None, max_length=40)
    name: str = Field(max_length=40)
    stats: dict[str, int] = Field(default_factory=dict)


class RaceSettings(BaseModel):
    races: list[RaceIn] = Field(max_length=12)
    name_tag_only: bool = False


class BossSummon(BaseModel):
    boss: str = Field(max_length=40)
    player: str = Field(max_length=17)


class QuestAnswer(BaseModel):
    answer: Literal["approve", "refuse"]


class NewEvent(BaseModel):
    title: str = Field(max_length=200)
    details: str = Field("", max_length=600)
    kind: Literal["advancement", "online", "approval"] = "online"
    goal: str = Field("", max_length=100)
    starts_at: float
    ends_at: float
    start_server: bool = False
    # Only players with an entry from a quest reward can come (Events roleplay feature).
    entry_only: bool = False
    rewards: list[QuestReward] = Field(default_factory=list, max_length=4)


class EventFix(BaseModel):
    attended: bool


class NewPoll(BaseModel):
    question: str = Field(max_length=300)
    answers: list[str] = Field(max_length=5)
    closes_at: float


class GuideButtonRequest(BaseModel):
    """One guide button's typed values, by field id."""

    values: dict[str, int | bool | str] = Field(default_factory=dict, max_length=10)
    confirm: bool = False


class ProtectionFixRequest(BaseModel):
    """One fix from the Protection card, and for "change_port" the port
    (else the next free one)."""

    fix: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    port: int | None = Field(None, ge=1024, le=65535)


class JoinLaunchRequest(BaseModel):
    """Launch mode: how long (1 hour to 7 days) and how many players are expected."""

    hours: float = Field(24, ge=1, le=168)
    players: int = Field(ge=1, le=100000)


class JoinBlockRequest(BaseModel):
    address: str = Field(min_length=2, max_length=64)


class ConfigFileRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)


class ConfigFileSaveRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    text: str = Field(max_length=512 * 1024)
    version: str = Field(min_length=64, max_length=64)


class PcJoinRequest(BaseModel):
    """On the new PC: join the account the link is from."""

    link: str = Field(max_length=1024)
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class SyncJoinRequest(BaseModel):
    """From a new PC to a PC already in the account (agent/yourpcs.py)."""

    code: str = Field(max_length=128)
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    pc: dict[str, Any]
    sync_key: str = Field(max_length=128)


class SyncChangesRequest(BaseModel):
    records: list[dict[str, Any]] = Field(max_length=5000)


class SyncPingRequest(BaseModel):
    """From another of the owner's PCs, for Diagnose server: does this game
    port answer from here? Home network and Tailscale addresses only."""

    protocol: Literal["tcp", "raknet"]
    host: str = Field(max_length=15)
    port: int = Field(ge=1, le=65535)


class BotLinkRequest(BaseModel):
    """From the Bot PC, over a Bot link (agent/discord/botpc.py)."""

    interaction: dict[str, Any] | None = None
    server: str | None = Field(None, max_length=100)
    message: dict[str, Any] | None = None
    data: dict[str, Any] | None = None
    member: str | None = Field(None, max_length=25)
    name: str | None = Field(None, max_length=20)
    servers: list[str] = Field(default_factory=list, max_length=50)
    until: float | None = None


class InternetRequest(BaseModel):
    """Turn "Let friends join from the internet" on or off."""

    on: bool


class InternetTestRequest(BaseModel):
    # True when the owner said yes to sending the address to mcsrvstat.us
    # (asked once, kept for this PC).
    allow_mcsrvstat: bool = False


class WaterdogRequest(BaseModel):
    # playit's config.yml box (tunnel page, Configuration help, WaterdogPE tab).
    # It holds the tunnel's token: never logged or sent back.
    box: str = Field(min_length=1, max_length=64 * 1024)


class DuckDnsRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    token: str = Field(min_length=1, max_length=80)


class NoIpRequest(BaseModel):
    name: str = Field(min_length=1, max_length=253)
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class PhoneTestRequest(BaseModel):
    """The phone app's ping over mobile data."""

    address: str = Field(min_length=1, max_length=64)
    port: int = Field(ge=1, le=65535)
    works: bool


class FarViewChoiceRequest(BaseModel):
    choice: Literal["off", "distanthorizons", "voxy"]


class FarViewOptionsRequest(BaseModel):
    """Far view's settings: DH's "generate unvisited land" and Chunky's
    night load (how far out from 0, 0, and which world; empty: the main one)."""

    unvisited: bool = False
    load_ahead: bool = False
    radius: int = Field(2000, ge=100, le=30000)
    world: str = Field("", max_length=32, pattern=r"^[A-Za-z0-9_\-]*$")
