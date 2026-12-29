"""Importing a modpack, as a new server or into one: a Modrinth pack
(.mrpack) or a CurseForge pack (a .zip with ``manifest.json``).

Each file a CurseForge pack lists is asked of CurseForge when the pack is
read, kept in memory only until it is imported, and downloaded from
CurseForge's file servers checked by sha1. A mod its author keeps from other
apps doesn't stop the import: it is listed under "Needs you" on the server's
Mods page. A mod CurseForge tags for the game only is left out and listed for
the players.

Before anything is downloaded or changed, agent/modpackread.py reads the pack
and says what it holds: the Minecraft version, the loader version and the full
mod list, with what will be skipped and why. Then:

  * each mod is downloaded through the safe downloader, from Modrinth's CDN
    only (CurseForge's for its packs), and checked against the SHA-512 the
    pack lists (the sha1 CurseForge lists). A file the pack
    gives no SHA-512 for, or that isn't on Modrinth's CDN, is refused; a
    pack with any such file the server needs can't be imported
  * client-only files (``env.server`` is "unsupported", and client folders
    like resourcepacks/ in the overrides) are skipped, and the list of them
    is shown
  * the overrides are extracted with the same zip-slip check backup restore
    uses (check_archive_member): a pack with a path that would land outside
    the server folder, or a link, is refused as a whole
  * own jars (any .jar in the overrides, or a file of the server's own
    program, like libraries/) are code no site checked. They are listed as
    "not checked by a site", and the import only takes them when the person
    said yes to that list (``own_jars``) and holds "Add own .jar"
  * the server type and version are set up with the server type installer: a new
    server through create_server, an existing one through change_version
    when it isn't already on the pack's versions
  * importing into an existing server runs through the safe-change routine:
    the server is stopped, backed up and verified first, the add-ons it
    had are moved aside (kept, never deleted), and a failed import is put
    back from that backup
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import shutil
import time
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from . import downloads, linkedpack, notes, servertypes
from .downloads import DownloadError, FileSpec
from .events import Event
from .modpackread import (
    CLIENT,
    CLIENT_ONLY,
    DOWNLOAD_HOSTS,
    PENDING,
    ModpackError,
    Pack,
    inspect,
    override_members,
    resolve,
)
from .mods.curseforge import Blocked, CurseForgeClient
from .mods.sources import SourceError
from .security import antivirus
from .security.paths import (
    EXECUTABLE_EXTENSIONS,
    PathSafetyError,
    check_archive_member,
    is_inside,
    zip_member_is_symlink,
)

if TYPE_CHECKING:
    from .core import AgentCore, ServerContext
    from .jobs import JobHandle

log = logging.getLogger("msc.modpack")

UPLOAD_FOLDER = "modpack-uploads"
MAX_PACK_BYTES = 1024 * 1024 * 1024  # the .mrpack itself
UPLOAD_KEEP_SECONDS = 24 * 3600
OWN_JARS_NEEDED = (
    'This modpack has own jars not checked by a site. Importing them needs the "Add own '
    '.jar" permission. Ask the owner.'
)
OWN_JARS_ASK = (
    "This modpack has own jars not checked by a site ({names}). Import it only if you "
    "trust whoever made it, and say yes to that list."
)
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
# A CurseForge pack, read and asked about, until it is imported. In memory
# only: CurseForge's answers are never saved.
READ: dict[str, Pack] = {}
# Where a pack picked on a site came from (site, project, version), by
# upload token, so the server it goes into is linked to it.
ORIGIN: dict[str, dict[str, Any]] = {}


async def read(core: AgentCore, token: str, archive: Path) -> Pack:
    """The pack behind ``token``: read, and for a CurseForge pack its files
    asked about once and kept in memory until it's imported or forgotten."""
    if token in READ:
        return READ[token]
    pack = await asyncio.to_thread(inspect, archive)
    if any(f.status == PENDING for f in pack.files) and not pack.problems:
        await resolve(pack, CurseForgeClient(core.config))
    if pack.site == "CurseForge":
        READ[token] = pack
    return pack


# ----------------------------------------------------------------------
# uploads
# ----------------------------------------------------------------------
def upload_folder(core: AgentCore) -> Path:
    folder = core.config.data_dir / UPLOAD_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def upload_path(core: AgentCore, token: str) -> Path:
    if not TOKEN_RE.match(token or ""):
        raise ModpackError("That upload isn't known. Choose the pack again.")
    path = upload_folder(core) / f"{token}.mrpack"
    if not path.is_file():
        raise ModpackError("That upload isn't there any more. Choose the pack again.")
    return path


