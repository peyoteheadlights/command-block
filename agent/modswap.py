"""Swapping the mod a roleplay feature uses ("Mod used" on the Roleplay and
Quests page), with each player's data carried over.

A swap is only offered for a pair in PAIRS: one where Command Block can read
the old side and both write and read back the new side, or where nothing
per player carries and the preview says so. Races swaps between its own
built-in races and the Origins mod; Magic between Spell Engine with
Wizards, Iron's Spells 'n Spellbooks and Ars Nouveau. Each pair's two sides
run on the same mods server. Jobs, Land claims and Skills have a plugin on
Paper and a mod on the mod loaders, never both on one server, so they have
no pair here.

Swapping:

1. the preview lists every player with their value before and after, and
   says who can't be carried one-to-one (they pick again);
2. a "Before swapping <feature> mod" backup of the world and the mods
   folder is made, with the server stopped;
3. the old side is read (Origins keeps a player's origin in their .dat
   file, read once the server has stopped), the new mod is put in and the
   old one turned off (its files and data stay);
4. each player's value is written and read back. Built-in races are
   written straight into Command Block's own list. Origins can only be set
   with its console command, so those players move when they next join:
   ``origin set``, then ``origin get`` to check. Whoever doesn't read back
   the same is "not moved yet" and tried again on their next join.

Magic mods keep spells, mana and spell books each in their own way, so
nothing carries: the preview says players start fresh, that the old mod's
wands and spell books go from inventories and chests, and lists the quests
whose wand or spell book reward pauses (it's an item of the old mod).

Restoring that backup (or Undo) puts the old mod back with the files, and
the feature's setting and Command Block's race picks as they were.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import characters, roleplay, roleplay_mods, skillsmagic
from .addons import world_path
from .minecraft import nbt
from .minecraft.commands import CommandError
from .minecraft.playeractions import DONE, Action, PlayerActionError, check_name
from .minecraft.properties import world_folders
from .safechange import SafeChange, SafeChangeError, before, run_safe_change

if TYPE_CHECKING:
    from .core import ServerContext
    from .jobs import JobHandle

log = logging.getLogger(__name__)

SETTING = "mod_swaps"  # {feature: [swap records, oldest first]}
BACKUP_NAME = "swapping-mod"
BUILT_IN = "Built in"
UNREADABLE = "?"  # a player file that couldn't be read

# Origins' English answers (its en_us.json): commands.origin.set.success.single,
# commands.origin.get.result ("<player> has the following <layer>: <name> (<id>)").
LAYER = "origins:origin"
SET_ORIGIN = Action(
    "origin set {name} " + LAYER + " {origin}",
    done=(r"Set origin of {name} in layer",),
    failed=(r"Unknown origin", r"is not registered in layer", r"No player was found"),
)
GET_ORIGIN = Action(
    "origin get {name} " + LAYER,
    done=(r"{name} has the following .*\(([a-z0-9_.-]+:[a-z0-9_./-]+)\)\s*$",),
    failed=(r"No player was found",),
)
# The origins Origins itself comes with.
ORIGINS = frozenset(
    {
        "human",
        "merling",
        "arachnid",
        "blazeborn",
        "avian",
        "phantom",
        "feline",
        "elytrian",
        "enderian",
        "shulk",
    }
)


class SwapError(ValueError):
    """Written for people: shown in the apps as it is."""


# -- Races: built in <-> Origins ---------------------------------------------------------
def _picks(ctx: ServerContext) -> dict[str, Any]:
    """Command Block's race picks: {uuid: [race, picked_at]}."""
    rows = ctx.db.db.query(
        "SELECT uuid, race, picked_at FROM race_picks WHERE server_id = ? AND race IS NOT NULL",
        (ctx.server_id,),
    )
    return {str(r["uuid"]): [r["race"], r["picked_at"]] for r in rows}


