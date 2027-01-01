"""Suggested fixes for one server, behind the Overview's Recommendations card.

Each rule looks at measured facts only (house rule 1) and either says
nothing or returns one recommendation: what to do, one line on why, the
evidence it is based on, and where in the apps the fix is. A rule
never fires from a value nobody measured, and nothing here changes
anything on the PC; the person always presses the button themselves.

Later features add rules here (updates) instead of adding banners of
their own.

The person can dismiss a recommendation (hidden on this server until they
bring it back) or snooze it (hidden until its evidence changes, or until the
problem goes away and comes back).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import appinfo, memory
from .minecraft.analyzer import fix_for
from .minecraft.java import memory_limit_mb

DAY = 86400.0
BACKUP_MAX_AGE_DAYS = 7
CRASH_DAYS = 7  # a crash this recent gets a suggestion
BUSY_PLAYERS = 2  # "player count is high" for a home server
SLOW_SHARE = 0.25  # speed below the alert line in a quarter of busy samples
SLOW_MIN_SAMPLES = 5


@dataclass
class Facts:
    """Everything the rules may look at, as measured. None means unknown."""

    now: float
    backups: list[dict[str, Any]]  # newest first
    schedules: list[dict[str, Any]]
    samples: list[dict[str, Any]]  # the last hour of metrics, oldest first
    sample_interval: float
    memory_limit_mb: int | None
    disk_free_gb: float | None
    disk_alert_gb: float
    tps_alert: float
    mod_updates: list[dict[str, Any]]
    java: dict[str, Any] | None  # java_compatibility from the server status
    auto_restart: bool
    crashes: list[dict[str, Any]] = field(default_factory=list)  # newest first
    # TPS detection's result for this start (agent/monitoring/tps.py).
    tps: dict[str, Any] | None = None
    modrinth: bool = False  # this server type installs mods from Modrinth
    spark_installed: bool | None = None
    # The running servers' memory limits added up, against the PC's
    # measured total (agent/memory.py). None when RAM couldn't be read.
    memory: dict[str, Any] | None = None
    power: dict[str, Any] | None = None  # agent/keepawake.py status()
    offsite_folder: str = ""  # backups.offsite_directory, "" when off
    # Installed with the setup, whose Start menu entry installs Java.
    installed: bool = False
    # Tailscale said it stopped after the agent moved onto it.
    tailscale_down: bool = False
    mods: list[dict[str, Any]] = field(default_factory=list)  # installed, as list_installed
    online_at: float | None = None  # when the server last came online, None when off
    # What the answer check found while the server runs (agent/monitoring/answering.py).
    not_answering: dict[str, Any] | None = None
    # The Discord bot's first problem (agent/discord/bot.py), None when fine or off.
    discord: dict[str, Any] | None = None
    # The server's type and what its console last printed (None: not yet).
    type_id: str = ""
    type_name: str = ""
    minecraft_version: str | None = None
    loader_version: str | None = None
    # Safety notes (agent/notes.py): warnings matching this server, known
    # bad files found on it, and the "Notes from 40 days ago" label when the
    # notes file is out of date.
    advisories: list[dict[str, Any]] = field(default_factory=list)
    bad_files: list[dict[str, Any]] = field(default_factory=list)
    notes_age: str | None = None
    # Newer server software (agent/softwarecheck.py), as last checked.
    software: dict[str, Any] = field(default_factory=dict)
    # Add-on suggestions (agent/suggestions.py): the last check, the
    # speed-ups with their measured reason, and who the server is for.
    addons: dict[str, Any] | None = None
    speed_ups: dict[str, Any] = field(default_factory=dict)
    played_by: str = ""
    # The same mod twice, or add-ons that do the same job (agent/mods/overlap.py).
    overlaps: list[dict[str, Any]] = field(default_factory=list)
    # The Modrinth Server Project lists an older upload of ours (agent/modrinthshare.py).
    modrinth_older: dict[str, Any] | None = None


@dataclass
class Recommendation:
    id: str
    title: str
    reason: str
    evidence: str
    action: dict[str, str]  # {"label": ..., "page": ...}
    fingerprint: str
    details: dict[str, Any] = field(default_factory=dict)  # numbers and sources

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "reason": self.reason,
            "evidence": self.evidence,
            "action": self.action,
            "details": self.details,
        }


Rule = Callable[[Facts], Recommendation | list[Recommendation] | None]


def _days(seconds: float) -> str:
    days = int(seconds // DAY)
    return "1 day" if days == 1 else f"{days} days"


def no_recent_backup(f: Facts) -> Recommendation | None:
    good = [b for b in f.backups if b.get("status") == "ok"]
    if not good:
        return Recommendation(
            id="no_backup",
            title="Take a first backup",
            reason="If the world breaks, a backup is the only way back.",
            evidence="No checked backup of this server exists yet.",
            action={"label": "Back up now", "page": "backups"},
            fingerprint="none",
            details={"backups_recorded": len(f.backups), "source": "backups table"},
        )
    newest = good[0]
    age = f.now - float(newest["created_at"])
    if age < BACKUP_MAX_AGE_DAYS * DAY:
        return None
    return Recommendation(
        id="old_backup",
        title="Back up the world",
        reason="The newest backup is over a week old. A problem now would lose that week.",
        evidence=f"Last checked backup was {_days(age)} ago ({newest['name']}).",
        action={"label": "Back up now", "page": "backups"},
        fingerprint=f"backup:{newest['id']}",
        details={"backup": newest["name"], "age_seconds": round(age), "source": "backups table"},
    )


def no_backup_schedule(f: Facts) -> Recommendation | None:
    def backs_up(s: dict[str, Any]) -> bool:  # on its own or as one of its steps
        steps = (s.get("payload") or {}).get("steps") or [] if s.get("task") == "steps" else [s]
        return any(step.get("task") == "backup" for step in steps)

    if any(s.get("enabled") and backs_up(s) for s in f.schedules):
        return None
    return Recommendation(
        id="no_backup_schedule",
        title="Back up automatically",
        reason="A daily backup means you never have to remember.",
        evidence="No backup schedule is on for this server.",
        action={"label": "Add schedule", "page": "schedules"},
        fingerprint=f"schedules:{len(f.schedules)}",
        details={"schedules": len(f.schedules), "source": "schedules table"},
    )


def newest_crash(f: Facts) -> Recommendation | None:
    """The newest crash of the last week, as the analyzer read it. A cause
    rated confirmed or likely gets its fix; anything less says what was found
    and offers the Get help file, so nobody is sent after a guess. A good
    start since then ends it, except running out of memory, which happens
    while the server runs."""
    if not f.crashes or float(f.crashes[0].get("ts") or 0) < f.now - CRASH_DAYS * DAY:
        return None
    crash = f.crashes[0]
    category = crash.get("category")
    if category != "OutOfMemoryError" and (f.online_at or 0) > float(crash["ts"]):
        return None
    analysis = (crash.get("context") or {}).get("analysis") or {}
    confidence = crash.get("confidence") or "unknown"
    fix = fix_for(category, confidence, analysis.get("suspect_mods") or [], f.mods)
    age = f.now - float(crash["ts"])
    when = "under a day ago" if age < DAY else f"{_days(age)} ago"
    found = crash.get("summary") or "The cause could not be read from the log."
    details = {
        "crash_id": crash.get("id"),
        "category": category,
        "confidence": confidence,
        "fix": fix,
        "source": "crash analyzer (rule match on the log, with its confidence)",
    }
    if fix is None:
        return Recommendation(
            id="crash",
            title="Get help with the crash",
            reason="Command Block couldn't tell for sure what caused it.",
            evidence=f"It crashed {when}. What the log shows: {found}",
            action={"label": "Get help file", "page": "crashes"},
            fingerprint=f"crash:{crash.get('id')}",
            details=details,
        )
    return Recommendation(
        id="crash",
        title=fix["title"],
        reason=f"It crashed {when} and the log shows why ({confidence}).",
        evidence=found,
        action={"label": fix["label"], "page": "crashes"},
        fingerprint=f"crash:{crash.get('id')}:{f.memory_limit_mb}",
        details=details,
    )


def disk_low(f: Facts) -> Recommendation | None:
    if f.disk_free_gb is None or f.disk_free_gb >= f.disk_alert_gb:
        return None
    return Recommendation(
        id="disk_low",
        title="Free up disk space",
        reason="Backups and the world stop saving when the drive is full.",
        evidence=f"{f.disk_free_gb:.1f} GB free on the server's drive, below the "
        f"{f.disk_alert_gb:g} GB alert line.",
        action={"label": "See what uses space", "page": "performance"},
        fingerprint=f"disk:{int(f.disk_free_gb)}",
        details={"free_gb": f.disk_free_gb, "alert_gb": f.disk_alert_gb, "source": "disk usage"},
    )


def mod_updates(f: Facts) -> Recommendation | None:
    if not f.mod_updates:
        return None
    names = [m["name"] for m in f.mod_updates]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    count = len(names)
    return Recommendation(
        id="mod_updates",
        title=f"Update {count} mod{'s' if count != 1 else ''}",
        reason="Updates often fix bugs and crashes.",
        evidence=f"Modrinth has newer builds for {shown}.",
        action={"label": "Open mods", "page": "mods"},
        fingerprint="updates:" + ",".join(sorted(m["mod_id"] for m in f.mod_updates)),
        details={"mods": names, "source": "last Modrinth update check"},
    )


def java_too_old(f: Facts) -> Recommendation | None:
    if not f.java or f.java.get("verdict") != "incompatible":
        return None
    reason = "This Minecraft version won't start on the Java installed now."
    if f.installed:
        # The setup installs Java and points this server at it, on the PC.
        reason += (
            f' On the PC, open "{appinfo.SETUP_SHORTCUT}" from the Start menu, then '
            '"Java for your servers", and tick this server.'
        )
    return Recommendation(
        id="java_too_old",
        title=f"Install Java {f.java['required']}",
        reason=reason,
        evidence=f"Minecraft {f.java['minecraft_version']} needs Java {f.java['required']}; "
        f"this PC has Java {f.java['java_major']}.",
        action={"label": "Get Java", "url": "https://adoptium.net/temurin/releases/"},
        fingerprint=f"java:{f.java['java_major']}:{f.java['required']}",
        details={k: f.java.get(k) for k in ("java_major", "required", "minecraft_version")},
    )


def auto_restart_off(f: Facts) -> Recommendation | None:
    if f.auto_restart:
        return None
    return Recommendation(
        id="auto_restart_off",
        title="Restart after a crash",
        reason="With this off, a crash keeps the server down until someone starts it.",
        evidence="Restart after a crash is off.",
        action={"label": "Open settings", "page": "settings"},
        fingerprint="auto_restart:off",
        details={"setting": "monitor.auto_restart", "value": False},
    )


def slow_while_busy(f: Facts) -> Recommendation | None:
    busy = [
        s
        for s in f.samples
        if s.get("players") is not None
        and s["players"] >= BUSY_PLAYERS
        and s.get("tps") is not None
    ]
    slow = [s for s in busy if s["tps"] < f.tps_alert]
    if len(slow) < SLOW_MIN_SAMPLES or len(slow) < SLOW_SHARE * len(busy):
        return None
    worst = min(s["tps"] for s in slow)
    return Recommendation(
        id="slow_while_busy",
        title="Reduce lag when friends play",
        reason="The server falls behind when several people are on.",
        evidence=f"Game speed dropped below {f.tps_alert:g} of 20 in {len(slow)} of {len(busy)} "
        f"readings with {BUSY_PLAYERS} or more players in the last hour (lowest {worst:.1f}).",
        action={"label": "Open performance", "page": "performance"},
        fingerprint=f"slow:{len(slow) // 10}",
        details={
            "busy_samples": len(busy),
            "slow_samples": len(slow),
            "lowest_tps": worst,
            "tps_alert": f.tps_alert,
            "source": "TPS samples with player counts",
        },
    )


def install_spark(f: Facts) -> Recommendation | None:
    """Only when automatic detection asked and nothing answered. spark adds
    a way to read the game speed; it does not make anything faster."""
    tps = f.tps or {}
    if (
        not f.modrinth
        or f.spark_installed is not False
        or tps.get("mode") != "auto"
        or tps.get("state") != "unavailable"
        or not tps.get("tried")
    ):
        return None
    tried = ", ".join(str(t.get("command")) for t in tps["tried"])
    return Recommendation(
        id="install_spark",
        title="Install spark to see game speed",
        reason="Game speed shows as Unknown because nothing on this server reports it.",
        evidence=f"Asked with {tried} when the server started; none answered.",
        action={"label": "Find spark", "page": "mods", "search": "spark"},
        fingerprint="spark:" + ",".join(sorted(str(t.get("command")) for t in tps["tried"])),
        details={"tried": [t.get("command") for t in tps["tried"]], "source": "TPS detection"},
    )


def memory_over_pc(f: Facts) -> Recommendation | None:
    m = f.memory
    if not m or not m.get("total_mb") or m["together_mb"] <= m["total_mb"]:
        return None
    names = ", ".join(m["names"])
    return Recommendation(
        id="memory_over_pc",
        title="Lower the memory limits",
        reason="Running servers are allowed more memory than the PC has, so one may crash.",
        evidence=f"{names} may use up to {m['together_mb'] / 1024:.1f} GB together; this PC "
        f"has {m['total_mb'] / 1024:.1f} GB.",
        action={"label": "Open game settings", "page": "game-settings"},
        fingerprint=f"memory:{m['together_mb']}:{m['total_mb']}",
        details={**m, "source": "-Xmx of running servers; total memory measured by psutil"},
    )


def pc_may_sleep(f: Facts) -> Recommendation | None:
    p = f.power
    if not p or not p.get("supported"):
        return None
    if not p.get("enabled"):
        return Recommendation(
            id="pc_may_sleep",
            title="Keep the PC awake",
            reason="If Windows sleeps, the server stops for everyone playing.",
            evidence="Keep the PC awake is off.",
            action={"label": "Open PC settings", "page": "app-settings"},
            fingerprint="keep_awake:off",
            details={"setting": "power.keep_awake", "value": False},
        )
    notes = p.get("still_sleeps") or []
    if not notes:
        return None
    if "on_battery" in notes:
        evidence = "This PC is running on battery. Windows can still sleep when it runs low."
    else:
        evidence = "Closing the lid puts this PC to sleep (Windows power settings)."
    return Recommendation(
        id="pc_may_sleep",
        title="Windows can still sleep",
        reason="Keep awake is on, but some things still put the PC to sleep.",
        evidence=evidence,
        action={"label": "Open PC settings", "page": "app-settings"},
        fingerprint="sleep:" + ",".join(sorted(notes)),
        details={"still_sleeps": notes, "source": "battery (psutil), lid (Windows power plan)"},
    )


def offsite_backups(f: Facts) -> Recommendation | None:
    good = [b for b in f.backups if b.get("status") == "ok"]
    if not good:
        return None  # no_backup comes first
    if not f.offsite_folder:
        return Recommendation(
            id="offsite_backups",
            title="Keep a copy off this PC",
            reason="Backups on the same drive are lost if the drive fails.",
            evidence="No folder for second copies is set.",
            action={"label": "Open backups", "page": "backups"},
            fingerprint="offsite:none",
            details={"setting": "backups.offsite_directory", "value": ""},
        )
    newest = good[0]
    copy = newest.get("copy") or {}
    if copy.get("state") in ("failed", "unreachable", "missing"):
        return Recommendation(
            id="offsite_copy_failed",
            title="Copy the newest backup off the PC",
            reason="The newest backup has no second copy.",
            evidence=f"{newest['name']}: {copy.get('reason') or 'not copied'}.",
            action={"label": "Open backups", "page": "backups"},
            fingerprint=f"offsite:{newest['id']}:{copy.get('state')}",
            details={"backup": newest["name"], "copy": copy, "source": "backups table"},
        )
    return None


def tailscale_stopped(f: Facts) -> Recommendation | None:
    if not f.tailscale_down:
        return None
    return Recommendation(
        id="tailscale_stopped",
        title="Phones can't reach this PC: Tailscale stopped",
        reason="Phones and other PCs reach the agent through Tailscale.",
        evidence="Tailscale says it isn't connected.",
        action={"label": "Reconnect", "page": "tailscale"},
        fingerprint="tailscale:down",
        details={"source": "tailscale status --json, checked every minute"},
    )


DISCORD_WORDS = {
    "token_rejected": (
        "Discord refused the bot's token",
        "Paste a new token: reset it in Discord's developer portal.",
    ),
    "intents_refused": (
        "The Discord bot can't log in",
        "It asked for a switch that's off in Discord's developer portal.",
    ),
    "refused": (
        "The Discord bot can't log in",
        "Discord closed its connection. Paste the token again to try once more.",
    ),
    "manage_roles": (
        "The Discord bot can't give Discord roles",
        "It needs Manage Roles in {guild}.",
    ),
    "role_too_low": (
        "The Discord bot's role is too low",
        "In {guild}, drag the bot's role above {role} in Server Settings > Roles.",
    ),
    "channel_blocked": (
        "The Discord bot can't post in a channel",
        "In {guild}, let the bot see, post and add reactions in #{channel}.",
    ),
    "console_public": (
        "Everyone can see a console channel",
        "In {guild}, make #{channel} private: it shows everything {server} prints.",
    ),
}


def discord_problem(f: Facts) -> Recommendation | None:
    if not f.discord:
        return None
    title, reason = DISCORD_WORDS[f.discord["id"]]
    return Recommendation(
        id="discord_problem",
        title=title,
        reason=reason.format(**{"guild": "", "role": "", "channel": "", "server": "", **f.discord}),
        evidence="Checked against Discord when the bot connected or the Discord page was opened.",
        action={"label": "Open the Discord page", "page": "discord"},
        fingerprint=f"discord:{f.discord['id']}:{f.discord.get('role') or f.discord.get('channel') or ''}",
        details={
            **f.discord,
            "source": "the bot's connection and Discord's role and channel lists",
        },
    )


def security_advisories(f: Facts) -> list[Recommendation]:
    """One per warning in the signed notes file that matches this server's
    type and the version its console printed. The link is only shown."""
    found = []
    for a in f.advisories:
        evidence = (
            f"{f.type_name} {f.minecraft_version} is in the affected range "
            f"({a['from']} to {a['to']}). From the signed safety notes."
        )
        if f.notes_age:
            evidence += f" {f.notes_age}"
        found.append(
            Recommendation(
                id=f"advisory_{a['id']}",
                title=a["title"],
                reason=a["what_to_do"],
                evidence=evidence,
                action={"label": "Read more", "url": a["link"]},
                fingerprint=f"advisory:{a['id']}",
                details={**a, "source": "signed safety notes file"},
            )
        )
    return found


def known_bad_files(f: Facts) -> Recommendation | None:
    if not f.bad_files:
        return None
    names = [b["filename"] for b in f.bad_files]
    first = f.bad_files[0]
    return Recommendation(
        id="known_bad_files",
        title="Remove a known bad file",
        reason=f"{first['name']}: {first['why']}",
        evidence=f"On the safety notes' list of known bad files: {', '.join(names)}.",
        action={"label": "Open mods", "page": "mods"},
        fingerprint="bad:" + ",".join(sorted(names)),
        details={"files": f.bad_files, "source": "SHA-512 of each file, signed safety notes"},
    )


def overlapping_mods(f: Facts) -> Recommendation | None:
    if not f.overlaps:
        return None
    first = f.overlaps[0]
    names = " and ".join(m["name"] for m in first["mods"][:2])
    count = len(f.overlaps)
    return Recommendation(
        id="overlapping_mods",
        title=(
            f"{first['mods'][0]['name']} is here twice"
            if first["kind"] == "same_mod"
            else f"{names} do the same job"
        )
        + (f" (and {count - 1} more)" if count > 1 else ""),
        reason=first["why"],
        evidence=first["say"],
        action={"label": "Open mods", "page": "mods"},
        fingerprint="overlaps:"
        + ",".join(sorted(m["filename"] for o in f.overlaps for m in o["mods"])),
        details={"overlaps": f.overlaps, "source": "the jars, the safety notes' same-job list"},
    )


def _version_fix(f: Facts, minecraft: str, loader: str | None) -> dict[str, Any]:
    """The button runs the normal version change: backup first, one Undo."""
    return {
        "kind": "version",
        "title": "Update",
        "type": f.type_id,
        "minecraft_version": minecraft,
        "loader_version": loader,
    }


def newer_build(f: Facts) -> Recommendation | None:
    """Only while the console still prints the build the offer was made for."""
    from .softwarecheck import build_of

    offer = f.software.get("build")
    if (
        not offer
        or offer["minecraft"] != f.minecraft_version
        or offer["installed"] != build_of(f.type_id, f.loader_version)
    ):
        return None
    return Recommendation(
        id="newer_build",
        title=f"{f.type_name} build {offer['build']} is out",
        reason="Newer builds of the same Minecraft version fix bugs and security holes.",
        evidence=f"This server runs build {offer['installed']}; {offer['build']} is the newest "
        f"stable build for Minecraft {offer['minecraft']}.",
        action={"label": "Update", "page": "settings"},
        fingerprint=f"build:{offer['build']}",
        details={
            **offer,
            "fix": _version_fix(f, offer["minecraft"], offer["loader"]),
            "source": "the official source's build list, checked once a day",
        },
    )


def newer_minecraft(f: Facts) -> Recommendation | None:
    offer = f.software.get("minecraft")
    if not offer or offer["from"] != f.minecraft_version:
        return None
    return Recommendation(
        id="newer_minecraft",
        title=f"Minecraft {offer['minecraft']} is out",
        reason="Move up when your mods and plugins support it. A backup is taken first, "
        "and the change can be rolled back.",
        evidence=f"This server runs Minecraft {offer['from']}; {f.type_name} offers "
        f"{offer['minecraft']} as its newest stable release.",
        action={"label": "Update", "page": "settings"},
        fingerprint=f"minecraft:{offer['minecraft']}",
        details={
            **offer,
            "fix": _version_fix(f, offer["minecraft"], None),
            "source": "the official source's version list, checked once a day",
        },
    )


SUGGEST = "suggest_"


def _suggestion(f: Facts, item: dict[str, Any], measured: str | None) -> Recommendation:
    """One add-on suggestion, or one of the speed-ups that aren't add-ons."""
    if item["kind"] == "settings":
        return Recommendation(
            id=f"{SUGGEST}paper_settings",
            title=item["name"],
            reason="Fewer chunks around each player means less work for the server.",
            evidence=f"{measured} View distance is {item['now']['view-distance']} and "
            f"simulation distance {item['now']['simulation-distance']} in server.properties.",
            action={"label": "Lower them", "page": "game-settings"},
            fingerprint="paper:" + ",".join(f"{k}={v}" for k, v in sorted(item["values"].items())),
            details={
                "fix": {"kind": "game_settings", "values": item["values"]},
                "source": "TPS or memory readings, and server.properties",
            },
        )
    if item["kind"] == "change_type":
        return Recommendation(
            id=f"{SUGGEST}fabric",
            title=item["name"],
            reason="Lithium makes the game logic faster without changing how the game plays. "
            "Your world and Minecraft version stay.",
            evidence=f"{measured} Lithium has a Fabric build for Minecraft {f.minecraft_version}.",
            action={"label": "Change server type", "page": "settings"},
            fingerprint=f"fabric:{f.minecraft_version}",
            details={"source": "TPS or memory readings, and Lithium's Modrinth versions"},
        )
    evidence = measured or (
        f"On the hand-checked list for {f.type_name} servers, with a build for Minecraft "
        f"{f.minecraft_version}."
    )
    return Recommendation(
        id=SUGGEST + re.sub(r"[^a-z0-9]+", "_", item["project"].lower()),
        title=f"Add {item['name']}",
        reason=item.get("description") or "",
        evidence=evidence,
        action={"label": "Add", "page": "mods"},
        fingerprint=f"addon:{item['project']}:{item['version']}",
        details={
            "fix": {"kind": "add_on", "project": item["project"], "name": item["name"]},
            "place": item["place"],
            "downloads": item["downloads"],
            "source": "hand-checked list in the safety notes, checked against the add-on's site",
        },
    )


