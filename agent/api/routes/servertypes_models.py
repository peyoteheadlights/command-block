"""What the routes in servertypes.py accept and answer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..models import Open, PaletteColor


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


class BedrockTerms(Open):
    """Whether Mojang's EULA and Privacy Policy were accepted (needed before
    the Bedrock server is downloaded), by whom and when."""

    accepted: bool
    user: str | None = None
    at: float | None = None
    eula_url: str
    privacy_url: str


class KeptBedrockVersion(Open):
    version: str
    sha256: str | None = None
    size: int | None = None
    downloaded_at: float | None = None


class BedrockVersions(Open):
    """The Bedrock versions this app kept. Mojang only offers the newest, so
    older ones can be installed only from these."""

    kept: list[KeptBedrockVersion]
    folder: str


class ServerType(Open):
    id: str
    name: str
    edition: str = "java"
    content: str | None = None
    ease: str | None = None
    snapshots: bool = False
    picks_loader: bool = False
    loader_name: str | None = None
    latest_only: bool = False
    takes_memory_limit: bool = True
    crossplay: bool = False
    has_content: bool = False
    recommended: bool = False
    modrinth: bool = False
    metadata_files: list[str] = []
    version_source: str | None = None
    goals: list[str] = Field([], description="vanilla, plugins and/or mods: what it suits")
    technical_only: bool = Field(False, description="Offered for new servers only in Technical")
    changes_farms: bool = Field(False, description="Some farms work differently than in vanilla")
    never_recommended: bool = False
    like: str | None = Field(None, description="The built-in type a notes-file type copies")
    hint: str | None = Field(
        None, description="A notes-file type's one line; built-in ones are in the strings table"
    )


class ServerTypes(Open):
    types: list[ServerType]
    recommended: str
    default: str


class TypeAdvice(Open):
    """The New server picker's recommendation for what someone wants."""

    goal: str = Field(description="vanilla, plugins or mods")
    types: list[str] = Field(description="The Java types that fit, in the table's order")
    recommended: list[str]
    warn: list[str] = Field(
        description="Types that change how some farms work: picking one after saying vanilla shows the warning"
    )


class BackedUpServer(Open):
    """A server in an off-PC backup folder, with its newest copy."""

    id: str
    name: str
    type: str | None = None
    type_name: str | None = None
    minecraft: str | None = Field(None, description="null: its copies don't say")
    backup_name: str
    backup_at: float
    size_bytes: int
    copies: int
    here: bool = Field(description="a server on this PC has the same name")
    problem: str | None = Field(None, description="why it can't come back")


class BackupFolderServers(Open):
    servers: list[BackedUpServer]


class BringInFound(Open):
    """A server folder or zip, read before anything is copied."""

    source: str = Field(description="folder or zip")
    path: str
    type: str | None = Field(None, description="null: a kind the app can't tell (a custom jar)")
    type_name: str | None = None
    jar: str = ""
    jars: list[str] = []
    minecraft: str | None = Field(
        None, description="What its files say; confirmed only once the console prints it"
    )
    loader: str | None = None
    needs_install: bool = False
    content: str | None = None
    addons: int = 0
    worlds: int = 0
    size_bytes: int = 0
    files: int = 0
    problem: str | None = None
    can_bring_in: bool
    summary: str


class OfferedVersion(Open):
    minecraft: str
    stable: bool = True
    loaders: list[str] = []
    java_required: int | None = Field(
        None, description="The oldest Java it runs on; null when unknown"
    )
    kept: bool = False
    latest: bool = False


class TypeVersions(Open):
    type: str
    type_name: str
    latest_only: bool = False
    snapshots: bool = False
    picks_loader: bool = False
    loader_name: str | None = None
    latest_stable: str | None = None
    versions: list[OfferedVersion]
    source_problem: str | None = Field(
        None,
        description='Why the list may be out of date ("From 3 days ago, couldn\'t reach PaperMC.")',
    )
    saved_at: float | None = Field(
        None, description="When the saved list shown was read; null when it was read just now"
    )


class LastVersionChange(Open):
    at: float | None = None
    type: str | None = None
    previous_type: str | None = None
    minecraft_version: str | None = None
    can_roll_back: bool = False


