"""Saving a small file, reading a JSON one, and a file's hash.

write_file saves so a crash or a power cut can't leave half of the file: the
new text goes into a temporary file next to the real one, is pushed out
of Windows' memory onto the disk, and only then takes the real name. Whoever
reads the file sees the old one or the new one, never a piece of either.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any


def write_file(
    path: Path, data: str | bytes, before_swap: Callable[[Path], object] | None = None
) -> None:
    """Replace ``path`` with ``data``. The folder must exist. Text gets this
    PC's line endings, bytes are kept as they are. ``before_swap`` gets the
    temporary file before anyone can find it under the real name (to limit
    who can open it)."""
    temp = path.with_name(f".{path.name}.part")
    temp.unlink(missing_ok=True)  # made new, so it gets the folder's access list
    try:
        with (
            temp.open("wb") if isinstance(data, bytes) else temp.open("w", encoding="utf-8")
        ) as out:
            out.write(data)  # type: ignore[arg-type]
            out.flush()
            os.fsync(out.fileno())
        if before_swap:
            before_swap(temp)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def read_json(path: Path) -> dict[str, Any] | None:
    """The object in a JSON file, or None when the file is missing, can't be
    read or holds something else."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def file_hash(path: str | Path, algorithm: str = "sha256") -> str:
    """The file's hash as hex, read piece by piece so a big file fits in memory."""
    with open(path, "rb") as file:
        return hashlib.file_digest(file, algorithm).hexdigest()