def addon_suggestions(f: Facts) -> list[Recommendation]:
    """Add-ons worth having, best first: a speed-up when this server was
    measured to be slow, then "Good to have" picked by who the server is
    for, then companions of what's here. Only ones that are safe to add
    with one click: a stable build that doesn't change gameplay and goes on
    the server. visible() shows the first one not dismissed or snoozed."""
    if not f.addons:
        return []
    reason = (f.speed_ups.get("reason") or {}).get("evidence")
    safe = [
        i
        for i in f.addons["items"]
        if not i["technical_only"] and not i["changes_gameplay"] and i["place"] != "players"
    ]
    picks = [i for i in safe if i["kind"] != "performance"]
    # Ones marked for who this server is for first; otherwise the notes' order.
    picks.sort(key=lambda i: (f.played_by not in i["played_by"], i["kind"] != "good_to_have"))
    faster = [i for i in f.speed_ups.get("items", []) if i["kind"] != "performance" or i in safe]
    return [_suggestion(f, i, reason) for i in faster] + [_suggestion(f, i, None) for i in picks]


def not_answering(f: Facts) -> Recommendation | None:
    """Online, but three checks in a row got no answer. Says what was seen
    and what the app already did about it."""
    found = f.not_answering
    if not found:
        return None
    return Recommendation(
        id="not_answering",
        title="The server isn't answering",
        reason=" ".join([found["what"], *found["why"]]),
        evidence=found["fix"],
        action={"label": "Restart", "page": "overview"},
        fingerprint=f"answering:{found['since']}",
        details={
            **found,
            "fix": {"kind": "restart", "label": "Restart"},
            "source": "server list ping on the game port and a console list, once a minute",
        },
    )


