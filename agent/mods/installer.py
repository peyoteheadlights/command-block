"""Adding mods, plugins and datapacks to a server."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..files import write_file
from ..minecraft.properties import FILENAME, FormError, PropertiesFile, world_folder
from ..security.paths import (
    PathSafetyError,
    assert_not_symlink,
    safe_filename,
    safe_join,
)
from .curseforge import Blocked
from .jarinfo import ModInfo, read_mod_jar
from .rules import (
    FILE_EXT,
    JAR_EXT,
    MAX_FILE_BYTES,
    UNKNOWN_FILE,
    AlreadyHere,
    ModError,
    checked,
    datapack_problem,
    is_datapack,
    refuse_flagged,
    refuse_known_bad,
)
from .sources import LABELS, SourceError, split

if TYPE_CHECKING:
    from .manager import ModManager


# How deep required plugins of required plugins are added.
MAX_NEEDS_DEPTH = 6


class ModInstaller:
    """Adds files to one server, from a site or from the PC."""

    def __init__(self, mods: ModManager) -> None:
        self.mods = mods

    def preview_install(self, mod_id_or_slug: str) -> dict[str, Any]:
        existing = self.mods.find_by_id(mod_id_or_slug)
        return {"already_installed": existing.to_dict() if existing else None}

    async def install_from_site(
        self,
        project: str,
        user: str,
        version_id: str | None = None,
        minecraft_version: str | None = None,
        allow_replace: bool = False,
        install_dependencies: bool = False,
        depth: int = 0,
    ) -> dict[str, Any]:
        """Download and install a mod or plugin from Modrinth, or from
        Hangar, CurseForge or SpigotMC when ``project`` is "hangar:<id>",
        "curseforge:<id>" or "spiget:<id>". Returns what changed. A CurseForge mod its author
        keeps from other apps is put under "Needs you" (Blocked)."""
        self.mods.require_content()
        self.mods.require_server_offline(f"install a {self.mods.word}")
        source, plain = split(project)
        if source == "github":
            raise ModError("Add a file from GitHub with Add from a link.")
        site = self.mods.site(source)
        version = await self._pick_version(site, project, version_id, minecraft_version)

        filename = version["file"]["filename"]
        target = safe_join(self.mods.mods_dir, filename, allowed_extensions=JAR_EXT)
        if target.exists() and not allow_replace:
            raise ModError(
                f"{filename} is already in the {self.mods.server_type.content} folder, so nothing "
                "was changed. Use Update, or confirm that you want to replace it."
            )

        try:
            data, filename, sha256 = await self.mods.download(site, version)
        except Blocked as exc:
            self.mods.need_you(exc.need)
            raise
        installed, replaced = await self.mods.change(
            self._place_download, target, filename, data, sha256, version["file"]["url"], depth
        )
        self.mods.record(
            "install",
            user,
            installed,
            new_version=installed.version,
            source=version["file"]["url"],
            sha256=sha256,
            detail=f"{LABELS[source]} {version['version_number']} ({version['release_type']})",
        )
        self.mods.remember(
            installed.mod_id,
            source,
            {**version, "project_id": version.get("project_id") or plain},
            sha256=installed.sha256,
        )
        self.mods.done_needing(version.get("project_id") or plain)
        await self.mods.emit(
            "mod_installed",
            f"Installed {installed.name} {installed.version}",
            level="success",
            mod=installed.to_dict(),
            source=source,
        )
        return {
            "installed": installed.to_dict(),
            **self._not_loaded_yet(),
            "compatibility": self.mods.compatibility_verdict(version, installed),
            "replaced": replaced,
            "sha256": sha256,
            "source": version["file"]["url"],
            "release_type": version["release_type"],
            **checked(source),
            **await self._needs_report(source, version, user, install_dependencies, depth),
        }

    def _place_download(
        self, target: Path, filename: str, data: bytes, sha256: str, url: str, depth: int
    ) -> tuple[ModInfo, dict[str, Any] | None]:
        """Check a downloaded jar and put it in the folder. Returns it, and
        the one it replaced."""
        refuse_known_bad(data, filename)
        self.mods.require_server_offline(f"install a {self.mods.word}")
        twin = next(
            (m for m in self.mods.scan() if m.sha256 == sha256 and m.path != str(target)), None
        )
        if twin:
            # The same file from the other site, or under another name.
            raise ModError(
                f"That file is already installed as {twin.filename}, so nothing was changed."
            )
        with self._part_file(filename, data) as temp:
            info = read_mod_jar(temp, compute_hash=False)
            self.mods.check_loader(info)
            here = depth and self.mods.find_by_id(info.mod_id)
            if here:  # a needed mod already brought by a jar from elsewhere
                raise AlreadyHere(f"{info.mod_id} is already installed as {here.filename}.")
            replaced = None
            if target.exists():
                assert_not_symlink(target)
                replaced = self._take_out(target, source="replaced-on-install").to_dict()
            self.mods.place_jar(temp, target)
        installed = read_mod_jar(target)
        installed.sha256 = sha256
        self.mods.archive(target, installed, source=url)
        return installed, replaced

    async def _pick_version(
        self, site: Any, project: str, version_id: str | None, minecraft_version: str | None
    ) -> dict[str, Any]:
        """The version asked for, or the newest one that fits this server."""
        mc_version = minecraft_version or self.mods.server.mc_version
        kind = self.mods.server_type.name
        version: dict[str, Any] | None
        if version_id:
            version = await site.version(version_id)
        else:
            version = await site.latest_for(split(project)[1], mc_version)
        if not version:
            raise ModError(
                f"There's no {kind} version of '{project}'"
                + (f" for Minecraft {mc_version}." if mc_version else ".")
            )
        if mc_version and mc_version not in version["game_versions"]:
            raise ModError(
                f"{version['version_number']} is for Minecraft "
                f"{', '.join(version['game_versions'][:6])}, not {mc_version}. "
                "Pick another version."
            )
        if not self.mods.server_type.accepts_any([loader.lower() for loader in version["loaders"]]):
            raise ModError(
                f"That file is for {', '.join(version['loaders'])}, not {kind}, "
                "so it wasn't installed."
            )
        return version

    @contextmanager
    def _part_file(self, filename: str, data: bytes) -> Iterator[Path]:
        """The new jar under a temporary name in the mods folder, so it can be
        read before it takes its place. Always gone afterwards."""
        temp = self.mods.mods_dir / f".{filename}.part"
        temp.write_bytes(data)
        try:
            yield temp
        finally:
            temp.unlink(missing_ok=True)

    def _take_out(self, target: Path, source: str) -> ModInfo:
        """Save a copy of the jar that is about to be replaced, then remove it."""
        old = read_mod_jar(target)
        self.mods.archive(target, old, source=source)
        with self.mods.letting_go(target):
            target.unlink()
        return old

    def _not_loaded_yet(self) -> dict[str, str]:
        """Writing a jar into the folder is not the same as the server loading
        it. That is only known once the server has started and reported it, so
        it stays unverified until then."""
        return {
            "loaded_by_minecraft": "not verified",
            "loaded_detail": (
                f"The file is in the {self.mods.server_type.content} folder. Start the server "
                "to find out whether it loads."
            ),
        }

    async def _needs_report(
        self, source: str, version: dict[str, Any], user: str, install: bool, depth: int
    ) -> dict[str, Any]:
        """What the new file needs beside it, after adding those when
        ``install`` is on."""
        listed = version.get("dependencies") or []
        report: dict[str, Any] = {
            "dependencies_installed": [],
            # Hangar's: the ones not on Hangar (a link the owner clicks; never
            # downloaded) and the optional ones (listed, not added).
            "dependencies_links": [
                {"name": d.get("name"), "url": d["url"], "required": d["type"] == "required"}
                for d in listed
                if d.get("url") and not d.get("project_id")
            ],
            "dependencies_optional": [
                {"name": d.get("name"), "project": d["project_id"]}
                for d in listed
                if d["type"] == "optional" and d.get("project_id")
            ],
            "needs_you": [],
        }
        if source in ("hangar", "curseforge"):
            needs = [
                d
                for d in listed
                if d["type"] == "required"
                and d.get("project_id")
                and not await asyncio.to_thread(self._has, d)
            ]
            if install:
                done = await self._add_needs(needs, user, depth)
                report["dependencies_installed"] = [r for r in done if r["result"] == "installed"]
                report["dependencies_failed"] = [r for r in done if r["result"] == "failed"]
                report["needs_you"] = [r["need"] for r in done if r["result"] == "needs_you"]
                needs = [d for d in needs if not await asyncio.to_thread(self._has, d)]
            report["dependencies_required"] = [
                {"mod_id": d["project_id"], "title": d.get("name"), "installed": False}
                for d in needs
            ]
        # Modrinth's are planned from this version's metadata and installed
        # through the same verified path; see dependencies.py.
        elif install:
            outcome = await self.mods.deps.install(None, user)
            results = outcome["results"]
            report["dependencies_installed"] = [r for r in results if r["result"] == "installed"]
            report["dependencies_failed"] = [r for r in results if r["result"] == "failed"]
            report["dependencies_required"] = [
                {"mod_id": g["mod_id"], "title": g["name"], "installed": False}
                for g in outcome["still_missing"]
            ]
        else:
            report["dependencies_required"] = [
                {
                    "mod_id": g["mod_id"],
                    "title": g["name"],
                    "installed": False,
                    "range_text": g["range_text"],
                }
                for g in (await asyncio.to_thread(self.mods.deps.analyse))["items"]
                if g["status"] == "missing" and g["kind"] == "required"
            ]
        return report

    def _has(self, need: dict[str, Any]) -> bool:
        """Whether a required add-on is here already: added from that
        project, or a jar of that name."""
        name = str(need.get("name") or "").lower()
        site = split(need["project_id"])[0]
        return any(
            mod.mod_id.lower() == name or self.mods.origin(mod) == (site, need["project_id"])
            for mod in self.mods.scan()
        )

    async def _add_needs(
        self, needs: list[dict[str, Any]], user: str, depth: int
    ) -> list[dict[str, Any]]:
        """Add each required Hangar plugin or CurseForge mod, with a version
        that fits this server, and theirs in turn. One that fails is
        reported, not hidden; one its author keeps from other apps waits
        under "Needs you" while the rest go ahead."""
        results: list[dict[str, Any]] = []
        for need in needs:
            title = need.get("name") or need["project_id"]
            if await asyncio.to_thread(self._has, need):  # added for another one just now
                continue
            if depth >= MAX_NEEDS_DEPTH:
                results.append(
                    {
                        "title": title,
                        "result": "failed",
                        "detail": "The chain of needs is too long.",
                    }
                )
                continue
            try:
                got = await self.install_from_site(
                    need["project_id"], user, install_dependencies=True, depth=depth + 1
                )
            except AlreadyHere:
                continue
            except Blocked as exc:
                results.append({"title": exc.need["name"], "result": "needs_you", "need": exc.need})
                continue
            except (ModError, SourceError, PathSafetyError) as exc:
                results.append({"title": title, "result": "failed", "detail": str(exc)})
                continue
            installed = got["installed"]
            results.append(
                {
                    "title": installed.get("name") or title,
                    "result": "installed",
                    "version": installed["version"],
                }
            )
            results += got["dependencies_installed"] + got.get("dependencies_failed", [])
            results += [
                {"title": n["name"], "result": "needs_you", "need": n} for n in got["needs_you"]
            ]
        return results

    async def install_local_file(
        self,
        filename: str,
        data: bytes,
        user: str,
        allow_replace: bool = False,
        source: str = "file",
        version: dict[str, Any] | None = None,
        ask_first: bool = False,
    ) -> dict[str, Any]:
        """Install a jar or datapack from the PC, or from a GitHub link
        (``source`` and ``version`` say where it came from). Same rules as
        a Modrinth install; it is read to check it fits this server first.
        ``ask_first``: a jar no site lists. Every check runs, then it stops
        with the warning to confirm, and nothing is written."""
        self.mods.require_server_offline(f"install a {self.mods.word}")
        safe_filename(filename, FILE_EXT)
        if not data.startswith(b"PK"):
            raise ModError("That file isn't a .jar or .zip file.")
        if len(data) > MAX_FILE_BYTES:
            raise ModError("That file is bigger than the 300 MB limit.")
        await asyncio.to_thread(refuse_known_bad, data, filename)
        if is_datapack(data):
            return await self._install_datapack(filename, data, user, allow_replace, source)
        self.mods.require_content()
        if filename.lower().endswith(".zip"):
            raise ModError(
                f"{filename} can't be added. "
                + (
                    datapack_problem(data)
                    or f"It's a {self.mods.word}, so its name has to end in .jar."
                )
            )
        target = safe_join(self.mods.mods_dir, filename, allowed_extensions=JAR_EXT)
        if target.exists() and not allow_replace:
            raise ModError(f"{filename} is already there, so nothing was changed.")
        await refuse_flagged(data, filename)
        where = (version or {}).get("file", {}).get("url") or "upload"
        installed = await self.mods.change(
            self._place_upload,
            target,
            data,
            allow_replace,
            ask_first,
            "uploaded" if source == "file" else where,
        )
        self.mods.record("install", user, installed, source=where, detail=f"Added {filename}")
        self.mods.remember(installed.mod_id, source, version, sha256=installed.sha256)
        if source == "curseforge" and version:
            self.mods.done_needing(version["project_id"])
        await self.mods.emit(
            "mod_installed",
            f"Installed {installed.name} {installed.version} from {LABELS[source]}",
            level="success",
            mod=installed.to_dict(),
            source=source,
        )
        return {
            "installed": {**installed.to_dict(), "kind": self.mods.word},
            "source": source,
            **checked(source),
            **self._not_loaded_yet(),
        }

    def _place_upload(
        self, target: Path, data: bytes, allow_replace: bool, ask_first: bool, source: str
    ) -> ModInfo:
        """Check a jar from the PC and put it in the folder."""
        self.mods.require_server_offline(f"install a {self.mods.word}")
        if target.exists() and not allow_replace:
            raise ModError(f"{target.name} is already there, so nothing was changed.")
        with self._part_file(target.name, data) as temp:
            self.mods.check_loader(read_mod_jar(temp, compute_hash=True))
            if ask_first:
                raise FormError(
                    {"confirm": UNKNOWN_FILE, "sha512": hashlib.sha512(data).hexdigest()}
                )
            if target.exists():
                self._take_out(target, source="replaced-on-upload")
            self.mods.place_jar(temp, target)
        installed = read_mod_jar(target)
        self.mods.archive(target, installed, source=source)
        return installed

    @property
    def datapacks_dir(self) -> Path:
        """The main world's datapacks folder (Paper's split layout keeps
        its datapacks there too)."""
        props = self.mods.config.server_dir / FILENAME
        values = PropertiesFile.read(props).values() if props.is_file() else {}
        return (
            world_folder(self.mods.config.server_dir, values, self.mods.server_type) / "datapacks"
        )

    async def _install_datapack(
        self, filename: str, data: bytes, user: str, allow_replace: bool, source: str
    ) -> dict[str, Any]:
        if self.mods.server_type.edition != "java":
            raise ModError(f"{self.mods.server_type.name} servers don't use Java datapacks.")
        folder = self.datapacks_dir
        if not filename.lower().endswith(".zip"):
            raise ModError(f"{filename} is a datapack, so its name has to end in .zip.")
        folder.mkdir(parents=True, exist_ok=True)
        target = safe_join(folder, filename, allowed_extensions={".zip"})
        if target.exists() and not allow_replace:
            raise ModError(f"{filename} is already in the world's datapacks folder.")
        write_file(target, data)
        name = Path(filename).stem
        self.mods.record(
            "install",
            user,
            mod_id=name.lower(),
            mod_name=name,
            source="upload" if source == "file" else source,
            sha256=hashlib.sha256(data).hexdigest(),
            detail=f"Datapack {filename} into {folder.parent.name}/datapacks",
        )
        await self.mods.emit(
            "mod_installed", f"Added the datapack {name}", level="success", source=source
        )
        return {
            "installed": {"filename": filename, "name": name, "kind": "datapack"},
            "source": source,
            "checked_by": None,
            "loaded_by_minecraft": "not verified",
            "loaded_detail": (
                f"The datapack is in {folder.parent.name}/datapacks. Minecraft turns it on "
                "when the server starts; /datapack list shows whether it did."
            ),
        }
