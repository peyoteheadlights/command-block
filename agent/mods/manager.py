"""The mod and plugin manager.

Mods (Fabric, Quilt, Forge, NeoForge) live in mods/; plugins (Paper,
Purpur) live in plugins/; datapacks in the world's datapacks/. Which one,
which loaders are accepted and which sites' listings fit come from the
server type's capabilities (agent/servertypes). Add-ons come from Modrinth,
Hangar, CurseForge or a GitHub release, all through the same calls
(agent/mods/sources.py), or from a file. This file lists, turns off and
removes them, installer.py adds them, updates.py updates them and goes back,
and rules.py holds what a file has to pass first. Every write is:

  * confined to the mods folder by agent.security.paths
  * limited to .jar (and .jar.disabled) files, and .zip datapacks
  * recorded in mod_history with actor, source URL and SHA-256
  * reversible - removals go to a trash folder, updates keep the old jar

Nothing here executes a downloaded file. The only program that ever reads a
mod jar is the Minecraft server itself, when the operator starts it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from .. import notes
from ..events import Event, EventBus
from ..files import file_hash
from ..security.paths import (
    PathSafetyError,
    assert_not_symlink,
    is_inside,
    safe_filename,
)
from . import checks, overlap, store
from .curseforge import CurseForgeClient, file_prints
from .dependencies import PLATFORM_IDS, DependencyResolver
from .github import GitHubReleases
from .hangar import HangarClient
from .installer import ModInstaller
from .jarinfo import (
    DISABLED_SUFFIX,
    ModInfo,
    range_satisfies,
    read_library_mods,
    read_mod_jar,
    wrong_loader_reason,
)
from .modrinth import ModrinthClient
from .rules import (
    JAR_EXT,
    LIVE,
    NEEDS_YOU,
    ModError,
    checked,
)
from .sources import LABELS, AddonSource, SourceError
from .spiget import SpigetClient
from .updates import ModUpdates

if TYPE_CHECKING:
    from ..backups import BackupManager
    from ..config import ServerConfig
    from ..database.db import ServerDb
    from ..minecraft.process import MinecraftServer
    from ..servertypes import ServerType

log = logging.getLogger("msc.mods")

T = TypeVar("T")


class ModManager:
    """One server's mods folder: what is in it, where each mod came from, and
    the only way files go in and out of it."""

    def __init__(
        self,
        config: ServerConfig,
        bus: EventBus,
        db: ServerDb,
        server: MinecraftServer,
        backups: BackupManager | None = None,
    ) -> None:
        self.config = config
        self.bus = bus
        self.db = db
        self.server = server
        self.backups = backups
        self.modrinth = ModrinthClient(config)
        self.hangar = HangarClient(config)
        self.github = GitHubReleases(config)
        self.curseforge = CurseForgeClient(config)
        self.spiget = SpigetClient(server)
        self.deps = DependencyResolver(self)
        # One copy of each jar, shared by every server (agent/mods/store.py).
        self.store = store.for_config(db, config)
        self._cache: tuple[float, list[ModInfo]] | None = None
        self._changes = 0  # goes up each time the folder changes
        self._changing = threading.Lock()
        self.installer = ModInstaller(self)
        self.updates = ModUpdates(self)

    @property
    def server_type(self) -> ServerType:
        return self.config.server_type

    @property
    def word(self) -> str:
        """ "mod" or "plugin", for messages."""
        return "plugin" if self.server_type.content == "plugins" else "mod"

    def require_content(self) -> None:
        if not self.server_type.has_content:
            raise ModError(
                f"{self.server_type.name} servers don't use mods or plugins. Change the "
                "server type in Server settings to add some."
            )

    def check_loader(self, info: ModInfo, discarded: bool = True) -> None:
        """Refuse a jar built for another loader, in plain words."""
        reason = wrong_loader_reason(info, self.server_type.accepts, self.server_type.name)
        if reason:
            raise ModError(reason + (" It wasn't installed." if discarded else ""))
        if LIVE.get() and "paper" in info.loaders:
            raise ModError(
                f"{info.name or info.filename} is a Paper plugin (it has paper-plugin.yml), "
                "which PlugManX can't load. Use Install and restart."
            )

    def site(self, name: str) -> AddonSource:
        """The add-on source called ``name``, when this server can use it."""
        if name == "hangar" and not self.server_type.hangar_platform:
            raise ModError(f"Hangar has plugins for Paper servers, not {self.server_type.name}.")
        if name == "curseforge" and not self.curseforge.loaders:
            raise ModError(
                f"CurseForge here has mods for mod loaders, not {self.server_type.name}."
            )
        if name == "spiget" and self.server_type.content != "plugins":
            raise ModError(f"SpigotMC has plugins, not mods for {self.server_type.name}.")
        sites: dict[str, AddonSource] = {
            "modrinth": self.modrinth,
            "hangar": self.hangar,
            "github": self.github,
            "curseforge": self.curseforge,
            "spiget": self.spiget,
        }
        if name not in sites:
            raise ModError("That add-on source isn't known.")
        return sites[name]

    def record_of(self, mod: ModInfo) -> dict[str, Any]:
        return self.db.get_setting(f"mod_source:{mod.mod_id}") or {}

    def origin(self, mod: ModInfo) -> tuple[str, str | None]:
        """Where ``mod`` came from and its project there. Add-ons noted
        before Hangar was added have no "source": they are Modrinth's."""
        record = self.record_of(mod)
        source = record.get("source") or "modrinth"
        if source == "modrinth":
            return source, record.get("modrinth_project") or mod.modrinth_project or mod.mod_id
        return source, record.get("project")

    def remember(
        self,
        mod_id: str,
        source: str,
        version: dict[str, Any] | None = None,
        sha256: str | None = None,
    ) -> None:
        """Note where an add-on came from, for its updates. ``sha256`` is the
        file this version was saved as, so a roll back or Undo that puts
        another file back is not taken for this version."""
        record: dict[str, Any] = {"source": source}
        if sha256:
            record["sha256"] = sha256
        if version:
            record.update(
                project=version.get("project_id"),
                version_id=version.get("version_id"),
                version=version.get("version_number"),
            )
            if source == "modrinth":
                record["modrinth_project"] = version.get("project_id")
            if version.get("client_only"):  # CurseForge: for the game, not servers
                record["client_only"] = True
            # What the site says this version doesn't work with, for the
            # "same job" rows (agent/mods/overlap.py).
            incompatible = [
                d["project_id"]
                for d in version.get("dependencies") or []
                if d.get("type") == "incompatible" and d.get("project_id")
            ]
            # Modrinth's answer is saved even when empty, so the catch-up
            # (fit.catch_up) knows this one was asked.
            if incompatible or source == "modrinth":
                record["incompatible"] = incompatible
        self.db.set_setting(f"mod_source:{mod_id}", record)

    async def match_on_hangar(self, mod: ModInfo) -> None:
        """A jar that came from nowhere the app knows, looked up on Hangar
        by its SHA-256 once, so a plugin found there gets its updates."""
        try:
            project = await self.hangar.by_hash(mod.sha256)
        except SourceError:
            return  # asked again next time
        if project:
            self.remember(mod.mod_id, "hangar", {"project_id": f"hangar:{project}"})
        else:  # still asked on Modrinth by its id, as before
            self.db.set_setting(f"mod_source:{mod.mod_id}", {"hangar_checked": True})

    async def match_on_curseforge(self, mods: list[ModInfo]) -> None:
        """Jars that came from nowhere the app knows, looked up on CurseForge
        by fingerprint, all in one call, once. A match counts only when its
        sha1 is the jar's too, so a mod is never taken for another."""
        fresh = [mod for mod in mods if not self.record_of(mod)]
        if not fresh or not self.curseforge.loaders:
            return
        prints = await asyncio.to_thread(lambda: [file_prints(mod.path) for mod in fresh])
        try:
            found = await self.curseforge.by_fingerprint([p for p, _ in prints])
        except SourceError:
            return  # asked again next time
        for mod, (print_, sha1) in zip(fresh, prints, strict=True):
            version = found.get(print_)
            if version and version["file"]["sha1"] == sha1:
                self.remember(mod.mod_id, "curseforge", version)
            else:  # still asked on Modrinth by its id, as before
                self.db.set_setting(f"mod_source:{mod.mod_id}", {"curseforge_checked": True})

    def needs_you(self) -> list[dict[str, Any]]:
        return self.db.get_setting(NEEDS_YOU) or []

    def need_you(self, need: dict[str, Any]) -> None:
        """List a mod under "Needs you" (once)."""
        rest = [n for n in self.needs_you() if n["project"] != need["project"]]
        self.db.set_setting(NEEDS_YOU, [*rest, need])

    def done_needing(self, project: str) -> bool:
        """Take ``project`` off "Needs you"; whether it was there."""
        before = self.needs_you()
        rest = [n for n in before if n["project"] != project]
        self.db.set_setting(NEEDS_YOU, rest)
        return len(rest) != len(before)

    def source_of(self, mod: ModInfo) -> str | None:
        """The source the app installed ``mod`` from, None for a jar it
        didn't add (copied into the folder by hand). Never a guess."""
        record = self.record_of(mod)
        return record.get("source") or ("modrinth" if record.get("modrinth_project") else None)

    @property
    def mods_dir(self) -> Path:
        path = self.config.mods_dir
        if not self.config.server_dir_configured:
            raise ModError(
                "The Minecraft server folder isn't set. Set server.directory in config/config.yaml."
            )
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def backup_dir(self) -> Path:
        path = self.config.mod_backup_dir
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def trash_dir(self) -> Path:
        path = self.config.mod_trash_dir
        path.mkdir(parents=True, exist_ok=True)
        return path

    def scan(self, use_cache: bool = False, max_age: float = 10.0) -> list[ModInfo]:
        if use_cache and self._cache and time.time() - self._cache[0] < max_age:
            return self._cache[1]
        if not self.server_type.has_content:
            return []
        mods: list[ModInfo] = []
        before = self._changes
        for entry in sorted(self.mods_dir.iterdir()):
            if not entry.is_file() or entry.is_symlink():
                continue
            name = entry.name
            if not (name.endswith(".jar") or name.endswith(".jar" + DISABLED_SUFFIX)):
                continue
            mods.append(read_mod_jar(entry))
        if before == self._changes:  # else a change came in while the jars were read
            self._cache = (time.time(), mods)
        return mods

    def provided(self, mods: list[ModInfo]) -> tuple[dict[str, ModInfo], bool]:
        """Every mod id the server loads, mapped to what brings it: the jars
        in ``mods`` (an enabled copy first), the mods they carry inside, and
        the mods that come with the server software (its libraries folder).

        The second value is False when a needed id wasn't found and the
        libraries folder isn't there yet (Fabric makes it on the first
        start), so whether that id is really missing can't be told.
        """
        index: dict[str, ModInfo] = {}
        for mod in sorted(mods, key=lambda m: not m.enabled):
            for carried in (mod, *mod.bundled):
                index.setdefault(carried.mod_id, carried)
        needed = {d.mod_id for m in mods if m.enabled for d in m.dependencies} - PLATFORM_IDS
        if self.server_type.content != "mods" or needed <= index.keys():
            return index, True
        libraries = self.config.server_dir / "libraries"
        if not libraries.is_dir():
            return index, False
        for carried in read_library_mods(libraries):
            index.setdefault(carried.mod_id, carried)
        return index, True

    def platform_versions(self) -> dict[str, str | None]:
        """The versions the server's console reported, by the id mods use to
        depend on them. Java and other loaders' ids aren't known."""
        return {
            "minecraft": self.server.mc_version,
            self.server_type.loader_mod_id or "": self.server.loader_version,
        }

    def list_installed(self, use_cache: bool = False) -> list[dict[str, Any]]:
        mods = self.scan(use_cache=use_cache)
        issues = self.check_all(mods)
        by_file = {i["filename"]: i for i in issues["per_mod"]}
        result = []
        for mod in mods:
            row = mod.to_dict()
            row["issues"] = by_file.get(mod.filename, {}).get("issues", [])
            row["status"] = by_file.get(mod.filename, {}).get("status", "ok")
            latest = self.db.query_one(
                "SELECT version, created_at FROM mod_versions WHERE server_id = ? AND mod_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (self.server.server_id, mod.mod_id),
            )
            row["has_history"] = bool(latest)
            source = self.source_of(mod)
            row["source"] = source
            row["source_name"] = LABELS.get(source or "")
            # Only a site that lists the file has looked at it; a file or a
            # GitHub release was checked by nobody.
            row.update(checked(source))
            update = self.db.get_setting(f"mod_update:{mod.mod_id}")
            if update and update.get("installed_version") == mod.version:
                row["update_available"] = {**update, "held_until": self.updates.held_until(update)}
            else:
                row["update_available"] = None
            result.append(row)
        return result

    def forget_scan(self) -> None:
        """The folder changed, so the next scan reads it again."""
        self._changes += 1
        self._cache = None

    def find(self, filename: str) -> ModInfo:
        name = safe_filename(filename)
        for mod in self.scan():
            if mod.filename == name:
                return mod
        raise ModError(f"{filename} isn't in the {self.server_type.content} folder.")

    def find_by_id(self, mod_id: str) -> ModInfo | None:
        for mod in self.scan():
            if mod.mod_id == mod_id:
                return mod
        return None

    def check_all(self, mods: list[ModInfo] | None = None) -> dict[str, Any]:
        """Dependency, duplicate and compatibility checks across the folder.

        Limits are stated openly: this reads declared metadata only. Two mods
        can still conflict at runtime with nothing in their metadata to say so,
        and this checker cannot see that.
        """
        mods = mods if mods is not None else self.scan()
        enabled = [m for m in mods if m.enabled]
        installed, software_known = self.provided(enabled)
        mc_version = self.server.mc_version
        loader_version = self.server.loader_version

        per_mod: list[dict[str, Any]] = []
        problems: list[dict[str, Any]] = checks.duplicate_ids(enabled)
        for mod in mods:
            issues = checks.jar_issues(mod, self.server_type)
            if not mod.enabled:
                per_mod.append(
                    {
                        "filename": mod.filename,
                        "mod_id": mod.mod_id,
                        "status": "disabled",
                        "issues": issues,
                    }
                )
                continue
            if mod.environment == "client":
                issues.append(checks.client_only_issue(mod))
            else:
                issues += checks.dependency_issues(
                    mod, installed, self.platform_versions(), software_known
                )
                issues += checks.breaks_issues(mod, installed)
            per_mod.append(
                {
                    "filename": mod.filename,
                    "mod_id": mod.mod_id,
                    "status": checks.status_of(issues),
                    "issues": issues,
                }
            )
            problems.extend(
                {**i, "mod": mod.name, "filename": mod.filename}
                for i in issues
                if i["severity"] == "error"
            )

        return {
            "per_mod": per_mod,
            "problems": problems,
            "overlaps": self.overlaps(enabled),
            "minecraft_version": mc_version,
            "fabric_loader": loader_version,
            "loader_version": loader_version,
            "loader_name": self.server_type.loader_name,
            "checked_at": time.time(),
            "claim": (
                "No problems found in what the files say"
                if not problems
                else f"{len(problems)} problem(s) found in what the files say"
            ),
            "claim_note": (
                "This only reads what each file says it needs. Nothing was run or tested, "
                "so two files can still clash in ways neither one mentions."
            ),
            "limitations": [
                "Only what each file declares is checked ("
                + ", ".join(self.server_type.metadata_files)
                + ").",
                f"{self.word.capitalize()}s can still clash with nothing declared in their files.",
                "The Minecraft and loader versions are read from the server console, so they're "
                "only known after the server has started once.",
            ],
        }

    def overlaps(self, enabled: list[ModInfo] | None = None) -> list[dict[str, Any]]:
        """The same mod twice and add-ons that do the same job, each with
        which one to keep when the facts say (agent/mods/overlap.py)."""
        if enabled is None:
            enabled = [m for m in self.scan(use_cache=True) if m.enabled]
        return overlap.find(
            enabled,
            self.origin,
            self.record_of,
            notes.same_job(self.server_type.id),
            self.server.mc_version or (self.server.pending_version or {}).get("minecraft_version"),
        )

    def compatibility_verdict(
        self, modrinth_version: dict | None, mod: ModInfo | None = None
    ) -> dict[str, Any]:
        """How confident we are that a mod will work here.

        Four verdicts, and none of them is "it works":

          verified_metadata  the file's own information declares this
                             Minecraft version, and Modrinth agrees
          likely             Modrinth lists this Minecraft version, but the
                             file's own information could not confirm it
          unknown            the server's Minecraft version has not been
                             observed yet, so nothing can be compared
          incompatible       a declared requirement is not met

        Listing on Modrinth is a publisher's claim, not a test result, so it
        never produces better than "likely" on its own.
        """
        mc_version = self.server.mc_version
        if not mc_version:
            return {
                "verdict": "unknown",
                "detail": (
                    "The server's Minecraft version hasn't been seen yet. It's read from "
                    "the console the first time the server starts, so this can't be checked yet."
                ),
            }
        declared = None
        mc_range = mod.minecraft_range if mod else None
        if mc_range:
            syntax = next(
                (d.syntax for d in (mod.dependencies if mod else []) if d.mod_id == "minecraft"),
                "fabric",
            )
            declared = range_satisfies(mc_version, mc_range, syntax)
        listed = None
        if modrinth_version:
            listed = mc_version in (modrinth_version.get("game_versions") or [])
        if declared is False:
            return {
                "verdict": "incompatible",
                "detail": f"This {self.word} says it needs Minecraft {mc_range}, "
                f"but this server runs {mc_version}.",
            }
        if declared is True and listed is not False:
            return {
                "verdict": "verified_metadata",
                "detail": f"This {self.word} says it works with {mc_range}, which "
                f"includes {mc_version}. That's what the file says, not a test.",
            }
        if listed:
            return {
                "verdict": "likely",
                "detail": f"Modrinth lists this build for Minecraft {mc_version}, but the "
                f"file's own information doesn't confirm it. That's what the "
                f"author says, not a test.",
            }
        return {
            "verdict": "unknown",
            "detail": "Neither the file's own information nor Modrinth confirms this "
            "Minecraft version.",
        }

    def record(
        self,
        action: str,
        user: str,
        mod: ModInfo | None = None,
        *,
        mod_id: str | None = None,
        mod_name: str | None = None,
        old_version: str | None = None,
        new_version: str | None = None,
        source: str | None = None,
        sha256: str | None = None,
        result: str = "ok",
        detail: str | None = None,
    ) -> int:
        return self.db.insert(
            "mod_history",
            {
                "server_id": self.server.server_id,
                "ts": time.time(),
                "user": user,
                "action": action,
                "mod_id": mod_id or (mod.mod_id if mod else None),
                "mod_name": mod_name or (mod.name if mod else None),
                "old_version": old_version,
                "new_version": new_version or (mod.version if mod else None),
                "source": source,
                "sha256": sha256 or (mod.sha256 if mod else None),
                "result": result,
                "detail": detail,
            },
        )

    def history(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.db.query(
            "SELECT * FROM mod_history WHERE server_id = ? ORDER BY ts DESC LIMIT ?",
            (self.server.server_id, limit),
        )

    def archive(self, path: Path, mod: ModInfo, source: str | None = None) -> Path:
        """Copy a jar into mod-backups/<mod_id>/<timestamp>-<filename>."""
        folder = self.backup_dir / (mod.mod_id or "unknown")
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base_name = path.name.replace(DISABLED_SUFFIX, "")
        target = folder / f"{stamp}-{base_name}"
        # Two archives can land in the same second (pre-update then post-update,
        # or archive-then-rollback). Never let the second one overwrite the
        # first: an archive that silently changed content would defeat the
        # SHA-256 check that rollback relies on.
        counter = 1
        while target.exists():
            target = folder / f"{stamp}-{counter}-{base_name}"
            counter += 1
        self.store.place(path, target)
        self.db.insert(
            "mod_versions",
            {
                "server_id": self.server.server_id,
                "mod_id": mod.mod_id,
                "version": mod.version,
                "filename": base_name,
                "archive_path": str(target),
                "sha256": mod.sha256 or file_hash(target),
                "source": source,
                "created_at": time.time(),
            },
        )
        return target

    @staticmethod
    @contextmanager
    def letting_go(path: Path) -> Iterator[None]:
        """Windows won't remove or rename a file another program has open,
        and a linked file is open on every server that runs with it."""
        try:
            yield
        except PermissionError as exc:
            try:
                shared = path.stat().st_nlink > 1
            except OSError:
                shared = False
            if not shared:
                raise
            raise ModError(
                f"Couldn't change {path.name}. It's one file shared with another server, "
                "and a running server keeps its files locked. If one of those servers "
                "is running, stop it and try again."
            ) from exc

    def place_jar(self, source: Path, target: Path) -> None:
        """Put a checked jar into the server's folder through the store,
        and remember whether it could be linked (the Mods page says so when
        this server's files are stored separately)."""
        linked = self.store.place(source, target)
        self.db.set_setting("mods_stored_separately", not linked)

    async def download(self, site: AddonSource, version: dict[str, Any]) -> tuple[bytes, str, str]:
        """The site's file, from the store when it's already there (no
        download, same checks after), else downloaded and checked."""
        file = version.get("file") or {}
        name = file.get("filename")
        kept = name and self.store.find(
            sha256=file.get("sha256"), sha1=file.get("sha1"), sha512=file.get("sha512")
        )
        if not name or not kept:
            return await site.download(version)
        safe_filename(name, JAR_EXT)
        data = await asyncio.to_thread(kept.read_bytes)
        return data, name, hashlib.sha256(data).hexdigest()

    def require_server_offline(self, action: str) -> None:
        if self.server.state.value == "RESTART_PENDING":
            # The countdown could restart the server while a jar is half-written.
            raise ModError(f"An automatic restart is counting down. Cancel it before you {action}.")
        if LIVE.get() and self.server.state.value == "ONLINE":
            return  # agent/mods/live.py unloads and loads the plugins itself
        if self.server.running:
            raise ModError(
                f"The server is {self.server.state.value.lower()}. Stop it before you {action}: "
                f"it keeps {self.word} files open while it runs, and changing them mid-game "
                "can damage the world."
            )

    async def emit(self, type_: str, message: str, level: str = "info", **data: Any) -> None:
        await self.bus.publish(Event(type=type_, message=message, level=level, data=data))

    def removal_impact(self, filename: str) -> dict[str, Any]:
        """What breaks if this mod goes away."""
        mod = self.find(filename)
        dependents = []
        for other in self.scan():
            if other.filename == mod.filename or not other.enabled:
                continue
            for dep in other.dependencies:
                if dep.mod_id == mod.mod_id and dep.kind == "depends":
                    dependents.append(
                        {
                            "name": other.name,
                            "mod_id": other.mod_id,
                            "filename": other.filename,
                            "requires": dep.version_range,
                        }
                    )
        return {
            "mod": mod.to_dict(),
            "dependents": dependents,
            "warning": (
                f"{len(dependents)} other {self.word}(s) say they need {mod.mod_id}. "
                "Removing it may stop the server from starting."
            )
            if dependents
            else None,
        }

    async def change(self, work: Callable[..., T], *args: Any) -> T:
        """Run a change to this server's add-ons in a worker thread. One at a
        time, so two of them never take the same file name. ``work`` checks
        that the server is stopped itself: it may have started meanwhile."""

        def alone() -> T:
            with self._changing:
                try:
                    return work(*args)
                finally:
                    self.forget_scan()

        return await asyncio.to_thread(alone)

    async def remove(self, filename: str, user: str, backup: bool = True) -> dict[str, Any]:
        mod, archived, trash = await self.change(self._to_trash, filename, user, backup)
        await self.emit(
            "mod_removed", f"Removed {mod.name} {mod.version}", level="warn", mod=mod.to_dict()
        )
        return {"removed": mod.to_dict(), "archived": archived, "trash": str(trash)}

    def _to_trash(self, filename: str, user: str, backup: bool) -> tuple[ModInfo, str | None, Path]:
        self.require_server_offline(f"remove a {self.word}")
        mod = self.find(filename)
        path = Path(mod.path)
        assert_not_symlink(path)
        if not is_inside(self.mods_dir, path):
            raise PathSafetyError(f"That file isn't inside the {self.server_type.content} folder.")
        archived = None
        if backup:
            archived = str(self.archive(path, mod, source="removed"))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        trash_target = self.trash_dir / f"{stamp}-{path.name}"
        with self.letting_go(path):
            shutil.move(str(path), str(trash_target))
        self.record(
            "remove",
            user,
            mod,
            old_version=mod.version,
            source="local",
            detail=f"Moved to {trash_target.name}",
        )
        return mod, archived, trash_target

    async def set_enabled(self, filename: str, enabled: bool, user: str) -> dict[str, Any]:
        mod, changed = await self.change(self._switch, filename, enabled, user)
        if changed:
            word = "Enabled" if enabled else "Disabled"
            await self.emit(f"mod_{word.lower()}", f"{word} {mod.name}", mod=mod.to_dict())
        return {"mod": mod.to_dict(), "changed": changed}

    def _switch(self, filename: str, enabled: bool, user: str) -> tuple[ModInfo, bool]:
        self.require_server_offline(f"turn a {self.word} on or off")
        mod = self.find(filename)
        path = Path(mod.path)
        assert_not_symlink(path)
        if enabled == mod.enabled:
            return mod, False
        if enabled:
            new_name = path.name[: -len(DISABLED_SUFFIX)]
        else:
            new_name = path.name + DISABLED_SUFFIX
        target = self.mods_dir / new_name
        if not is_inside(self.mods_dir, target):
            raise PathSafetyError(
                f"Refusing to write outside the {self.server_type.content} folder."
            )
        if target.exists():
            raise ModError(f"{new_name} is already in the {self.server_type.content} folder.")
        with self.letting_go(path):
            path.rename(target)
        updated = read_mod_jar(target)
        action = "enable" if enabled else "disable"
        self.record(action, user, updated, detail=f"{path.name} -> {new_name}")
        return updated, True

    async def close(self) -> None:
        await self.modrinth.close()
