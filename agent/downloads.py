"""The safe downloader: one module for every file and list the app fetches.

Rules, the same for every source (Mojang, Fabric, Quilt, Forge, NeoForge,
Paper, Purpur, Leaf, Modrinth, Hangar, CurseForge's files and our CurseForge
relay, GeyserMC, Adoptium's Java, this app's own GitHub releases and the
one release an owner added an add-on from):

  * HTTPS only, and only from the official hosts in ALLOWED_HOSTS. A
    redirect is followed only to another allowed host.
  * a size cap on every response
  * the file is checked against the checksum its source publishes (SHA-512,
    SHA-256, SHA-1 or, for Purpur, MD5) before anything uses it. A
    mismatch discards the file.
  * when the source publishes no checksum the file is still accepted where
    the caller allows it, but recorded as "unverified", never as checked
  * a jar is handed to Windows antivirus (agent/security/antivirus.py)
    and refused when it finds something
  * files are written to a temporary name and only renamed into place once
    they are complete and checked, so a failed download leaves nothing
    half-written behind

Nothing downloaded here is executed by this module.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlparse

import httpx

from . import __version__

if TYPE_CHECKING:
    from .jobs import JobHandle

log = logging.getLogger("msc.downloads")

ALLOWED_HOSTS = frozenset(
    {
        # Mojang
        "piston-meta.mojang.com",
        "piston-data.mojang.com",
        "launchermeta.mojang.com",
        "launcher.mojang.com",
        # Fabric
        "meta.fabricmc.net",
        "maven.fabricmc.net",
        # Quilt
        "meta.quiltmc.org",
        "maven.quiltmc.org",
        # Forge
        "maven.minecraftforge.net",
        "files.minecraftforge.net",
        # NeoForge
        "maven.neoforged.net",
        # Paper
        "fill.papermc.io",
        "fill-data.papermc.io",
        "api.papermc.io",
        # Purpur
        "api.purpurmc.org",
        # Leaf (a Paper fork)
        "api.leafmc.one",
        # Modrinth
        "api.modrinth.com",
        "cdn.modrinth.com",
        "cdn-raw.modrinth.com",
        # Hangar (PaperMC's plugin site): its API and the files it points to.
        "hangar.papermc.io",
        "hangarcdn.papermc.io",
        # CurseForge: only through our relay (agent/mods/curseforge.py), with
        # Firebase's anonymous sign-in, and its file servers. Only the paths
        # in SHARED_HOST_PATHS.
        "europe-west1-command-block-d4526.cloudfunctions.net",
        "identitytoolkit.googleapis.com",
        "securetoken.googleapis.com",
        "edge.forgecdn.net",
        "mediafilez.forgecdn.net",
        # Spiget (a public copy of SpigotMC's list): paid anti-cheat prices
        # (agent/anticheat.py) and the free plugins Roleplay and Quests
        # needs (agent/mods/spiget.py). Only the paths in SHARED_HOST_PATHS.
        "api.spiget.org",
        "cdn.spiget.org",
        # GeyserMC
        "download.geysermc.org",
        # Eclipse Temurin (Adoptium's Java), for the installer and Diagnose
        # server's "Install Java N" (agent/diagnosefix.py)
        "api.adoptium.net",
        # GitHub: this app's own releases (the updater) and Temurin's
        # files. Only the paths in GITHUB_PATHS are allowed there; the
        # download hosts below are where GitHub redirects those to.
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        # Bedrock Dedicated Server: Mojang's download links service and the
        # zip files it points to. Only the paths in SHARED_HOST_PATHS.
        "net-secondary.web.minecraft-services.net",
        "www.minecraft.net",
        "minecraft.azureedge.net",
        # Tailscale's Windows setup, for the desktop app's Tailscale step.
        "pkgs.tailscale.com",
        # Tebex's Game Server API, read only, for the Store (agent/store.py).
        "plugin.tebex.io",
        # Node.js and npm's packages for Diagnose server's test player, only
        # when the installer is built (agent/joinbot.py prepare), each
        # checked against a pinned checksum.
        "nodejs.org",
        "registry.npmjs.org",
        # mcsrvstat.us pings the address the owner typed, from the internet,
        # for Diagnose server (agent/waysin.py). Read only.
        "api.mcsrvstat.us",
        # The DuckDNS and No-IP names' update addresses (agent/ddns.py).
        "www.duckdns.org",
        "dynupdate.no-ip.com",
        # playit.gg's link step, only its two claim calls (agent/playit.py).
        "api.playit.gg",
        # jNeedle's list of known bad mods, checked before a clicked deep
        # scan with jNeedle (agent/mods/scanprograms.py). Only its path.
        "maven.kosmx.dev",
        # VirusTotal's file lookup, with the owner's own key, for the deep
        # scan (agent/mods/virustotal.py). Only a SHA-256 is sent.
        "www.virustotal.com",
    }
)

REPO = "peyoteheadlights/command-block"
# github.com and api.github.com hold everyone's files, so only these paths
# are allowed there: this repo's release list and release files, and
# Adoptium's Temurin release files.
GITHUB_PATHS = {
    "api.github.com": (f"/repos/{REPO}/releases",),
    "github.com": (
        f"/{REPO}/releases/download/",
        "/adoptium/",
        # playit.gg's signed Windows setup, for the desktop app's "Use playit.gg".
        "/playit-cloud/playit-agent/releases/",
    ),
}
# The same for Mojang's Bedrock hosts, Tailscale's package site, Hangar,
# Google's sign-in and Firebase hosts and CurseForge's file servers, which
# also serve web pages and other files: only the links list, the Bedrock
# server zips, Tailscale's Windows setup, Hangar's API and its plugin files,
# the relay and Sign in with Modrinth's function, the two sign-in calls, CurseForge's mod files,
# Tebex's two reads and jNeedle's list.
SHARED_HOST_PATHS = {
    "net-secondary.web.minecraft-services.net": ("/api/v1.0/download/links",),
    "www.minecraft.net": ("/bedrockdedicatedserver/",),
    "minecraft.azureedge.net": ("/bin-win/", "/bin-linux/"),
    "pkgs.tailscale.com": ("/stable/tailscale-setup-",),
    "hangar.papermc.io": ("/api/v1/",),
    "hangarcdn.papermc.io": ("/plugins/",),
    "europe-west1-command-block-d4526.cloudfunctions.net": ("/curseforge/", "/modrinth/"),
    "identitytoolkit.googleapis.com": ("/v1/accounts:signUp",),
    "securetoken.googleapis.com": ("/v1/token",),
    "edge.forgecdn.net": ("/files/",),
    "mediafilez.forgecdn.net": ("/files/",),
    "plugin.tebex.io": ("/information", "/packages"),
    "nodejs.org": ("/dist/",),
    "api.spiget.org": ("/v2/resources/",),
    "cdn.spiget.org": ("/file/spiget-resources/",),
    "api.playit.gg": ("/claim/setup", "/claim/exchange"),
    "maven.kosmx.dev": ("/dev/kosmx/needles/",),
    "www.virustotal.com": ("/api/v3/files/",),
}
# One more repo whose release list and release files may be read, while an
# add-on from a GitHub link is read or updated (see allow_releases).
_link_repo: ContextVar[str | None] = ContextVar("link_repo", default=None)
# A rented server's Pterodactyl panel, which the owner allowed by clicking
# Connect: only its client API, only inside one panel call (agent/rented.py).
_panel_host: ContextVar[str | None] = ContextVar("panel_host", default=None)
PANEL_PATH = "/api/client"

MAX_LIST_BYTES = 20 * 1024 * 1024  # a version list or API answer
MAX_FILE_BYTES = 300 * 1024 * 1024  # one server jar, installer or mod
CHUNK = 256 * 1024
USER_AGENT = f"command-block/{__version__} (+https://github.com/peyoteheadlights/command-block)"
# Strongest first: when a source publishes several, the strongest is checked.
ALGORITHMS = ("sha512", "sha256", "sha1", "md5")

# Tests replace this with an httpx.MockTransport. Nothing else may set it.
TRANSPORT: httpx.AsyncBaseTransport | None = None


class DownloadError(RuntimeError):
    """A download or list could not be fetched or did not check out. The
    message is written for the person reading it."""

    status: int | None = None  # the site's answer code, when it sent one


class DownloadNotFound(DownloadError):
    """The site answered 404: it doesn't have that (an answer, not an outage)."""