def older_on_modrinth(f: Facts) -> Recommendation | None:
    """Only when the Server Project lists one of our own earlier uploads."""
    older = f.modrinth_older
    if not older:
        return None
    return Recommendation(
        id="older_on_modrinth",
        title="Your Modrinth server page lists an older modpack",
        reason="Players who press Play on Modrinth get the old version and may not be able to join.",
        evidence=f"Modrinth lists version {older['listed']}; the newest you put up is {older['newest']}.",
        action={"label": "Open mods", "page": "mods"},
        fingerprint=f"modrinth_older:{older['listed']}:{older['newest']}",
        details={"source": "Modrinth's v3 project page, read when the Modrinth card was opened"},
    )


RULES: tuple[Rule, ...] = (
    not_answering,
    security_advisories,
    known_bad_files,
    tailscale_stopped,
    discord_problem,
    java_too_old,
    no_recent_backup,
    no_backup_schedule,
    disk_low,
    newest_crash,
    slow_while_busy,
    memory_over_pc,
    offsite_backups,
    pc_may_sleep,
    auto_restart_off,
    install_spark,
    mod_updates,
    overlapping_mods,
    older_on_modrinth,
    newer_build,
    newer_minecraft,
    addon_suggestions,
)


def evaluate(facts: Facts) -> list[Recommendation]:
    found = []
    for rule in RULES:
        result = rule(facts)
        if isinstance(result, list):
            found.extend(result)
        elif result is not None:
            found.append(result)
    return found


