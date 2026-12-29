"""Reading a modpack: a Modrinth pack (.mrpack) or a CurseForge pack (a .zip
with ``manifest.json``). Nothing is downloaded or changed here.

A .mrpack is a zip holding ``modrinth.index.json`` (the Minecraft version,
the loader and its version, and every mod file with its hashes and where to
download it) and ``overrides/`` and ``server-overrides/`` folders of files
copied in as they are (configs, scripts, small extras). Its
``client-overrides/`` mods, resource packs and shader packs go to the
player-only folder (agent/mods/sides.py), which the server never loads.

A pack another Command Block owner made from a plugin server (Paper,
Purpur...) carries ``server-overrides/command-block.json``, because a
.mrpack can only name Fabric, Quilt, Forge or NeoForge: it names the server
type and the plugins the pack can't download. It is read, never written.

A CurseForge pack's ``manifest.json`` lists only each mod's project and file
id, and its ``overrides`` folder. ``resolve`` asks CurseForge about each file
through our relay (agent/mods/curseforge.py).
"""

from __future__ import annotations

import json
import re
import tempfile
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from . import notes, servertypes
from .mods.curseforge import FILE_HOSTS as CURSEFORGE_HOSTS
from .mods.curseforge import GOOD_STATUS, LOADERS, Blocked, CurseForgeClient, version_of
from .mods.sides import FOLDER as PLAYER_FOLDER
from .mods.sources import SourceError
from .security.paths import (
    EXECUTABLE_EXTENSIONS,
    PathSafetyError,
    check_archive_member,
    safe_filename,
    zip_member_is_symlink,
)

if TYPE_CHECKING:
    from .jobs import JobHandle

INDEX = "modrinth.index.json"
MANIFEST = "manifest.json"
# A CurseForge pack's loader ("forge-47.2.0") as a .mrpack would name it.
CURSEFORGE_LOADERS = {
    "forge": "forge",
    "fabric": "fabric-loader",
    "quilt": "quilt-loader",
    "neoforge": "neoforge",
}
FOLDER_RE = re.compile(r"^[\w.-]{1,64}$")
MAX_INDEX_BYTES = 8 * 1024 * 1024
MAX_UNPACKED_BYTES = 4 * 1024 * 1024 * 1024  # all overrides, uncompressed
MAX_MEMBERS = 50_000
MAX_FILES = 2_000  # mods listed in the index
# Applied in this order, so a server-only file wins over the shared one.
CLIENT_FOLDER = "client-overrides"
OVERRIDE_FOLDERS = ("overrides", "server-overrides", CLIENT_FOLDER)
# What players get from client-overrides, kept flat in the player-only
# folder: folder -> the one file kind allowed in it.
PLAYER_KINDS = {"mods": ".jar", "resourcepacks": ".zip", "shaderpacks": ".zip"}
# The plugin server a Command Block owner's pack was made from (read only).
SERVER_NOTE = "command-block.json"
MAX_NOTE_BYTES = 64 * 1024
MAX_NOTE_PLUGINS = 200
# Folders and files in the overrides that only the game client uses.
CLIENT_ONLY = frozenset(
    {
        "resourcepacks",
        "shaderpacks",
        "screenshots",
        "saves",
        "options.txt",
        "optionsof.txt",
        "optionsshaders.txt",
        "servers.dat",
        "servers.dat_old",
        # Every other file in client-overrides: the game's own settings.
        CLIENT_FOLDER,
    }
)
# Mods are only taken from Modrinth's own CDN.
DOWNLOAD_HOSTS = frozenset({"cdn.modrinth.com"})
# A file entry may also come from CurseForge's file servers: a modpack made
# by Command Block puts in a CurseForge mod only when its author lets other
# apps download it (agent/modpackmake.py). Checked by SHA-512 all the same.
FILE_HOSTS = DOWNLOAD_HOSTS | CURSEFORGE_HOSTS
SHA512_RE = re.compile(r"^[0-9a-fA-F]{128}$")

DOWNLOAD = "download"
CLIENT = "client_only"
REFUSED = "refused"
PENDING = "pending"  # a CurseForge file not asked about yet
NEEDS_YOU = "needs_you"  # its author keeps it from other apps
OPTIONAL = "optional"  # the pack turns it off
MODRINTH_DATA = re.compile(r"^/data/([A-Za-z0-9]{1,64})/")


class ModpackError(RuntimeError):
    """The pack can't be read or imported. Written for people."""


