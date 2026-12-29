"""What a mod, plugin or datapack file has to pass before it is added."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from .. import notes
from .sources import LABELS

# True while agent/mods/live.py makes a change with the server running.
LIVE: ContextVar[bool] = ContextVar("live_plugin_change", default=False)

JAR_EXT = {".jar"}
# What can be added from a file or a link: mods and plugins, and datapacks.
FILE_EXT = {".jar", ".zip"}
MAX_FILE_BYTES = 300 * 1024 * 1024
# A jar Modrinth, Hangar and CurseForge don't list (agent/mods/addfrom.py).
# Never "scanned" or "checked": nothing can tell what a jar will do.
UNKNOWN_FILE = (
    "Modrinth, Hangar and CurseForge don't list this file, so the app can't tell what it "
    "is or who made it. Add it only if you trust where it came from."
)
# The same jar, for an account without "Add own .jar" (permissions.MODS_OWN_JAR).
OWN_JAR_NEEDED = (
    "Modrinth, Hangar and CurseForge don't list this jar, so adding it needs the "
    '"Add own .jar" permission. Ask the owner.'
)
# A jar with one of these is a mod or plugin (agent/mods/jarinfo.py reads them).
MOD_FILES = (
    "fabric.mod.json",
    "quilt.mod.json",
    "META-INF/mods.toml",
    "META-INF/neoforge.mods.toml",
    "mcmod.info",
    "plugin.yml",
    "paper-plugin.yml",
)
# Mods CurseForge's authors don't let other apps download: their page and a
# drop zone, until the owner drops the file in (see Blocked).
NEEDS_YOU = "curseforge_needs_you"
# How each site's files are checked, for the one weaker than the rest.
CHECKED_WITH = {"curseforge": "sha1"}


class ModError(RuntimeError):
    """Operator-visible mod management problem."""


class AlreadyHere(ModError):
    """A needed mod turned out to be installed already, from another site."""


def checked(source: str | None) -> dict[str, Any]:
    """Who checked a file, and how when it's the weaker sha1: only a site
    that lists the very file has looked at it."""
    listed = source in ("modrinth", "hangar", "curseforge")
    return {
        "checked_by": LABELS[source] if listed and source else None,
        "checked_with": CHECKED_WITH.get(source or ""),
    }


def published_at(text: str | None) -> float | None:
    """A site's release date ("2026-11-20T08:00:00Z") as a timestamp, or
    None when it gave none or one that can't be read."""
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()


def refuse_known_bad(data: bytes, filename: str) -> None:
    """Refuse a file the signed safety notes list as known bad (agent/notes.py)."""
    bad = notes.known_bad(data)
    if bad:
        raise ModError(
            f"{filename} is on the safety notes' list of known bad files ({bad['why']}), "
            "so it wasn't installed."
        )


async def refuse_flagged(data: bytes, filename: str) -> None:
    """Refuse a jar Windows antivirus finds something in. A file from a
    site was checked as it downloaded (agent/downloads.py); this is for
    files that arrive another way, like an upload."""
    from ..security import antivirus

    found = await asyncio.to_thread(antivirus.scan_jar, data, filename)
    if found:
        raise ModError(antivirus.refusal(found, filename, by_hand=True))


def is_datapack(data: bytes) -> bool:
    """A datapack, not a mod or plugin that happens to carry pack.mcmeta."""
    if datapack_problem(data):
        return False
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
    return not any(name in names for name in MOD_FILES)


def datapack_problem(data: bytes) -> str | None:
    """None when ``data`` is a datapack Minecraft can load (a zip with
    pack.mcmeta and data/ at its top), else why not, in plain words. Only
    read, never unpacked: the zip goes into the world as it is."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "pack.mcmeta" not in names:
                inside = any(n.endswith("/pack.mcmeta") for n in names)
                return (
                    "Its pack.mcmeta is in a folder inside the zip, so Minecraft won't load it. "
                    "Zip the files inside that folder instead."
                    if inside
                    else "It has no mod, plugin or datapack information inside."
                )
            if not any(n.startswith("data/") for n in names):
                return (
                    "It's a resource pack. Players add those in their own game, not on the server."
                )
            if zf.getinfo("pack.mcmeta").file_size > 64 * 1024:
                return "Its pack.mcmeta is too big to be real."
            meta = json.loads(zf.read("pack.mcmeta").decode("utf-8-sig"))
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError):
        return "Its pack.mcmeta can't be read."
    if not isinstance(meta, dict) or not isinstance(meta.get("pack"), dict):
        return "Its pack.mcmeta can't be read."
    return None
