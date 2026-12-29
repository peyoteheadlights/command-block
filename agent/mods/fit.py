"""Do the other mods still fit? The "Still fit?" card.

After a mod or plugin is updated, rolled back, added or removed, and after
a Minecraft or loader version change, this looks at what the mods and the
sites say and lists:

- ``needs_change``: mods whose version doesn't fit any more, each with a
  newer version that does (the card's ticked list; "Change these" sends
  them to Update all),
- ``no_fit``: mods that don't fit, with no version to change to,
- ``cant_tell``: mods nothing said anything about either way.

Only declared facts count: the ranges in each jar,
its "breaks" list, the site saying a version is built for this Minecraft
version and loader, and the site's "incompatible" links. Nothing said is
"can't tell", never "fits". It changes nothing.

On a weak mini PC: all Modrinth mods are asked in two calls (by the sha1
the store saved when the file came in), other sites once per mod that
needs it, and only after the last of several quick changes (Update all
updates one mod at a time).
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..events import Event
from . import sides
from .dependencies import PLATFORM_IDS, describe_range, pretty_name
from .jarinfo import ModInfo, range_satisfies
from .modrinth import ModrinthError
from .rules import ModError
from .sources import LABELS, SourceError
from .store import hashes_of

if TYPE_CHECKING:
    from ..core import ServerContext

log = logging.getLogger("msc.mods.fit")

SETTING = "mod_fit"
# The events that start a check, and how long after the last one it runs.
MOD_EVENTS = ("mod_installed", "mod_updated", "mod_rolled_back", "mod_removed")
# A Modpack update counts as a version change: every mod is looked at.
VERSION_EVENTS = ("version_changed", "version_rolled_back", "modpack_updated")
WAIT = 3.0


def empty(about: str = "") -> dict[str, Any]:
    return {"about": about, "needs_change": [], "no_fit": [], "cant_tell": []}


def shown(result: dict[str, Any] | None) -> bool:
    if not result:
        return False
    return any(result[key] for key in ("needs_change", "no_fit", "cant_tell"))


# ---------------------------------------------------------------- when
class Later:
    """Waits for the last of several quick changes, then checks once."""

    def __init__(self, ctx: ServerContext):
        self.ctx = ctx
        self.task: asyncio.Task | None = None
        self.names: list[str] = []
        self.ids: set[str] = set()
        self.everything = False

    def heard(self, event: Event) -> None:
        data = event.data or {}
        if event.type in VERSION_EVENTS:
            self.everything = True
            if data.get("about"):
                self.names.append(str(data["about"]))
            elif data.get("minecraft_version"):
                self.names.append(f"Minecraft {data['minecraft_version']}")
        elif event.type in MOD_EVENTS and data.get("mod"):
            mod = data["mod"]
            self.names.append(f"{mod.get('name') or mod.get('mod_id')} {mod.get('version')}")
            self.ids.add(str(mod.get("mod_id")))
        else:
            return
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = asyncio.create_task(self._run(), name=f"mod-fit-{self.ctx.server_id}")

    async def _run(self) -> None:
        await asyncio.sleep(WAIT)
        names = self.names
        about = names[0] if len(names) == 1 else "these changes"
        await refresh(self.ctx, about, None if self.everything else set(self.ids))
        # Cleared only once checked: a newer change cancels this run and
        # the next run checks these changes too.
        self.names, self.ids, self.everything = [], set(), False

    def stop(self) -> None:
        if self.task:
            self.task.cancel()


async def catch_up(mods) -> None:
    """Modrinth mods installed before the app saved what their version
    doesn't work with (for the "Doing the same job" card): asked all at
    once by the sha1 the store saved, then never again."""
    missing: dict[str, ModInfo] = {}
    for mod in await asyncio.to_thread(mods.scan, use_cache=True):
        if (
            mod.enabled
            and mods.source_of(mod) == "modrinth"
            and "incompatible" not in mods.record_of(mod)
        ):
            missing[(await asyncio.to_thread(_hashes, mods, mod))["sha1"]] = mod
    if not missing:
        return
    try:
        found = await mods.modrinth.installed_versions(list(missing))
    except ModrinthError:
        log.info("couldn't ask Modrinth what older mods don't work with", exc_info=True)
        return
    for sha1, mod in missing.items():
        record = mods.record_of(mod)
        record["incompatible"] = [
            d["project_id"]
            for d in (found.get(sha1) or {}).get("dependencies") or []
            if d.get("type") == "incompatible" and d.get("project_id")
        ]
        mods.db.set_setting(f"mod_source:{mod.mod_id}", record)


async def refresh(ctx: ServerContext, about: str, mod_ids: set[str] | None) -> None:
    """Check, save the answer for the Mods page and tell the apps. A check
    that fails is logged; the card is only cleared, never made up."""
    await catch_up(ctx.mods)
    await sides.catch_up(ctx.mods)
    try:
        result = await check_fit(ctx, about, mod_ids)
    except Exception:
        log.exception("the Still fit? check failed")
        return
    result["checked_at"] = time.time()
    ctx.db.set_setting(SETTING, result if shown(result) else None)
    count = len(result["needs_change"])
    await ctx.bus.publish(
        Event(
            type="mod_fit",
            level="warn" if shown(result) else "info",
            message=(
                f"{count} {ctx.mods.word}{'' if count == 1 else 's'} need a different version "
                f"to go with {about}"
                if count
                else f"Checked the other {ctx.mods.word}s after {about}"
            ),
            data={"shown": shown(result)},
        )
    )


# ---------------------------------------------------------------- check
# A range one jar states on another: who states it, on whom, the range, and
# whether it is a "breaks" range.
Link = tuple[ModInfo, ModInfo, Any, bool]


def _links(installed: list[ModInfo], index: dict[str, ModInfo]) -> list[Link]:
    tops = {id(m) for m in installed}
    links: list[Link] = []
    for mod in installed:
        for dep in mod.dependencies:
            other = index.get(dep.mod_id)
            if dep.kind != "depends" or dep.mod_id in PLATFORM_IDS:
                continue
            if other and id(other) in tops:
                links.append((mod, other, dep, False))
        for bad in mod.breaks:
            other = index.get(bad.mod_id)
            if other and id(other) in tops:
                links.append((mod, other, bad, True))
    return links


def _check_platform(
    mods, installed: list[ModInfo], minecraft: str, wrong: dict[str, list[str]]
) -> set[str]:
    """Adds to ``wrong`` what each jar says about Minecraft and the loader.
    Returns the mods whose jar says this Minecraft version is fine."""
    platform = {**mods.platform_versions(), "minecraft": minecraft}
    pending = mods.server.pending_version or {}
    if pending.get("loader_version") and mods.server_type.loader_mod_id:
        platform[mods.server_type.loader_mod_id] = pending["loader_version"]
    jar_ok: set[str] = set()
    for mod in installed:
        for dep in mod.dependencies:
            target = platform.get(dep.mod_id)
            if dep.kind != "depends" or not target:
                continue
            ok = range_satisfies(target, dep.version_range, dep.syntax)
            if ok is False:
                wrong.setdefault(mod.mod_id, []).append(
                    f"{pretty_name(dep.mod_id).capitalize()} {target} isn't in its range "
                    f"({describe_range(dep.version_range)})"
                )
            elif ok and dep.mod_id == "minecraft":
                jar_ok.add(mod.mod_id)
    return jar_ok


def _check_links(
    links: list[Link],
    just_changed: set[str],
    wrong: dict[str, list[str]],
    unsure: dict[str, list[str]],
) -> None:
    """Adds to ``wrong`` and ``unsure`` what the mods say about each other."""
    for stater, other, dep, breaks in links:
        ok = range_satisfies(other.version, dep.version_range, dep.syntax)
        # The one to change: the one that states the range, unless it was
        # just changed on purpose, then the other one.
        to_change = other if stater.mod_id in just_changed else stater
        if to_change.mod_id in just_changed:
            continue
        said = (
            f"{stater.name} {'breaks with' if breaks else 'needs'} {other.name} "
            + describe_range(dep.version_range)
        )
        if (breaks and ok is not False) or (not breaks and ok is False):
            wrong.setdefault(to_change.mod_id, []).append(f"{said}, and {other.version} is here")
        elif ok is None:
            unsure.setdefault(to_change.mod_id, []).append(
                f"Can't read {stater.name}'s range for {other.name} ({dep.version_range})"
            )


def _row(mod: ModInfo, why: str) -> dict[str, Any]:
    return {
        "mod_id": mod.mod_id,
        "name": mod.name or mod.mod_id,
        "filename": mod.filename,
        "why": why,
    }


def _verdict(
    mod: ModInfo, why: str, site: dict[str, Any], doubt: str | None, minecraft: str
) -> tuple[str, dict[str, Any]]:
    """Which list a mod that doesn't fit goes in, and its row there."""
    if site.get("error"):
        return "cant_tell", _row(mod, f"{why}. {site['error']}")
    candidate = site.get("candidate")
    if not candidate:
        no_other = (
            f"No version for Minecraft {minecraft} yet"
            if site.get("label")
            else "It was added from a file, so there's no other version to pick"
        )
        return "no_fit", _row(mod, f"{why}. {no_other}")
    if doubt:
        return "cant_tell", _row(mod, f"{why}. {doubt}")
    return "needs_change", {
        **_row(mod, why),
        "from": mod.version,
        "to": candidate.get("version_number") or "",
        "version_id": candidate["version_id"],
    }


