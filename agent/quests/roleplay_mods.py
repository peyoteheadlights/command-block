"""Roleplay features that need a plugin or mod (Jobs needs Jobs Reborn on
Paper, JobsAddon on Fabric and NeoForge; Land claims, Player shops and
Towns need GriefPrevention or Open Parties and Claims, QuickShop-Hikari and
KingdomsX; Skills needs AuraSkills or LevelZ; Magic needs MagicSpells, or
Spell Engine with Wizards; NPCs needs FancyNpcs or Easy NPC; Dungeons needs
Dungeons and Taverns).

On a mods server some features can use another mod instead (an option):
Magic can use Iron's Spells 'n Spellbooks or Ars Nouveau, Dungeons can use
YUNG's Better Dungeons, and Races can come from Origins. Which Minecraft
versions an option has is looked up on Modrinth, so a new release shows as
soon as Modrinth has it. An option with no version for this server is
greyed out with the version it needs.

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

import asyncio
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..mods.dependencies import modrinth_slug_for
from ..mods.modrinth import newest
from ..mods.rules import AlreadyHere
from ..mods.sources import LABELS, NotFound, SourceError, split
from . import roleplay

if TYPE_CHECKING:
    from ..core import ServerContext
    from ..mods.jarinfo import ModInfo

CARD_TTL = 30 * 60
LOOK_UP_TTL = 60 * 60  # an hour between version lookups on Modrinth
RETRY_TTL = 5 * 60  # five minutes before asking again after a failed lookup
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
    "skills": {
        "plugins": (
            Needed(
                "auraskills",
                "AuraSkills",
                "Gives players skills like Mining and Farming that level up as they play.",
                ("auraskills",),
            ),
        ),
        "mods": (
            Needed(
                "levelz",
                "LevelZ",
                "Gives players a level that goes up as they play, with points to spend on skills.",
                ("levelz",),
            ),
        ),
    },
    "magic": {
        "plugins": (
            Needed(
                "magicspells",
                "MagicSpells",
                "Lets players cast spells like Fireball and Heal with wands and items.",
                ("magicspells",),
            ),
        ),
        "mods": (
            Needed(
                "spell-engine",
                "Spell Engine",
                "Lets players cast spells from the weapons and items that have them.",
                ("spell_engine",),
            ),
            Needed(
                "wizards",
                "Wizards (RPG Series)",
                "Adds wizard wands, staffs and robes with arcane, fire and frost spells.",
                ("wizards",),
            ),
        ),
    },
    "npcs": {
        "plugins": (
            Needed(
                "fancynpcs",
                "FancyNpcs",
                "Lets you place NPCs that players can talk to.",
                ("fancynpcs",),
            ),
        ),
        "mods": (
            Needed(
                "easy-npc",
                "Easy NPC",
                "Lets you place NPCs that players can talk to.",
                ("easy_npc_bundle", "easy_npc"),
            ),
        ),
    },
    "dungeons": {
        "mods": (
            Needed(
                "dungeons-and-taverns",
                "Dungeons and Taverns",
                "Adds dungeons, taverns and towers to new parts of the world.",
                ("mr_dungeons_andtaverns",),
            ),
        ),
    },
}


@dataclass(frozen=True)
class Option:
    """Another mod a feature can use instead, on mods servers."""

    key: str
    name: str
    sentence: str
    files: tuple[Needed, ...]


OPTIONS: dict[str, tuple[Option, ...]] = {
    "dungeons": (
        Option(
            "yungs_better_dungeons",
            "YUNG's Better Dungeons",
            "Bigger underground dungeons with their own monsters and loot.",
            (
                Needed(
                    "yungs-better-dungeons",
                    "YUNG's Better Dungeons",
                    "Adds bigger underground dungeons with their own monsters and loot.",
                    ("betterdungeons",),
                ),
            ),
        ),
    ),
    "magic": (
        Option(
            "irons_spells",
            "Iron's Spells 'n Spellbooks",
            "Spell books and scrolls with over a hundred spells.",
            (
                Needed(
                    "irons-spells-n-spellbooks",
                    "Iron's Spells 'n Spellbooks",
                    "Adds spell books, scrolls and over a hundred spells to cast.",
                    ("irons_spellbooks",),
                ),
            ),
        ),
        Option(
            "ars_nouveau",
            "Ars Nouveau",
            "Players make their own spells in a spell book.",
            (
                Needed(
                    "ars-nouveau",
                    "Ars Nouveau",
                    "Lets players make their own spells in a spell book.",
                    ("ars_nouveau",),
                ),
            ),
        ),
    ),
    "races": (
        Option(
            "origins",
            "Origins",
            "Players pick an origin (like Avian or Merling) on a screen when they first join.",
            (
                Needed(
                    "origins",
                    "Origins",
                    "Lets players pick an origin with its own powers when they first join.",
                    ("origins",),
                ),
            ),
        ),
    ),
}
LOADER_NAMES = {"fabric": "Fabric", "forge": "Forge", "neoforge": "NeoForge", "quilt": "Quilt"}

# Cards waiting for Install or Cancel, by id. Kept in memory only: a card
# from before the agent restarted is simply shown again.
_cards: dict[str, dict[str, Any]] = {}
# Version lookups by (Modrinth slug, the server's loaders): when, and the
# Minecraft versions found (None when Modrinth couldn't be reached), and the
# project's own loaders when it has nothing for this server's.
_looked_up: dict[tuple[str, tuple[str, ...]], tuple[float, set[str] | None, list[str] | None]] = {}


def options_of(ctx: ServerContext, key: str) -> tuple[Option, ...]:
    """The other mods ``key`` can use here (only on mods servers)."""
    return OPTIONS.get(key, ()) if ctx.config.server_type.content == "mods" else ()


def option_of(ctx: ServerContext, key: str, option: str | None) -> Option | None:
    if option is None:
        return None
    found = next((o for o in options_of(ctx, key) if o.key == option), None)
    if found is None:
        raise roleplay.RoleplayError(
            f"{roleplay.FEATURES[key].name} has no option called {option} on {ctx.name}."
        )
    return found


def needed(ctx: ServerContext, key: str, option: str | None = None) -> tuple[Needed, ...]:
    picked = option_of(ctx, key, option)
    if picked is not None:
        return picked.files
    return NEEDED.get(key, {}).get(ctx.config.server_type.content or "", ())


def chosen(ctx: ServerContext, key: str) -> str | None:
    """The option ``key`` uses now, or None for its usual mods (or built-in)."""
    return (uses(ctx).get(key) or {}).get("option")


def choose(ctx: ServerContext, key: str, option: str | None) -> None:
    """Notes which option ``key`` uses."""
    saved = uses(ctx)
    saved[key] = {**(saved.get(key) or {"uses": [], "added": []}), "option": option}
    ctx.db.set_setting(SETTING, saved)


def crossplay(ctx: ServerContext) -> bool:
    """True when Bedrock players join through Geyser."""
    return bool(ctx.config.server_type.crossplay and ctx.config.server.crossplay)


def license_text(license_id: str) -> str:
    """Modrinth's license id as people read it."""
    if license_id == "LicenseRef-All-Rights-Reserved":
        return "All rights reserved"
    if license_id.startswith("LicenseRef-"):  # Modrinth's id for a custom license
        return license_id.removeprefix("LicenseRef-").replace("-", " ")
    return license_id


