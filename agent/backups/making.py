"""Making a backup, and its second copy off the PC.

A backup is written as name.zip.part, hashed, renamed, then opened and
checked before it counts as one.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import farview
from ..events import Event
from ..files import file_hash
from ..minecraft.properties import world_folders
from ..mods import sides
from ..security.paths import (
    directory_size,
    safe_filename,
    safe_join,
)
from . import hold, offsite
from .archive import (
    ARCHIVE_EXT,
    BackupError,
    collect,
    in_scope,
    unique,
    unlink,
    verify_archive,
    write_archive,
)

if TYPE_CHECKING:
    from ..jobs import JobHandle
    from .manager import BackupManager


# Backups that leave out the excluded folders. A backup made before a change
# (safety) or a season is that change's Undo, so it always holds everything.
EXCLUDING_KINDS = ("manual", "scheduled")

log = logging.getLogger("msc.backups")


@dataclass
class _Plan:
    """What one backup will hold and where it goes."""

    kind: str
    sources: list[Path]
    excludes: set[str]
    target: Path
    # What it holds, by top-level name (a Bedrock world copied while the
    # server holds it still counts as "worlds").
    included: str


class BackupMaker:
    """Making one server's backups."""

    def __init__(self, backups: BackupManager) -> None:
        self.backups = backups
        self.config = backups.config
        self.bus = backups.bus
        self.db = backups.db
        self.server = backups.server

    def sources(self, includes: list[str] | None = None) -> list[Path]:
        if not includes:
            # The configured list, plus what this server's type keeps
            # elsewhere (Paper's plugins/ and their data, Forge's
            # defaultconfigs/), so a backup never leaves a server's
            # add-ons behind.
            includes = list(self.config.backups.include)
            for extra in self.config.server_type.backup_extra:
                if extra not in includes:
                    includes.append(extra)
            # The world as server.properties names it. The list says
            # "world", but a server whose level-name is "survival" keeps its
            # world in survival/, and a backup without it holds no world.
            for folder in sorted(world_folders(self.config.server_dir, self.config.server_type)):
                if folder not in includes:
                    includes.append(folder)
            # The Server / Players / Both marks and, unless turned off, the
            # player-only folder (agent/mods/sides.py).
            for extra in sides.backup_names(self.db):
                if extra not in includes:
                    includes.append(extra)
        base = self.config.server_dir
        found = []
        for name in includes:
            # No traversal in include lists either. A name may be a path
            # inside the folder ("plugins/Chunky/config.yml"): one settings
            # file backed up on its own.
            if "/" in name:
                path = safe_join(base, *name.split("/"))
            else:
                safe_filename(name)
                path = base / name
            if path.exists():
                found.append(path)
        return found

    def _plan(self, name: str | None, kind: str, includes: list[str] | None) -> _Plan:
        """Choose the files, and refuse when there is nothing to back up or
        no room for it."""
        sources = self.sources(includes)
        if not sources:
            raise BackupError("Nothing to back up: none of the configured folders exist")
        excludes = set(self.config.backups.exclude) if kind in EXCLUDING_KINDS else set()
        # A whole folder left out isn't in the backup at all (not even empty,
        # which a restore would put back as empty).
        sources = [s for s in sources if not in_scope(self._name(s), excludes)]
        if not sources:
            raise BackupError("Nothing to back up: every folder is left out")

        directory = self.backups.directory
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = unique(directory / f"{kind}-{stamp}{('-' + name) if name else ''}.zip")
        safe_filename(target.name, ARCHIVE_EXT)
        free = shutil.disk_usage(directory).free
        estimated = sum(directory_size(s) if s.is_dir() else s.stat().st_size for s in sources)
        if free < estimated * 0.35 + 200 * 1024**2:
            raise BackupError(
                f"Not enough free disk space: {free / 1024**3:.1f} GB free, "
                f"about {estimated / 1024**3:.1f} GB of source data"
            )
        return _Plan(kind, sources, excludes, target, ",".join(self._name(s) for s in sources))

    def _name(self, path: Path) -> str:
        """A file's path inside the server folder, as the archive names it."""
        return path.relative_to(self.config.server_dir).as_posix()

    async def make(
        self,
        name: str | None,
        kind: str,
        includes: list[str] | None,
        user: str,
        note: str | None,
        job: JobHandle | None,
    ) -> dict[str, Any]:
        if self.backups._running:
            raise BackupError("A backup is already running")
        if job:
            job.step("Finding the files to back up")
        self.backups._running = True  # before the first await: one backup at a time
        try:
            plan = await asyncio.to_thread(self._plan, name, kind, includes)
        except BaseException:
            self.backups._running = False
            raise
        base_name = plan.target.name
        part = plan.target.with_name(f"{base_name}.part")
        started = time.time()
        await self.bus.publish(Event(type="backup_started", message=f"Backup started: {base_name}"))
        try:
            async with self._world_kept_still(plan.sources, job) as (sources, extra):
                files, size, digest = await self._write(part, sources, plan.excludes, extra, job)
            part.replace(plan.target)
            # "the zip command returned" is not the same as "there is a good
            # backup". Verify the archive before recording it as usable: it
            # must exist, open, pass a member-by-member integrity test,
            # contain something, and hash to the value we just computed.
            verification = await asyncio.to_thread(
                verify_archive, plan.target, digest, expected_files=files
            )
        except Exception as exc:
            unlink(part)
            self._record(plan, status="failed", note=str(exc)[:400])
            await self._failed(f"Backup failed: {exc}", {"error": str(exc)})
            raise BackupError(str(exc)) from exc
        except BaseException:
            unlink(part)  # cancelled: no row, no file
            unlink(plan.target)
            raise
        finally:
            self.backups._running = False

        ok, reason = verification["ok"], verification.get("reason")
        row_id = self._record(
            plan,
            size_bytes=size,
            sha256=digest,
            status="ok" if ok else "unverified",
            note=note if ok else f"FAILED VERIFICATION: {reason}",
        )
        if not ok:
            await self._failed(
                f"Backup failed verification: {reason}", {"name": base_name, "reason": reason}
            )
            raise BackupError(
                f"The backup was written but failed verification: {reason}. "
                f"It is recorded as unverified and must not be relied on."
            )
        copy = await self.copy_offsite(row_id, plan.target, digest, base_name, job)
        done = {
            "id": row_id,
            "name": base_name,
            "size_bytes": size,
            "files": files,
            "seconds": time.time() - started,
        }
        self.db.audit("backup_create", user=user, target=base_name, detail=f"{files} files")
        await self.bus.publish(
            Event(
                type="backup_completed",
                level="success",
                message=f"Backup verified: {base_name} "
                f"({size / 1024**3:.2f} GB, {done['seconds']:.0f}s)",
                data=done,
            )
        )
        await self.backups.apply_retention()
        return {
            **done,
            "path": str(plan.target),
            "sha256": digest,
            "verified": True,
            "verification": verification,
            "copy": copy,
        }

    def _record(self, plan: _Plan, **values: Any) -> int:
        """Put a backup on the list, whether it worked or not."""
        row = {
            "server_id": self.server.server_id,
            "name": plan.target.name,
            "path": str(plan.target),
            "kind": plan.kind,
            "created_at": time.time(),
            "size_bytes": 0,
            "includes": plan.included,
            "sha256": None,
            "excludes": ",".join(sorted(plan.excludes)) or None,
            **values,
        }
        return self.db.insert("backups", row)

    async def _failed(self, message: str, data: dict[str, Any]) -> None:
        await self.bus.publish(
            Event(type="backup_failed", level="error", message=message, data=data)
        )

    @asynccontextmanager
    async def _world_kept_still(
        self, sources: list[Path], job: JobHandle | None
    ) -> AsyncIterator[tuple[list[Path], list[tuple[Path, str]]]]:
        """Stop a running server writing its world while it is copied. Gives
        the sources to copy, and (file, name in the archive) pairs held
        outside the server folder."""
        # Only a backup holding folders (the world) needs Minecraft to
        # flush and pause saving; a copy of one settings file doesn't.
        online = self.server.running and self.server.state.value == "ONLINE"
        if not online or not any(source.is_dir() for source in sources):
            yield sources, []
            return
        kind = self.config.server_type
        worlds = self.config.server_dir / kind.world_root if kind.world_root else None
        if kind.backup_method == "save_hold" and worlds in sources:
            # Bedrock: the world is copied while the server holds its
            # saves (agent/backups/hold.py); the rest is copied as is.
            if job:
                job.step("Asking the server to hold its world still")
            staging = Path(tempfile.mkdtemp(prefix="mcsc-hold-", dir=self.backups.directory))
            try:
                copied = await hold.copy_world(self.server, worlds, staging)
                extra = [(staging / rel, f"{kind.world_root}/{rel}") for rel in copied]
                yield [s for s in sources if s != worlds], extra
            finally:
                await asyncio.to_thread(shutil.rmtree, staging, ignore_errors=True)
            return
        saving_disabled = False
        try:
            try:
                await self.server.send_command("save-all flush", internal=True)
                await asyncio.sleep(3)
                await self.server.send_command("save-off", internal=True)
                saving_disabled = True
                await asyncio.sleep(1)
            except Exception:
                log.warning("could not flush the world before backup", exc_info=True)
            yield sources, []
        finally:
            if saving_disabled:
                await hold.resume_saving(self.server, "save-on", "the backup")

    async def _write(
        self,
        part: Path,
        sources: list[Path],
        excludes: set[str],
        extra: list[tuple[Path, str]],
        job: JobHandle | None,
    ) -> tuple[int, int, str]:
        """Write the archive. Returns how many files it holds, its size and
        its hash."""
        # Player-only files Modrinth lists, when the owner chose to get
        # them again after a restore instead of keeping copies.
        skipped = sides.backup_skips(self.config, self.db)
        base = self.config.server_dir
        members = [
            m
            for m in await asyncio.to_thread(collect, sources)
            if m not in skipped
            # Far-view data: rebuilt from the world, and often gigabytes.
            and not farview.is_far_view_data(m.relative_to(base))
            and not in_scope(self._name(m), excludes)
        ]
        used = {m.relative_to(base).parts[0] for m in members}
        empty = [s for s in sources if s.is_dir() and s.name not in used]
        if job:
            job.step("Writing the backup", total=len(members) + len(extra), unit="files")
        files, size = await asyncio.to_thread(
            write_archive,
            part,
            members,
            base,
            self.config.backups.compression != "store",
            job.advance if job else None,
            extra,
            empty,
        )
        if job:
            job.step("Checking the backup")
        return files, size, await asyncio.to_thread(file_hash, part)

    async def copy_offsite(
        self, row_id: int, path: Path, digest: str, name: str, job: JobHandle | None
    ) -> dict[str, Any]:
        """Copy a verified backup to the off-PC folder and check the copy.
        Never raises: a failed copy is recorded and reported as a warning."""
        root = self.backups.offsite_root
        if root is None:
            return {"state": "none"}
        reason = offsite.unavailable_reason(root)
        destination = offsite.target_folder(root, self.server.server_id) / name
        if reason is None:
            try:
                await asyncio.to_thread(offsite.copy_file, path, destination, digest, job)
            except offsite.OffsiteError as exc:
                reason = str(exc)
            except Exception as exc:  # pragma: no cover - reported, never hidden
                log.exception("off-PC copy failed")
                reason = f"unexpected error: {exc}"
        if reason is None:
            offsite.record(self.db, row_id, offsite.OK, str(destination), None)
            row = self.db.server_row(self.server.server_id) or {}
            about = {
                "name": self.config.server.name,
                # The owner's own jar isn't in a backup, so it can't come back.
                "type": "custom" if self.config.server.custom_jar else self.config.server.type,
                "minecraft": self.server.mc_version,
                "loader": row.get("loader"),
            }
            await asyncio.to_thread(offsite.write_about, root, self.server.server_id, about)
            return {"state": "ok", "path": str(destination)}
        offsite.record(self.db, row_id, offsite.FAILED, None, reason)
        await self.bus.publish(
            Event(
                type="backup_copy_failed",
                level="warn",
                message=f"Backup {name} is safe on this PC, but its second copy failed: {reason}",
                data={"name": name, "reason": reason, "folder": str(root)},
            )
        )
        return {"state": "failed", "reason": reason}
