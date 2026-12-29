"""One server's list of backups: making, checking, restoring, clearing up.

Rules that do not bend:

  * restoring always creates a safety backup of the current state first
  * a backup is verified (zip integrity + SHA-256) before it is restored
  * the server is stopped before a restore, and only started again if asked
  * retention never touches the live world, only files under the backup folder

Creating and restoring run as jobs (agent/jobs.py), so the apps show
their real progress and a server never runs two at once. Restoring goes
through the safe-change routine (agent/safechange.py).

The zip files are written and read in archive.py, and making one is making.py.

When an off-PC folder is set (backups.offsite_directory), each verified
backup is also copied there and the copy checked (agent/backups/offsite.py).
A copy that fails is reported; the local backup stands either way.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..changes import ChangeHistory
from ..events import Event, EventBus
from ..minecraft.properties import world_folders
from ..safechange import SafeChange, run_safe_change
from ..security.paths import (
    PathSafetyError,
    directory_size,
    is_inside,
    safe_existing,
    safe_join,
)
from . import offsite
from .archive import (
    ARCHIVE_EXT,
    BackupError,
    extract,
    in_scope,
    remove,
    single_files,
    split,
    unlink,
    verify_archive,
    verify_restored,
)
from .making import BackupMaker

if TYPE_CHECKING:
    from ..config import ServerConfig
    from ..database.db import ServerDb
    from ..jobs import JobHandle, JobTracker
    from ..minecraft.process import MinecraftServer

log = logging.getLogger("msc.backups")

MAX_EXCLUDES = 30
# Where the map add-ons the app knows (agent/suggestions.py MAPS) keep their
# drawn tiles. Offered as exclusions only when the folder is really there.
MAP_TILES = {
    "plugins/dynmap/web/tiles": "Dynmap",
    "dynmap/web/tiles": "Dynmap",
    "plugins/BlueMap/web/maps": "BlueMap",
    "bluemap/web/maps": "BlueMap",
    "plugins/squaremap/web/tiles": "squaremap",
    "config/squaremap/web/tiles": "squaremap",
}


def label(row: dict[str, Any]) -> str | None:
    """How the Backups list names a backup made before a change: by what it
    came before ("Before changing game settings"). Older backups' notes said
    "Automatic safety copy before: ..." and read the same way."""
    if row.get("kind") == "season":
        return f"Old season, kept forever ({row.get('note') or 'season'})"
    if row.get("kind") != "safety":
        return None
    note = (row.get("note") or "").strip()
    at = note.lower().find("before")
    if at < 0:
        return "Before a change"
    rest = note[at + len("before") :].lstrip(": ").strip()
    return f"Before {rest}" if rest else "Before a change"


def check_excludes(value: Any, base: Path, worlds: set[str]) -> list[str]:
    """The exclusions as typed, cleaned: paths inside the server folder,
    written with "/", never a world itself. Raises BackupError in plain
    words when one isn't allowed."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise BackupError("Exclusions are a list of folder paths.")
    if len(value) > MAX_EXCLUDES:
        raise BackupError(f"Up to {MAX_EXCLUDES} folders can be left out.")
    out: list[str] = []
    for raw in value:
        entry = raw.strip().replace("\\", "/").strip("/")
        if not entry:
            continue
        try:
            safe_join(base, *entry.split("/"))
        except PathSafetyError as exc:
            raise BackupError(f"{raw} isn't a folder inside the server folder.") from exc
        if entry.split("/")[0] in worlds and "/" not in entry:
            raise BackupError(f"{entry} is the world, which every backup holds.")
        if entry not in out:
            out.append(entry)
    return out


