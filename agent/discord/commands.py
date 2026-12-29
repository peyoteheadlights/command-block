"""Every slash command and button the bot has, with the permission each one
needs, and what Discord is told about them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..events import Event
from ..game_events import ANSWERS
from ..security import permissions as P
from .calls import Button, Call, Command
from .membercommands import (
    answer_address,
    answer_form,
    link,
    my_links,
    report,
    see_report,
    show_level,
    show_stats,
    unlink,
    whitelist_add,
    whitelist_ask,
)
from .questcommands import (
    answer_claim,
    event_create,
    poll_create,
    quest_create,
    quest_done,
    quest_join,
    quest_progress,
    quest_suggest,
    rsvp,
    vote,
)
from .servercommands import (
    answer_request,
    backup,
    diagnose_server,
    ip,
    kick_or_ban,
    players,
    rented_start,
    rented_status,
    rented_stop,
    request_start,
    restart,
    start,
    status,
    store_link,
)

if TYPE_CHECKING:
    from ..core import ServerContext


NAME_OPTION = {
    "type": 3,
    "name": "name",
    "description": "Your Minecraft name",
    "required": True,
    "max_length": 17,
}


def command_list(names: dict[str, str], rented: dict[str, str] | None = None) -> list[dict]:
    """The commands as Discord registers them in one Discord server. The
    server option lists that Discord server's own Minecraft servers; /rented
    is there only when the owner put a rented server on Discord."""
    server = {
        "type": 3,
        "name": "server",
        "description": "Which Minecraft server",
        "required": False,
        "choices": [{"name": name[:100], "value": sid} for sid, name in sorted(names.items())][:25],
    }
    out: list[dict] = []
    for command in COMMANDS.values():
        options = list(command.options)
        if command.group == "rented":
            if not rented:
                continue
            choices = [{"name": n[:100], "value": i} for i, n in sorted(rented.items())][:25]
            options = [{**RENTED_OPTION, "choices": choices}]
        if command.needs_server and server["choices"]:
            options.append(server)
        entry = {
            "name": command.name.split(" ")[-1],
            "description": command.description,
            "type": 1,
            "options": options,
        }
        if not command.group:
            out.append(entry)
            continue
        group = next((c for c in out if c["name"] == command.group), None)
        if group is None:
            group = {
                "name": command.group,
                "description": GROUPS[command.group],
                "type": 1,
                "options": [],
            }
            out.append(group)
        group["options"].append(entry)  # a subcommand: an option of type 1
    return out


def on_the_list(data: dict) -> bool:
    """A command, button or pop-up form the bot has: all a Bot link may
    pass on (permissions.check_bot_link)."""
    body, kind = data.get("data") or {}, data.get("type")
    if kind == 2:
        name = str(body.get("name"))
        if name in GROUPS:
            name = f"{name} {(body.get('options') or [{}])[0].get('name')}"
        return name in COMMANDS
    if kind == 3:
        custom = str(body.get("custom_id") or "")
        return custom == "cancel" or custom.removeprefix("sure:").split(":")[0] in BUTTONS
    if kind == 5:
        _, wanted, *_ = str(body.get("custom_id")).split(":") + ["", ""]
        return str(body.get("custom_id")).startswith("form:") and bool(
            wanted in COMMANDS and COMMANDS[wanted].form
        )
    return False


def form_of(command: Command, ctx: ServerContext) -> dict:
    """A command's pop-up form, tied to the server it was opened for."""
    return {
        "custom_id": f"form:{command.name}:{ctx.core.botpc.to_discord(ctx.server_id)}",
        "title": command.form_title.format(server=ctx.name)[:45],
        "components": [{"type": 1, "components": [box]} for box in command.form],
    }


def form_values(body: dict) -> dict[str, str]:
    """What was typed in a pop-up form, by field. Only text, and the same
    checks as the command's options run on it afterwards."""
    out: dict[str, str] = {}
    for row in body.get("components") or []:
        for box in row.get("components") or [row.get("component") or {}]:
            if box.get("custom_id") and isinstance(box.get("value"), str):
                out[str(box["custom_id"])] = box["value"]
    return out


BUTTON_ARGS = ("username", "claim_id", "form_id", "address_id", "report_id")


