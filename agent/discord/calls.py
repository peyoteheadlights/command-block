"""What a slash command and a button are, and the reasons one is refused."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..jobs import JobConflict
from ..minecraft.playeractions import PlayerActionError
from ..quests import QuestError
from ..security.auth import Principal
from ..startrequests import StartRequestError
from ..whitelist import WhitelistError
from .botpc import LinkRefused
from .links import LinkError

if TYPE_CHECKING:
    from ..core import ServerContext
    from .bot import Bot


EPHEMERAL = 64
# Minecraft names as the server prints them; Floodgate's "." is kept.
NAME_RE = re.compile(r"^\.?[A-Za-z0-9_]{1,16}$")


class Refused(Exception):
    """A command that can't go ahead, with the words to say why."""


# Refusals whose words are safe to show in Discord as they are.
SAYS_WHY = (
    Refused,
    LinkError,
    StartRequestError,
    PlayerActionError,
    JobConflict,
    QuestError,
    WhitelistError,
    LinkRefused,
)


@dataclass
class Call:
    """One slash command as it arrived."""

    guild_id: str
    channel_id: str | None
    user: dict
    principal: Principal
    options: dict[str, Any]
    interaction: dict
    ctx: ServerContext | None = None
    arg: str = ""  # a button's player name

    @property
    def member_id(self) -> str:
        return str(self.user["id"])

    @property
    def member_name(self) -> str:
        return str(self.user.get("global_name") or self.user.get("username") or "someone")

    @property
    def button(self) -> str:
        """The pressed button's action, "kick" for "sure:kick:survival:Sam"."""
        return str(self.interaction["data"]["custom_id"]).removeprefix("sure:").split(":")[0]


Handler = Callable[["Bot", Call], Awaitable[str]]


@dataclass
class Command:
    name: str
    description: str
    # Checked like a route's: on the chosen server when needs_server, else
    # on at least one server. SERVER_VIEW is what everyone in a Discord
    # server tied to that Minecraft server holds.
    permission: str
    handler: Handler
    needs_server: bool = True
    options: list[dict] = field(default_factory=list)
    # Answered "thinking..." first, for work that can take longer than the
    # 3 seconds Discord waits for an answer.
    slow: bool = False
    # A pop-up form (Discord's modal) asks for these instead of command
    # options: text inputs, their values arriving as the options.
    form: list[dict] = field(default_factory=list)
    form_title: str = ""  # {server} filled in

    @property
    def group(self) -> str:
        """ "quest" for "quest join": Discord shows it as /quest join."""
        return self.name.split(" ")[0] if " " in self.name else ""


@dataclass
class Button:
    """A button under an alert. Its id is "action:server:player"; one with
    ``sure`` asks "Are you sure?" (only the presser sees it) first."""

    action: str
    label: str
    permission: str
    handler: Handler
    sure: str | None = None  # the question; {name} and {server} filled in
    style: int = 2  # Discord's grey; 1 blue, 3 green, 4 red
