"""Newer versions of the mods on a server, and going back to an older one."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import savedlists
from ..files import file_hash
from ..security.paths import (
    PathSafetyError,
    is_inside,
    safe_join,
)
from .jarinfo import (
    DISABLED_SUFFIX,
    ModInfo,
    read_mod_jar,
)
from .rules import (
    JAR_EXT,
    ModError,
    published_at,
    refuse_known_bad,
)
from .sources import LABELS, SourceError

if TYPE_CHECKING:
    from .manager import ModManager


NO_UPDATES = "Added from a file, so there's no list to check it against for updates."
BLOCKED_UPDATE = "{version} is out, but its author doesn't let other apps download it."
# How many mods Update all asks Modrinth about at the same time.
PLAN_CHECKS_AT_ONCE = 6


class ModUpdates:
    """Checks one server's mods for updates, installs them and rolls them back."""

    def __init__(self, mods: ModManager) -> None:
        self.mods = mods

    def versions_for(self, mod_id: str) -> list[dict[str, Any]]:
        rows = self.mods.db.query(
            "SELECT * FROM mod_versions WHERE server_id = ? AND mod_id = ? ORDER BY created_at DESC",
            (self.mods.server.server_id, mod_id),
        )
        current = self.mods.find_by_id(mod_id)
        for row in rows:
            row["is_current"] = bool(current and current.version == row["version"])
            row["exists"] = Path(row["archive_path"]).is_file()
        return rows

    def target_version(self) -> str | None:
        """The Minecraft version add-on updates are for: the one the console
        reported or, right after a version change, the one being set up (so
        the updates offered fit the new version, not the old one)."""
        pending = self.mods.server.pending_version or {}
        return pending.get("minecraft_version") or self.mods.server.mc_version

    async def check_updates(
        self, minecraft_version: str | None = None, background: bool = False
    ) -> list[dict[str, Any]]:
        """Ask the site each mod or plugin came from (turned-off ones too,
        so their updates are offered; they stay off) and save what it says
        for the Mods list. Returns the updates found. The ``background``
        check every few hours leaves CurseForge out: our relay is asked
        only when someone presses Check or opens Update all."""
        found, _ = await self._check(minecraft_version or self.target_version(), not background)
        return [entry for _, entry in found]

    async def _check(
        self, mc_version: str | None, relay: bool = True
    ) -> tuple[list[tuple[ModInfo, dict[str, Any]]], list[tuple[ModInfo, str]]]:
        """Each mod with a newer version and its saved update, and each mod
        its site couldn't be asked about with the reason. Several are asked
        at once."""
        mods = await asyncio.to_thread(self.mods.scan)
        if relay:
            await self.mods.match_on_curseforge(mods)
        asking = asyncio.Semaphore(PLAN_CHECKS_AT_ONCE)

        async def ask(
            mod: ModInfo,
        ) -> tuple[str, dict[str, Any] | None | Exception, str | None]:
            async with asking:
                if not self.mods.record_of(mod) and self.mods.server_type.hangar_platform:
                    await self.mods.match_on_hangar(mod)
                source, project = self.mods.origin(mod)
                if source == "file" or not project:
                    return "", SourceError(NO_UPDATES), None
                if source == "curseforge" and not relay:
                    return project, SourceError("Checked when you press Check."), None
                with savedlists.watch() as used:
                    try:
                        site = self.mods.site(source)
                        latest = await site.latest_for(project, mc_version, like=mod.filename)
                    except (SourceError, ModError) as exc:
                        return project, exc, None
                # "From 3 days ago, couldn't reach Modrinth." when the
                # answer is the site's saved list.
                return project, latest, savedlists.problem(used)[1]

        answers = await asyncio.gather(*(ask(mod) for mod in mods))
        found: list[tuple[ModInfo, dict[str, Any]]] = []
        unchecked: list[tuple[ModInfo, str]] = []
        for mod, (project, latest, saved) in zip(mods, answers, strict=True):
            entry = None
            if isinstance(latest, Exception):
                unchecked.append((mod, str(latest)))
                continue
            if latest:
                entry = self._note_update(mod, project, latest, saved)
            if latest and entry and entry["source"] == "curseforge" and not latest["file"]["url"]:
                # Its author keeps CurseForge files from other apps: no
                # Update button for it, only where to get it.
                self.mods.db.set_setting(f"mod_update:{mod.mod_id}", None)
                need = await self.mods.curseforge.need_for(latest)
                reason = BLOCKED_UPDATE.format(version=entry["latest_version"])
                where = (
                    f" Get it from {need['page']}" if need["page"] else " Get it from CurseForge."
                )
                unchecked.append((mod, reason + where))
                continue
            if entry:
                found.append((mod, entry))
            elif saved:
                # A saved list is never "up to date": nobody checked just now.
                unchecked.append((mod, f"{saved} The saved list shows nothing newer."))
        if any(saved is None and not isinstance(latest, Exception) for _, latest, saved in answers):
            self.mods.db.set_setting("mod_updates_checked_at", time.time())
        return found, unchecked

    def _note_update(
        self, mod: ModInfo, project: str, latest: dict[str, Any], saved: str | None = None
    ) -> dict[str, Any] | None:
        """Save what the site said about ``mod`` for the Mods list; returns
        the update, or None when it is up to date. ``saved`` says how old
        the list was when it came from a saved copy."""
        record = self.mods.record_of(mod)
        if (
            not latest["version_number"]
            or latest["version_number"] == mod.version
            or self._is_installed_file(mod, latest)
            # A release tag ("v1.3") rarely matches the jar's own version,
            # so the saved release counts while its file is still the one there.
            or (
                record.get("source") == "github"
                and latest["version_id"] == record.get("version_id")
                and record.get("sha256") in (None, mod.sha256)
            )
        ):
            if not saved:
                self.mods.db.set_setting(f"mod_update:{mod.mod_id}", None)
            return None
        entry = {
            "mod_id": mod.mod_id,
            "name": mod.name,
            "filename": mod.filename,
            "installed_version": mod.version,
            "latest_version": latest["version_number"],
            "version_id": latest["version_id"],
            "release_type": latest.get("release_type"),
            "game_versions": latest.get("game_versions", []),
            "project": project,
            "source": self.mods.origin(mod)[0],
            "changelog": (latest.get("changelog") or "")[:400],
            "saved": saved,
            "published": published_at(latest.get("date_published")),
        }
        self.mods.db.set_setting(f"mod_update:{mod.mod_id}", entry)
        return {**entry, "held_until": self.held_until(entry)}

    def held_until(self, update: dict[str, Any]) -> float | None:
        """When the update hold on ``update`` ends, or None when it isn't
        held: its site put it out more than the hold's days ago, the hold
        is 0 days, or the site gave no date. Update all and the update
        notices wait for it; Update now on that one doesn't."""
        days = min(max(self.mods.config.mods.update_hold_days, 0), 14)
        published = update.get("published")
        if not days or not published:
            return None
        until = float(published) + days * 86400
        return until if until > time.time() else None

    @staticmethod
    def _is_installed_file(mod: ModInfo, version: dict[str, Any]) -> bool:
        """Is ``version``'s file the very jar that is installed? Modrinth's
        version name often differs from the one inside the jar (Sodium's
        "mc1.21.1-0.6.0-fabric" is "0.6.0+mc1.21.1" in the jar), so the
        names alone would offer the same file again and again."""
        file = version.get("file") or {}
        for algorithm in ("sha512", "sha256", "sha1"):
            if file.get(algorithm):
                return file_hash(mod.path, algorithm) == file[algorithm].lower()
        return False

    async def update_plan(self) -> dict[str, Any]:
        """What "Update all" would change: every mod or plugin, turned off
        ones too, that its site has a newer version of. One that can't be
        checked (its site is down, or it came from a file) is listed in
        ``unchecked`` with the reason, never left out as if it were up to date. What it finds is saved for the
        Mods list too, as a check for updates would."""
        found, unchecked = await self._check(self.target_version())

        def row(mod: ModInfo) -> dict[str, Any]:
            return {"mod_id": mod.mod_id, "name": mod.name or mod.mod_id, "filename": mod.filename}

        keys = (
            "installed_version",
            "latest_version",
            "version_id",
            "project",
            "source",
            "saved",
            "held_until",
        )
        return {
            "updates": [
                {**row(mod), "enabled": mod.enabled, **{key: entry[key] for key in keys}}
                for mod, entry in found
            ],
            "unchecked": [{**row(mod), "reason": reason} for mod, reason in unchecked],
            "checked_at": self.mods.db.get_setting("mod_updates_checked_at"),
        }

    async def update(
        self, filename: str, user: str, version_id: str | None = None
    ) -> dict[str, Any]:
        self.mods.require_server_offline(f"update a {self.mods.word}")
        mod = await asyncio.to_thread(self.mods.find, filename)
        source, project = self.mods.origin(mod)
        if source == "file" or not project:
            raise ModError(
                f"{mod.name} was added from a file, so there's nothing to update it from."
            )
        site = self.mods.site(source)
        version: dict[str, Any] | None
        if version_id:
            version = await site.version(version_id)
        else:
            version = await site.latest_for(project, self.target_version(), like=mod.filename)
        if not version:
            raise ModError(
                f"{LABELS[source]} has no newer {self.mods.server_type.name} version of {mod.name}."
            )
        if await asyncio.to_thread(self._is_installed_file, mod, version):
            self.mods.db.set_setting(f"mod_update:{mod.mod_id}", None)
            raise ModError(
                f"{mod.name} is already this version ({version['version_number']}), "
                "so nothing was changed."
            )
        data, new_filename, sha256 = await self.mods.download(site, version)
        archived, installed = await self.mods.change(
            self._swap, mod, data, new_filename, sha256, version["file"]["url"]
        )
        self.mods.record(
            "update",
            user,
            installed,
            old_version=mod.version,
            new_version=installed.version,
            source=version["file"]["url"],
            sha256=sha256,
        )
        self.mods.remember(
            installed.mod_id,
            source,
            {**version, "project_id": version.get("project_id") or project},
            sha256=installed.sha256,
        )
        self.mods.db.set_setting(f"mod_update:{installed.mod_id}", None)
        await self.mods.emit(
            "mod_updated",
            f"Updated {installed.name}: {mod.version} to {installed.version}",
            level="success",
            mod=installed.to_dict(),
            previous=mod.version,
        )
        return {
            "updated": installed.to_dict(),
            "previous_version": mod.version,
            "rollback_archive": str(archived),
            "loaded_by_minecraft": "not verified",
            "loaded_detail": (
                "The new file is in place. Start the server to find out whether it loads. "
                "If the server won't start, go back to the old version from Versions."
            ),
        }

    def _swap(
        self, mod: ModInfo, data: bytes, new_filename: str, sha256: str, url: str
    ) -> tuple[Path, ModInfo]:
        """Put the new jar where the old one was, or the old one back when
        that fails. Returns the old one's saved copy, and the new one."""
        self.mods.require_server_offline(f"update a {self.mods.word}")
        refuse_known_bad(data, new_filename)
        old_path = Path(mod.path)
        if not old_path.is_file():
            raise ModError(f"{mod.filename} was removed or turned off meanwhile. Try again.")
        archived = self.mods.archive(old_path, mod, source="pre-update")
        target = safe_join(self.mods.mods_dir, new_filename, allowed_extensions=JAR_EXT)
        if not mod.enabled:
            # A turned-off mod is updated, and stays off.
            target = target.with_name(target.name + DISABLED_SUFFIX)
        temp = self.mods.mods_dir / f".{new_filename}.part"
        temp.write_bytes(data)
        try:
            probe = read_mod_jar(temp, compute_hash=False)
            self.mods.check_loader(probe, discarded=False)
            with self.mods.letting_go(old_path):
                old_path.unlink()
            self.mods.place_jar(temp, target)
        except Exception:
            temp.unlink(missing_ok=True)
            if not old_path.exists():  # put the old jar back
                self.mods.place_jar(archived, old_path)
            raise
        temp.unlink(missing_ok=True)
        installed = read_mod_jar(target)
        installed.sha256 = sha256
        self.mods.archive(target, installed, source=url)
        return archived, installed

    async def rollback(self, mod_id: str, archive_path: str, user: str) -> dict[str, Any]:
        restored, previous_version = await self.mods.change(
            self._put_back, mod_id, archive_path, user
        )
        await self.mods.emit(
            "mod_rolled_back",
            f"Rolled {restored.name} back to {restored.version}",
            level="warn",
            mod=restored.to_dict(),
            previous=previous_version,
        )
        return {"restored": restored.to_dict(), "previous_version": previous_version}

    def _put_back(self, mod_id: str, archive_path: str, user: str) -> tuple[ModInfo, str | None]:
        self.mods.require_server_offline(f"go back to an older {self.mods.word}")
        row = self.mods.db.query_one(
            "SELECT * FROM mod_versions WHERE server_id = ? AND mod_id = ? AND archive_path = ?",
            (self.mods.server.server_id, mod_id, archive_path),
        )
        if not row:
            raise ModError(f"That saved version isn't in this server's {self.mods.word} history.")
        source = Path(row["archive_path"])
        if not source.is_file():
            raise ModError("The saved copy of that version is missing from the backups folder.")
        if not is_inside(self.mods.backup_dir, source):
            raise PathSafetyError(f"That path is outside the saved {self.mods.word} folder.")
        if row.get("sha256"):
            actual = file_hash(source)
            if actual != row["sha256"]:
                raise ModError("The saved copy has changed since it was saved, so it wasn't used.")

        current = self.mods.find_by_id(mod_id)
        previous_version = current.version if current else None
        if current:
            current_path = Path(current.path)
            self.mods.archive(current_path, current, source="pre-rollback")
            with self.mods.letting_go(current_path):
                current_path.unlink()
        target = safe_join(self.mods.mods_dir, row["filename"], allowed_extensions=JAR_EXT)
        self.mods.place_jar(source, target)
        restored = read_mod_jar(target)
        self.mods.record(
            "rollback",
            user,
            restored,
            old_version=previous_version,
            new_version=restored.version,
            source=str(source),
        )
        return restored, previous_version