class ServerVersion(Open):
    """One server's type and version as its console reported them; null
    means Unknown, never a guess from a file name."""

    type: str
    capabilities: ServerType
    custom_jar: bool = Field(False, description="The owner's own jar: never checked or updated")
    minecraft_version: str | None = None
    minecraft_version_source: str | None = None
    loader_version: str | None = None
    loader_name: str | None = None
    detected_type: str | None = None
    pending_version: dict[str, Any] | None = None
    eula_required: bool = False
    eula_url: str
    last_change: LastVersionChange | None = None


class PreflightSide(Open):
    type: str
    type_name: str
    minecraft_version: str | None = None
    loader_version: str | None = None


class JavaCheck(Open):
    verdict: str = Field(description="ok, incompatible, unknown or not_needed")
    detail: str | None = None


class VersionPreflight(Open):
    """What a version or type change would do, before anything happens."""

    current: PreflightSide
    target: PreflightSide
    type_change: bool
    gentle_type_change: bool
    direction: str
    downgrade_warning: bool
    java: JavaCheck
    java_required: int | None = None
    moved_aside: list[str] = []
    unknown_support: list[str] = []
    not_supporting: list[str] = []
    crossplay: bool = False
    crossplay_available: bool = False


class TypeChangeTarget(Open):
    id: str
    name: str
    changes_farms: bool = False


class WorldCopy(Open):
    """A suggested name and folder for a Bedrock/Java copy, and what it leaves out."""

    name: str
    directory: str
    warning: str
    left_out: list[str]


class TypeChangeOptions(Open):
    """What the Change server type card offers (owner only)."""

    type: str
    targets: list[TypeChangeTarget]
    minecraft_version: str | None = Field(None, description="null: not seen yet, so no change")
    problem: str | None = None
    running: bool
    players_online: int = 0
    copy_to_other_edition: WorldCopy | None = Field(None, description="Technical mode only")


class SimilarAddon(Open):
    kind: str = Field(description="same (that add-on's build for the new type) or look_alike")
    name: str
    project: str = Field(description="The id to send to /mods/install")


class SimilarAddons(Open):
    """After Change server type: add-ons to offer with Add buttons. Each also
    says which old add-on it is for ("for")."""

    type: str
    suggestions: list[SimilarAddon]
    problems: list[str] = []


class VersionChanged(Open):
    ok: bool
    job_id: str
    verified: bool | None = None
    crossplay_turned_off: bool | None = None


class VersionRolledBack(Open):
    ok: bool
    job_id: str
    type: str


class EulaAccepted(Open):
    ok: bool
    url: str


class SignInCode(Open):
    url: str
    code: str


class ConsoleFriends(Open):
    """The MCXboxBroadcast add-on (agent/consolefriends.py)."""

    available: bool
    on: bool
    sign_in: SignInCode | None = Field(None, description="Owner only")
    gamertag: str | None = None
    problem: str | None = None


class Crossplay(Open):
    """Whether Bedrock players can join this Java server (Geyser)."""

    console_friends: ConsoleFriends | None = None

    available: bool
    unavailable_reason: str | None = None
    enabled: bool
    port: int | None = None
    default_port: int
    suggested_port: int | None = None
    username_prefix: str = ""
    missing_mod: str | None = None
    ready: bool = False
    differences: list[str] = []
    address: str | None = Field(None, description="Only from a measured Tailscale address")
    address_unknown: str | None = None


class CrossplaySaved(Crossplay):
    ok: bool


class BedrockNewOptions(Open):
    port: int | None = Field(None, description="null when no free pair of UDP ports was found")
    port_v6: int | None = None
    eula_url: str
    privacy_url: str
    terms: dict[str, Any] | None = Field(
        None, description="Who accepted Mojang's terms and when; null before anyone did"
    )


class NewServerOptions(Open):
    types: list[ServerType]
    recommended: str
    memory_mb: int | None = Field(
        None, description="The suggested memory; null when the PC's memory couldn't be read"
    )
    memory_reason: str | None = None
    total_mb: int | None = Field(
        None,
        description="The PC's measured memory, the most a new server can be given; null when it couldn't be read",
    )
    port: int
    color: str
    palette: list[PaletteColor]
    eula_url: str
    played_by: str = Field(
        "", description="This PC's first-run answer to \"Who's this server for?\""
    )
    kind_tips: list[str] = Field(
        default_factory=list,
        description="Kinds whose tips to show (vanilla, mods, plugins, bedrock)",
    )
    bedrock: BedrockNewOptions