def _put_picks(ctx: ServerContext, kept: dict[str, Any]) -> None:
    db = ctx.db.db
    db.execute(
        "UPDATE race_picks SET race = NULL, picked_at = NULL WHERE server_id = ?",
        (ctx.server_id,),
    )
    for uuid, (race, picked_at) in kept.items():
        db.execute(
            "INSERT INTO race_picks (server_id, uuid, race, picked_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(server_id, uuid) DO UPDATE SET race = excluded.race, "
            "picked_at = excluded.picked_at",
            (ctx.server_id, uuid, race, picked_at),
        )


def _race_values(ctx: ServerContext) -> dict[str, str | None]:
    return {uuid: race for uuid, (race, _) in _picks(ctx).items()}


def _race_name(ctx: ServerContext, key: str | None) -> str | None:
    if not key:
        return None
    race = characters.find_race(characters.settings(ctx.db.db, ctx.server_id)["races"], key)
    return race["name"] if race else key


def _origin_of_race(ctx: ServerContext, key: str | None) -> str | None:
    """The Origins origin with the race's key or name, like Human."""
    race = characters.find_race(characters.settings(ctx.db.db, ctx.server_id)["races"], key or "")
    if race is None:
        return None
    for word in (race["key"], race["name"].lower().replace(" ", "_")):
        if word in ORIGINS:
            return f"origins:{word}"
    return None


def _origin_name(origin: str | None) -> str | None:
    if not origin or origin == UNREADABLE:
        return None
    return origin.split(":", 1)[-1].replace("_", " ").title()


def _origin_in(data: Any) -> str | None:
    """The origin picked in Origins' layer, found anywhere in a player's NBT
    (Origins keeps it as {"Layer": "origins:origin", "Origin": "<id>"})."""
    if isinstance(data, dict):
        if data.get("Layer") == LAYER and isinstance(data.get("Origin"), str):
            return data["Origin"]
        data = list(data.values())
    if isinstance(data, list):
        for value in data:
            if (found := _origin_in(value)) is not None:
                return found
    return None


def _origin_values(ctx: ServerContext) -> dict[str, str | None]:
    """Each player's origin from their .dat file: None for none picked,
    UNREADABLE when the file couldn't be read."""
    out: dict[str, str | None] = {}
    folder = world_path(ctx) / "playerdata"
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.dat")):
        try:
            origin = _origin_in(nbt.read(path.read_bytes()))
        except (OSError, nbt.NbtError):
            out[path.stem] = UNREADABLE
            continue
        out[path.stem] = None if origin in (None, "origins:empty") else origin
    return out


def _race_of_origin(ctx: ServerContext, origin: str | None) -> str | None:
    """The built-in race with the origin's name, like human."""
    if not origin or origin == UNREADABLE:
        return None
    races = characters.settings(ctx.db.db, ctx.server_id)["races"]
    race = characters.find_race(races, origin.split(":", 1)[-1].replace("_", " "))
    return race["key"] if race else None


async def _set_origin(ctx: ServerContext, name: str, origin: str | None) -> bool:
    """Sets the online player's origin and reads it back."""
    if origin is None:
        return True  # Origins asks them on its own screen
    name = check_name(name, "java")
    sent = await ctx.player_actions.send_built(
        "roleplay_origin_set", name, SET_ORIGIN.command.format(name=name, origin=origin), SET_ORIGIN
    )
    if await ctx.core.quests.answer(sent, 20.0) != DONE:
        return False
    got = await ctx.player_actions.send_built(
        "roleplay_origin_get", name, GET_ORIGIN.command.format(name=name), GET_ORIGIN
    )
    if await ctx.core.quests.answer(got, 20.0) != DONE:
        return False
    return (got.message or "").rstrip().endswith(f"({origin})")


def _set_race(ctx: ServerContext, uuid: str, race: str | None) -> bool:
    """Writes the player's built-in race and reads it back."""
    db = ctx.db.db
    db.execute(
        "INSERT INTO race_picks (server_id, uuid, race, picked_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(server_id, uuid) DO UPDATE SET race = excluded.race, "
        "picked_at = excluded.picked_at",
        (ctx.server_id, uuid, race, time.time() if race else None),
    )
    row = characters.picked(db, ctx.server_id, uuid)
    return row is not None and row["race"] == race