def new_upload(core: AgentCore) -> tuple[str, Path]:
    """A fresh token and the file the upload is written to. Old uploads
    nobody imported are cleared out first."""
    folder = upload_folder(core)
    now = time.time()
    for old in folder.glob("*.mrpack*"):
        try:
            if now - old.stat().st_mtime > UPLOAD_KEEP_SECONDS:
                old.unlink()
        except OSError:
            pass
    token = secrets.token_hex(16)
    return token, folder / f"{token}.mrpack"


def forget(core: AgentCore, token: str) -> None:
    READ.pop(token, None)
    ORIGIN.pop(token, None)
    if TOKEN_RE.match(token or ""):
        (upload_folder(core) / f"{token}.mrpack").unlink(missing_ok=True)


# ----------------------------------------------------------------------
# putting a pack's files in place
# ----------------------------------------------------------------------
async def _download_all(
    pack: Pack, folder: Path, job: JobHandle | None, mods: Any = None
) -> list[dict[str, Any]]:
    """Each file the pack lists, checked. A .jar already in the shared
    store (agent/mods/store.py) isn't downloaded again; every jar ends up
    linked from the store."""
    wanted = pack.downloads
    total = sum(f.size or 0 for f in wanted)
    if job:
        job.step(
            f"Downloading {len(wanted)} file(s) from {pack.site}",
            total=total if total else None,
            unit="bytes",
        )
    fetched = []
    for item in wanted:
        assert item.url and (item.sha512 or item.sha1)
        target = check_archive_member(folder, item.path)
        kept = None
        jar = target.suffix.lower() == ".jar"
        if mods is not None and jar:
            kept = await asyncio.to_thread(mods.store.find, sha1=item.sha1, sha512=item.sha512)
        if kept:
            bad = notes.known_bad(await asyncio.to_thread(kept.read_bytes))
            if bad:
                raise ModpackError(f"{item.name} is on the list of known bad files ({bad['why']}).")
            target.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(mods.place_jar, kept, target)
            size = target.stat().st_size
            fetched.append(
                {
                    "path": item.path,
                    "file": target.name,
                    "size": size,
                    "source": "store",
                    "verified": True,
                    "checked_with": "sha256",
                }
            )
            if job and item.size:
                job.advance(item.size)
            continue
        spec = FileSpec(
            url=downloads.check_url(item.url),
            name=item.name,
            sha512=item.sha512,
            sha1=item.sha1,
            size=item.size,
            allow_unverified=False,
        )
        try:
            got = await downloads.download(spec, target.parent)
        except DownloadError as exc:
            raise ModpackError(f"{item.name}: {exc}") from exc
        # A CurseForge pack lists no SHA-512, so the known bad list is asked now.
        bad = notes.known_bad(await asyncio.to_thread(got.path.read_bytes)) if item.sha1 else None
        if bad:
            got.path.unlink(missing_ok=True)
            raise ModpackError(f"{item.name} is on the list of known bad files ({bad['why']}).")
        if mods is not None and jar:
            await asyncio.to_thread(mods.place_jar, got.path, got.path)
        fetched.append({"path": item.path, **got.to_dict()})
        if job and item.size:
            job.advance(item.size)
    return fetched


def _extract_overrides(
    pack: Pack,
    archive: Path,
    folder: Path,
    advance: Callable[[int], None] | None = None,
    mods: Any = None,
    skip: frozenset[str] = frozenset(),
) -> list[str]:
    written: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        for member, relative in override_members(zf, pack.folders):
            top = relative.split("/", 1)[0]
            if top in CLIENT_ONLY or Path(relative).suffix.lower() in EXECUTABLE_EXTENSIONS:
                continue
            if relative in skip:
                continue
            target = check_archive_member(folder, relative, zip_member_is_symlink(member))
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f".{target.name}.part")
            try:
                with zf.open(member) as source, open(temp, "wb") as out:
                    shutil.copyfileobj(source, out, 1024 * 1024)
                jar = target.suffix.lower() == ".jar"
                if jar:
                    found = antivirus.scan_file(temp, target.name)
                    if found:
                        raise ModpackError(antivirus.refusal(found, relative))
                if mods is not None and jar:
                    mods.place_jar(temp, target)  # a jar the pack carries itself is shared too
                else:
                    temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
            written.append(relative)
            if advance:
                advance(1)
    return written