def loader_text(loaders: list[str]) -> str:
    """["fabric", "forge", "quilt"] as "Fabric, Forge or Quilt"."""
    names = [LOADER_NAMES.get(x, x.title()) for x in loaders]
    return " or ".join([", ".join(names[:-1]), names[-1]] if len(names) > 2 else names)


async def look_up(ctx: ServerContext) -> None:
    """Asks Modrinth which Minecraft versions each option has, at most once
    an hour per mod, so the page can say which ones fit this server."""
    now = time.time()
    loaders = ctx.config.server_type.modrinth_loaders
    for key in OPTIONS:
        for option in options_of(ctx, key):
            slug = option.files[0].project
            found = _looked_up.get((slug, loaders))
            if found is not None and now - found[0] < (LOOK_UP_TTL if found[1] else RETRY_TTL):
                continue
            try:
                versions = await ctx.mods.modrinth.versions(slug)
                games = {g for v in versions for g in v.get("game_versions") or []}
                own = [] if games else (await ctx.mods.modrinth.project(slug)).get("loaders")
            except NotFound:
                _looked_up[(slug, loaders)] = (now, None, None)
                continue
            except SourceError:
                _looked_up[(slug, loaders)] = (now, None, [])
                continue
            _looked_up[(slug, loaders)] = (now, games, list(own or []))