@dataclass(frozen=True)
class Pair:
    """One swap the feature can do, and how each player's value carries."""

    feature: str
    old: str | None  # the option key, or None for the feature's own
    new: str | None
    read: Callable[[ServerContext], dict[str, str | None]]  # {uuid: value} on the old side
    carry: Callable[[ServerContext, str | None], str | None]  # None: nothing to carry
    shown_old: Callable[[ServerContext, str | None], str | None]
    shown_new: Callable[[ServerContext, str | None], str | None]
    again: str  # what a player with nothing carried does
    # Written while the server is stopped (read back at once), or None:
    # written on the player's next join with the console.
    write_now: Callable[[ServerContext, str, str | None], bool] | None
    write_on_join: Callable[[ServerContext, str, str | None], Awaitable[bool]] | None
    notes: tuple[str, ...] = ()
    # The value already on the new side, kept when the old side has none
    # for the player (no data, or unreadable).
    kept: Callable[[ServerContext, str], str | None] | None = None

    def after(self, ctx: ServerContext, uuid: str, value: str | None) -> str | None:
        if value in (None, UNREADABLE) and self.kept is not None:
            return self.kept(ctx, uuid)
        return self.carry(ctx, value)


def _race_now(ctx: ServerContext, uuid: str) -> str | None:
    row = characters.picked(ctx.db.db, ctx.server_id, uuid)
    return row["race"] if row else None


PAIRS: tuple[Pair, ...] = (
    Pair(
        feature="races",
        old=None,
        new="origins",
        read=_race_values,
        carry=_origin_of_race,
        shown_old=_race_name,
        shown_new=lambda ctx, v: _origin_name(v),
        again="Picks an origin on Origins' screen when they join.",
        write_now=None,
        write_on_join=_set_origin,
        notes=(
            "Origins gives its own powers, so the race stats from Command Block go back to normal.",
            "Each player's origin is set when they next join.",
        ),
    ),
    Pair(
        feature="races",
        old="origins",
        new=None,
        read=_origin_values,
        carry=_race_of_origin,
        shown_old=lambda ctx, v: _origin_name(v),
        shown_new=_race_name,
        again="Picks a race again with !race.",
        write_now=_set_race,
        write_on_join=None,
        notes=("Origins' powers stop. Each race gets the stats set for it here.",),
        kept=_race_now,
    ),
)


MAGIC = (None, "irons_spells", "ars_nouveau")
MAGIC_NOTES = (
    "Spells, mana and spell books don't carry over: each magic mod keeps its own. "
    "Players start fresh with {new}.",
    "Wands and spell books from {old} go from inventories and chests. "
    "Restoring the backup brings them back.",
)
PAIRS += tuple(
    Pair(
        feature="magic",
        old=old,
        new=new,
        read=lambda ctx: {},
        carry=lambda ctx, v: None,
        shown_old=lambda ctx, v: v,
        shown_new=lambda ctx, v: v,
        again="",
        write_now=None,
        write_on_join=None,
        notes=MAGIC_NOTES,
    )
    for old in MAGIC
    for new in MAGIC
    if old != new
)


def _side_name(ctx: ServerContext, key: str, side: str | None) -> str:
    if side is None:
        usual = roleplay_mods.needed(ctx, key)
        return " with ".join(w.name.split(" (")[0] for w in usual) if usual else BUILT_IN
    option = roleplay_mods.option_of(ctx, key, side)
    return option.name if option else side


def pairs_from(ctx: ServerContext, key: str) -> list[Pair]:
    """The swaps ``key`` can do here now: it's on, and the new side isn't
    known (from the last Modrinth look-up) to need another loader or
    Minecraft version. The download card checks the rest."""
    if key not in roleplay.turned_on(ctx):
        return []
    here = {o["key"] for o in roleplay_mods.options(ctx, key) if o["state"] != "greyed"}
    now = roleplay_mods.chosen(ctx, key)
    return [
        p
        for p in PAIRS
        if p.feature == key
        and p.old == now
        and (p.new is None or p.new in here)
        and (p.old is None or p.old in here)
    ]