async def check_fit(
    ctx: ServerContext, about: str, mod_ids: set[str] | None = None
) -> dict[str, Any]:
    """``mod_ids`` None: everything (after a version change); otherwise the
    mods just changed, checked against the mods they state ranges with."""
    mods = ctx.mods
    result = empty(about)
    minecraft = mods.updates.target_version()
    if not minecraft or not mods.server_type.has_content:
        return result  # nothing to check against yet
    result["minecraft_version"] = minecraft
    installed = [m for m in await asyncio.to_thread(mods.scan) if m.enabled]
    index, _ = await asyncio.to_thread(mods.provided, installed)
    links = _links(installed, index)
    wrong: dict[str, list[str]] = {}
    unsure: dict[str, list[str]] = {}
    jar_ok: set[str] = set()
    checking, to_check = installed, links
    if mod_ids is None:
        # Minecraft and the loader only change in a version change.
        jar_ok = _check_platform(mods, installed, minecraft, wrong)
    else:
        linked: set[str] = set()
        for stater, other, _, _ in links:
            if stater.mod_id in mod_ids or other.mod_id in mod_ids:
                linked |= {stater.mod_id, other.mod_id}
        checking = [m for m in installed if m.mod_id in linked]
        to_check = [link for link in links if link[0].mod_id in linked]
    _check_links(to_check, mod_ids or set(), wrong, unsure)

    # Mods that were just changed on purpose are never listed themselves.
    others = [m for m in checking if m.mod_id not in (mod_ids or set())]
    to_ask = [m for m in others if mod_ids is None or m.mod_id in wrong]
    sites = await _ask_sites(mods, to_ask, minecraft)
    for mod in others:
        site = sites.get(mod.mod_id, {})
        problems = list(wrong.get(mod.mod_id, []))
        if site.get("listed") is False:
            problems.append(f"{site['label']} doesn't list {mod.version} for Minecraft {minecraft}")
        if problems:
            candidate = site.get("candidate")
            doubt = _candidate_doubt(mod, candidate, links, installed, mods) if candidate else None
            key, row = _verdict(mod, problems[0], site, doubt, minecraft)
            result[key].append(row)
        elif unsure.get(mod.mod_id):
            result["cant_tell"].append(_row(mod, unsure[mod.mod_id][0]))
        elif mod_ids is None and not (mod.mod_id in jar_ok or site.get("listed")):
            nothing_said = f"Neither it nor its site says it works with Minecraft {minecraft}"
            result["cant_tell"].append(_row(mod, site.get("error") or nothing_said))
    if mod_ids is not None:
        # A check of a few changed mods only adds to the saved card: rows
        # for mods still here that it didn't look at stay.
        keep = {m.mod_id for m in installed} - {m.mod_id for m in checking} - mod_ids
        saved = ctx.db.get_setting(SETTING) or {}
        for key in ("needs_change", "no_fit", "cant_tell"):
            kept = [r for r in saved.get(key) or [] if r["mod_id"] in keep]
            if kept:
                result[key] += kept
                result["about"] = "these changes"
    return result


