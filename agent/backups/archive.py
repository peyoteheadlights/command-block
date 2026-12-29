"""A backup's zip file: writing one, checking it and putting it back.

Nothing here knows about the list of backups or tells the apps anything.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
import zipfile
from collections.abc import Callable, Iterable
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..files import file_hash
from ..safechange import note_moved, put_back_moved
from ..security.paths import (
    check_archive_member,
    zip_member_is_symlink,
)

if TYPE_CHECKING:
    from ..database.db import ServerDb


ARCHIVE_EXT = {".zip"}

log = logging.getLogger("msc.backups")


class BackupError(RuntimeError):
    pass


def unique(path: Path) -> Path:
    """path, or path with -2, -3... added, so two backups or two restores
    within the same second never write over each other."""
    if not path.exists():
        return path
    stem, suffix = (path.stem, path.suffix) if path.suffix == ".zip" else (path.name, "")
    number = 2
    while True:
        candidate = path.with_name(f"{stem}-{number}{suffix}")
        if not candidate.exists():
            return candidate
        number += 1


def unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:  # still open (Windows); removed at the next agent start
        log.warning("could not remove %s", path, exc_info=True)


def remove(paths: list[str]) -> None:
    for name in paths:
        path = Path(name)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def in_scope(member: str, only: set[str]) -> bool:
    """Whether an archive member is one of ``only`` or inside one of them.
    An entry is a top-level name ("world") or a path ("plugins/a/b.yml")."""
    return any(member == e or member.startswith(e.rstrip("/") + "/") for e in only)


def split(value: str | None) -> list[str]:
    return [p for p in (value or "").split(",") if p]


def single_files(row: dict[str, Any]) -> set[str] | None:
    """What a backup of single files inside folders puts back: just those
    files, never the whole folder they are in. None for any other backup."""
    includes = {p for p in (row.get("includes") or "").split(",") if p}
    return includes if any("/" in p for p in includes) else None


def collect(sources: list[Path]) -> list[Path]:
    """Every file a backup of ``sources`` will hold."""
    files: list[Path] = []
    for source in sources:
        if source.is_file():
            files.append(source)
            continue
        for root, dirs, names in os.walk(source, followlinks=False):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
            for name in names:
                full = Path(root) / name
                if full.is_symlink():
                    continue
                # session.lock is held open by the JVM on Windows
                if name in ("session.lock",):
                    continue
                # MCXboxBroadcast's Microsoft sign-in (agent/consolefriends.py)
                if name == "cache.json" and full.parent.name == "mcxboxbroadcast":
                    continue
                files.append(full)
    return files


def write_archive(
    target: Path,
    files: list[Path],
    base: Path,
    compress: bool = True,
    progress: Callable[[int], None] | None = None,
    extra: Iterable[tuple[Path, str]] = (),
    empty: Iterable[Path] = (),
) -> tuple[int, int]:
    """Write the archive. ``extra`` is (file, name in the archive) pairs
    held outside ``base``: a Bedrock world copied while the server ran.
    ``empty`` are included folders with no files: each gets a folder
    entry, so a restore puts it back empty (Undo of adding the first
    mods to an empty mods folder takes them away again)."""
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    written = 0
    with zipfile.ZipFile(target, "w", compression=compression, allowZip64=True) as zf:
        for folder in empty:
            zf.writestr(f"{folder.relative_to(base).as_posix()}/", b"")
        inside = ((full, full.relative_to(base).as_posix()) for full in files)
        for full, arcname in chain(inside, extra):
            try:
                zf.write(full, arcname)
                written += 1
            except (OSError, ValueError) as exc:
                log.warning("skipping %s: %s", full, exc)
            if progress:
                progress(1)
    return written, target.stat().st_size


def verify_archive(
    path: Path, expected_sha256: str | None = None, expected_files: int | None = None
) -> dict[str, Any]:
    """Actually open the archive and check it. Source of truth: the file."""
    if not path.is_file():
        return {"ok": False, "reason": "the archive file does not exist on disk"}
    size = path.stat().st_size
    if size < 22:  # smaller than an empty zip's end-of-archive record
        return {"ok": False, "reason": f"the archive is implausibly small ({size} bytes)"}
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if all(name.endswith("/") for name in names):
                return {"ok": False, "reason": "the archive contains no files"}
            damaged = zf.testzip()
        if damaged:
            return {"ok": False, "reason": f"the archive is damaged at {damaged}"}
    except (zipfile.BadZipFile, OSError) as exc:
        return {"ok": False, "reason": f"the archive could not be opened: {exc}"}
    if expected_files is not None and len(names) < expected_files:
        return {
            "ok": False,
            "reason": f"expected at least {expected_files} entries, found {len(names)}",
        }
    if expected_sha256:
        if file_hash(path) != expected_sha256:
            return {
                "ok": False,
                "reason": "the SHA-256 does not match the value computed "
                "when the archive was written",
            }
    return {
        "ok": True,
        "entries": len(names),
        "size_bytes": size,
        "checks": [
            "file exists",
            "archive opens",
            "member integrity test",
            "entry count",
            "SHA-256 match" if expected_sha256 else "size",
        ],
    }


def extract(
    db: ServerDb,
    path: Path,
    base: Path,
    only: set[str] | None = None,
    left_out: list[str] | None = None,
) -> list[str]:
    """Move the archive's top-level folders aside, then extract it. If
    anything fails, what was moved aside is put back. With ``only``,
    just those entries are touched: top-level names, or single files
    inside a folder, which are moved aside on their own. ``left_out``
    are the folders the backup didn't hold (map tiles): today's copy is
    moved back in from the folder set aside, so a restore never loses
    them."""
    replaced: list[str] = []
    moved: list[tuple[Path, Path]] = []
    units: set[str] = set()
    try:
        with zipfile.ZipFile(path) as zf:
            members = zf.namelist()
            # reject any member that would escape the server directory
            for info in zf.infolist():
                check_archive_member(base, info.filename, zip_member_is_symlink(info))
            if only is not None:
                members = [m for m in members if in_scope(m, only)]
                if not members:
                    raise BackupError("This backup holds none of the folders to put back.")
            # What is moved aside whole: the top-level folders, or an
            # entry of ``only`` that is a path inside one (one file).
            files = [e for e in only or () if "/" in e]

            def unit(member: str) -> str:
                return next((e for e in files if in_scope(member, {e})), member.split("/")[0])

            units = {unit(m) for m in members} - {""}
            for unit_name in sorted(units):
                live = base / unit_name
                if live.exists():
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    retired = unique(live.with_name(f"{live.name}.replaced-{stamp}"))
                    note_moved(db, live, retired)
                    shutil.move(str(live), str(retired))
                    moved.append((live, retired))
                    replaced.append(str(retired))
                else:
                    note_moved(db, live, None)
            zf.extractall(base, members=members)
    except Exception as exc:
        # What this restore made where nothing was before goes too.
        moved_names = {live for live, _ in moved}
        made = [(base / u, None) for u in sorted(units) if base / u not in moved_names]
        left = put_back_moved([*made, *moved])
        if left:
            raise BackupError(
                f"Restore failed: {exc}. The previous files could not be put back; "
                f"they are still in {', '.join(left)}."
            ) from exc
        raise BackupError(f"Restore failed and the previous files were put back: {exc}") from exc
    _bring_back(base, moved, left_out or [])
    return replaced


def _bring_back(base: Path, moved: list[tuple[Path, Path]], left_out: list[str]) -> None:
    """Move the folders a backup didn't hold back in from what was set aside."""
    for entry in left_out:
        for live, retired in moved:
            unit_name = live.relative_to(base).as_posix()
            if not entry.startswith(unit_name + "/"):
                continue
            rest = entry[len(unit_name) + 1 :].split("/")
            old, new = retired.joinpath(*rest), base.joinpath(*entry.split("/"))
            if old.exists() and not new.exists():
                try:
                    new.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(old), str(new))
                except OSError:
                    # Still safe in the folder set aside, which is kept.
                    log.warning("could not move %s back in", entry, exc_info=True)


