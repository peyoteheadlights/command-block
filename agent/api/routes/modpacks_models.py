"""What the routes in modpacks.py accept and answer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..models import Open, Undo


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


class ModpackFile(Open):
    name: str
    path: str | None = None
    size: int | None = None
    status: str = Field(description="download, client_only or refused")
    reason: str | None = None


class Modpack(Open):
    name: str
    version: str | None = None
    summary: str | None = None
    minecraft_version: str | None = None
    type: str | None = None
    type_name: str | None = None
    loader_version: str | None = None
    files: list[ModpackFile] = []
    download_count: int = 0
    download_bytes: int = 0
    client_only: list[str] = []
    skipped_overrides: list[str] = []
    own_jars: list[str] = Field([], description='"Not checked by a site": needs own_jars sent')
    plugins_to_get: list[str] = Field([], description="From command-block.json, get by hand")
    problems: list[str] = []
    can_import: bool


class ModpackInto(Open):
    version_change: bool
    running: bool | None = None


class ModpackInspected(Open):
    token: str
    pack: Modpack
    into: ModpackInto | None = Field(None, description="What importing into server_id would do")


class ModpackImported(Open):
    ok: bool
    job_id: str | None = None
    modpack: dict[str, Any]
    version_change: bool | None = None
    undo: Undo | None = None


class NewerMod(Open):
    name: str
    from_: str = Field(alias="from")
    to: str


class ModpackChanges(Open):
    """What Modpack update changes, compared by file hash."""

    from_version: str
    to_version: str
    added: list[str]
    removed: list[str]
    newer: list[NewerMod]
    added_by_you: list[str] = Field(description="Mods not from the modpack: kept")
    configs_changed_by_you: list[str] = Field(description="Kept unless use_pack_configs is sent")
    new_own_jars: list[str] = Field([], description="New or changed own jars: needs own_jars sent")
    version_change: bool
    minecraft_version: str
    problems: list[str]


class ModpackUpdatePreview(Open):
    token: str
    pack: Modpack
    changes: ModpackChanges


class ModpackMadeFile(Open):
    """The newest modpack made from a server (agent/modpackmake.py)."""

    token: str
    filename: str
    name: str
    version: str
    size_bytes: int
    made_at: float
    trust_note: bool = False
    get_yourself: list[str] = []
    own_jars: list[dict[str, Any]] = Field(
        default=[], description="Own jars inside: name, path (in the server folder), side"
    )


class ModpackMakeOptions(Open):
    """What the Make a modpack screen offers."""

    name: str
    version: str
    configs: list[dict[str, Any]] = Field(description="path, size_bytes")
    players_loaders: list[dict[str, str]] = Field(
        description="id, name; empty on a mod server (its own loader is used)"
    )
    discord: bool
    discord_limit_bytes: int
    required_to_join: dict[str, Any] = Field(
        description="available: the Companion mod is on the server; on: ticked last time; "
        "needs_fabric: a vanilla server, which can't run the Companion (show Change server type)"
    )
    chat_line: dict[str, Any] = Field(
        description="on, text: the line for players without the modpack, with {name}, "
        "{version}, {link} and {get_it} placeholders"
    )
    title_screen: dict[str, Any] = Field(
        description="button (on, address), flavor_text (on, text), background (on), "
        "background_set: a picture was uploaded"
    )
    made: ModpackMadeFile | None = None


class ModpackMade(Open):
    """A modpack made; save it with GET .../modpack/made/{token}."""

    ok: bool
    job_id: str | None = None
    token: str
    filename: str
    files: int
    size_bytes: int
    own_files: list[str] = Field(description="Own files inside, not from Modrinth or CurseForge")
    trust_note: str | None = None
    get_yourself: list[dict[str, Any]] = Field(
        description="CurseForge mods its authors keep from other apps: name, filename, page"
    )
    plugins_to_get: list[str] = []
    left_out: list[str] = []
    discord: bool = False


class ModpackPosted(Open):
    ok: bool
    posted: int
    as_link: bool = Field(
        default=False, description="Too big for Discord, so the bot posted the download link"
    )


class ResourcePack(Open):
    """The server resource pack: a zip the link serves, or an outside link."""

    source: str = Field(description="file or link")
    filename: str | None = None
    url: str | None = Field(
        None, description="What players' games download; none while unreachable"
    )
    sha1: str | None = None
    size_bytes: int | None = None
    required: bool = Field(description="Players must accept the resource pack")
    served: bool = Field(description="Served by this PC's download link")


class DownloadLinkState(Open):
    """The Download link card: on or off, the modpack's link, the resource pack."""

    on: bool
    why_not: str | None = Field(None, description="Why the link can't be turned on here")
    listening: bool
    route: Literal["playit", "internet", "tailscale"] | None = Field(
        None, description="The way in the link friends get uses"
    )
    internet_problem: str | None = Field(
        None, description="Why the link isn't on the internet, though joining from it is on"
    )
    tunnel_port: int | None = Field(
        None, description="playit.gg is on with no tunnel for the link: the port to point one at"
    )
    modpack_url: str | None = None
    speed_cap_bytes: int
    resource_pack: ResourcePack | None = None
    max_pack_bytes: int
    undo: Undo | None = None
    restart_needed: bool = False


class ModrinthAccount(Open):
    """Sign in with Modrinth on this PC. The token itself is never in an answer."""

    available: bool = Field(description="False when this copy has no sign-in service set")
    signed_in: bool
    username: str | None = None
    ran_out: bool = Field(description="Was signed in, but Modrinth's sign-in ran out")


class ModrinthSignInStarted(Open):
    url: str = Field(description="Modrinth's page to open in the browser")


class ModrinthShare(Open):
    """The "Put it on Modrinth" card of one server."""

    account: ModrinthAccount
    made: dict[str, Any] | None = Field(None, description="The newest made modpack: name, version")
    project: dict[str, Any] | None = Field(
        None, description="This server's Modrinth modpack project: id, slug, title, url"
    )
    uploads: list[dict[str, Any]] = Field(description="version_id, version, at; newest first")
    own_jars: list[dict[str, Any]] = Field(
        description="Own jars in the newest modpack: path, name, side, slug, url (once put up)"
    )
    server_project: dict[str, Any] | None = Field(
        None, description="The owner's Modrinth Server Project: id, slug, url"
    )
    older: dict[str, Any] | None = Field(
        None, description="The Server Project lists an older upload: listed, newest"
    )
    address: str | None = Field(None, description="The address typed for friends, if any")


class ModpackUpdated(Open):
    ok: bool
    job_id: str | None = None
    changes: ModpackChanges
    kept_configs: list[str]
    version_change: bool
    undo: Undo | None = None