def alert_buttons(event: Event, ctx: ServerContext) -> list[dict]:
    """The buttons under an alert in the alerts channel."""
    data = event.data or {}
    # The button's argument: a player, or the claim, request, address or report.
    name = str(
        next((data[k] for k in BUTTON_ARGS if data.get(k)), "")  # first one the alert has
    )
    wanted = {
        "player_joined": ("kick", "ban"),
        "player_left": ("ban",),
        "server_crashed": ("restart",),
        "crash_loop": ("restart",),
        "server_not_answering": ("restart",),
        "low_tps": ("restart",),
        "high_mspt": ("restart",),
        "backup_failed": ("backup",),
        "backup_copy_failed": ("backup",),
        "start_request": ("start_yes", "start_no"),
        "quest_claim": ("claim_yes", "claim_no"),
        "whitelist_form": ("form_yes", "form_no"),
        "new_address": ("address_allow", "address_ignore"),
        "player_report": ("report_see",),
    }.get(event.type, ())
    if not ctx.config.server_type.bans:
        wanted = tuple(a for a in wanted if a != "ban")
    if event.type.startswith("player_") and not name:
        wanted = ()
    if event.type == "new_address":
        name = str(data.get("address_id") or "")
    row = [
        {
            "type": 2,
            "style": BUTTONS[a].style,
            "label": BUTTONS[a].label,
            "custom_id": f"{a}:{ctx.core.botpc.to_discord(ctx.server_id)}:{name}"[:100],
        }
        for a in wanted
    ]
    return [{"type": 1, "components": row}] if row else []


def rsvp_buttons(event: dict[str, Any], server: str) -> list[dict]:
    """Going / Maybe / Can't, until the event ends or is called off."""
    if event["state"] not in ("coming", "on"):
        return []
    return [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": BUTTONS[f"rsvp_{a}"].style,
                    "label": BUTTONS[f"rsvp_{a}"].label,
                    "custom_id": f"rsvp_{a}:{server}:{event['id']}",
                }
                for a in ANSWERS
            ],
        }
    ]


def vote_buttons(poll: dict[str, Any], server: str) -> list[dict]:
    """One button per answer while the poll is open."""
    if not poll["open"]:
        return []
    return [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 1,
                    "label": answer[:80],
                    "custom_id": f"vote:{server}:{poll['id']}.{i}",
                }
                for i, answer in enumerate(poll["answers"])
            ],
        }
    ]


def sure_buttons(button: Button, call: Call) -> list[dict]:
    assert call.ctx is not None
    server = call.ctx.core.botpc.to_discord(call.ctx.server_id)
    return [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 4,
                    "label": f"Yes, {button.label.lower()}",
                    "custom_id": f"sure:{button.action}:{server}:{call.arg}"[:100],
                },
                {"type": 2, "style": 2, "label": "Cancel", "custom_id": "cancel"},
            ],
        }
    ]


# The quest kinds for /quest create (Discord's choices: name shown, value sent).
KIND_CHOICES = [
    {"name": "A stat count (goal: mined:diamond_ore)", "value": "stat"},
    {"name": "An advancement (goal: end/kill_dragon)", "value": "advancement"},
    {"name": "Hours played", "value": "playtime"},
    {"name": "Joins", "value": "joins"},
    {"name": "Bring items (goal: diamond)", "value": "items"},
    {"name": "Needs approval", "value": "approval"},
]
TITLE_OPTION = {
    "type": 3,
    "name": "title",
    "description": "The quest",
    "required": True,
    "max_length": 80,
}
QUEST_OPTION = {
    "type": 4,
    "name": "quest",
    "description": "The quest's number on the board",
    "required": True,
    "min_value": 1,
}
RENTED_OPTION = {
    "type": 3,
    "name": "rented",
    "description": "Which rented server",
    "required": True,
}
GROUPS = {
    "rented": "Rented servers on a host: status, start and stop",
    "quest": "Quests: join one, see your progress, say you're done",
    "event": "Events: make one (if your Discord role may)",
    "poll": "Polls: make one (if your Discord role may)",
    "whitelist": "Whitelist: add a player (if your Discord role may), or ask to join",
}
EVENT_KINDS = [
    {"name": "Online 15 minutes during it", "value": "online"},
    {"name": "Earn an advancement during it (goal: end/kill_dragon)", "value": "advancement"},
    {"name": "A moderator says who came", "value": "approval"},
]

REWARD_OPTIONS = [
    {"type": 8, "name": "role", "description": "Reward: a Discord role"},
    {
        "type": 3,
        "name": "item",
        "description": "Reward: an item, like diamond",
        "max_length": 100,
    },
    {
        "type": 4,
        "name": "item_count",
        "description": "How many of the item (1-64)",
        "min_value": 1,
        "max_value": 64,
    },
    {
        "type": 4,
        "name": "xp_levels",
        "description": "Reward: Minecraft XP levels (1-30)",
        "min_value": 1,
        "max_value": 30,
    },
    {
        "type": 4,
        "name": "level_xp",
        "description": "Reward: Level XP (1-500)",
        "min_value": 1,
        "max_value": 500,
    },
]