def _pair(ctx: ServerContext, key: str, to: str | None) -> Pair:
    feature = roleplay.FEATURES.get(key)
    if feature is None:
        raise SwapError("There's no roleplay feature with that name.")
    if key not in roleplay.turned_on(ctx):
        raise SwapError(f"Turn {feature.name} on first.")
    if roleplay_mods.chosen(ctx, key) == to:
        raise SwapError(f"{feature.name} uses {_side_name(ctx, key, to)} already.")
    found = next((p for p in pairs_from(ctx, key) if p.new == to), None)
    if found is None:
        raise SwapError(f"Command Block can't carry {feature.name} over to that mod here.")
    return found


def _records(ctx: ServerContext) -> dict[str, list[dict[str, Any]]]:
    return ctx.db.get_setting(SETTING) or {}


def _names(ctx: ServerContext) -> dict[str, str]:
    """{uuid: the player's latest name}."""
    rows = ctx.db.db.query(
        "SELECT uuid, username FROM players WHERE server_id = ? ORDER BY last_seen",
        (ctx.server_id,),
    )
    return {str(r["uuid"]): str(r["username"]) for r in rows if r["uuid"] and r["username"]}


def not_moved(ctx: ServerContext, key: str) -> list[str]:
    """The players whose data for ``key`` didn't move yet, by name."""
    found = _records(ctx).get(key) or []
    names = _names(ctx)
    last = found[-1] if found and not found[-1].get("undone") else {}
    return sorted(names.get(u, u) for u in last.get("left", {}))


def row(ctx: ServerContext, key: str) -> dict[str, Any]:
    """The Mod used picker for one feature on the page."""
    return {
        "uses": _side_name(ctx, key, roleplay_mods.chosen(ctx, key))
        if key in roleplay.turned_on(ctx)
        else None,
        "to": [{"key": p.new, "name": _side_name(ctx, key, p.new)} for p in pairs_from(ctx, key)],
        "not_moved": not_moved(ctx, key),
    }


def preview(ctx: ServerContext, key: str, to: str | None) -> dict[str, Any]:
    """Every player's value before and after, as the swap would carry it."""
    pair = _pair(ctx, key, to)
    feature = roleplay.FEATURES[key]
    names = _names(ctx)
    players: list[dict[str, Any]] = []
    for uuid, value in pair.read(ctx).items():
        after = pair.after(ctx, uuid, value)
        note = None
        if value == UNREADABLE and after is None:
            note = f"Couldn't read their {_side_name(ctx, key, pair.old)} data. {pair.again}"
        elif after is None:
            note = pair.again
        players.append(
            {
                "uuid": uuid,
                "player": names.get(uuid, uuid),
                "before": pair.shown_old(ctx, value),
                "after": pair.shown_new(ctx, after),
                "note": note,
            }
        )
    players.sort(key=lambda p: p["player"].lower())
    title = f"Swapping {feature.name} mod"
    old, new = _side_name(ctx, key, pair.old), _side_name(ctx, key, to)
    return {
        "feature": feature.name,
        "from": old,
        "to": new,
        "players": players,
        "notes": [n.format(old=old, new=new) for n in pair.notes],
        "paused": _paused_after(ctx, key, to),
        "backup": before(title),
    }


def _paused_after(ctx: ServerContext, key: str, to: str | None) -> list[str]:
    """The quests going on now whose wand or spell book reward isn't in the
    new magic mod, by title: they pause after the swap."""
    if key != "magic":
        return []
    items = skillsmagic.SPELL_ITEMS.get(to, ())
    return [
        q["title"]
        for q in ctx.core.quests.active(ctx.server_id)
        if any(r["kind"] == "spell" and r["item"] not in items for r in json.loads(q["rewards"]))
    ]