def _candidate_doubt(
    mod: ModInfo, candidate: dict[str, Any], links, installed: list[ModInfo], mods
) -> str | None:
    """Why the site's newest fitting version might still not fit, from what
    the other mods state about this one and the site's "incompatible"
    links; None when nothing says so."""
    number = candidate.get("version_number") or ""
    for stater, other, dep, breaks in links:
        if other is not mod:
            continue
        ok = range_satisfies(number, dep.version_range, dep.syntax)
        if (ok is True and breaks) or (ok is False and not breaks) or ok is None:
            return (
                f"Can't tell if {number} fits {stater.name}'s range "
                f"({describe_range(dep.version_range)})"
            )
    projects = {mods.origin(m)[1]: m for m in installed if m is not mod}
    for dep in candidate.get("dependencies") or []:
        other = projects.get(dep.get("project_id"))
        if dep.get("type") == "incompatible" and other:
            return f"Its site says {number} doesn't work with {other.name}"
    return None


async def _ask_sites(mods, wanted: list[ModInfo], minecraft: str) -> dict[str, dict[str, Any]]:
    """For each mod: ``label`` (its site), ``listed`` (True or False when
    the site says whether the installed file is for this Minecraft version,
    None when it doesn't say), ``candidate`` (the newest fitting version
    that isn't the installed file) and ``error`` (the site couldn't be
    asked). A mod from a file gets an empty answer."""
    found: dict[str, dict[str, Any]] = {}
    on_modrinth: dict[str, ModInfo] = {}
    others: list[tuple[ModInfo, str, str]] = []
    for mod in wanted:
        source, project = mods.origin(mod)
        if source == "file" or not project:
            continue
        found[mod.mod_id] = {"label": LABELS.get(source, source)}
        if source == "modrinth":
            on_modrinth[(await asyncio.to_thread(_hashes, mods, mod))["sha1"]] = mod
        else:
            others.append((mod, source, project))

    if on_modrinth:
        sha1s = list(on_modrinth)
        try:
            now = await mods.modrinth.installed_versions(sha1s)
            newest = await mods.modrinth.fitting_versions(sha1s, minecraft)
        except ModrinthError as exc:
            for mod in on_modrinth.values():
                found[mod.mod_id]["error"] = str(exc)
        else:
            for sha1, mod in on_modrinth.items():
                answer = found[mod.mod_id]
                if sha1 in now:
                    answer["listed"] = minecraft in now[sha1]["game_versions"] and bool(
                        set(now[sha1]["loaders"]) & set(mods.modrinth.loaders)
                    )
                fit = newest.get(sha1)
                if fit and fit["file"].get("sha1") != sha1:
                    answer["candidate"] = fit
                if fit and fit["file"].get("sha1") == sha1:
                    answer["listed"] = True

    for mod, source, project in others:
        answer = found[mod.mod_id]
        try:
            site = mods.site(source)
            versions = (
                await site.versions(project, minecraft)
                if hasattr(site, "versions")
                else [
                    v for v in [await site.latest_for(project, minecraft, like=mod.filename)] if v
                ]
            )
        except (SourceError, ModError) as exc:
            answer["error"] = str(exc)
            continue
        hashes = await asyncio.to_thread(_hashes, mods, mod)
        mine = [v for v in versions if _same_file(hashes, v)]
        if hasattr(site, "versions"):
            answer["listed"] = bool(mine)
        elif mine:
            answer["listed"] = True
        releases = [v for v in versions if v.get("release_type") == "release"] or versions
        if releases and not _same_file(hashes, releases[0]):
            answer["candidate"] = releases[0]
    return found


def _hashes(mods, mod: ModInfo) -> dict[str, Any]:
    """The installed file's hashes as the store saved them when it came in;
    read from the file only for a jar that never went through the store."""
    row = mod.sha256 and mods.store.db.query_one(
        "SELECT sha256, sha1, sha512 FROM stored_files WHERE sha256 = ?", (mod.sha256,)
    )
    return dict(row) if row else hashes_of(Path(mod.path))


def _same_file(hashes: dict[str, Any], version: dict[str, Any]) -> bool:
    """Is ``version``'s file the installed one? Told by a hash the site
    published, never by the version's name."""
    file = version.get("file") or {}
    for algorithm in ("sha512", "sha256", "sha1"):
        if file.get(algorithm) and hashes.get(algorithm):
            return str(file[algorithm]).lower() == hashes[algorithm]
    return False