def gather(ctx, addons: dict[str, Any] | None = None) -> Facts:
    """Read one server's measured facts for the rules. ``addons`` is the
    last add-on suggestions check (agent/suggestions.py kept())."""
    from . import modrinthshare, suggestions
    from .softwarecheck import saved_offers

    status = ctx.server.status()
    # The sampler's latest reading. Taking a fresh one here would restart
    # the sampler's network and process CPU windows.
    last = ctx.metrics.last or {}
    installed = ctx.mods.list_installed(use_cache=True)
    updates = [
        {"mod_id": m["mod_id"], "name": m["name"]}
        for m in installed
        # One in the update hold isn't offered yet.
        if m.get("update_available") and not m["update_available"]["held_until"]
    ]
    server_type = ctx.config.server_type
    spark = any(
        "spark" in str(m.get(k) or "").lower()
        for m in installed
        for k in ("mod_id", "name", "filename")
    )
    total = memory.total_ram_mb()
    running_mb, rows = memory.together_mb(ctx, include_self=ctx.server.running)
    running = [r for r in rows if r["running"]]
    keepawake = getattr(ctx.core, "keepawake", None)
    return Facts(
        now=time.time(),
        backups=ctx.backups.list_backups(),
        schedules=ctx.scheduler.list_schedules(),
        samples=ctx.metrics.history(hours=1),
        sample_interval=float(ctx.config.monitor.sample_interval),
        memory_limit_mb=memory_limit_mb(ctx.config.server.jvm_args),
        disk_free_gb=last.get("disk_free_gb"),
        disk_alert_gb=float(ctx.config.thresholds.disk_free_gb),
        tps_alert=float(ctx.config.thresholds.tps_min),
        mod_updates=updates,
        java=status.get("java_compatibility"),
        auto_restart=bool(ctx.config.monitor.auto_restart),
        crashes=ctx.crashes.list_crashes(limit=50),
        tps=dict(ctx.server.tps_status or {}) if getattr(ctx.server, "tps_status", None) else None,
        modrinth=server_type.modrinth,
        spark_installed=spark if server_type.modrinth else None,
        memory=(
            {
                "total_mb": total,
                "together_mb": running_mb,
                "names": [r["name"] for r in running],
            }
            if total and running
            else None
        ),
        power=keepawake.status() if keepawake else None,
        offsite_folder=ctx.config.backups.offsite_directory.strip(),
        installed=appinfo.installed(),
        tailscale_down=bool(getattr(getattr(ctx.core, "tailscale", None), "down", False)),
        mods=installed,
        online_at=status.get("online_at") if status.get("state") == "ONLINE" else None,
        not_answering=ctx.answering.problem if status.get("state") == "ONLINE" else None,
        discord=ctx.core.discord.problem() if getattr(ctx.core, "discord", None) else None,
        type_id=server_type.id,
        type_name=server_type.name,
        minecraft_version=status.get("minecraft_version"),
        loader_version=status.get("loader_version"),
        advisories=matching_advisories(ctx, server_type.id, status.get("minecraft_version")),
        bad_files=[
            b
            for b in ctx.core.notes.bad_installed.get(ctx.server_id, [])
            if any(m["filename"] == b["filename"] for m in installed)
        ],
        notes_age=ctx.core.notes.age_label(),
        software=saved_offers(ctx),
        addons=addons,
        speed_ups=suggestions.speed_ups(ctx, addons, technical=False) if addons else {},
        played_by=ctx.config.server.played_by,
        overlaps=ctx.mods.overlaps(),
        modrinth_older=modrinthshare.older(ctx),
    )


