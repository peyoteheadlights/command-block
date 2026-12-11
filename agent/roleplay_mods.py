"""Roleplay features that need a plugin or mod (Jobs needs Jobs Reborn on
Paper, JobsAddon on Fabric and NeoForge; Land claims, Player shops and
Towns need GriefPrevention or Open Parties and Claims, QuickShop-Hikari and
KingdomsX).

Turning one on first answers with a download card: one row per file to add,
with its size, license and source, and whether players must install it
too. Nothing is downloaded or run until the owner presses Install, and
Install goes through the same download, checksum and jar scanner path as
the Mods tab. When any file fails, the ones added in that run come out again
and the feature stays off.

Which files a feature uses, and which of those it added, is kept in the
"roleplay_mods" setting. Turning the feature off turns off the files it
added (unless another mod needs them), so they leave the auto-made modpack
and Required to join. Their data folders are kept.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import roleplay
from .mods.dependencies import modrinth_slug_for
from .mods.manager import AlreadyHere
from .mods.sources import LABELS, split

if TYPE_CHECKING:
    from .core import ServerContext
    from .mods.jarinfo import ModInfo

CARD_TTL = 30 * 60
MOST_DEPENDENCIES = 8
SETTING = "roleplay_mods"


@dataclass(frozen=True)
class Needed:
    project: str  # "spiget:<id>" or a Modrinth slug
    name: str
    sentence: str
    mod_ids: tuple[str, ...]  # the id its jar gives itself
    license: str | None = None  # None: read from Modrinth
    page: str | None = None  # None: read from Modrinth


# By feature, then by what the server adds on.
NEEDED: dict[str, dict[str, tuple[Needed, ...]]] = {
    "jobs": {
        "plugins": (
            Needed(
                "spiget:4216",
                "Jobs Reborn",
                "Gives players jobs that level up and pay them as they play.",
                ("jobs",),
                "Apache-2.0 or GPL-3.0",
                "https://www.spigotmc.org/resources/4216/",
            ),
            Needed(
                "spiget:87610",
                "CMILib",
                "A library Jobs Reborn needs to run.",
                ("cmilib",),
                "Not stated",
                "https://www.spigotmc.org/resources/87610/",
            ),
        ),
        "mods": (
            Needed(
                "jobsaddon",
                "JobsAddon",
                "Gives players jobs that level up as they play.",
                ("jobsaddon",),
            ),
        ),
    },
    "land_claims": {
        "plugins": (
            Needed(
                "griefprevention",
                "GriefPrevention",
                "Lets players claim land with a golden shovel so others can't grief it.",
                ("griefprevention",),
            ),
        ),
        "mods": (
            Needed(
                "open-parties-and-claims",
                "Open Parties and Claims",
                "Lets players claim chunks and make parties to share them.",
                ("openpartiesandclaims",),
            ),
        ),
    },
    "player_shops": {
        "plugins": (
            Needed(
                "quickshop-hikari",
                "QuickShop-Hikari",
                "Lets players turn a chest into a shop that sells or buys items.",
                ("quickshop-hikari",),
            ),
        ),
    },
    "towns": {
        "plugins": (
            Needed(
                "kingdomsx",
                "KingdomsX",
                "Lets players found towns (kingdoms), invite others and claim land for them.",
                ("kingdoms", "kingdomsx"),
            ),
        ),
    },
}

# Cards waiting for Install or Cancel, by id. Kept in memory only: a card
# from before the agent restarted is simply shown again.
_cards: dict[str, dict[str, Any]] = {}


def needed(ctx: ServerContext, key: str) -> tuple[Needed, ...]:
    return NEEDED.get(key, {}).get(ctx.config.server_type.content or "", ())


def size_text(size: Any) -> str:
    if not isinstance(size, int) or size <= 0:
        return "Not stated"
    if size < 1024**2:
        return f"{max(size // 1024, 1)} KB"
    return f"{size / 1024**2:.1f} MB"


def _matches(ctx: ServerContext, mod: ModInfo, ids: set[str]) -> bool:
    _, project = ctx.mods.origin(mod)
    return bool(
        {mod.mod_id.lower(), modrinth_slug_for(mod.mod_id.lower()), str(project or "")} & ids
    )


def _jar(ctx: ServerContext, ids: set[str]) -> ModInfo | None:
    """The installed jar (on or off) that is one of ``ids``. One that's on wins."""
    found = [m for m in ctx.mods.scan() if _matches(ctx, m, ids)]
    return next((m for m in found if m.enabled), found[0] if found else None)


def _row(feature: roleplay.Feature, name: str, sentence: str, **more: Any) -> dict[str, Any]:
    return {"name": name, "sentence": sentence, "feature": feature.name, **more}