@contextmanager
def allow_releases(repo: str) -> Iterator[None]:
    """Inside the block, ``owner/repo``'s releases may be read from GitHub too."""
    token = _link_repo.set(repo)
    try:
        yield
    finally:
        _link_repo.reset(token)


@contextmanager
def allow_panel(host: str) -> Iterator[None]:
    """Inside the block, ``host``'s Pterodactyl client API may be called."""
    token = _panel_host.set(host.lower())
    try:
        yield
    finally:
        _panel_host.reset(token)


@dataclass(frozen=True)
class FileSpec:
    """One file to fetch. ``name`` is generated by the app, never taken
    from a request or a server's answer."""

    url: str
    name: str
    sha512: str | None = None
    sha256: str | None = None
    sha1: str | None = None
    md5: str | None = None
    size: int | None = None
    # When False, a source that publishes no checksum is refused instead
    # of recorded as unverified.
    allow_unverified: bool = True
    max_bytes: int = MAX_FILE_BYTES

    def expected(self) -> tuple[str, str] | None:
        for algorithm in ALGORITHMS:
            value = getattr(self, algorithm)
            if value:
                return algorithm, str(value).strip().lower()
        return None


@dataclass
class FetchedFile:
    path: Path
    size: int
    sha256: str
    verified: bool
    checked_with: str | None  # the algorithm checked, None when unverified
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.path.name,
            "size": self.size,
            "sha256": self.sha256,
            "verified": self.verified,
            "checked_with": self.checked_with,
            "source": self.source,
        }