COMMANDS: dict[str, Command] = {
    c.name: c
    for c in (
        Command(
            "status",
            "Is the Minecraft server online, and how many are playing",
            P.SERVER_VIEW,
            status,
        ),
        Command("players", "Who's playing right now", P.SERVER_VIEW, players),
        # Rented servers (agent/rented.py): only status, start and stop.
        Command(
            "rented status",
            "Is the rented server online",
            P.SERVER_VIEW,
            rented_status,
            needs_server=False,
        ),
        Command(
            "rented start",
            "Start the rented server (if your Discord role may start servers)",
            P.SERVER_CONTROL,
            rented_start,
            needs_server=False,
            slow=True,
        ),
        Command(
            "rented stop",
            "Stop the rented server (if your Discord role may start servers)",
            P.SERVER_CONTROL,
            rented_stop,
            needs_server=False,
            slow=True,
        ),
        Command("ip", "How to join the Minecraft server", P.SERVER_VIEW, ip, slow=True),
        Command("store", "Where to support the Minecraft server", P.SERVER_VIEW, store_link),
        Command(
            "start",
            "Start the Minecraft server (if your Discord role may)",
            P.SERVER_CONTROL,
            start,
            slow=True,
        ),
        Command(
            "diagnose",
            "Test joining the Minecraft server and see what stops players (if your role may)",
            P.SERVER_DIAGNOSE,
            diagnose_server,
            slow=True,
        ),
        Command(
            "request-start",
            "Ask the owner and moderators to start the Minecraft server",
            P.SERVER_VIEW,
            request_start,
        ),
        Command(
            "link",
            "Link your Minecraft account to your Discord account",
            P.SERVER_VIEW,
            link,
            options=[NAME_OPTION],
        ),
        Command(
            "links", "Your linked Minecraft accounts", P.SERVER_VIEW, my_links, needs_server=False
        ),
        Command(
            "stats",
            "A player's stats: playtime, deaths, mobs, blocks, advancements",
            P.SERVER_VIEW,
            show_stats,
            options=[
                {
                    **NAME_OPTION,
                    "name": "player",
                    "description": "The Minecraft name (leave out for your own)",
                    "required": False,
                }
            ],
        ),
        Command(
            "level",
            "Your Level, your XP and your next Level role",
            P.SERVER_VIEW,
            show_level,
            needs_server=False,
            slow=True,
        ),
        Command("quest join", "Join a quest", P.SERVER_VIEW, quest_join, options=[QUEST_OPTION]),
        Command(
            "quest progress",
            "How far you are on your quests",
            P.SERVER_VIEW,
            quest_progress,
            options=[{**QUEST_OPTION, "required": False}],
        ),
        Command(
            "quest done",
            "Say you've done a quest (items are counted, never taken)",
            P.SERVER_VIEW,
            quest_done,
            slow=True,
            options=[
                QUEST_OPTION,
                {"type": 3, "name": "note", "description": "What you did", "max_length": 300},
                {"type": 11, "name": "screenshot", "description": "A screenshot, if it helps"},
            ],
        ),
        Command(
            "quest suggest",
            "Suggest a quest to the owner and moderators",
            P.SERVER_VIEW,
            quest_suggest,
            options=[
                TITLE_OPTION,
                {"type": 3, "name": "details", "description": "More about it", "max_length": 300},
            ],
        ),
        Command(
            "quest create",
            "Make a quest (if your Discord role may)",
            P.QUESTS_MANAGE,
            quest_create,
            slow=True,
            options=[
                TITLE_OPTION,
                {
                    "type": 3,
                    "name": "kind",
                    "description": "What it asks for",
                    "required": True,
                    "choices": KIND_CHOICES,
                },
                {
                    "type": 3,
                    "name": "goal",
                    "description": "The stat, advancement or item",
                    "max_length": 100,
                },
                {
                    "type": 4,
                    "name": "count",
                    "description": "How many (hours for playtime)",
                    "min_value": 1,
                },
                {
                    "type": 3,
                    "name": "repeat",
                    "description": "How often it comes back (00:00 on the PC's clock)",
                    "choices": [
                        {"name": "Once", "value": "once"},
                        {"name": "Every day", "value": "daily"},
                        {"name": "Every week (Monday)", "value": "weekly"},
                        {"name": "Every month", "value": "monthly"},
                        {"name": "Every year", "value": "yearly"},
                    ],
                },
                {
                    "type": 3,
                    "name": "ends",
                    "description": "Last day, like 2026-12-31",
                    "max_length": 10,
                },
                {"type": 3, "name": "details", "description": "More about it", "max_length": 300},
                *REWARD_OPTIONS,
            ],
        ),
        Command(
            "event create",
            "Make an event (if your Discord role may)",
            P.QUESTS_MANAGE,
            event_create,
            slow=True,
            options=[
                {
                    "type": 3,
                    "name": "title",
                    "description": "The event",
                    "required": True,
                    "max_length": 80,
                },
                {
                    "type": 3,
                    "name": "start",
                    "description": "When, on the PC's clock, like 2026-10-30 20:00",
                    "required": True,
                    "max_length": 16,
                },
                {
                    "type": 4,
                    "name": "minutes",
                    "description": "How long (15 to 1440 minutes, 60 if left out)",
                    "min_value": 15,
                    "max_value": 1440,
                },
                {
                    "type": 3,
                    "name": "kind",
                    "description": "How attendance is counted",
                    "choices": EVENT_KINDS,
                },
                {
                    "type": 3,
                    "name": "goal",
                    "description": "The advancement, for that kind",
                    "max_length": 100,
                },
                {
                    "type": 5,
                    "name": "start_server",
                    "description": "Start the server 10 minutes before",
                },
                {"type": 3, "name": "details", "description": "More about it", "max_length": 300},
                *REWARD_OPTIONS,
            ],
        ),
        Command(
            "poll create",
            "Make a poll (if your Discord role may)",
            P.QUESTS_MANAGE,
            poll_create,
            options=[
                {
                    "type": 3,
                    "name": "question",
                    "description": "The question",
                    "required": True,
                    "max_length": 150,
                },
                *(
                    {
                        "type": 3,
                        "name": f"answer{i}",
                        "description": f"Answer {i}",
                        "required": i <= 2,
                        "max_length": 55,
                    }
                    for i in range(1, 6)
                ),
                {
                    "type": 4,
                    "name": "hours",
                    "description": "Open for how many hours (1 to 168, 24 if left out)",
                    "min_value": 1,
                    "max_value": 168,
                },
            ],
        ),
        Command(
            "whitelist add",
            "Put a player on the whitelist (if your Discord role may)",
            P.PLAYERS_MANAGE,
            whitelist_add,
            slow=True,
            options=[{**NAME_OPTION, "description": "Their Minecraft name", "max_length": 20}],
        ),
        Command(
            "whitelist ask",
            "Ask the owner and moderators to let you in",
            P.SERVER_VIEW,
            whitelist_ask,
            form=[
                {
                    "type": 4,
                    "custom_id": "name",
                    "label": "Your Minecraft name",
                    "style": 1,
                    "min_length": 1,
                    "max_length": 20,
                    "required": True,
                },
                {
                    "type": 4,
                    "custom_id": "why",
                    "label": "Why you'd like to join",
                    "style": 2,
                    "min_length": 1,
                    "max_length": 300,
                    "required": True,
                },
            ],
            form_title="Ask to join {server}",
        ),
        Command(
            "report",
            "Report a player to the owner and moderators, privately",
            P.SERVER_VIEW,
            report,
            slow=True,
            options=[
                {
                    **NAME_OPTION,
                    "name": "player",
                    "description": "Who you're reporting",
                    "max_length": 20,
                },
                {
                    "type": 3,
                    "name": "reason",
                    "description": "What happened",
                    "required": True,
                    "max_length": 300,
                },
            ],
        ),
        Command(
            "unlink",
            "Remove one of your linked Minecraft accounts",
            P.SERVER_VIEW,
            unlink,
            needs_server=False,
            options=[{**NAME_OPTION, "description": "The Minecraft name to unlink"}],
        ),
    )
}