async def put_in_place(
    pack: Pack,
    archive: Path,
    folder: Path,
    job: JobHandle | None,
    mods: Any = None,
    skip: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Download the pack's mods and extract its overrides into ``folder``
    (all but ``skip``). With ``mods`` (the server's ModManager) jars go
    through the shared store."""
    fetched = await _download_all(pack, folder, job, mods)
    if job:
        job.step("Copying the pack's other files", total=pack.overrides, unit="files")
    written = await asyncio.to_thread(
        _extract_overrides, pack, archive, folder, job.advance if job else None, mods, skip
    )
    return {"downloaded": fetched, "overrides": written}


def check_in_place(pack: Pack, folder: Path, result: dict[str, Any]) -> tuple[bool, str]:
    for item in pack.downloads:
        path = folder / item.path
        if not path.is_file():
            return False, f"{item.name} isn't there after the import"
        if item.size is not None and path.stat().st_size != item.size:
            return False, f"{item.name} isn't the size the pack lists"
    for relative in result["overrides"]:
        if not (folder / relative).is_file():
            return False, f"{relative} isn't there after the import"
    against = "CurseForge's sha1" if pack.site == "CurseForge" else "the pack's SHA-512"
    return True, (
        f"{len(pack.downloads)} mod file(s) checked against {against} and "
        f"{len(result['overrides'])} other file(s) in place"
    )


# ----------------------------------------------------------------------
# the two ways in
# ----------------------------------------------------------------------
async def import_new(
    core: AgentCore,
    token: str,
    *,
    name: str,
    directory: str,
    memory_mb: int | None = None,
    color: str | None = None,
    eula_accepted: bool = False,
    user: str = "system",
    own_jars: bool = False,
) -> dict[str, Any]:
    """Create a new server set up the way the pack says, with its files.
    ``own_jars``: the person said yes to the pack's own jars."""
    from .servertypes.create import create_server

    archive = upload_path(core, token)
    pack = await read(core, token, archive)
    check_can_import(pack, pack.own_jars, own_jars)

    async def after_install(ctx: ServerContext, folder: Path, job: JobHandle | None) -> dict:
        result = await put_in_place(pack, archive, folder, job, ctx.mods)
        ok, detail = check_in_place(pack, folder, result)
        if not ok:
            raise ModpackError(f"The import couldn't be checked: {detail}")
        return {"modpack": _summary(pack, result, detail)}

    result = await create_server(
        core,
        name=name,
        directory=directory,
        type_id=pack.type_id,
        minecraft=pack.minecraft,
        loader=pack.loader_version,
        memory_mb=memory_mb,
        color=color,
        eula_accepted=eula_accepted,
        user=user,
        after_install=after_install,
        title=f"Creating {name.strip()} from the {pack.name} modpack",
    )
    ctx = core.get_server(result["server_id"])
    await linkedpack.remember(ctx, pack, token, archive)
    forget(core, token)
    list_needs(ctx, pack)
    await ctx.bus.publish(_event(pack, ctx.name, result.get("modpack") or {}))
    return result


def check_can_import(pack: Pack, own: list[str], said_yes: bool) -> None:
    """Refuse a pack with problems, or with own jars (``own``) nobody said
    yes to. Whether the account may add own jars is the route's check."""
    if pack.problems:
        raise ModpackError(pack.problems[0])
    if own and not said_yes:
        raise ModpackError(OWN_JARS_ASK.format(names=", ".join(own[:5])))


def matches(ctx: ServerContext, pack: Pack) -> bool:
    """Whether the server already runs the pack's type and versions, going
    only by what its console reported (or the version just installed and
    still pending). Unknown never counts as matching."""
    if ctx.config.server.type != pack.type_id:
        return False
    pending = ctx.server.pending_version or {}
    minecraft = ctx.server.mc_version or pending.get("minecraft_version")
    if minecraft != pack.minecraft:
        return False
    if not pack.loader_version:
        return True
    loader = ctx.server.loader_version or pending.get("loader_version")
    if not loader:
        return False
    # Forge's console prints only the build; the app records "<mc>-<build>".
    return loader == pack.loader_version or pack.loader_version.endswith(f"-{loader}")


def plan_into(ctx: ServerContext, pack: Pack) -> dict[str, Any]:
    """What importing into this server will do, for the confirmation."""
    return {
        "version_change": not matches(ctx, pack),
        "current_type": ctx.config.server.type,
        "current_minecraft": ctx.server.mc_version,
        "content_folder": ctx.config.server_type.content_folder
        or servertypes.get(pack.type_id).content_folder,
        "running": ctx.server.running,
    }


async def import_into(
    ctx: ServerContext, token: str, user: str = "system", own_jars: bool = False
) -> dict[str, Any]:
    """Import a pack into an existing server. Sets the server up on the
    pack's type and versions first when it isn't on them already.
    ``own_jars``: the person said yes to the pack's own jars."""
    from .safechange import SafeChange, before, safe_change_job
    from .servertypes.install import change_version

    archive = upload_path(ctx.core, token)
    pack = await read(ctx.core, token, archive)
    check_can_import(pack, pack.own_jars, own_jars)
    version_result = None
    if not matches(ctx, pack):
        version_result = await change_version(
            ctx, pack.type_id, pack.minecraft, pack.loader_version, user=user
        )
    folder = ctx.config.server_dir
    title = f"Importing the {pack.name} modpack into {ctx.name}"

    targets = await asyncio.to_thread(_pack_targets, pack, archive)

    async def change(job: JobHandle | None) -> dict[str, Any]:
        # Files the pack adds that weren't there before. The safety backup
        # puts back what was there; these are taken away again if the
        # import fails, so nothing of a half-done import is left loaded.
        new_files = [rel for rel in targets if not (folder / rel).exists()]
        try:
            moved = await asyncio.to_thread(_move_content_aside, ctx)
            result = await put_in_place(pack, archive, folder, job, ctx.mods)
            ok, detail = await asyncio.to_thread(check_in_place, pack, folder, result)
            if not ok:
                raise ModpackError(f"The import couldn't be checked: {detail}")
        except BaseException:
            await asyncio.to_thread(remove_new_files, folder, new_files)
            raise
        return {**result, "moved_aside": moved, "detail": detail}

    plan = SafeChange(
        title=title,
        change=change,
        check=None,  # the change checks itself, so it can tidy up first
        stop_server=True,
        take_backup=True,
        backup_name="pre-modpack",
        backup_note=before(title),
        # The usual backup list plus every top-level folder or file the
        # pack writes to (kubejs/, defaultconfigs/, scripts/ and the like),
        # so the undo covers everything the import changes.
        backup_includes=_backup_list(ctx, targets),
    )

    job, outcome = await safe_change_job(ctx, "modpack", plan, user, title=title)
    await linkedpack.remember(ctx, pack, token, archive)
    forget(ctx.core, token)
    list_needs(ctx, pack)
    summary = _summary(pack, outcome, outcome["detail"])
    ctx.core.db.audit(
        "modpack_import",
        user=user,
        target=ctx.server_id,
        detail=f"{pack.name} {pack.version or ''}".strip(),
        server_id=ctx.server_id,
    )
    await ctx.bus.publish(_event(pack, ctx.name, summary))
    return {
        "job_id": job.id,
        "modpack": summary,
        "moved_aside": outcome["moved_aside"],
        "version_change": version_result is not None,
        "undo": outcome.get("undo"),
    }


def _pack_targets(pack: Pack, archive: Path) -> list[str]:
    """Every path inside the server folder the import writes: the mods it
    downloads and the override files it extracts."""
    targets = [f.path.replace("\\", "/") for f in pack.downloads]
    with zipfile.ZipFile(archive) as zf:
        for _member, relative in override_members(zf, pack.folders):
            top = relative.split("/", 1)[0]
            if top in CLIENT_ONLY or Path(relative).suffix.lower() in EXECUTABLE_EXTENSIONS:
                continue
            targets.append(relative)
    return list(dict.fromkeys(targets))


def _backup_list(ctx: ServerContext, targets: list[str]) -> list[str]:
    includes = list(ctx.config.backups.include)
    for extra in ctx.config.server_type.backup_extra:
        if extra not in includes:
            includes.append(extra)
    for relative in targets:
        top = relative.split("/", 1)[0]
        if top and top not in includes:
            includes.append(top)
    return includes


def remove_new_files(folder: Path, relatives: list[str]) -> None:
    """Take away files a failed import added, and folders it left empty."""
    for relative in relatives:
        try:
            path = check_archive_member(folder, relative)
        except PathSafetyError:
            continue
        if path.is_file() and not path.is_symlink():
            path.unlink(missing_ok=True)
        parent = path.parent
        while parent != folder and is_inside(folder, parent):
            try:
                parent.rmdir()  # only when empty
            except OSError:
                break
            parent = parent.parent


def _move_content_aside(ctx: ServerContext) -> dict[str, Any]:
    """Move the add-ons the server had into the trash folder (kept, never
    deleted), so only the pack's own are loaded."""
    source = ctx.config.mods_dir
    if not source.is_dir():
        return {"moved": [], "folder": None}
    trash = ctx.config.mod_trash_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-before-modpack"
    moved = []
    for entry in sorted(source.iterdir()):
        if not entry.is_file() or entry.is_symlink() or ".jar" not in entry.name:
            continue
        trash.mkdir(parents=True, exist_ok=True)
        shutil.move(str(entry), str(trash / entry.name))
        moved.append(entry.name)
    return {"moved": moved, "folder": str(trash) if moved else None}


def _summary(pack: Pack, result: dict[str, Any], detail: str) -> dict[str, Any]:
    return {
        "name": pack.name,
        "version": pack.version,
        "minecraft_version": pack.minecraft,
        "type": pack.type_id,
        "loader_version": pack.loader_version,
        "downloaded": len(result.get("downloaded") or []),
        "overrides": len(result.get("overrides") or []),
        "client_only": [f.name for f in pack.files if f.status == CLIENT],
        "needs_you": [f.need["name"] for f in pack.files if f.need],
        "check": detail,
    }


def list_needs(ctx: ServerContext, pack: Pack) -> None:
    """The pack's mods whose authors keep them from other apps, under the
    server's "Needs you", to be dropped in by hand."""
    for item in pack.files:
        if item.need:
            ctx.mods.need_you(item.need)


async def from_curseforge(
    core: AgentCore, project: str, version_id: str | None = None
) -> tuple[str, Pack]:
    """Download a CurseForge modpack's newest release (or ``version_id``,
    sha1 checked) as an upload, then read it like one."""
    from .mods.curseforge import MODPACKS

    client = CurseForgeClient(core.config)
    version: dict[str, Any] | None
    try:
        if version_id:
            version = await client.version(version_id)
            if version["project_id"] != project:
                raise ModpackError("That file isn't part of this modpack.")
        else:
            version = await client.latest_for(project, None, kind=MODPACKS)
        if not version:
            raise ModpackError("CurseForge has no file of that modpack to download.")
        token, path = new_upload(core)
        spec = await client.spec(version, ext=".zip", name=path.name)
    except Blocked as exc:
        raise ModpackError(str(exc)) from exc
    except SourceError as exc:
        raise ModpackError(str(exc)) from exc
    try:
        await downloads.download(replace(spec, max_bytes=MAX_PACK_BYTES), path.parent)
        ORIGIN[token] = linkedpack.origin("curseforge", version)
        return token, await read(core, token, path)
    except BaseException as exc:
        forget(core, token)
        if isinstance(exc, DownloadError):
            raise ModpackError(str(exc)) from exc
        raise


async def from_modrinth(
    core: AgentCore, project: str, version_id: str | None = None
) -> tuple[str, Pack]:
    """Download a Modrinth modpack's newest release (or ``version_id``;
    sha512 checked, from Modrinth's CDN only) as an upload, then read it
    like one."""
    from .mods.modrinth import ModrinthClient

    client = ModrinthClient(core.config)
    version: dict[str, Any] | None
    try:
        if version_id:
            version = await client.version(version_id)
            if version.get("project_id") != project:
                raise ModpackError("That file isn't part of this modpack.")
        else:
            version = await client.latest_for(project, None, loaders=())
    except SourceError as exc:
        raise ModpackError(str(exc)) from exc
    finally:
        await client.close()
    version = version or {}
    file = version.get("file") or {}
    if not file.get("url") or not str(file.get("filename") or "").endswith(".mrpack"):
        raise ModpackError("Modrinth has no modpack file of that project to download.")
    if urlparse(file["url"]).hostname not in DOWNLOAD_HOSTS or not file.get("sha512"):
        raise ModpackError("That modpack file can't be checked, so it wasn't downloaded.")
    token, path = new_upload(core)
    spec = FileSpec(
        url=file["url"],
        name=path.name,
        sha512=file["sha512"],
        size=file.get("size"),
        allow_unverified=False,
        max_bytes=MAX_PACK_BYTES,
    )
    try:
        await downloads.download(spec, path.parent)
        ORIGIN[token] = linkedpack.origin("modrinth", version)
        return token, await read(core, token, path)
    except BaseException as exc:
        forget(core, token)
        if isinstance(exc, DownloadError):
            raise ModpackError(str(exc)) from exc
        raise


def _event(pack: Pack, server_name: str, summary: dict[str, Any]) -> Event:
    return Event(
        type="modpack_imported",
        level="success",
        message=(
            f"Imported the {pack.name} modpack into {server_name}: "
            f"{summary.get('downloaded', 0)} mod file(s), checked"
        ),
        data=summary,
    )
