"""Land claims for the Land claims roleplay feature, read from the claims
plugin or mod's own save files, and the command for its reward.

On Paper, GriefPrevention keeps one file per claim in
plugins/GriefPreventionData/ClaimData. Only top-level claims are counted:
a subdivision inside a claim is not more land. On Fabric, NeoForge and
Forge, Open Parties and Claims keeps one file per player in the world's
data/openpartiesandclaims/player-claims folder, and there the count is
claimed chunks. Both are only read, never written. When the files can't be
read (GriefPrevention set up with MySQL, a file being saved, the plugin or
mod not started yet) the answer is None and the quest says "can't check
right now": a count is never guessed.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..minecraft import nbt
from ..minecraft.playeractions import Action

if TYPE_CHECKING:
    from ..core import ServerContext

CANT_CHECK = "Command Block can't check land claims right now, so progress waits."
OWNER_RE = re.compile(r"^Owner:\s*['\"]?([0-9a-fA-F-]*)['\"]?\s*$", re.M)
PARENT_RE = re.compile(r"^Parent Claim ID:\s*['\"]?(-?\d+)['\"]?\s*$", re.M)
# GriefPrevention answers in the console, but nobody has checked its exact
# words yet, so this stays "sent" rather than claiming it worked.
# Claims per owner, kept for a few seconds so one check reads the folder once.
OWNERS_FOR = 20.0
_owners: dict[Path, tuple[float | None, list[str] | None, dict[str, int]]] = {}
PLUGIN_REWARDS = {"claim_blocks": Action("adjustbonusclaimblocks {name} {amount}", done=())}


def on_plugins(ctx: ServerContext) -> bool:
    return ctx.config.server_type.content == "plugins"


def rewards(ctx: ServerContext) -> dict[str, Action]:
    """The claim reward commands this server's claims plugin or mod takes.
    Open Parties and Claims has no console command that adds to a
    player's bonus chunks, so it has none."""
    return PLUGIN_REWARDS if on_plugins(ctx) else {}


def count(ctx: ServerContext, uuid: str) -> int | None:
    """How many claims the player owns (chunks with Open Parties and
    Claims), or None when that can't be read right now."""
    try:
        if on_plugins(ctx):
            return _from_plugin(Path(ctx.mods.mods_dir) / "GriefPreventionData" / "ClaimData", uuid)
        from ..addons import world_path

        folder = world_path(ctx) / "data" / "openpartiesandclaims" / "player-claims"
        return _from_mod(folder, uuid)
    except (OSError, UnicodeDecodeError, nbt.NbtError, ValueError, TypeError):
        return None


def _from_plugin(folder: Path, uuid: str) -> int | None:
    if not folder.is_dir():
        return None  # MySQL, or GriefPrevention hasn't started yet
    paths = sorted(folder.glob("*.yml"))
    # The file names, not the folder's change time: Windows doesn't always
    # update a folder's time when a file is added.
    now, names = time.monotonic(), [path.name for path in paths]
    read_at, seen, owners = _owners.get(folder, (None, None, {}))
    # One read serves every player in a check, unless a claim file was added
    # or removed since.
    if read_at is None or now - read_at > OWNERS_FOR or seen != names:
        owners = {}
        for path in paths:
            found = path.read_text(encoding="utf-8")
            owner, parent = OWNER_RE.search(found), PARENT_RE.search(found)
            if owner and (not parent or parent.group(1) == "-1"):
                key = owner.group(1).lower()
                owners[key] = owners.get(key, 0) + 1
        _owners[folder] = (now, names, owners)
    return owners.get(uuid.lower(), 0)


def _from_mod(folder: Path, uuid: str) -> int | None:
    if not folder.is_dir():
        return None  # the mod hasn't started yet
    path = folder / f"{uuid}.nbt"
    if not path.is_file():
        return 0  # no claims yet
    dimensions = nbt.read(path.read_bytes()).get("dimensions")
    if not isinstance(dimensions, dict):
        return None
    return sum(_chunks(claims) for claims in dimensions.values())


def _chunks(dimension: Any) -> int:
    if not isinstance(dimension, dict) or not isinstance(dimension.get("claims", []), list):
        raise ValueError("not a claims list")
    return sum(
        len(c.get("positions") or []) for c in dimension.get("claims", []) if isinstance(c, dict)
    )
