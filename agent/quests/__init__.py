"""Quests and Roleplay: what players do on a server for a reward, and the
features the owner can turn on around it.

``rules.py`` checks what a quest may hold and ``book.py`` keeps the quests and
who joined them. The book hands the rest to ``progress.py`` (how far a player
is), ``claims.py`` ("I'm done" and the owner's answer), ``rewards.py`` (giving
them) and ``chat.py`` (!quests and the menu inside the game).

``roleplay.py`` is the list of features. The built-in ones are ``coins.py``,
``characters.py`` (races, cards and dice), ``roleplay_extras.py`` (titles,
bosses and events), ``leaderboards.py`` and ``playerguide.py``. The others
need a plugin or mod (``roleplay_mods.py`` picks it, ``modswap.py`` changes
it for another): ``joblevels.py``, ``skillsmagic.py``, ``landclaims.py`` and
``economy.py`` read what it saves, and ``modquests.py`` suggests quests that
fit the server's mods.

The rest of the agent imports from here only.
"""

from . import (
    characters,
    coins,
    economy,
    joblevels,
    leaderboards,
    modquests,
    modswap,
    playerguide,
    roleplay,
    roleplay_extras,
    roleplay_mods,
    skillsmagic,
)
from .book import Quests
from .rules import (
    MAX_STACK,
    Kind,
    QuestError,
    allowed_kinds,
    check_rewards,
    one_line,
    parse_id,
)

__all__ = [
    "MAX_STACK",
    "Kind",
    "QuestError",
    "Quests",
    "allowed_kinds",
    "characters",
    "check_rewards",
    "coins",
    "economy",
    "joblevels",
    "leaderboards",
    "modquests",
    "modswap",
    "one_line",
    "parse_id",
    "playerguide",
    "roleplay",
    "roleplay_extras",
    "roleplay_mods",
    "skillsmagic",
]