async def card(ctx: ServerContext, key: str) -> dict[str, Any] | None:
    """The download card for turning ``key`` on, or None when everything it
    needs is already here and on. Asks the sites, downloads nothing."""
    feature = roleplay.FEATURES[key]
    wants = needed(ctx, key)
    if not wants:
        return None
    mc = ctx.server.mc_version
    if not mc:
        raise roleplay.RoleplayError(
            f"Start {ctx.name} once so Command Block can read its Minecraft version."
        )
    rows: list[dict[str, Any]] = []
    problem = None
    queue: list[tuple[Needed | str, int]] = [(w, 0) for w in wants]
    seen: set[str] = set()
    while queue:
        want, depth = queue.pop(0)
        if isinstance(want, Needed):
            ids = {want.project, *want.mod_ids, split(want.project)[1]}
            project = want.project
        else:  # a Modrinth project id a mod needs
            ids, project = {want}, want
        if ids & seen:
            continue
        source, plain = split(project)
        info: dict[str, Any] = {}
        if source == "modrinth":
            info = await ctx.mods.modrinth.project(plain)
            ids |= {str(info.get("slug") or ""), str(info.get("project_id") or "")} - {""}
        seen |= ids
        name = want.name if isinstance(want, Needed) else str(info.get("title") or plain)
        sentence = want.sentence if isinstance(want, Needed) else str(info.get("description") or "")
        jar = _jar(ctx, ids)
        if jar is not None and jar.enabled:
            rows.append(_row(feature, name, sentence, state="here", mod_id=jar.mod_id))
            continue
        common = {
            "license": (want.license if isinstance(want, Needed) else None)
            or info.get("license")
            or "Not stated",
            "source": LABELS[source],
            "page": (want.page if isinstance(want, Needed) else None) or info.get("page"),
            "players_need": info.get("client_side") == "required",
        }
        if jar is not None:  # here but turned off: Install turns it on again
            rows.append(
                _row(
                    feature,
                    name,
                    sentence,
                    state="turn_on",
                    mod_id=jar.mod_id,
                    filename=jar.filename,
                    size=size_text(jar.size_bytes),
                    **common,
                )
            )
            continue
        version = await ctx.mods.site(source).latest_for(plain, mc)
        if not version:
            problem = (
                f"{name} has no version for Minecraft {mc} on {LABELS[source]} yet, so "
                f"{feature.name} can't be turned on here."
            )
            break
        file = version["file"]
        rows.append(
            _row(
                feature,
                name,
                sentence,
                state="download",
                project=project,
                version_id=version["version_id"],
                version=version["version_number"],
                size=file.get("size_text") or size_text(file.get("size")),
                **common,
            )
        )
        if depth < 3:
            queue += [
                (d["project_id"], depth + 1)
                for d in version.get("dependencies") or []
                if d.get("type") == "required" and d.get("project_id")
            ]
        if len(rows) > len(wants) + MOST_DEPENDENCIES:
            problem = f"{name} needs more mods than Command Block adds for you."
            break
    if problem is None and all(r["state"] == "here" for r in rows):
        return None
    _drop_old()
    card_id = secrets.token_urlsafe(12)
    made = {
        "id": card_id,
        "server_id": ctx.server_id,
        "feature": key,
        "name": feature.name,
        "made_at": time.time(),
        "problem": problem,
        "mods": [r for r in rows if r["state"] != "here"],
        "already_here": [r for r in rows if r["state"] == "here"],
    }
    _cards[card_id] = made
    return shown(made)


def shown(made: dict[str, Any]) -> dict[str, Any]:
    """The card as the apps show it: no version ids or file names."""
    hidden = ("project", "version_id", "filename")
    return {
        "id": made["id"],
        "feature": made["feature"],
        "name": made["name"],
        "problem": made["problem"],
        "mods": [{k: v for k, v in r.items() if k not in hidden} for r in made["mods"]],
        "already_here": [r["name"] for r in made["already_here"]],
    }


def _drop_old() -> None:
    now = time.time()
    for old in [k for k, c in _cards.items() if now - c["made_at"] > CARD_TTL]:
        del _cards[old]


def take(ctx: ServerContext, key: str, card_id: str) -> dict[str, Any]:
    """The card Install was pressed on, once."""
    _drop_old()
    made = _cards.get(card_id)
    if made is None or made["server_id"] != ctx.server_id or made["feature"] != key:
        raise roleplay.RoleplayError(
            "That download card has run out. Turn the feature on again to see a new one."
        )
    if made["problem"]:
        raise roleplay.RoleplayError(made["problem"])
    del _cards[card_id]
    return made


def uses(ctx: ServerContext) -> dict[str, dict[str, list[str]]]:
    """{feature: {"uses": mod ids, "added": the ones it added or turned on}}."""
    return ctx.db.get_setting(SETTING) or {}


