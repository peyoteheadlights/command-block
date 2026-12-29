"""How each account likes the apps, kept here so it follows the person to every
device.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .manager import AuthManager


# How each account likes the apps (Simple or Technical, theme),
# kept here so the choice follows the person to every device.
PREFERENCE_CHOICES: dict[str, tuple[str, ...]] = {
    "mode": ("simple", "technical"),
    "theme": ("system", "light", "dark", "graphite", "contrast"),
    "tips": ("on", "off"),
}
PREFERENCE_DEFAULTS: dict[str, str] = {"mode": "simple", "theme": "system", "tips": "on"}

# "Is this your first time making a Minecraft server?" and, for "No",
# the kinds made before. first_time None: "I know what I'm doing".
WELCOME_KINDS = ("vanilla", "mods", "plugins", "bedrock")

# The warnings and tips each account hid, by their words' key, so they
# stay hidden on every device. "Show all warnings again" clears them.
HIDDEN_MAX = 200


class Preferences:
    """Mode, theme, tips, the first questions, hidden warnings and the alerts read."""

    def __init__(self, auth: AuthManager) -> None:
        self.auth = auth

    def get(self, user: str) -> dict[str, str]:
        saved = self.auth.db.get_setting(f"user:{user}:preferences", {}) or {}
        prefs = dict(PREFERENCE_DEFAULTS)
        for key, choices in PREFERENCE_CHOICES.items():
            if saved.get(key) in choices:
                prefs[key] = saved[key]
        return prefs

    def set(self, user: str, updates: dict[str, str]) -> dict[str, str]:
        prefs = self.get(user)
        for key, value in updates.items():
            if value not in PREFERENCE_CHOICES.get(key, ()):
                raise ValueError(f"{value!r} is not a choice for {key}")
            prefs[key] = value
        self.auth.db.set_setting(f"user:{user}:preferences", prefs)
        return prefs

    def welcome(self, user: str) -> dict[str, Any]:
        saved = self.auth.db.get_setting(f"user:{user}:welcome", None)
        if not isinstance(saved, dict):
            return {"answered": False, "first_time": None, "kinds": []}
        kinds = [k for k in saved.get("kinds") or [] if k in WELCOME_KINDS]
        first = saved.get("first_time")
        return {
            "answered": True,
            "first_time": first if first in (True, False) else None,
            "kinds": kinds,
        }

    def set_welcome(
        self, user: str, first_time: bool | None, kinds: Sequence[str], defaults: bool = True
    ) -> dict[str, Any]:
        """Saves the answers. On first run (``defaults``) they also pick the
        mode and tips: Yes is Simple mode with tips, No and "I know what I'm
        doing" Technical without. PC settings changes only the kinds."""
        if any(k not in WELCOME_KINDS for k in kinds):
            raise ValueError("Unknown kind of server.")
        if not defaults:
            first_time = self.welcome(user)["first_time"]
        if first_time is not False and defaults:
            kinds = []  # only "No" asks which kinds
        kinds = [k for k in WELCOME_KINDS if k in kinds]
        self.auth.db.set_setting(f"user:{user}:welcome", {"first_time": first_time, "kinds": kinds})
        if not defaults:
            return self.welcome(user)
        self.set(
            user,
            {
                "mode": "simple" if first_time else "technical",
                "tips": "on" if first_time else "off",
            },
        )
        return self.welcome(user)

    def kind_tips(self, user: str) -> list[str]:
        """The kinds whose tips the New server panel shows. Tips on: every
        kind. Otherwise, after "No", the kinds not made before, once each
        (``made_kind``). Kinds hidden with "Don't show again" are left out."""
        if self.get(user)["tips"] == "on":
            kinds = list(WELCOME_KINDS)
        else:
            answers = self.welcome(user)
            made = answers["kinds"] if answers["first_time"] is False else WELCOME_KINDS
            kinds = [k for k in WELCOME_KINDS if k not in made]
        hidden = set(self.hidden(user))
        return [k for k in kinds if f"tip.kind.{k}" not in hidden]

    def made_kind(self, user: str, kind: str) -> None:
        """A server of this kind was made, so its tips were seen: after "No"
        it now counts as a kind made before."""
        saved = self.auth.db.get_setting(f"user:{user}:welcome", None)
        if not isinstance(saved, dict) or saved.get("first_time") is not False:
            return
        kinds = self.welcome(user)["kinds"]
        if kind in WELCOME_KINDS and kind not in kinds:
            ordered = [k for k in WELCOME_KINDS if k in (*kinds, kind)]
            self.auth.db.set_setting(f"user:{user}:welcome", {**saved, "kinds": ordered})

    def hidden(self, user: str) -> list[str]:
        saved = self.auth.db.get_setting(f"user:{user}:hidden", [])
        return [k for k in saved if isinstance(k, str)] if isinstance(saved, list) else []

    def hide(self, user: str, key: str) -> list[str]:
        keys = self.hidden(user)
        if key not in keys:
            keys = [*keys, key][-HIDDEN_MAX:]
            self.auth.db.set_setting(f"user:{user}:hidden", keys)
        return keys

    def show_all_again(self, user: str) -> None:
        self.auth.db.set_setting(f"user:{user}:hidden", [])

    # -- alerts read -----------------------------------------------------
    # The newest alert each account has read, like a chat app's read marker:
    # every alert after it is unread, on every device the account uses.
    def alerts_read(self, user: str) -> int:
        return int(self.auth.db.get_setting(f"user:{user}:alerts_read", 0) or 0)

    def mark_alerts_read(self, user: str, up_to: int) -> int:
        # Only moves forward, so a device that's behind can't unread anything.
        read = max(self.alerts_read(user), up_to)
        self.auth.db.set_setting(f"user:{user}:alerts_read", read)
        return read