def options(ctx: ServerContext, key: str) -> list[dict[str, Any]]:
    """The options for ``key`` as the page shows them, from the last lookup:
    "offered" when it has a version for this server's Minecraft, else
    "greyed" with what it needs, or "unknown" when that isn't known yet."""
    mc = ctx.server.mc_version
    picked = chosen(ctx, key) if key in roleplay.turned_on(ctx) else None
    loaders = ctx.config.server_type.modrinth_loaders
    out = []
    for option in options_of(ctx, key):
        found = _looked_up.get((option.files[0].project, loaders))
        if not mc:
            state = "unknown"
            reason = f"Start {ctx.name} once so Command Block can read its Minecraft version."
        elif found is None:
            state, reason = "unknown", "Command Block hasn't checked Modrinth for its versions yet."
        elif found[2] is None:
            state, reason = "unknown", "Modrinth doesn't list this mod right now."
        elif found[1] is None:
            state = "unknown"
            reason = "Command Block can't reach Modrinth right now to check its versions."
        elif not found[1]:
            state, reason = "greyed", f"Needs {loader_text(found[2]) or 'another loader'}"
        elif mc in found[1]:
            state, reason = "offered", None
        else:
            state, reason = "greyed", f"Needs Minecraft {newest(found[1]) or 'another version'}"
        out.append(
            {
                "key": option.key,
                "name": option.name,
                "sentence": option.sentence,
                "state": "in_use" if option.key == picked else state,
                "reason": reason,
            }
        )
    return out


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


def _brought_and_off(ctx: ServerContext, key: str, option: str | None) -> list[str]:
    """The projects of files this feature added last time (like a
    dependency it downloaded) that are here but turned off now."""
    saved = uses(ctx).get(key) or {}
    if saved.get("option") != option:
        return []
    out = []
    for mod_id in saved.get("added") or []:
        jar = ctx.mods.find_by_id(mod_id)
        if jar is None or jar.enabled:
            continue
        source, project = ctx.mods.origin(jar)
        plain = project or modrinth_slug_for(mod_id)
        out.append(plain if source == "modrinth" else f"{source}:{plain}")
    return out