@dataclass
class PackFile:
    path: str
    name: str
    size: int | None
    status: str
    reason: str | None = None
    server: str | None = None  # the pack's env.server: required, optional, unsupported
    client: str | None = None  # the pack's env.client, for Server / Players / Both
    sha512: str | None = field(default=None, repr=False)
    sha1: str | None = field(default=None, repr=False)
    url: str | None = field(default=None, repr=False)
    need: dict[str, Any] | None = None  # what "Needs you" shows
    # The exact file, for Modpack update's diff (agent/linkedpack.py): its
    # SHA-512 on Modrinth, "curseforge:<project>-<file>" on CurseForge.
    key: str | None = field(default=None, repr=False)
    project: str | None = field(default=None, repr=False)  # the mod's project on its site


@dataclass
class Pack:
    name: str
    version: str | None
    summary: str | None
    minecraft: str
    type_id: str
    type_name: str
    loader_version: str | None
    files: list[PackFile]
    overrides: int
    overrides_bytes: int
    skipped_overrides: list[str]
    problems: list[str]
    site: str = "Modrinth"
    folders: tuple[str, ...] = OVERRIDE_FOLDERS
    # Own jars, by where they land in the server folder.
    own_jars: list[str] = field(default_factory=list)
    # From command-block.json: plugins the pack can't download.
    plugins_to_get: list[str] = field(default_factory=list)

    @property
    def downloads(self) -> list[PackFile]:
        return [f for f in self.files if f.status == DOWNLOAD]

    def to_dict(self) -> dict[str, Any]:
        files = []
        for f in self.files:
            entry = asdict(f)
            for hidden in ("sha512", "sha1", "url", "need", "key", "project"):
                entry.pop(hidden, None)
            files.append(entry)
        return {
            "name": self.name,
            "version": self.version,
            "summary": self.summary,
            "minecraft_version": self.minecraft,
            "type": self.type_id,
            "type_name": self.type_name,
            "loader_version": self.loader_version,
            "files": files,
            "download_count": len(self.downloads),
            "download_bytes": sum(f.size or 0 for f in self.downloads),
            "client_only": [f.name for f in self.files if f.status == CLIENT],
            "refused": [
                {"name": f.name, "reason": f.reason} for f in self.files if f.status == REFUSED
            ],
            "needs_you": [f.need for f in self.files if f.need],
            "site": self.site,
            "overrides": self.overrides,
            "overrides_bytes": self.overrides_bytes,
            "skipped_overrides": self.skipped_overrides,
            "own_jars": self.own_jars,
            "plugins_to_get": self.plugins_to_get,
            "problems": self.problems,
            "can_import": not self.problems,
        }


def _check_file(entry: Any) -> PackFile:
    """One entry of the index's "files", sorted into download, client-only
    or refused (with the reason)."""
    if not isinstance(entry, dict):
        return PackFile(path="?", name="?", size=None, status=REFUSED, reason="not readable")
    path = str(entry.get("path") or "")
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    size = entry.get("fileSize")
    size = int(size) if isinstance(size, int) and size >= 0 else None
    env: dict[str, Any] = entry["env"] if isinstance(entry.get("env"), dict) else {}
    server = str(env.get("server")) if env.get("server") else None
    client = str(env.get("client")) if env.get("client") else None
    found = PackFile(
        path=path, name=name or path, size=size, status=DOWNLOAD, server=server, client=client
    )
    if server == "unsupported":
        found.status, found.reason = CLIENT, "only for the game itself, not servers"
        return found
    try:
        check_archive_member(Path(tempfile.gettempdir()) / "mcsc-pack-check", path)
        safe_filename(name)
    except PathSafetyError:
        found.status, found.reason = REFUSED, "its file name or folder isn't safe to write"
        return found
    hashes: dict[str, Any] = entry["hashes"] if isinstance(entry.get("hashes"), dict) else {}
    sha512 = str(hashes.get("sha512") or "")
    if not SHA512_RE.match(sha512):
        found.status, found.reason = REFUSED, "the pack gives no SHA-512 to check it against"
        return found
    bad = notes.BAD_FILES.get(sha512.lower())
    if bad:
        found.status, found.reason = REFUSED, f"it's on the list of known bad files ({bad['why']})"
        return found
    urls = [str(u) for u in (entry.get("downloads") or []) if isinstance(u, str)]
    sites = [
        u for u in urls if urlparse(u).scheme == "https" and urlparse(u).hostname in FILE_HOSTS
    ]
    if not sites:
        found.status, found.reason = REFUSED, "it isn't on Modrinth's or CurseForge's download site"
        return found
    found.sha512, found.url = sha512.lower(), sites[0]
    found.key = found.sha512
    project = MODRINTH_DATA.match(urlparse(found.url).path)
    found.project = project.group(1) if project else None
    return found