async def _put_in(ctx: ServerContext, pair: Pair, made: dict[str, Any] | None, user: str) -> None:
    """The new side in, the old side's files off (kept, so Restore and a
    swap back find them). The feature stays on."""
    key = pair.feature
    was = roleplay_mods.uses(ctx).get(key) or {}
    old = set(was.get("uses") or [])
    # What the feature added, and the old mod itself; never a file the
    # owner put in for something else.
    off = set(was.get("added") or []) & old
    for want in roleplay_mods.needed(ctx, key, pair.old):
        off.update(want.mod_ids)
    if pair.new is not None or roleplay_mods.needed(ctx, key):
        if made is not None:
            await roleplay_mods._install_made(ctx, key, made, user)
        else:
            roleplay_mods.note_here(ctx, key, pair.new)
    else:
        saved = roleplay_mods.uses(ctx)
        saved[key] = {"uses": [], "added": [], "option": None}
        ctx.db.set_setting(roleplay_mods.SETTING, saved)
    keep = set((roleplay_mods.uses(ctx).get(key) or {}).get("uses") or [])
    for mod_id in sorted(off - keep):
        mod = ctx.mods.find_by_id(mod_id)
        if mod is None or not mod.enabled or roleplay_mods._needed_elsewhere(ctx, mod_id, old):
            continue
        await ctx.mods.set_enabled(mod.filename, False, user)
    roleplay.turn(ctx, key, True, user)


def _card_needed(ctx: ServerContext, pair: Pair) -> bool:
    """True when the new side needs a file that isn't here and on."""
    for want in roleplay_mods.needed(ctx, pair.feature, pair.new):
        jar = roleplay_mods._jar(ctx, {want.project, *want.mod_ids, want.project.split(":", 1)[-1]})
        if jar is None or not jar.enabled:
            return True
    return False


async def swap(
    ctx: ServerContext, key: str, to: str | None, card_id: str | None, user: str
) -> dict[str, Any]:
    """Swaps ``key`` over to ``to`` (None: its own) behind a backup, carrying
    each player's value. The apps show the preview and ask first."""
    pair = _pair(ctx, key, to)
    feature = roleplay.FEATURES[key]
    ctx.require_free()
    made = roleplay_mods.take(ctx, key, card_id) if card_id else None
    if made is not None and made["option"] != to:
        raise SwapError("That download card is for another mod. Look at the swap again.")
    if made is None and _card_needed(ctx, pair):
        raise SwapError(f"Look at the swap again: {_side_name(ctx, key, to)} needs downloading.")
    title = f"Swapping {feature.name} mod"
    directory = ctx.config.server_dir
    mods_folder = ctx.mods.mods_dir.relative_to(directory).as_posix()

    async def change(job: JobHandle | None) -> dict[str, Any]:
        values = pair.read(ctx)
        left: dict[str, str | None] = {}
        record = {
            "from": pair.old,
            "to": pair.new,
            "at": time.time(),
            "uses": roleplay_mods.uses(ctx).get(key),
            "picks": _picks(ctx),
            "left": left,
        }
        moved, again = 0, 0
        try:
            await _put_in(ctx, pair, made, user)
            for uuid, value in values.items():
                after = pair.after(ctx, uuid, value)
                if after is None:
                    again += 1
                if pair.write_now is not None:
                    if pair.write_now(ctx, uuid, after):
                        moved += after is not None
                    else:
                        left[uuid] = after
                elif after is not None:
                    left[uuid] = after
            record["uses_after"] = roleplay_mods.uses(ctx).get(key)
            record["picks_after"] = _picks(ctx)
            records = _records(ctx)
            records[key] = [*(records.get(key) or []), record]
            ctx.db.set_setting(SETTING, records)
        except BaseException:  # the files go back from the backup; the setting too
            _put_back(ctx, key, record)
            raise
        return {"moved": moved, "again": again}

    plan = SafeChange(
        title=title,
        change=change,
        stop_server=True,
        start_after=ctx.server.state.value in ("ONLINE", "STARTING"),
        backup_name=BACKUP_NAME,
        backup_includes=[*sorted(world_folders(directory, ctx.config.server_type)), mods_folder],
    )

    async def run(job: JobHandle | None) -> dict[str, Any]:
        return await run_safe_change(ctx.server, ctx.backups, plan, job=job, user=user)

    try:
        _, outcome = await ctx.core.jobs.run(
            "mod_swap",
            f"{title} on {ctx.name}",
            run,
            server_id=ctx.server_id,
            risky=True,
            user=user,
        )
    except SafeChangeError as exc:
        raise SwapError(str(exc)) from exc
    return {
        "to": _side_name(ctx, key, to),
        "moved": outcome["moved"],
        "again": outcome["again"],
        "left": not_moved(ctx, key),
        "backup": outcome["safety_backup"]["name"] if outcome.get("safety_backup") else None,
    }