def check_url(url: str) -> str:
    """Return the URL if it is HTTPS to an allowed host, else raise."""
    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https":
        raise DownloadError("Only secure (https) downloads are allowed.")
    host = (parsed.hostname or "").lower()
    if host and host == _panel_host.get():
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            raise DownloadError("That panel address isn't allowed.")
        if parsed.path != PANEL_PATH and not parsed.path.startswith(PANEL_PATH + "/"):
            raise DownloadError(f"Only the panel's client API can be called on {host}.")
        return url
    if host not in ALLOWED_HOSTS:
        raise DownloadError(
            f"Downloads from {host or 'that address'} aren't allowed. "
            "Only official Minecraft, mod loader, Modrinth, Hangar, CurseForge, Java, "
            "Tailscale and this app's own sites are."
        )
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise DownloadError("That download address isn't allowed.")
    prefixes = GITHUB_PATHS.get(host)
    repo = _link_repo.get()
    if prefixes is not None and repo:
        prefixes = (*prefixes, f"/repos/{repo}/releases", f"/{repo}/releases/download/")
    if prefixes is not None and not any(parsed.path.startswith(p) for p in prefixes):
        raise DownloadError(
            "Only this app's own releases and Temurin's files can be downloaded from GitHub."
        )
    prefixes = SHARED_HOST_PATHS.get(host)
    if prefixes is not None and not any(parsed.path.startswith(p) for p in prefixes):
        raise DownloadError(f"That file can't be downloaded from {host}.")
    return url


def source_name(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _client(timeout: float = 60.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=20.0),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=False,  # redirects are followed by hand, host by host
        transport=TRANSPORT,
    )


def _plain_status(status: int, host: str) -> str:
    if status == 404:
        return f"{host} doesn't have that file (it may have been removed)."
    if status == 429:
        return f"{host} is busy and asked us to slow down. Try again in a minute."
    if status in (401, 403):
        return f"{host} refused the download."
    if status >= 500:
        return f"{host} has a problem right now. Try again later."
    return f"{host} refused the request (error {status})."


async def _send(
    client: httpx.AsyncClient,
    url: str,
    stream: bool = False,
    headers: dict | None = None,
    method: str = "GET",
    content: bytes | None = None,
    files: dict | None = None,
) -> tuple[httpx.Response, str]:
    """GET (or POST ``content``, or a multipart form of ``files``, to)
    ``url``, following up to five redirects between allowed hosts. A sign-in
    token never follows a redirect."""
    for _ in range(6):
        check_url(url)
        request = client.build_request(method, url, headers=headers, content=content, files=files)
        try:
            response = await client.send(request, stream=stream)
        except httpx.TimeoutException as exc:
            raise DownloadError(f"{source_name(url)} took too long to answer.") from exc
        except httpx.HTTPError as exc:
            raise DownloadError(
                f"Couldn't reach {source_name(url)}. Check the PC's internet connection."
            ) from exc
        if response.has_redirect_location:
            location = response.headers.get("location", "")
            await response.aclose()
            url = urljoin(url, location)
            headers = {
                k: v
                for k, v in (headers or {}).items()
                if k.lower() not in ("authorization", "x-tebex-secret", "x-apikey")
            }
            method, content, files = "GET", None, None
            continue
        # 304: unchanged since the ETag asked with (fetch_if_changed).
        if response.status_code >= 300 and response.status_code != 304:
            await response.aclose()
            error = DownloadNotFound if response.status_code == 404 else DownloadError
            failed = error(_plain_status(response.status_code, source_name(url)))
            failed.status = response.status_code
            raise failed
        return response, url
    raise DownloadError(
        f"{source_name(url)} kept sending the download somewhere else, so it was stopped."
    )


async def _read(response: httpx.Response, final: str, max_bytes: int) -> bytes:
    try:
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > max_bytes:
                raise DownloadError(f"{source_name(final)} sent more data than expected.")
        return bytes(data)
    finally:
        await response.aclose()


async def fetch_bytes(url: str, max_bytes: int = MAX_LIST_BYTES, **request: Any) -> bytes:
    """``request``: ``headers``, ``method`` and ``content``, as _send takes them."""
    async with _client() as client:
        response, final = await _send(client, url, stream=True, **request)
        return await _read(response, final, max_bytes)