def _player_path(relative: str) -> str:
    """Where a client-overrides file goes: mods/x.jar, resourcepacks/x.zip
    and shaderpacks/x.zip into the player-only folder; anything else stays
    under client-overrides/, which CLIENT_ONLY skips."""
    top, _, name = relative.partition("/")
    if name and "/" not in name and PLAYER_KINDS.get(top) == Path(name).suffix.lower():
        return f"{PLAYER_FOLDER}/{name}"
    return f"{CLIENT_FOLDER}/{relative}"


def override_members(
    zf: zipfile.ZipFile, folders: tuple[str, ...] = OVERRIDE_FOLDERS
) -> list[tuple[zipfile.ZipInfo, str]]:
    """(entry, path inside the server folder) for every override file, in
    the order they are applied. command-block.json is read, never placed."""
    found = []
    for folder in folders:
        prefix = f"{folder}/"
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name.startswith(prefix) or info.is_dir():
                continue
            relative = name[len(prefix) :]
            if not relative or relative == SERVER_NOTE:
                continue
            found.append((info, _player_path(relative) if folder == CLIENT_FOLDER else relative))
    return found


def is_own_code(relative: str, software_paths: tuple[str, ...]) -> bool:
    """Whether an override file is code no site checked: a .jar anywhere,
    or a file of the server's own program (libraries/, the launch jar,
    user_jvm_args.txt), which Java would load or read its arguments from."""
    top = relative.split("/", 1)[0].lower()  # Windows doesn't mind the case
    return Path(relative).suffix.lower() == ".jar" or top in {p.lower() for p in software_paths}