async def joined(ctx: ServerContext, uuid: str, name: str) -> None:
    """A player whose data didn't move yet: written now they're here."""
    records = _records(ctx)
    for key, found in records.items():
        if not found or found[-1].get("undone") or uuid not in found[-1]["left"]:
            continue
        last = found[-1]
        pair = next(
            (p for p in PAIRS if (p.feature, p.old, p.new) == (key, last["from"], last["to"])), None
        )
        if pair is None or roleplay_mods.chosen(ctx, key) != pair.new:
            continue
        value = last["left"][uuid]
        try:
            if pair.write_on_join is not None:
                ok = await pair.write_on_join(ctx, name, value)
            else:
                ok = pair.write_now is not None and pair.write_now(ctx, uuid, value)
        except (PlayerActionError, CommandError) as exc:
            log.warning("couldn't move %s's %s: %s", name, key, exc)
            continue
        if ok:  # the records may have changed while the console answered
            current = _records(ctx)
            same = [r for r in current.get(key) or [] if r["at"] == last["at"]]
            if same:
                same[0]["left"].pop(uuid, None)
                ctx.db.set_setting(SETTING, current)


def _put_back(ctx: ServerContext, key: str, record: dict[str, Any], side: str = "") -> None:
    """The feature's setting and the race picks as they were before
    ``record`` (``side`` "_after": as they were right after it)."""
    saved = roleplay_mods.uses(ctx)
    if record.get("uses" + side) is None:
        saved.pop(key, None)
    else:
        saved[key] = record["uses" + side]
    ctx.db.set_setting(roleplay_mods.SETTING, saved)
    _put_picks(ctx, record["picks" + side])


def restored(ctx: ServerContext, backup: str | None, replaced: list[str] | None) -> None:
    """A backup came back. When it brought the mods folder back, the
    feature's setting and the race picks follow the files: as they were
    before the first swap made after the backup, or (a restore of a newer
    backup, like Redo) as they were right after the last swap before it."""
    records = _records(ctx)
    top = ctx.mods.mods_dir.relative_to(ctx.config.server_dir).parts[0]
    if not backup or not records:
        return
    if not any(Path(p).name.startswith(f"{top}.replaced-") for p in replaced or ()):
        return  # the mods weren't put back, so the mod in use didn't change
    row = ctx.db.db.query_one(
        "SELECT created_at FROM backups WHERE server_id = ? AND name = ?",
        (ctx.server_id, backup),
    )
    if row is None:
        return
    for key, found in records.items():
        later = [r for r in found if r["at"] >= row["created_at"]]
        earlier = [r for r in found if r["at"] < row["created_at"]]
        if later and not later[0].get("undone"):
            _put_back(ctx, key, later[0])
        elif earlier and earlier[-1].get("undone"):
            _put_back(ctx, key, earlier[-1], "_after")
        for r in found:
            r["undone"] = r["at"] >= row["created_at"]
    ctx.db.set_setting(SETTING, records)
