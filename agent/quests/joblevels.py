"""Job levels for the Jobs roleplay feature, read from the jobs plugin or
mod's own save files, and the commands for its rewards.

On Paper, Jobs Reborn keeps players in plugins/Jobs/jobs.sqlite.db. On
Fabric and NeoForge, JobsAddon keeps them in each player's file in the
world's playerdata folder. Both are only read, never written. When a file
can't be read (Jobs Reborn set up with MySQL, a file being saved, a mod
version that keeps them elsewhere) the answer is None and the quest says
"can't check right now": a level is never guessed.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from ..minecraft import nbt
from ..minecraft.playeractions import Action

if TYPE_CHECKING:
    from ..core import ServerContext

CANT_CHECK = "Command Block can't check job levels right now, so progress waits."
MAX_LEVEL = 1000
MAX_JOB_XP = 100_000
JOB_RE = re.compile(r"^[a-z0-9_]{1,40}$")
# The jobs each one comes with. Jobs Reborn's owner can add or rename jobs
# in plugins/Jobs/jobs, which are read when there.
PLUGIN_JOBS = (
    "woodcutter",
    "miner",
    "builder",
    "digger",
    "farmer",
    "hunter",
    "fisherman",
    "weaponsmith",
    "brewer",
    "enchanter",
    "explorer",
    "crafter",
)
MOD_JOBS = ("lumberjack", "miner", "brewer", "builder", "farmer", "fisher", "smith", "warrior")
LEVELS_SQL = (
    "SELECT COALESCE(NULLIF(j.job, ''), n.name) AS job, j.level FROM jobs j "
    "JOIN users u ON u.id = j.userid LEFT JOIN jobNames n ON n.id = j.jobid "
    "WHERE u.player_uuid = ?"
)
# Neither prints an answer anybody has checked yet, so these stay "sent"
# rather than claiming they worked. The pay boost is for every player in
# that job (Jobs Reborn has no boost for one player), for some minutes.
PLUGIN_REWARDS = {
    "job_xp": Action("jobs exp {name} {job} add {amount}", done=()),
    "job_pay_boost": Action("jobs boost {job} money {rate} {minutes}m", done=()),
}
MOD_REWARDS = {"job_xp": Action("job {name} add xp {job} {amount}", done=())}


def on_plugins(ctx: ServerContext) -> bool:
    return ctx.config.server_type.content == "plugins"


def job_names(ctx: ServerContext) -> list[str]:
    """The jobs a quest can name, lowercase."""
    if not on_plugins(ctx):
        return list(MOD_JOBS)
    folder = Path(ctx.mods.mods_dir) / "Jobs" / "jobs"
    try:
        found = sorted(
            p.stem.lower()
            for p in folder.glob("*.yml")
            if not p.stem.startswith("_") and JOB_RE.match(p.stem.lower())
        )
    except OSError:
        found = []
    return found or list(PLUGIN_JOBS)


def rewards(ctx: ServerContext) -> dict[str, Action]:
    """The job reward commands this server's jobs plugin or mod takes."""
    return PLUGIN_REWARDS if on_plugins(ctx) else MOD_REWARDS


def plain(job: str) -> str:
    """ "jobsaddon:miner" and "Miner" both mean "miner"."""
    return job.rpartition(":")[2].strip().lower()


def levels(ctx: ServerContext, uuid: str) -> dict[str, int] | None:
    """The player's level in each job ({} before they take one), or None
    when the levels can't be read right now."""
    try:
        if on_plugins(ctx):
            return _from_plugin(Path(ctx.mods.mods_dir) / "Jobs" / "jobs.sqlite.db", uuid)
        from ..addons import world_path

        return _from_mod(world_path(ctx) / "playerdata" / f"{uuid}.dat")
    except (OSError, sqlite3.Error, nbt.NbtError, ValueError, TypeError):
        return None


def _from_plugin(path: Path, uuid: str) -> dict[str, int] | None:
    if not path.is_file():
        return None  # MySQL, or Jobs Reborn hasn't started yet
    # Read-only, so a busy file is never locked or changed by us.
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)) as db:
        rows = db.execute(LEVELS_SQL, (uuid,)).fetchall()
    return {plain(str(job)): int(level) for job, level in rows if job}


def _from_mod(path: Path) -> dict[str, int] | None:
    if not path.is_file():
        return {}  # hasn't joined since, so no job yet
    jobs = nbt.read(path.read_bytes()).get("Jobs")
    if jobs is None:
        return {}
    if not isinstance(jobs, list):
        return None
    return {
        plain(str(j["Key"])): int(j["Level"])
        for j in jobs
        if isinstance(j, dict) and isinstance(j.get("Key"), str) and isinstance(j.get("Level"), int)
    }
