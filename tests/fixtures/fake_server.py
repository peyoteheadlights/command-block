"""A stand-in for a Minecraft server, used by the test-suite.

It prints the same console lines a real server prints, accepts the same
commands on stdin, and can be told to crash - so start/stop/crash/restart
logic is tested for real, without a 6 GB JVM or a real world folder.

FAKE_TYPE picks which server type it imitates (fabric, quilt, forge,
neoforge, paper, purpur or vanilla), so each type's version and loader
line is parsed from a real console line rather than asserted about.
FAKE_MC_VERSION sets the Minecraft version it reports, which is how a
version change is confirmed the way a real server confirms it.
"""

import json
import os
import sys
import time
from decimal import Decimal


def configured(key: str) -> str:
    try:
        with open("server.properties", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def configured_port() -> str:
    """server-port from server.properties in the working folder, like the
    real server."""
    try:
        with open("server.properties", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("server-port="):
                    return line.split("=", 1)[1].strip() or "25565"
    except OSError:
        pass
    return "25565"


BOOT_DELAY = float(os.environ.get("FAKE_BOOT_DELAY", "0.2"))
# A real server takes seconds to save and stop. Default 0 keeps the unit
# tests fast; the UI tests set it so the "Stopping…" state is observable.
STOP_DELAY = float(os.environ.get("FAKE_STOP_DELAY", "0"))
# Which TPS provider this fake server has: tick (vanilla 1.20.3+ `tick query`),
# carpet (`tps`), spark (`spark tps`) or none. Commands of a missing provider
# get the same "Unknown or incomplete command" reply a real server gives.
TPS_PROVIDER = os.environ.get("FAKE_TPS_PROVIDER", "tick")
MSPT = os.environ.get("FAKE_MSPT", "31.0")
# Which server type this fake imitates, and the version it reports.
SERVER_TYPE = os.environ.get("FAKE_TYPE", "fabric")
MC_VERSION = os.environ.get("FAKE_MC_VERSION", "1.21.1")
LOADER_VERSION = os.environ.get("FAKE_LOADER_VERSION", "")
# Refuse to start until eula.txt says eula=true, like the real server.
CHECK_EULA = os.environ.get("FAKE_CHECK_EULA") == "1"


def out(msg: str) -> None:
    print(msg, flush=True)


def stamp(thread: str, level: str, msg: str) -> str:
    return f"[{time.strftime('%H:%M:%S')}] [{thread}/{level}]: {msg}"


def eula_accepted() -> bool:
    try:
        with open("eula.txt", encoding="utf-8") as fh:
            return "eula=true" in fh.read().lower()
    except OSError:
        return False


# The player lists Minecraft keeps, as Minecraft writes them, so the
# Players page's buttons are answered the way a real server answers them.
LISTS = {"whitelist": "whitelist.json", "ops": "ops.json", "banned": "banned-players.json"}
FAKE_UUID = "069a79f4-44e9-4726-a5be-fca90e38aaf5"
INVENTORY: dict[tuple[str, str], int] = {}  # (player, item id) -> count, from "fakeitem"
# Game rules, answered like Minecraft's /gamerule: a few of each kind.
GAME_RULES: dict[str, str] = {"keepInventory": "false", "mobGriefing": "true", "spawnRadius": "10"}
IPS: set[tuple[str, str]] = set()  # (player or "", address): an IP whitelist add-on's list
TEAMS: set[str] = set()  # teams made with "team add"
# The scoreboard: objective -> its display name, and (objective, holder) -> score.
OBJECTIVES: dict[str, str] = {}
SCORES: dict[tuple[str, str], int] = {}
LIST_SLOT: list[str] = []  # the objective shown in the player list
# EssentialsX's balances: a player has one once they joined. ECO_ADDS off makes
# "eco give" answer without adding, like a plugin that lost the payment.
ESSENTIALS: dict[str, Decimal] = {}
ECO_ADDS = [True]
# The Origins mod's picks: player -> origin id. ORIGIN_SETS off makes
# "origin set" answer without setting, like a mod that lost the pick.
ORIGINS: dict[str, str] = {}
ORIGIN_SETS = [True]


def money(amount: Decimal) -> str:
    return f"${amount:,.2f}"


def essentials(parts: list[str]) -> str | None:
    """EssentialsX's English answers to eco give and balance."""
    if parts[:2] == ["eco", "give"] and len(parts) == 4:
        name = parts[2]
        if name not in ESSENTIALS:
            return "Player not found."
        if ECO_ADDS[0]:
            ESSENTIALS[name] += Decimal(parts[3])
        return f"{money(Decimal(parts[3]))} added to {name} account. New balance: {money(ESSENTIALS[name])}"
    if parts[0] == "balance" and len(parts) == 2:
        if parts[1] not in ESSENTIALS:
            return "Player not found."
        return f"Balance of {parts[1]}: {money(ESSENTIALS[parts[1]])}"
    return None


def origins(parts: list[str], players: list[str]) -> str | None:
    """Origins' English answers to origin set and origin get."""
    if len(parts) < 3 or parts[2] != "origins:origin":
        return None
    name = parts[1]
    if name not in players:
        return "No player was found"
    if parts[0] == "set" and len(parts) == 4:
        if not parts[3].startswith("origins:"):
            return f"Unknown origin: {parts[3]}"
        if ORIGIN_SETS[0]:
            ORIGINS[name] = parts[3]
        shown = parts[3].split(":")[-1].title()
        return f"Set origin of {name} in layer Origin to {shown}."
    if parts[0] == "get" and len(parts) == 3:
        origin = ORIGINS.get(name, "origins:empty")
        return f"{name} has the following Origin: {origin.split(':')[-1].title()} ({origin})"
    return None


def scoreboard(parts: list[str]) -> str | None:
    """The lines vanilla 1.13+ prints for the scoreboard commands coins use."""
    if parts[:2] == ["objectives", "add"] and len(parts) >= 4:
        if parts[2] in OBJECTIVES:
            return "An objective already exists by that name"
        OBJECTIVES[parts[2]] = json.loads(" ".join(parts[4:])) if len(parts) > 4 else parts[2]
        return f"Created new objective [{OBJECTIVES[parts[2]]}]"
    if parts[:2] == ["objectives", "modify"] and len(parts) >= 5 and parts[3] == "displayname":
        if parts[2] not in OBJECTIVES:
            return f"Unknown scoreboard objective '{parts[2]}'"
        OBJECTIVES[parts[2]] = json.loads(" ".join(parts[4:]))
        return f"Changed the display name of [{parts[2]}] to [{OBJECTIVES[parts[2]]}]"
    if parts[:3] == ["objectives", "setdisplay", "list"] and len(parts) == 4:
        if parts[3] not in OBJECTIVES:
            return f"Unknown scoreboard objective '{parts[3]}'"
        if LIST_SLOT == [parts[3]]:
            return "Nothing changed. That display slot is already showing that objective"
        LIST_SLOT[:] = [parts[3]]
        return f"Set display slot list to show objective [{OBJECTIVES[parts[3]]}]"
    if parts[:2] == ["objectives", "remove"] and len(parts) == 3:
        if parts[2] not in OBJECTIVES:
            return f"Unknown scoreboard objective '{parts[2]}'"
        shown = OBJECTIVES.pop(parts[2])
        for key in [k for k in SCORES if k[0] == parts[2]]:
            del SCORES[key]
        if LIST_SLOT == [parts[2]]:
            LIST_SLOT.clear()
        return f"Removed objective [{shown}]"
    if parts[0] == "players" and len(parts) >= 4 and parts[1] in ("get", "add", "remove"):
        holder, objective = parts[2], parts[3]
        if objective not in OBJECTIVES:
            return f"Unknown scoreboard objective '{objective}'"
        shown = OBJECTIVES[objective]
        if parts[1] == "get":
            if (objective, holder) not in SCORES:
                return f"Can't get value of {objective} for {holder}; none is set"
            return f"{holder} has {SCORES[(objective, holder)]} [{shown}]"
        amount = int(parts[4])
        now = SCORES.get((objective, holder), 0) + (amount if parts[1] == "add" else -amount)
        SCORES[(objective, holder)] = now
        way = "Added {} to" if parts[1] == "add" else "Removed {} from"
        return f"{way.format(amount)} [{shown}] for {holder} (now {now})"
    return None


def read_list(which: str) -> list[dict]:
    try:
        with open(LISTS[which], encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def write_list(which: str, entries: list[dict]) -> None:
    with open(LISTS[which], "w", encoding="utf-8") as fh:
        json.dump(entries, fh, indent=2)


def player_command(cmd: str, players: list[str]) -> str | None:
    """The line vanilla Minecraft prints for a player command, after
    changing its list file the way Minecraft does. None: not one of them."""
    parts = cmd.split(" ")
    word = parts[0]
    # Whitelist add-ons, answering the way their jars do. EasyWhitelist and
    # Zero Whitelist call Minecraft's own whitelist code.
    if word in ("easywhitelist", "zwl"):
        return player_command(" ".join(["whitelist", *parts[1:]]), players)
    if word == "wltxt" and len(parts) == 4 and parts[2] == "player":
        said = player_command(f"whitelist {parts[1]} {parts[3]}", players) or ""
        name = parts[3]
        if parts[1] == "add":
            return (
                f"{name} is already on the player list."
                if "already" in said
                else (f"{name} has been added to the player list.")
            )
        return (
            f"{name} was not found on the player list."
            if "not" in said
            else (f"{name} has been removed from the player list.")
        )
    if word == "ipwl" and len(parts) == 4:
        name, ip = parts[2], parts[3]
        if parts[1] in ("add", "addip"):
            IPS.add((name.lower(), ip))
            return (
                f"Added {name} with IP {ip}." if parts[1] == "add" else f"Added IP {ip} to {name}."
            )
        if parts[1] == "removeip":
            if (name.lower(), ip) not in IPS:
                return f"IP not found for {name}: {ip}"
            IPS.discard((name.lower(), ip))
            return f"Removed IP {ip} from {name}."
    if word == "ipwhitelist" and len(parts) == 3:
        if parts[1] == "addip":
            IPS.add(("", parts[2]))
            return f"\u00a7aWhitelisted IP (Manual): {parts[2]}"
        if parts[1] == "removeip":
            IPS.discard(("", parts[2]))
            return f"\u00a7eRemoved IP: {parts[2]}"
    if word == "whitelist" and len(parts) >= 3 and parts[1] in ("add", "remove"):
        name = parts[2]
        entries = read_list("whitelist")
        listed = any(e["name"].lower() == name.lower() for e in entries)
        if parts[1] == "add":
            if listed:
                return "Player is already whitelisted"
            write_list("whitelist", [*entries, {"uuid": FAKE_UUID, "name": name}])
            return f"Added {name} to the whitelist"
        if not listed:
            return "Player is not whitelisted"
        write_list("whitelist", [e for e in entries if e["name"].lower() != name.lower()])
        return f"Removed {name} from the whitelist"
    if word in ("op", "deop") and len(parts) == 2:
        name = parts[1]
        entries = read_list("ops")
        listed = any(e["name"].lower() == name.lower() for e in entries)
        if word == "op":
            if listed:
                return "Nothing changed. The player already is an operator"
            entry = {"uuid": FAKE_UUID, "name": name, "level": 4, "bypassesPlayerLimit": False}
            write_list("ops", [*entries, entry])
            return f"Made {name} a server operator"
        if not listed:
            return "Nothing changed. The player is not an operator"
        write_list("ops", [e for e in entries if e["name"].lower() != name.lower()])
        return f"Made {name} no longer a server operator"
    if word == "kick" and len(parts) >= 2:
        name = parts[1]
        if name not in players:
            return "No player was found"
        players.remove(name)
        reason = " ".join(parts[2:]) or "Kicked by an operator"
        return f"Kicked {name}: {reason}"
    if word == "ban" and len(parts) >= 2:
        name = parts[1]
        entries = read_list("banned")
        if any(e["name"].lower() == name.lower() for e in entries):
            return "Nothing changed. The player is already banned"
        reason = " ".join(parts[2:]) or "Banned by an operator."
        entry = {
            "uuid": FAKE_UUID,
            "name": name,
            "created": "2026-10-05 22:00:00 +0000",
            "source": "Server",
            "expires": "forever",
            "reason": reason,
        }
        write_list("banned", [*entries, entry])
        if name in players:
            players.remove(name)
        return f"Banned {name}: {reason}"
    if word == "scoreboard" and len(parts) >= 3:
        return scoreboard(parts[1:])
    if word in ("eco", "balance"):
        return essentials(parts)
    if word == "origin":
        return origins(parts[1:], players)
    # Quest rewards and the "bring items" count (clear with 0 takes nothing).
    if word == "give" and len(parts) == 4:
        if parts[1] not in players:
            return "No player was found"
        if parts[2] == "minecraft:nothing":
            return f"Unknown item '{parts[2]}'"
        name = parts[2].split(":")[-1].replace("_", " ").title()
        return f"Gave {parts[3]} [{name}] to {parts[1]}"
    if word == "xp" and len(parts) == 5 and parts[1] == "add":
        if parts[2] not in players:
            return "No player was found"
        return f"Gave {parts[3]} experience levels to {parts[2]}"
    if word == "clear" and len(parts) == 4 and parts[3] == "0":
        if parts[1] not in players:
            return "No player was found"
        held = INVENTORY.get((parts[1], parts[2]), 0)
        if not held:
            return f"No items were found on player {parts[1]}"
        return f"Found {held} matching item(s) on player {parts[1]}"
    # Titles (a team with a prefix) and Boss events (a summon next to a player).
    if word == "team" and len(parts) >= 3 and parts[1] == "add":
        if parts[2] in TEAMS:
            return "A team already exists by that name"
        TEAMS.add(parts[2])
        return f"Created team [{' '.join(parts[3:]).strip(chr(34))}]"
    if word == "team" and len(parts) == 3 and parts[1] == "remove":
        if parts[2] not in TEAMS:
            return f"Unknown team '{parts[2]}'"
        TEAMS.discard(parts[2])
        return f"Removed team [{parts[2]}]"
    if word == "team" and len(parts) >= 5 and parts[1] == "modify":
        if parts[2] not in TEAMS:
            return f"Unknown team '{parts[2]}'"
        return f"Team prefix set to {' '.join(parts[4:])}"
    if word == "team" and len(parts) == 4 and parts[1] == "join":
        if parts[2] not in TEAMS:
            return f"Unknown team '{parts[2]}'"
        return f"Added {parts[3]} to team [{parts[2]}]"
    if word == "execute" and parts[1] == "at" and parts[3:5] == ["run", "summon"]:
        if parts[2] not in players:
            return "No entity was found"
        name = parts[5].split(":")[-1].replace("_", " ").title()
        return f"Summoned new {name}"
    if word == "attribute" and len(parts) == 6 and parts[3:5] == ["base", "set"]:
        if parts[1] not in players:
            return "No entity was found"
        return f"Base value for attribute {parts[2]} for entity {parts[1]} set to {parts[5]}"
    if word == "pardon" and len(parts) == 2:
        name = parts[1]
        entries = read_list("banned")
        if not any(e["name"].lower() == name.lower() for e in entries):
            return "Nothing changed. The player isn't banned"
        write_list("banned", [e for e in entries if e["name"].lower() != name.lower()])
        return f"Unbanned {name}"
    return None


def startup_lines() -> list[str]:
    """The version and loader lines this type prints when it starts."""
    loader = LOADER_VERSION
    if SERVER_TYPE in ("fabric", "quilt"):
        name = "Fabric" if SERVER_TYPE == "fabric" else "Quilt"
        version = loader or ("0.16.5" if SERVER_TYPE == "fabric" else "0.26.0")
        return [
            stamp("main", "INFO", f"Loading Minecraft {MC_VERSION} with {name} Loader {version}")
        ]
    if SERVER_TYPE in ("forge", "neoforge"):
        name = "MinecraftForge" if SERVER_TYPE == "forge" else "NeoForge"
        version = loader or ("47.3.0" if SERVER_TYPE == "forge" else "21.1.9")
        return [
            stamp("main", "INFO", f"Starting minecraft server version {MC_VERSION}"),
            stamp("main", "INFO", f"{name} v{version} Initialized"),
        ]
    if SERVER_TYPE in ("paper", "purpur"):
        name = "Paper" if SERVER_TYPE == "paper" else "Purpur"
        version = loader or f"{MC_VERSION}-129-main@abc1234"
        return [
            stamp(
                "Server thread",
                "INFO",
                f"This server is running {name} version {version} "
                f"(Implementing API version {MC_VERSION}-R0.1-SNAPSHOT) (MC: {MC_VERSION})",
            )
        ]
    return [stamp("Server thread", "INFO", f"Starting minecraft server version {MC_VERSION}")]


def main() -> int:
    # The agent writes and reads UTF-8, like Minecraft; a Windows pipe would
    # otherwise use the old code page here.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    if CHECK_EULA and not eula_accepted():
        out(
            stamp(
                "main",
                "WARN",
                "You need to agree to the EULA in order to run the server. "
                "Go to eula.txt for more info.",
            )
        )
        return 0
    for line in startup_lines():
        out(line)
    # Behave like Fabric: scan the mods folder in the working directory and
    # load only files ending in exactly ".jar". Anything renamed to
    # ".jar.disabled" is ignored, which is what makes the disable feature
    # testable for real rather than by assertion about a filename.
    loaded = (
        sorted(name for name in os.listdir("mods") if name.endswith(".jar"))
        if os.path.isdir("mods")
        else []
    )
    out(stamp("main", "INFO", f"Loading {len(loaded)} mods:"))
    for name in loaded:
        out(stamp("main", "INFO", f"\t- {name[:-4]}"))
    if os.environ.get("FAKE_CRASH_ON_START") == "1":
        out(
            stamp(
                "main",
                "ERROR",
                'Exception in thread "main" java.lang.OutOfMemoryError: Java heap space',
            )
        )
        out("\tat net.minecraft.server.Main.main(Main.java:120)")
        return 1
    if os.environ.get("FAKE_MIXIN_CRASH") == "1":
        out(
            stamp(
                "main",
                "ERROR",
                "Mixin apply for mod voxy failed voxy.mixins.json:RenderMixin -> net.minecraft.class_310: org.spongepowered.asm.mixin.injection.throwables.InjectionError LVT changed",
            )
        )
        return 1
    time.sleep(BOOT_DELAY)
    if SERVER_TYPE in ("fabric", "quilt"):
        out(stamp("Server thread", "INFO", f"Starting minecraft server version {MC_VERSION}"))
    if "--port" in sys.argv:
        # Started behind Join protection: listen like a real server would,
        # on server-ip and the port it was given.
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from fake_game_port import FakeGamePort

        port = int(sys.argv[sys.argv.index("--port") + 1])
        game = FakeGamePort(configured("server-ip") or "0.0.0.0", port)
        out(
            stamp(
                "Server thread",
                "INFO",
                f"Starting Minecraft server on {configured('server-ip') or '*'}:{game.port}",
            )
        )
    else:
        out(stamp("Server thread", "INFO", f"Starting Minecraft server on *:{configured_port()}"))
    if os.environ.get("FAKE_HANG") == "1":
        while True:
            time.sleep(1)
    out(stamp("Server thread", "INFO", 'Done (1.234s)! For help, type "help"'))
    if os.environ.get("FAKE_CRASH_WHEN_ONLINE") == "1":
        time.sleep(0.2)
        out(stamp("Server thread", "ERROR", "java.lang.OutOfMemoryError: Java heap space"))
        return 1

    players: list[str] = []
    for raw in sys.stdin:
        cmd = raw.strip()
        if not cmd:
            continue
        if cmd == "stop":
            out(stamp("Server thread", "INFO", "Stopping server"))
            out(stamp("Server thread", "INFO", "Saving worlds"))
            time.sleep(STOP_DELAY)
            return 0
        if cmd == "crash":
            out(stamp("Server thread", "ERROR", "java.lang.OutOfMemoryError: Java heap space"))
            return 1
        if cmd in ("tick query", "tps", "spark tps"):
            provider = {"tick query": "tick", "tps": "carpet", "spark tps": "spark"}[cmd]
            if provider != TPS_PROVIDER:
                out(
                    stamp(
                        "Server thread",
                        "INFO",
                        "Unknown or incomplete command, see below for error",
                    )
                )
                out(stamp("Server thread", "INFO", f"{cmd}<--[HERE]"))
            elif provider == "tick":
                out(stamp("Server thread", "INFO", "The game is running normally"))
                out(stamp("Server thread", "INFO", "Target tick rate: 20.0 per second."))
                out(
                    stamp(
                        "Server thread", "INFO", f"Average time per tick: {MSPT}ms (Target: 50.0ms)"
                    )
                )
            elif provider == "carpet":
                out(stamp("Server thread", "INFO", f"TPS: 19.8 MSPT: {MSPT}"))
            else:
                out(
                    stamp(
                        "Server thread",
                        "INFO",
                        "TPS from last 5s, 10s, 1m, 5m, 15m: 19.9, 19.9, 20.0, 20.0, 20.0",
                    )
                )
            continue
        if cmd == "list":
            names = ", ".join(players)
            out(
                stamp(
                    "Server thread",
                    "INFO",
                    f"There are {len(players)} of a max of 20 players online: {names}",
                )
            )
            continue
        if cmd.startswith("fakejoin "):
            # "fakejoin Name", or "fakejoin Name <uuid>" for a second account.
            name, _, uuid = cmd.split(" ", 1)[1].partition(" ")
            players.append(name)
            ESSENTIALS.setdefault(name, Decimal(0))
            out(
                stamp(
                    "User Authenticator #1",
                    "INFO",
                    f"UUID of player {name} is {uuid or FAKE_UUID}",
                )
            )
            out(stamp("Server thread", "INFO", f"{name} joined the game"))
            continue
        if cmd.startswith("say "):
            out(stamp("Server thread", "INFO", f"[Server] {cmd[4:]}"))
            continue
        if cmd.startswith("fakechat "):
            name, said = cmd.split(" ", 2)[1:]
            out(stamp("Server thread", "INFO", f"<{name}> {said}"))
            continue
        if cmd.startswith("fakeline "):
            # A line of the server's own, like a death or an advancement.
            out(stamp("Server thread", "INFO", cmd.split(" ", 1)[1]))
            continue
        if cmd.startswith("fakeeco "):
            # "fakeeco Name 5" sets an EssentialsX balance; "fakeeco loses"
            # / "fakeeco works" make eco give lose the payment or not.
            words = cmd.split(" ")[1:]
            if words[0] in ("loses", "works"):
                ECO_ADDS[0] = words[0] == "works"
            else:
                ESSENTIALS[words[0]] = Decimal(words[1])
            continue
        if cmd.startswith("fakeorigins "):
            # "fakeorigins loses" / "fakeorigins works": origin set loses the pick or not.
            ORIGIN_SETS[0] = cmd.split(" ")[1] == "works"
            continue
        if cmd.startswith("fakeitem "):
            # "fakeitem Name minecraft:diamond 5": what the player carries.
            name, item, count = cmd.split(" ")[1:]
            INVENTORY[(name, item)] = int(count)
            continue
        if cmd.startswith("fakeleave "):
            name = cmd.split(" ", 1)[1]
            if name in players:
                players.remove(name)
            out(stamp("Server thread", "INFO", f"{name} left the game"))
            continue
        if cmd == "help":
            for usage in ("/gamerule", "/help [<command>]", "/say <message>", "/stop"):
                out(stamp("Server thread", "INFO", usage))
            continue
        if cmd == "help gamerule":
            for name in GAME_RULES:
                out(stamp("Server thread", "INFO", f"/gamerule {name} [<value>]"))
            continue
        if cmd.startswith("gamerule "):
            parts = cmd.split(" ")
            name, value = parts[1], (parts[2] if len(parts) > 2 else "")
            if name not in GAME_RULES:
                out(
                    stamp(
                        "Server thread",
                        "INFO",
                        "Unknown or incomplete command, see below for error",
                    )
                )
            elif value:
                GAME_RULES[name] = value
                out(stamp("Server thread", "INFO", f"Gamerule {name} is now set to: {value}"))
            else:
                out(
                    stamp(
                        "Server thread",
                        "INFO",
                        f"Gamerule {name} is currently set to: {GAME_RULES[name]}",
                    )
                )
            continue
        before = list(players)
        answer = player_command(cmd, players)
        if answer is not None:
            out(stamp("Server thread", "INFO", answer))
            for name in before:
                if name not in players:  # kicked or banned while online
                    out(stamp("Server thread", "INFO", f"{name} left the game"))
            continue
        out(stamp("Server thread", "INFO", f"[Console] {cmd}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