async def card(ctx: ServerContext, key: str, option: str | None = None) -> dict[str, Any] | None:
    """The download card for turning ``key`` on (with ``option``'s mods
    when given), or None when everything it needs is already here and on.
    Asks the sites, downloads nothing."""
    feature = roleplay.FEATURES[key]
    wants = needed(ctx, key, option)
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
    queue += [(project, 1) for project in _brought_and_off(ctx, key, option)]
    seen: set[str] = set()
    while queue:
        want, depth = queue.pop(0)
        if isinstance(want, Needed):
            ids = {want.project, *want.mod_ids, split(want.project)[1]}
            project = want.project
        else:  # a Modrinth project id a mod needs
            ids, project = {want, split(want)[1]}, want
        if ids & seen:
            continue
        source, plain = split(project)
        info: dict[str, Any] = {}
        if source == "modrinth":
            info = await ctx.mods.modrinth.project(plain)
            ids |= {str(info.get("slug") or ""), str(info.get("project_id") or "")} - {""}
        seen |= ids
        jar = await asyncio.to_thread(_jar, ctx, ids)
        name = (
            want.name
            if isinstance(want, Needed)
            else str(info.get("title") or (jar.name if jar else "") or plain)
        )
        sentence = want.sentence if isinstance(want, Needed) else str(info.get("description") or "")
        if jar is not None and jar.enabled:
            rows.append(_row(feature, name, sentence, state="here", mod_id=jar.mod_id))
            continue
        players_need = info.get("client_side") == "required"
        common = {
            "license": (want.license if isinstance(want, Needed) else None)
            or license_text(str(info.get("license") or ""))
            or "Not stated",
            "loaders": loader_text(list(info.get("loaders") or [])) or "Not stated",
            "source": LABELS[source],
            "page": (want.page if isinstance(want, Needed) else None) or info.get("page"),
            "players_need": players_need,
            # Bedrock players (through Geyser) can't add mods to their game.
            "java_only": players_need and crossplay(ctx),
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
        "option": option,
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
        "option": made["option"],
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


def uses(ctx: ServerContext) -> dict[str, dict[str, Any]]:
    """{feature: {"uses": mod ids, "added": the ones it added or turned on,
    "option": the option in use or None}}."""
    return ctx.db.get_setting(SETTING) or {}


async def install(ctx: ServerContext, key: str, card_id: str, user: str) -> None:
    """Adds what the card lists and turns the feature on. Run as a mod
    change (the server must be stopped). On any failure the files added or
    turned on in this run come out again and the feature stays off."""
    await _install_made(ctx, key, take(ctx, key, card_id), user)


def _row_key(row: dict[str, Any]) -> str:
    """The same mod on two features' cards has the same key."""
    return row.get("project") or row["mod_id"]


async def _install_made(
    ctx: ServerContext, key: str, made: dict[str, Any], user: str
) -> dict[str, str]:
    """install() for a card already taken. Returns {row key: mod id} for
    the files it downloaded or turned on."""
    feature = roleplay.FEATURES[key]
    if (reason := roleplay.why_not(ctx, feature)) is not None:
        raise roleplay.RoleplayError(f"{feature.name} can't run on {ctx.name}: {reason}")
    ctx.mods.require_server_offline(f"add what {feature.name} needs")
    added: list[str] = []  # file names to take out again on a failure
    turned_on: list[str] = []
    ids = [r["mod_id"] for r in made["already_here"]]
    mine: list[str] = []
    done_rows: dict[str, str] = {}
    try:
        for row in made["mods"]:
            if row["state"] == "turn_on":
                done = await ctx.mods.set_enabled(row["filename"], True, user)
                turned_on.append(done["mod"]["filename"])
                mod_id = row["mod_id"]
                done_rows[_row_key(row)] = mod_id
            else:
                try:
                    done = await ctx.mods.installer.install_from_site(
                        row["project"], user, version_id=row["version_id"], depth=1
                    )
                except AlreadyHere:  # brought in by a file added just before
                    continue
                added.append(done["installed"]["filename"])
                mod_id = done["installed"]["mod_id"]
                done_rows[_row_key(row)] = mod_id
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
        "option": made["option"],
    }
    ctx.db.set_setting(SETTING, saved)
    roleplay.turn(ctx, key, True, user)
    return done_rows