class BackupManager:
    def __init__(
        self,
        config: ServerConfig,
        bus: EventBus,
        db: ServerDb,
        server: MinecraftServer,
        jobs: JobTracker | None = None,
    ) -> None:
        self.config = config
        self.bus = bus
        self.db = db
        self.server = server
        self.jobs = jobs
        self._running = False
        # Undo and Redo for this server: run_safe_change records changes here.
        self.changes = ChangeHistory(db, server.server_id, self)
        self.maker = BackupMaker(self)

    @property
    def running(self) -> bool:
        return self._running

    def clear_parts(self) -> None:
        """An archive is written as name.zip.part and renamed once whole, so
        a half-written one never looks like a backup. At agent start (no
        backup runs then, even in a backups folder shared with another
        server) the ones a power cut or a cancel left are removed."""
        for left in self.directory.glob("*.zip.part"):
            unlink(left)

    @property
    def directory(self) -> Path:
        path = self.config.backup_dir
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def offsite_root(self) -> Path | None:
        """The folder second copies go to, or None when that is off."""
        value = self.config.backups.offsite_directory.strip()
        return Path(value) if value else None

    async def create(
        self,
        name: str | None = None,
        kind: str = "manual",
        includes: list[str] | None = None,
        user: str = "system",
        note: str | None = None,
        job: JobHandle | None = None,
    ) -> dict[str, Any]:
        """Create and verify a backup. Runs as a job of its own unless it is
        one step of another job (``job`` given)."""
        if job is None and self.jobs is not None:
            created, result = await self.jobs.run(
                "backup",
                f"Backing up {self.config.server.name}",
                lambda handle: self.maker.make(name, kind, includes, user, note, handle),
                server_id=self.server.server_id,
                risky=True,
                user=user,
            )
            return {**result, "job_id": created.id}
        return await self.maker.make(name, kind, includes, user, note, job)

    async def copy_again(self, backup_id: int, user: str = "system") -> dict[str, Any]:
        """Copy one existing backup off the PC (again), as a job."""
        row = self.get(backup_id)
        if self.offsite_root is None:
            raise BackupError("Choose a folder for second copies first.")
        if row["status"] != "ok":
            raise BackupError("Only a checked backup is copied off the PC.")
        path = Path(row["path"])
        if not is_inside(self.directory, path) or not await asyncio.to_thread(path.is_file):
            raise BackupError("That backup's file isn't in the backups folder any more.")

        async def run(job: JobHandle | None) -> dict[str, Any]:
            return await self.maker.copy_offsite(row["id"], path, row["sha256"], row["name"], job)

        if self.jobs is None:
            return await run(None)
        _, result = await self.jobs.run(
            "backup_copy",
            f"Copying {row['name']} off the PC",
            run,
            server_id=self.server.server_id,
            risky=True,
            user=user,
        )
        self.db.audit("backup_copy", user=user, target=row["name"], detail=result.get("state"))
        return result

    def list_backups(self) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM backups WHERE server_id = ? ORDER BY created_at DESC",
            (self.server.server_id,),
        )
        root = self.offsite_root
        for row in rows:
            row["exists"] = Path(row["path"]).is_file()
            row["copy"] = offsite.copy_status(row, root)
            row["label"] = label(row)
        return rows

    def get(self, backup_id: int) -> dict[str, Any]:
        row = self.db.query_one(
            "SELECT * FROM backups WHERE id = ? AND server_id = ?",
            (backup_id, self.server.server_id),
        )
        if not row:
            raise BackupError("That backup isn't on this server's list.")
        return row

    def verify(self, backup_id: int) -> dict[str, Any]:
        row = self.get(backup_id)
        path = Path(row["path"])
        if not is_inside(self.directory, path):
            raise PathSafetyError(
                "That backup file isn't in the backups folder, so it wasn't used."
            )
        result = verify_archive(path, row.get("sha256"))
        if result["ok"]:
            result["sha256"] = row.get("sha256")
        return result

    def path_for_download(self, backup_id: int) -> Path:
        row = self.get(backup_id)
        return safe_existing(self.directory, Path(row["path"]).name, ARCHIVE_EXT)

    async def delete(self, backup_id: int, user: str = "system") -> dict[str, Any]:
        row = self.get(backup_id)
        path = Path(row["path"])
        if not is_inside(self.directory, path):
            raise PathSafetyError("That file isn't in the backups folder, so nothing was deleted.")
        await asyncio.to_thread(self._remove, row)
        self.db.audit("backup_delete", user=user, target=row["name"])
        await self.bus.publish(
            Event(type="backup_deleted", level="warn", message=f"Deleted backup {row['name']}")
        )
        return {"deleted": row["name"]}

    def _remove(self, row: dict[str, Any]) -> None:
        """Delete a backup's file, its second copy and its row (blocking)."""
        Path(row["path"]).unlink(missing_ok=True)
        offsite.remove_copy(row, self.offsite_root)
        self.db.execute("DELETE FROM backups WHERE id = ?", (row["id"],))

    def set_kept(self, backup_id: int, kept: bool, user: str = "system") -> dict[str, Any]:
        """ "Keep this backup": the clean-up (retention) never deletes it.
        Deleting it by hand still works."""
        row = self.get(backup_id)
        if kept and row["status"] != "ok":
            raise BackupError("Only a checked backup can be kept.")
        self.db.execute("UPDATE backups SET kept = ? WHERE id = ?", (1 if kept else 0, backup_id))
        self.db.audit("backup_keep" if kept else "backup_unkeep", user=user, target=row["name"])
        return {"id": backup_id, "name": row["name"], "kept": kept}

    def size_preview(self) -> dict[str, Any]:
        """What a manual or scheduled backup would hold, measured now
        (blocking: walks the world). Each folder's size, each exclusion's
        size, and map tile folders that could be left out."""
        base = self.config.server_dir
        sources = self.maker.sources()
        names = [p.relative_to(base).as_posix() for p in sources]
        excludes = list(self.config.backups.exclude)
        folders: list[dict[str, Any]] = [
            {
                "path": name,
                "size_bytes": directory_size(path),
                "left_out": in_scope(name, set(excludes)),
            }
            for name, path in zip(names, sources, strict=True)
        ]

        def measured(path: str) -> dict[str, Any]:
            full = safe_join(base, *path.split("/"))
            return {
                "path": path,
                "exists": full.exists(),
                "size_bytes": directory_size(full) if full.exists() else 0,
                "in_backup": any(in_scope(path, {n}) for n in names),
            }

        left_out = [measured(path) for path in excludes]
        suggested = [
            {**measured(path), "name": add_on}
            for path, add_on in MAP_TILES.items()
            if path not in excludes and (base / path).is_dir()
        ]
        suggested = [s for s in suggested if s["in_backup"]]
        total = sum(f["size_bytes"] for f in folders if not f["left_out"])
        # Exclusions inside an included folder come off that folder's size.
        saved = sum(e["size_bytes"] for e in left_out if e["in_backup"] and "/" in e["path"])
        return {
            "folders": folders,
            "excluded": left_out,
            "suggested": suggested,
            "total_bytes": max(total - saved, 0),
            "free_bytes": shutil.disk_usage(self.directory).free,
        }

    async def restore(
        self,
        backup_id: int,
        user: str = "system",
        start_after: bool = False,
        only: set[str] | None = None,
        history: str = "push",
        note: str | None = None,
    ) -> dict[str, Any]:
        """Stop, verify, safety-backup, restore, check. The current world is
        never removed before the safety backup exists, and a restore whose
        result does not check out is put back from that safety backup.

        ``only`` limits the restore to those top-level folders and files of
        the archive (Restore world puts back the world and nothing else, so
        mods and settings changed since stay as they are)."""
        row = self.get(backup_id)
        check = await asyncio.to_thread(self.verify, backup_id)
        if not check["ok"]:
            raise BackupError(f"This backup did not verify: {check['reason']}")
        path = Path(row["path"])
        base = self.config.server_dir
        if only is None:
            only = single_files(row)

        left_out = split(row.get("excludes"))

        async def change(job: JobHandle | None) -> dict[str, Any]:
            replaced = await asyncio.to_thread(extract, self.db, path, base, only, left_out)
            return {"restored": row["name"], "replaced": replaced}

        async def verify_result(result: dict[str, Any]) -> tuple[bool, str]:
            return await asyncio.to_thread(verify_restored, path, base, only)

        plan = SafeChange(
            title=f"Restoring {row['name']}",
            change=change,
            check=verify_result,
            start_after=start_after,
            backup_name="pre-restore",
            backup_note=note or f"Before restoring {row['name']}",
            undo_on_change_error=False,
            history=history,
            puts_back=True,
            undo_scope=sorted(only) if only is not None else None,
        )

        async def run(job: JobHandle | None) -> dict[str, Any]:
            try:
                result = await run_safe_change(self.server, self, plan, job=job, user=user)
            except Exception as exc:
                await self.bus.publish(
                    Event(type="restore_failed", level="error", message=f"Restore failed: {exc}")
                )
                if isinstance(exc, BackupError):
                    raise
                raise BackupError(f"Restore failed: {exc}") from exc
            # The checked safety backup is the way back, so what was moved
            # aside is not kept as well (it would double the disk use).
            if result["safety_backup"]:
                await asyncio.to_thread(remove, result["replaced"])
            return result

        job_id = None
        if self.jobs is not None:
            created, result = await self.jobs.run(
                "restore",
                f"Restoring {row['name']} on {self.config.server.name}",
                run,
                server_id=self.server.server_id,
                risky=True,
                user=user,
            )
            job_id = created.id
        else:
            result = await run(None)
        safety = result["safety_backup"]
        self.db.audit(
            "backup_restore",
            user=user,
            target=row["name"],
            detail=f"safety={safety['name'] if safety else 'none'}; verified",
        )
        await self.bus.publish(
            Event(
                type="backup_restored",
                level="warn",
                message=f"Restored {row['name']}",
                data={
                    "backup": row["name"],
                    "safety_backup": safety["name"] if safety else None,
                    "replaced": result["replaced"],
                },
            )
        )
        return {
            **result,
            "verified": True,
            "verification": result["check"],
            "job_id": job_id,
        }

    async def put_back(self, backup_id: int) -> list[str]:
        """Extract a backup over the server folder with no safety copy of its
        own. Only the safe-change routine uses this, to undo a failed change
        from the safety backup it has just taken."""
        row = self.get(backup_id)
        return await asyncio.to_thread(
            extract, self.db, Path(row["path"]), self.config.server_dir, single_files(row)
        )

    async def apply_retention(self) -> dict[str, Any]:
        """Keep N daily, weekly and monthly backups. Safety backups are kept
        for 14 days regardless; manual, season and kept ("Keep this
        backup") backups are never auto-deleted."""
        keep_daily = self.config.backups.keep_daily
        keep_weekly = self.config.backups.keep_weekly
        keep_monthly = self.config.backups.keep_monthly
        rows = [r for r in await asyncio.to_thread(self.list_backups) if r["status"] == "ok"]

        keep: set[int] = set()
        buckets: dict[str, dict[str, dict]] = {"daily": {}, "weekly": {}, "monthly": {}}
        for row in sorted(rows, key=lambda r: r["created_at"], reverse=True):
            if row["kind"] in ("manual", "season") or row.get("kept"):
                keep.add(row["id"])
                continue
            if row["kind"] == "safety":
                if time.time() - row["created_at"] < 14 * 86400:
                    keep.add(row["id"])
                continue
            t = time.localtime(row["created_at"])
            for span, key in (
                ("daily", time.strftime("%Y-%m-%d", t)),
                ("weekly", time.strftime("%Y-W%W", t)),
                ("monthly", time.strftime("%Y-%m", t)),
            ):
                buckets[span].setdefault(key, row)
        for span, limit in (
            ("daily", keep_daily),
            ("weekly", keep_weekly),
            ("monthly", keep_monthly),
        ):
            chosen = sorted(buckets[span].values(), key=lambda r: r["created_at"], reverse=True)[
                :limit
            ]
            keep.update(r["id"] for r in chosen)

        removed = []
        for row in rows:
            if row["id"] in keep:
                continue
            # Asked again: the owner may have kept it while others were deleted.
            now = self.db.query_one("SELECT kept FROM backups WHERE id = ?", (row["id"],))
            if now and not now["kept"] and is_inside(self.directory, Path(row["path"])):
                await asyncio.to_thread(self._remove, row)
                removed.append(row["name"])
        if removed:
            await self.bus.publish(
                Event(
                    type="backup_retention",
                    message=f"Retention removed {len(removed)} old backup(s)",
                    data={"removed": removed},
                )
            )
        return {"removed": removed, "kept": len(keep)}

    def world_summary(self) -> list[dict[str, Any]]:
        base = self.config.server_dir
        # Sorted: the world's own name, then the same with _nether and _the_end.
        folders = sorted(world_folders(base, self.config.server_type))
        # Bedrock keeps all three dimensions in one folder.
        labels = ("Overworld", "Nether", "The End") if len(folders) > 1 else ("World",)
        backups = self.db.query(
            "SELECT name, created_at, includes FROM backups WHERE server_id = ? "
            "AND status = 'ok' ORDER BY created_at DESC",
            (self.server.server_id,),
        )
        out = []
        for key, label in zip(folders, labels, strict=True):
            path = base / key
            if not path.exists():
                out.append({"key": key, "label": label, "exists": False})
                continue
            last_backup = next(
                (
                    {"name": b["name"], "created_at": b["created_at"]}
                    for b in backups
                    if key in split(b["includes"])
                ),
                None,
            )
            out.append(
                {
                    "key": key,
                    "label": label,
                    "exists": True,
                    "size_bytes": directory_size(path),
                    "modified": path.stat().st_mtime,
                    "last_backup": last_backup,
                }
            )
        return out