async def install(ctx: ServerContext, key: str, card_id: str, user: str) -> None:
    """Adds what the card lists and turns the feature on. Run as a mod
    change (the server must be stopped). On any failure the files added or
    turned on in this run come out again and the feature stays off."""
    made = take(ctx, key, card_id)
    feature = roleplay.FEATURES[key]
    if (reason := roleplay.why_not(ctx, feature)) is not None:
        raise roleplay.RoleplayError(f"{feature.name} can't run on {ctx.name}: {reason}")
    ctx.mods.require_server_offline(f"add what {feature.name} needs")
    added: list[str] = []  # file names to take out again on a failure
    turned_on: list[str] = []
    ids = [r["mod_id"] for r in made["already_here"]]
    mine: list[str] = []
    try:
        for row in made["mods"]:
            if row["state"] == "turn_on":
                done = await ctx.mods.set_enabled(row["filename"], True, user)
                turned_on.append(done["mod"]["filename"])
                mod_id = row["mod_id"]
            else:
                try:
                    done = await ctx.mods.install_from_site(
                        row["project"], user, version_id=row["version_id"], depth=1
                    )
                except AlreadyHere:  # brought in by a file added just before
                    continue
                added.append(done["installed"]["filename"])
                mod_id = done["installed"]["mod_id"]
            ids.append(mod_id)
            mine.append(mod_id)
    except BaseException:
        for filename in added:
            await ctx.mods.remove(filename, user)
        for filename in turned_on:
            await ctx.mods.set_enabled(filename, False, user)
        raise
    saved = uses(ctx)
    before = saved.get(key) or {}
    saved[key] = {
        "uses": sorted(set(ids)),
        "added": sorted(set(mine) | (set(before.get("added") or []) & set(ids))),
    }
    ctx.db.set_setting(SETTING, saved)
    roleplay.turn(ctx, key, True, user)


def note_here(ctx: ServerContext, key: str) -> None:
    """Everything the feature needs was already here: note what it uses."""
    ids = []
    for want in needed(ctx, key):
        jar = _jar(ctx, {want.project, *want.mod_ids, split(want.project)[1]})
        if jar is not None:
            ids.append(jar.mod_id)
    saved = uses(ctx)
    before = saved.get(key) or {}
    saved[key] = {
        "uses": sorted(set(ids) | set(before.get("uses") or [])),
        "added": before.get("added") or [],
    }
    ctx.db.set_setting(SETTING, saved)


def _needed_elsewhere(ctx: ServerContext, mod_id: str, ours: set[str]) -> bool:
    """True when a jar that's on, and not one of ``ours``, needs ``mod_id``."""
    slug = modrinth_slug_for(mod_id)
    for mod in ctx.mods.scan():
        if not mod.enabled or mod.mod_id in ours:
            continue
        if any(
            d.kind == "depends" and modrinth_slug_for(d.mod_id) == slug for d in mod.dependencies
        ):
            return True
    return False


async def turn_off(ctx: ServerContext, key: str, user: str) -> None:
    """Turns the feature off and turns off the files it added, unless
    another mod needs one. Their data folders are kept. Run as a mod change
    when it added files (the server must be stopped)."""
    added = set((uses(ctx).get(key) or {}).get("added") or [])
    feature = roleplay.FEATURES[key]
    if added:
        ctx.mods.require_server_offline(f"turn off {feature.name}")
    for mod_id in sorted(added):
        mod = ctx.mods.find_by_id(mod_id)
        if mod is None or not mod.enabled or _needed_elsewhere(ctx, mod_id, added):
            continue
        await ctx.mods.set_enabled(mod.filename, False, user)
    roleplay.turn(ctx, key, False, user)


def needs_files(ctx: ServerContext, key: str) -> bool:
    """True when turning ``key`` off changes files (so the server must be off)."""
    return key in roleplay.turned_on(ctx) and bool((uses(ctx).get(key) or {}).get("added"))


def users_of(ctx: ServerContext, mod_id: str) -> list[roleplay.Feature]:
    """The features that are on and use this mod."""
    on = roleplay.turned_on(ctx)
    return [
        roleplay.FEATURES[key]
        for key, used in uses(ctx).items()
        if key in on and key in roleplay.FEATURES and mod_id in (used.get("uses") or [])
    ]


def used_by(ctx: ServerContext) -> dict[str, list[str]]:
    """{mod id: names of the features that are on and use it}, for the Mods tab."""
    out: dict[str, list[str]] = {}
    on = roleplay.turned_on(ctx)
    for key, used in uses(ctx).items():
        if key in on and key in roleplay.FEATURES:
            for mod_id in used.get("uses") or []:
                out.setdefault(mod_id, []).append(roleplay.FEATURES[key].name)
    return out


def removal_warning(ctx: ServerContext, mod_id: str) -> str | None:
    names = [f.name for f in users_of(ctx, mod_id)]
    if not names:
        return None
    return f"This turns off {' and '.join(names)} in Roleplay and Quests. Its quests pause."


async def mod_gone(ctx: ServerContext, mod_id: str, user: str) -> list[str]:
    """A mod a feature uses was removed or turned off: the feature goes off
    (its quests pause). Returns the names of the features turned off."""
    out = []
    for feature in users_of(ctx, mod_id):
        await turn_off(ctx, feature.key, user)
        out.append(feature.name)
    return out