def _server_note(zf: zipfile.ZipFile, names: set[str]) -> tuple[Any, list[str]] | None:
    """command-block.json: (the plugin server type, plugins to get by hand),
    or None when the pack has none. Another owner wrote it, so it is read
    strictly: anything off refuses the pack."""
    name = f"server-overrides/{SERVER_NOTE}"
    if name not in names:
        return None
    bad = ModpackError(f"The pack's {SERVER_NOTE} couldn't be read.")
    if zf.getinfo(name).file_size > MAX_NOTE_BYTES:
        raise bad
    try:
        note = json.loads(zf.read(name).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise bad from exc
    plugins = note.get("plugins", []) if isinstance(note, dict) else None
    if not isinstance(note, dict) or note.get("format") != 1 or not isinstance(plugins, list):
        raise bad
    try:
        server_type = servertypes.get(str(note.get("server_type") or "-"))
    except servertypes.UnknownServerType as exc:
        raise ModpackError(
            f"The pack's {SERVER_NOTE} names a server type this app doesn't know."
        ) from exc
    if server_type.content != "plugins":
        raise ModpackError(
            f"The pack's {SERVER_NOTE} names {server_type.name}, which isn't a plugin server."
        )
    to_get = []
    for plugin in plugins:
        if not isinstance(plugin, dict) or not isinstance(plugin.get("name"), str):
            raise bad
        # Only the name is shown, as plain text, cut short.
        shown = "".join(c for c in plugin["name"] if c.isprintable()).strip()[:100]
        if shown and plugin.get("site") != "Modrinth":
            to_get.append(shown)
    return server_type, to_get[:MAX_NOTE_PLUGINS]


@dataclass
class _Overrides:
    """What a pack's own files would do to a server's folder."""

    count: int = 0
    size: int = 0
    skipped: list[str] = field(default_factory=list)
    own: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def inspect(archive: Path) -> Pack:
    """Read a .mrpack or a CurseForge pack and say what importing it would
    do (a CurseForge pack's files are asked about later, in ``resolve``).
    Raises ModpackError when it isn't a usable modpack at all."""
    try:
        zf = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ModpackError(f"That file isn't a modpack this app can open ({exc}).") from exc
    with zf:
        if len(zf.infolist()) > MAX_MEMBERS:
            raise ModpackError("That pack holds far more files than a modpack does.")
        names = set(zf.namelist())
        curseforge = INDEX not in names and MANIFEST in names
        index: Any
        dependencies: Any
        if curseforge:
            index = _read_json(zf, MANIFEST)
            dependencies, raw_files, folders = _from_manifest(index)
        else:
            index = _modrinth_index(zf, names)
            dependencies, raw_files = index.get("dependencies"), index.get("files") or []
            folders = OVERRIDE_FOLDERS
        if not isinstance(dependencies, dict) or not dependencies.get("minecraft"):
            raise ModpackError("The pack doesn't say which Minecraft version it is for.")
        note = None if curseforge else _server_note(zf, names)
        server_type, loader, minecraft = _server_for(dependencies, note[0] if note else None)
        if not isinstance(raw_files, list) or len(raw_files) > MAX_FILES:
            raise ModpackError("The pack's file list couldn't be read.")
        files = [(_curseforge_file if curseforge else _check_file)(e) for e in raw_files]
        extra = _look_through_overrides(zf, folders, server_type.software_paths)

    version = index.get("versionId") or index.get("version")
    return Pack(
        name=str(index.get("name") or archive.stem)[:100],
        version=str(version)[:60] if version else None,
        summary=str(index.get("summary"))[:300] if index.get("summary") else None,
        minecraft=minecraft,
        type_id=server_type.id,
        type_name=server_type.name,
        loader_version=loader,
        files=files,
        overrides=extra.count,
        overrides_bytes=extra.size,
        skipped_overrides=extra.skipped[:50],
        problems=_refused_problem(files) + extra.problems,
        site="CurseForge" if curseforge else "Modrinth",
        folders=folders,
        own_jars=list(dict.fromkeys(extra.own)),
        plugins_to_get=note[1] if note else [],
    )


def _modrinth_index(zf: zipfile.ZipFile, names: set[str]) -> dict[str, Any]:
    if INDEX not in names:
        raise ModpackError(
            f"That file has no {INDEX} or {MANIFEST}, so it isn't a Modrinth or CurseForge modpack."
        )
    index = _read_json(zf, INDEX)
    if not isinstance(index, dict) or index.get("game") != "minecraft":
        raise ModpackError("That pack isn't for Minecraft.")
    if index.get("formatVersion") != 1:
        raise ModpackError("That pack uses a format this app doesn't know yet.")
    return index


def _server_for(dependencies: dict[str, Any], noted: Any | None) -> tuple[Any, str | None, str]:
    """(server type, its version, the Minecraft version) the pack needs.
    ``noted`` is the plugin server command-block.json names: the loader in
    ``dependencies`` is then the players' one."""
    from .servertypes.versions import VersionError, check_version

    server_type: Any = noted
    loader = None
    try:
        if not noted:
            server_type, loader = servertypes.for_mrpack(dependencies)
        minecraft = check_version(dependencies["minecraft"], "Minecraft version")
        if loader:
            loader = check_version(loader, f"{server_type.name} version")
    except (servertypes.UnknownServerType, VersionError) as exc:
        raise ModpackError(str(exc)) from exc
    return server_type, loader, minecraft


def _look_through_overrides(
    zf: zipfile.ZipFile, folders: tuple[str, ...], software_paths: tuple[str, ...]
) -> _Overrides:
    found = _Overrides()
    for member, relative in override_members(zf, folders):
        problem = _unsafe_place(member, relative)
        if problem:
            found.problems.append(problem)
            break
        top = relative.split("/", 1)[0]
        if top in CLIENT_ONLY:
            if top not in found.skipped:
                found.skipped.append(top)
        elif Path(relative).suffix.lower() in EXECUTABLE_EXTENSIONS:
            found.skipped.append(relative)
        else:
            if is_own_code(relative, software_paths):
                found.own.append(relative)
            found.count += 1
            found.size += member.file_size
    if found.size > MAX_UNPACKED_BYTES:
        found.problems.append("The pack's extra files add up to more than 4 GB unpacked.")
    return found


def _unsafe_place(member: zipfile.ZipInfo, relative: str) -> str | None:
    """Why an override file can't be written where the pack wants it."""
    try:
        check_archive_member(
            Path(tempfile.gettempdir()) / "mcsc-pack-check",
            relative,
            zip_member_is_symlink(member),
        )
    except PathSafetyError:
        return (
            f"The pack has a file ({member.filename}) that would be written outside "
            "the server's folder, so it can't be imported."
        )
    # Windows drops a name's trailing dots and spaces ("run.bat." is run.bat)
    # and reads "a:b" as a hidden stream, so no later check could trust such
    # a name.
    if any(part != part.rstrip(". ") or ":" in part for part in relative.split("/")):
        return (
            f"The pack has a file ({member.filename}) whose name Windows would change, "
            "so it can't be imported."
        )
    return None


def _refused_problem(files: list[PackFile]) -> list[str]:
    refused = [f for f in files if f.status == REFUSED]
    if not refused:
        return []
    return [
        f"{len(refused)} file(s) the server needs can't be downloaded safely: "
        + "; ".join(f"{f.name} ({f.reason})" for f in refused[:5])
    ]


def _read_json(zf: zipfile.ZipFile, name: str) -> Any:
    if zf.getinfo(name).file_size > MAX_INDEX_BYTES:
        raise ModpackError(f"The pack's {name} is far too big.")
    try:
        return json.loads(zf.read(name).decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ModpackError(f"The pack's {name} couldn't be read ({exc}).") from exc


def _from_manifest(manifest: Any) -> tuple[dict[str, Any], Any, tuple[str, ...]]:
    """A CurseForge manifest's versions (as a .mrpack names them), its files
    and its overrides folder."""
    if not isinstance(manifest, dict) or manifest.get("manifestType") != "minecraftModpack":
        raise ModpackError("That pack isn't a Minecraft modpack.")
    minecraft = manifest.get("minecraft")
    minecraft = minecraft if isinstance(minecraft, dict) else {}
    dependencies: dict[str, Any] = {"minecraft": minecraft.get("version")}
    loaders = [x for x in minecraft.get("modLoaders") or [] if isinstance(x, dict)]
    primary = next((x for x in loaders if x.get("primary")), loaders[0] if loaders else None)
    if primary:
        kind, _, version = str(primary.get("id") or "").partition("-")
        # An unknown loader name passes through, so for_mrpack refuses it by name.
        dependencies[CURSEFORGE_LOADERS.get(kind, kind or "an unknown loader")] = version
    folder = str(manifest.get("overrides") or "overrides")
    if not FOLDER_RE.match(folder) or folder in (".", ".."):
        raise ModpackError("The pack's overrides folder has a name that isn't safe.")
    return dependencies, manifest.get("files") or [], (folder,)


def _curseforge_file(entry: Any) -> PackFile:
    """One entry of a manifest's "files": a project and file id, asked of
    CurseForge later (resolve)."""
    project = entry.get("projectID") if isinstance(entry, dict) else None
    file_id = entry.get("fileID") if isinstance(entry, dict) else None
    if not isinstance(project, int) or not isinstance(file_id, int):
        return PackFile(path="?", name="?", size=None, status=REFUSED, reason="not readable")
    found = PackFile(
        path=f"{project}-{file_id}",
        name=f"CurseForge {project}",
        size=None,
        status=PENDING,
        key=f"curseforge:{project}-{file_id}",
        project=f"curseforge:{project}",
    )
    if entry.get("required") is False:
        found.status, found.reason = OPTIONAL, "the pack turns it off"
    return found


async def resolve(pack: Pack, client: CurseForgeClient, job: JobHandle | None = None) -> None:
    """Ask CurseForge about each of a CurseForge pack's files: where to
    download it and its sha1, or why it can't be. One call or a few per
    mod, at the relay's pace."""
    pending = [f for f in pack.files if f.status == PENDING]
    loader = LOADERS.get(pack.type_id)
    for number, item in enumerate(pending, start=1):
        if job:
            job.step(f"Asking CurseForge about mod {number} of {len(pending)}")
        project, file_id = item.path.split("-")
        try:
            found = await client.file(project, file_id, pack.minecraft, loader)
        except SourceError as exc:
            raise ModpackError(str(exc)) from exc
        version = version_of(found) if found else None
        name = (version or {}).get("file", {}).get("filename") or item.name
        item.name, item.status = name, DOWNLOAD
        try:
            safe_filename(name, {".jar", ".zip"})
        except PathSafetyError:
            item.status, item.reason = REFUSED, "its file name isn't safe to write"
            continue
        if not version or version["status"] not in GOOD_STATUS:
            item.status, item.reason = REFUSED, "CurseForge doesn't offer that file any more"
        elif version["client_only"] or not name.lower().endswith(".jar"):
            item.status, item.reason = CLIENT, "only for the game itself, not servers"
        elif not version["file"]["sha1"]:
            item.status, item.reason = REFUSED, "CurseForge gives no sha1 to check it against"
        else:
            item.path, item.size = f"mods/{name}", version["file"]["size"]
            try:
                spec = await client.spec(version)
            except Blocked as exc:
                item.status, item.reason, item.need = NEEDS_YOU, str(exc), exc.need
                continue
            except SourceError as exc:
                item.status, item.reason = REFUSED, str(exc)
                continue
            item.url, item.sha1 = spec.url, spec.sha1
    pack.problems += _refused_problem(pack.files)