BUTTONS: dict[str, Button] = {
    b.action: b
    for b in (
        Button("kick", "Kick", P.PLAYERS_MANAGE, kick_or_ban, "Kick {name} from {server}?"),
        Button("ban", "Ban", P.PLAYERS_MANAGE, kick_or_ban, "Ban {name} from {server}?", 4),
        Button("restart", "Restart", P.SERVER_CONTROL, restart, "Restart {server} now?"),
        Button("backup", "Back up", P.BACKUPS_CREATE, backup, "Back up {server} now?"),
        Button("start_yes", "Start", P.SERVER_CONTROL, answer_request, style=3),
        Button("start_no", "Say no", P.SERVER_CONTROL, answer_request),
        Button("claim_yes", "Approve", P.QUESTS_MANAGE, answer_claim, style=3),
        Button("claim_no", "Refuse", P.QUESTS_MANAGE, answer_claim),
        Button("rsvp_going", "Going", P.SERVER_VIEW, rsvp, style=3),
        Button("rsvp_maybe", "Maybe", P.SERVER_VIEW, rsvp),
        Button("rsvp_no", "Can't", P.SERVER_VIEW, rsvp),
        Button("vote", "Vote", P.SERVER_VIEW, vote),
        Button("form_yes", "Approve", P.PLAYERS_MANAGE, answer_form, style=3),
        Button("form_no", "Say no", P.PLAYERS_MANAGE, answer_form),
        Button("address_allow", "Allow", P.PLAYERS_MANAGE, answer_address, style=3),
        Button("address_ignore", "Ignore", P.PLAYERS_MANAGE, answer_address),
        Button("report_see", "See the report", P.PLAYERS_MANAGE, see_report, style=1),
    )
}