def note_here(ctx: ServerContext, key: str, option: str | None = None) -> None:
    """Everything the feature needs was already here: note what it uses."""
    ids = []
    for want in needed(ctx, key, option):
        jar = _jar(ctx, {want.project, *want.mod_ids, split(want.project)[1]})
        if jar is not None:
            ids.append(jar.mod_id)
    saved = uses(ctx)
    before = saved.get(key) or {}
    same = before.get("option") == option
    saved[key] = {
        "uses": sorted(set(ids) | (set(before.get("uses") or []) if same else set())),
        "added": before.get("added") or [] if same else [],
        "option": option,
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
        mod = await asyncio.to_thread(ctx.mods.find_by_id, mod_id)
        if mod is None or not mod.enabled:
            continue
        if await asyncio.to_thread(_needed_elsewhere, ctx, mod_id, added):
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


async def set_card(
    ctx: ServerContext, set_key: str, user: str
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """Applies a starter set: it only ticks features, through the same
    turn-on path as one feature. Features already on are left alone and
    ones that can't run here stay off. When nothing needs downloading the
    rest are turned on now and the card is None; otherwise one download
    card covers every feature in the set and nothing changes until Install.
    Also returns the features that stay off: name and reason."""
    starter = roleplay.STARTER_SETS[set_key]
    on = roleplay.turned_on(ctx)
    parts: dict[str, dict[str, Any]] = {}  # feature key: its own card
    here: list[str] = []  # everything it needs is here already
    builtin: list[str] = []  # needs no plugin or mod
    skipped: list[dict[str, str]] = []
    for key in starter.features:
        feature = roleplay.FEATURES[key]
        if key in on:
            continue
        if (reason := roleplay.why_not(ctx, feature)) is not None:
            skipped.append({"name": feature.name, "reason": reason})
            continue
        if not needed(ctx, key):
            builtin.append(key)
            continue
        try:
            made = await card(ctx, key)
        except roleplay.RoleplayError as exc:  # like no Minecraft version read yet
            skipped.append({"name": feature.name, "reason": str(exc)})
            continue
        if made is None:
            here.append(key)
        elif made["problem"]:
            skipped.append({"name": feature.name, "reason": made["problem"]})
        else:
            parts[key] = _cards.pop(made["id"])  # kept inside the set's card
    if not parts:
        _turn_on_set(ctx, here, builtin, user)
        return None, skipped
    mods: dict[str, dict[str, Any]] = {}  # one row per mod, even when two features need it
    already: dict[str, dict[str, Any]] = {}
    for part in parts.values():
        for row in part["mods"]:
            mods.setdefault(_row_key(row), row)
        for row in part["already_here"]:
            already.setdefault(row["mod_id"], row)
    made = {
        "id": secrets.token_urlsafe(12),
        "server_id": ctx.server_id,
        "feature": f"set:{set_key}",
        "option": None,
        "name": f"{starter.name} starter set",
        "made_at": time.time(),
        "problem": None,
        "mods": list(mods.values()),
        "already_here": list(already.values()),
        "set": set_key,
        "parts": parts,
        "here": here,
        "builtin": builtin,
        "turns_on": [
            roleplay.FEATURES[k].name for k in starter.features if k in {*parts, *here, *builtin}
        ],
        "skipped": skipped,
    }
    _cards[made["id"]] = made
    return {**shown(made), **{k: made[k] for k in ("set", "turns_on", "skipped")}}, skipped


def _turn_on_set(ctx: ServerContext, here: list[str], builtin: list[str], user: str) -> None:
    for key in here:
        note_here(ctx, key)
        roleplay.turn(ctx, key, True, user)
    for key in builtin:
        if key in OPTIONS:
            choose(ctx, key, None)
        roleplay.turn(ctx, key, True, user)


async def install_set(ctx: ServerContext, set_key: str, card_id: str, user: str) -> None:
    """Install on a starter set's card. Features that need no download go
    on first; then each feature's mods go in the same way as on its own
    card. A feature whose mods fail stays off (with its files taken out
    again); the ones done before it stay on and show as on."""
    made = take(ctx, f"set:{set_key}", card_id)
    _turn_on_set(ctx, made["here"], made["builtin"], user)
    done: dict[str, str] = {}  # row key: mod id, from earlier features in the set
    for key, part in made["parts"].items():
        shared = [done[_row_key(r)] for r in part["mods"] if _row_key(r) in done]
        # a mod an earlier feature added or turned on isn't added twice
        part["mods"] = [r for r in part["mods"] if _row_key(r) not in done]
        done |= await _install_made(ctx, key, part, user)
        if shared:  # but this feature uses it too
            saved = uses(ctx)
            saved[key]["uses"] = sorted({*saved[key]["uses"], *shared})
            ctx.db.set_setting(SETTING, saved)