def matching_advisories(ctx, type_id: str, minecraft: str | None) -> list[dict[str, Any]]:
    """The notes' warnings for this type and the version the console printed.
    Nothing matches an unknown version: no guess."""
    from .servertypes.versions import version_key

    notes = ctx.core.notes.notes
    if notes is None or not minecraft:
        return []
    return [
        a
        for a in notes.advisories
        if type_id in a["types"]
        and version_key(a["from"]) <= version_key(minecraft) <= version_key(a["to"])
    ]


STATE_KEY = "recommendations"


def visible(db, found: list[Recommendation], save: bool = True) -> dict[str, Any]:
    """Apply the person's dismissals and snoozes. A snooze ends when the
    rule's evidence changes or when the rule stops firing. With save=False
    the ended snoozes are kept, for callers whose ``found`` leaves some rules
    out (the support card's problem check skips the add-on suggestions)."""
    saved = db.get_setting(STATE_KEY, {}) or {}
    dismissed = set(saved.get("dismissed", []))
    snoozed = dict(saved.get("snoozed", {}))
    firing = {r.id: r for r in found}
    still = {
        rid: fp for rid, fp in snoozed.items() if rid in firing and firing[rid].fingerprint == fp
    }
    if save and still != snoozed:
        db.set_setting(STATE_KEY, {"dismissed": sorted(dismissed), "snoozed": still})
    shown = [r for r in found if r.id not in dismissed and r.id not in still]
    # At most one add-on suggestion at a time; the next shows once it's handled.
    first = next((r for r in shown if r.id.startswith(SUGGEST)), None)
    shown = [r for r in shown if not r.id.startswith(SUGGEST) or r is first]
    hidden = [r for r in found if r.id in dismissed or r.id in still]
    return {
        "recommendations": [r.to_dict() for r in shown],
        "hidden": [{**r.to_dict(), "dismissed": r.id in dismissed} for r in hidden],
    }


def act(db, found: list[Recommendation], rec_id: str, action: str) -> None:
    """Dismiss, snooze or bring back one recommendation."""
    saved = db.get_setting(STATE_KEY, {}) or {}
    dismissed = set(saved.get("dismissed", []))
    snoozed = dict(saved.get("snoozed", {}))
    if action == "restore":
        dismissed.discard(rec_id)
        snoozed.pop(rec_id, None)
    else:
        current = next((r for r in found if r.id == rec_id), None)
        if current is None:
            raise LookupError("That suggestion no longer applies")
        if action == "dismiss":
            dismissed.add(rec_id)
        else:
            snoozed[rec_id] = current.fingerprint
    db.set_setting(STATE_KEY, {"dismissed": sorted(dismissed), "snoozed": snoozed})
