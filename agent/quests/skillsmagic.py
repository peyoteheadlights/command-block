"""Skill levels for the Skills roleplay feature, read from the skills plugin
or mod's own save files, and the commands for the Skills and Magic rewards.

On Paper, AuraSkills keeps each player in plugins/AuraSkills/userdata/
<uuid>.yml, with a level per skill. On Fabric and NeoForge, LevelZ keeps one
level per player ("Level") in the player's file in the world's playerdata
folder. Both are only read, never written. When a file can't be read (a
database set up instead, a file being saved, a mod version that keeps it
elsewhere) the answer is None and the quest says "can't check right now": a
level is never guessed, and each level is read once, never added up.

No magic plugin or mod keeps a count of spells cast in a file Command Block
can read, so the "Cast spells" goal always waits (it can still be finished
with a moderator's approval). The Magic reward gives a wand or spell book
from the mod in use.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from ..minecraft import nbt
from ..minecraft.playeractions import Action

if TYPE_CHECKING:
    from ..core import ServerContext

CANT_CHECK = "Command Block can't check skill levels right now, so progress waits."
CANT_COUNT_SPELLS = "Command Block can't count spells cast yet, so progress waits."
MAX_LEVEL = 1000
MAX_SKILL_XP = 10_000
PLUGIN_SKILLS = (
    "farming",
    "foraging",
    "mining",
    "fishing",
    "excavation",
    "archery",
    "defense",
    "fighting",
    "endurance",
    "agility",
    "alchemy",
    "enchanting",
    "sorcery",
    "healing",
    "forging",
)
MOD_SKILLS = ("level",)  # LevelZ has one level per player
# Neither prints an answer anybody has checked yet, so these stay "sent"
# rather than claiming they worked.
PLUGIN_REWARDS = {"skill_xp": Action("skills xp add {name} {skill} {amount}", done=())}
MOD_REWARDS = {"skill_xp": Action("level {name} add experience {amount}", done=())}
# Wands and spell books the Magic reward can give, by the option in use
# (None: Spell Engine with Wizards). MagicSpells on Paper uses normal items
# to cast, so it has none.
SPELL_ITEMS: dict[str | None, tuple[str, ...]] = {
    None: (
        "wizards:wand_novice",
        "wizards:wand_arcane",
        "wizards:wand_fire",
        "wizards:wand_frost",
    ),
    "irons_spells": (
        "irons_spellbooks:copper_spell_book",
        "irons_spellbooks:iron_spell_book",
        "irons_spellbooks:gold_spell_book",
        "irons_spellbooks:diamond_spell_book",
    ),
    "ars_nouveau": (
        "ars_nouveau:novice_spell_book",
        "ars_nouveau:apprentice_spell_book",
        "ars_nouveau:archmage_spell_book",
    ),
}
SPELL_REWARD = Action(
    "give {name} {item} 1",
    done=(r"Gave 1 \[.+\] to {name}\b",),
    failed=(r"No player was found", r"Unknown item"),
)


def on_plugins(ctx: ServerContext) -> bool:
    return ctx.config.server_type.content == "plugins"


def skill_names(ctx: ServerContext) -> list[str]:
    """The skills a quest can name."""
    return list(PLUGIN_SKILLS if on_plugins(ctx) else MOD_SKILLS)


def spell_items(ctx: ServerContext) -> list[str]:
    """The wands and spell books the Magic reward can give here."""
    if on_plugins(ctx):
        return []
    from .roleplay_mods import chosen

    return list(SPELL_ITEMS.get(chosen(ctx, "magic"), ()))


def rewards(ctx: ServerContext) -> dict[str, Action]:
    """The Skills and Magic reward commands this server takes."""
    out = dict(PLUGIN_REWARDS if on_plugins(ctx) else MOD_REWARDS)
    if spell_items(ctx):
        out["spell"] = SPELL_REWARD
    return out


def levels(ctx: ServerContext, uuid: str) -> dict[str, int] | None:
    """The player's level in each skill ({} before they have one), or None
    when the levels can't be read right now."""
    try:
        if on_plugins(ctx):
            path = Path(ctx.mods.mods_dir) / "AuraSkills" / "userdata" / f"{uuid}.yml"
            return _from_plugin(path)
        from ..addons import world_path

        return _from_mod(world_path(ctx) / "playerdata" / f"{uuid}.dat")
    except (OSError, UnicodeDecodeError, yaml.YAMLError, nbt.NbtError, ValueError, TypeError):
        return None


def _from_plugin(path: Path) -> dict[str, int] | None:
    if not path.is_file():
        return {}  # hasn't joined since AuraSkills was added
    data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    skills = data.get("skills") if isinstance(data, dict) else None
    if not isinstance(skills, dict):
        return None
    out = {}
    for key, value in skills.items():
        level = value.get("level") if isinstance(value, dict) else None
        if isinstance(level, int):  # "auraskills/mining" means "mining"
            out[str(key).rpartition("/")[2].lower()] = level
    return out


def _from_mod(path: Path) -> dict[str, int] | None:
    if not path.is_file():
        return {}  # hasn't joined since, so no level yet
    level = nbt.read(path.read_bytes()).get("Level")
    if not isinstance(level, int):  # missing too: this LevelZ keeps it elsewhere
        return None
    return {"level": level}
