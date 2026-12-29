"""Spiget: a public copy of SpigotMC's plugin list, as a source for the
plugins Roleplay and Quests needs on Paper (agent/quests/roleplay_mods.py).

SpigotMC itself sits behind a bot check, so its files are read through
Spiget's API (``api.spiget.org``) and its file host (``cdn.spiget.org``).
Spiget publishes no checksum, so a file from here is recorded as
unverified; the jar scanner still checks it before it is placed.

Only free plugins whose file is a jar on Spiget's own host are used. Only
the newest version can be downloaded, so an older version id is refused.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .. import downloads
from ..security.paths import PathSafetyError, safe_filename
from .sources import NotFound, SourceError

log = logging.getLogger("msc.spiget")

API = "https://api.spiget.org/v2/resources"
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
DOWN = "SpigotMC's list (Spiget) isn't available right now."
ID_RE = re.compile(r"^\d{1,9}$")


def ids(value: str) -> tuple[str, str | None]:
    """("4216", "655380") from "spiget:4216:655380", ("4216", None) from
    "spiget:4216", or a refusal."""
    resource, _, version = str(value or "").removeprefix("spiget:").partition(":")
    if not ID_RE.match(resource) or (version and not ID_RE.match(version)):
        raise SourceError("That isn't a SpigotMC id.")
    return resource, version or None


def tested_for(tested: list[str], mc_version: str | None) -> list[str]:
    """The versions the author tested, newest first, plus ``mc_version``
    when its line ("1.21" for "1.21.1") is one of them."""
    found = [str(t) for t in reversed(tested or [])]
    if mc_version and mc_version not in found:
        if any(mc_version.startswith(t + ".") for t in found):
            found.insert(0, mc_version)
    return found


class SpigetClient:
    name = "spiget"
    label = "SpigotMC"

    def __init__(self, server):
        self.server = server

    async def _get(self, path: str) -> dict[str, Any]:
        try:
            data = await downloads.fetch_json(f"{API}/{path}")
        except downloads.DownloadNotFound as exc:
            raise NotFound("SpigotMC doesn't have that.") from exc
        except downloads.DownloadError as exc:
            log.info("spiget %s: %s", path, exc)
            raise SourceError(DOWN) from exc
        if not isinstance(data, dict):
            raise SourceError(DOWN)
        return data

    async def _newest(self, resource: str) -> dict[str, Any]:
        info = await self._get(resource)
        file = info.get("file") or {}
        if info.get("premium") or info.get("external") or file.get("type") != ".jar":
            raise SourceError(
                f"{info.get('name') or 'That plugin'} isn't a free jar on SpigotMC, "
                "so it can't be downloaded here."
            )
        latest = await self._get(f"{resource}/versions/latest")
        return {
            "version_id": f"spiget:{resource}:{latest.get('id')}",
            "project_id": f"spiget:{resource}",
            "name": info.get("name"),
            "version_number": str(latest.get("name") or ""),
            "release_type": "release",
            "game_versions": tested_for(info.get("testedVersions") or [], self.server.mc_version),
            "loaders": ["paper", "bukkit"],
            "dependencies": [],
            "file": {
                "filename": re.sub(
                    r"[^A-Za-z0-9._-]", "", f"{info.get('name')}-{latest.get('name')}"
                )
                + ".jar",
                "url": f"{API}/{resource}/download",
                # Spiget gives the size rounded, in its own unit.
                "size": None,
                "size_text": f"{file.get('size')} {file.get('sizeUnit') or ''}".strip(),
            },
        }

    async def version(self, version_id: str) -> dict[str, Any]:
        resource, wanted = ids(version_id)
        newest = await self._newest(resource)
        if wanted and newest["version_id"] != f"spiget:{resource}:{wanted}":
            raise NotFound("A newer version came out on SpigotMC. Try again to get it.")
        return newest

    async def latest_for(
        self, project: str, minecraft_version: str | None, *, like: str | None = None
    ) -> dict[str, Any] | None:
        newest = await self._newest(ids(project)[0])
        if minecraft_version and minecraft_version not in newest["game_versions"]:
            return None
        return newest

    async def download(self, version: dict[str, Any]) -> tuple[bytes, str, str]:
        file = version.get("file") or {}
        try:
            filename = safe_filename(str(file.get("filename") or ""), {".jar"})
        except PathSafetyError as exc:
            raise SourceError(f"This file can't be used: {exc}") from exc
        spec = downloads.FileSpec(
            url=str(file.get("url") or ""),
            name=filename,
            allow_unverified=True,
            max_bytes=MAX_DOWNLOAD_BYTES,
        )
        try:
            data, fetched = await downloads.download_bytes(spec)
        except downloads.DownloadError as exc:
            raise SourceError(f"The download from SpigotMC failed: {exc}") from exc
        return data, filename, fetched.sha256