async def fetch_if_changed(
    url: str, etag: str | None, max_bytes: int = MAX_LIST_BYTES
) -> tuple[bytes | None, str | None]:
    """(the answer, its ETag), or (None, etag) when the site says nothing
    changed since the answer with that ETag."""
    async with _client() as client:
        headers = {"If-None-Match": etag} if etag else None
        response, final = await _send(client, url, stream=True, headers=headers)
        if response.status_code == 304:
            await response.aclose()
            return None, etag
        new_etag = response.headers.get("etag")
        return await _read(response, final, max_bytes), new_etag


async def fetch_json(url: str, max_bytes: int = MAX_LIST_BYTES, **request: Any) -> Any:
    data = await fetch_bytes(url, max_bytes, **request)
    try:
        import json

        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DownloadError(f"{source_name(url)} sent an answer that couldn't be read.") from exc


async def fetch_text(url: str, max_bytes: int = MAX_LIST_BYTES) -> str:
    data = await fetch_bytes(url, max_bytes)
    return data.decode("utf-8", errors="replace")


async def download(
    spec: FileSpec,
    folder: Path,
    job: JobHandle | None = None,
    label: str | None = None,
    report: Callable[[int, int | None], None] | None = None,
) -> FetchedFile:
    """Fetch ``spec`` into ``folder`` under ``spec.name``. The file appears
    there only once it is complete and its checksum matched. ``report``
    (used by the installer) gets real bytes done and the total, when known."""
    from .security.paths import safe_join

    expected = spec.expected()
    if expected is None and not spec.allow_unverified:
        raise DownloadError(
            f"{source_name(spec.url)} doesn't publish a checksum for this file, "
            "so it can't be checked. Nothing was installed."
        )
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    target = safe_join(folder, spec.name)
    temp = target.with_name(f".{target.name}.part")
    digests = {"sha256": hashlib.sha256()}
    if expected and expected[0] != "sha256":
        digests[expected[0]] = hashlib.new(expected[0])
    if job:
        job.step(label or f"Downloading {spec.name}", total=spec.size, unit="bytes")
    size = 0
    try:
        async with _client(timeout=120.0) as client:
            response, final = await _send(client, spec.url, stream=True)
            try:
                total = spec.size
                length = response.headers.get("content-length")
                if total is None and length and length.isdigit():
                    total = int(length)
                    if job:
                        job.set_total(total, "bytes")
                # Opened and written in a worker thread, so a slow disk
                # never blocks the event loop while a large jar streams in.
                fh = await asyncio.to_thread(temp.open, "wb")
                try:
                    async for chunk in response.aiter_bytes(CHUNK):
                        size += len(chunk)
                        if size > spec.max_bytes:
                            raise DownloadError(
                                f"{spec.name} is bigger than the "
                                f"{spec.max_bytes // (1024 * 1024)} MB limit."
                            )
                        await asyncio.to_thread(fh.write, chunk)
                        for digest in digests.values():
                            digest.update(chunk)
                        if job:
                            job.advance(len(chunk))
                        if report:
                            report(size, total)
                finally:
                    await asyncio.to_thread(fh.close)
            finally:
                await response.aclose()
        if spec.size is not None and size != int(spec.size):
            raise DownloadError(
                f"{spec.name} arrived incomplete ({size} of {spec.size} bytes). Try again."
            )
        checked_with = None
        if expected:
            algorithm, value = expected
            if digests[algorithm].hexdigest().lower() != value:
                raise DownloadError(
                    f"{spec.name} didn't match the checksum {source_name(spec.url)} "
                    "published, so it was thrown away. Try again."
                )
            checked_with = algorithm
        if target.suffix.lower() == ".jar":
            await _antivirus(temp, spec.name)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    result = FetchedFile(
        path=target,
        size=size,
        sha256=digests["sha256"].hexdigest(),
        verified=checked_with is not None,
        checked_with=checked_with,
        source=final,
    )
    log.info(
        "downloaded %s from %s (%d bytes, %s)",
        spec.name,
        source_name(final),
        size,
        checked_with or "unverified",
    )
    return result


async def _antivirus(path: Path, name: str) -> None:
    """Refuse a jar Windows antivirus finds something in."""
    from .security import antivirus

    found = await asyncio.to_thread(antivirus.scan_file, path, name)
    if found:
        raise DownloadError(antivirus.refusal(found, name))


async def download_bytes(spec: FileSpec) -> tuple[bytes, FetchedFile]:
    """For small files a caller checks further in memory (a mod jar)."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="mcsc-dl-") as tmp:
        fetched = await download(spec, Path(tmp))
        data = await asyncio.to_thread(fetched.path.read_bytes)
    return data, fetched