def verify_restored(archive: Path, base: Path, only: set[str] | None = None) -> tuple[bool, str]:
    """Confirm the extracted files are actually on disk and the right size.

    A sample is checked rather than every file, because a 40 GB world would
    take minutes; the sample covers the first entries of each top-level
    folder, which is where a truncated extract shows up.
    """
    try:
        with zipfile.ZipFile(archive) as zf:
            entries = [i for i in zf.infolist() if not i.is_dir()]
        if only is not None:
            entries = [i for i in entries if in_scope(i.filename, only)]
    except (zipfile.BadZipFile, OSError) as exc:
        return False, f"the archive could not be re-opened to check the result: {exc}"
    if not entries:
        return False, "the archive contained no files"
    by_top: dict[str, list] = {}
    for item in entries:
        by_top.setdefault(item.filename.split("/")[0], []).append(item)
    checked = 0
    for items in by_top.values():
        for item in items[:5]:
            target = base / item.filename
            if not target.exists():
                return False, f"{item.filename} is missing after extraction"
            if target.stat().st_size != item.file_size:
                return (
                    False,
                    f"{item.filename} is {target.stat().st_size} bytes, expected {item.file_size}",
                )
            checked += 1
    return True, f"{checked} restored file(s) checked across {len(by_top)} top-level path(s)"
