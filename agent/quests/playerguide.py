"""Player guide: a written book that tells players how this server works,
written by Command Block from the quests and the Roleplay features that are on.

The owner turns it on with "Give players a guide". A Java player gets the
book on their first join and again with ``!guide`` (or ``/quests guide``
from the Companion mod). When the book changes, a player holding an old copy
is told once and can say ``!guide`` for the new one.

The guide is one section for quests and one per Roleplay feature that is on
and can run. The owner's and moderators' text for a section is kept apart
from Command Block's, by section, so it stays when features turn off and on.
A section that appears after the guide was turned on is held out of the book
until someone reads it ("Looks good") or edits it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import TYPE_CHECKING, Any

from ..minecraft.commands import CommandError
from ..minecraft.playeractions import Action, PlayerActionError, check_name
from ..servertypes.versions import version_key
from . import economy, roleplay

if TYPE_CHECKING:
    from ..core import ServerContext

log = logging.getLogger("msc.playerguide")

OLDEST = "1.14"  # single-quoted strings in commands, which the JSON pages need
COMPONENTS_FROM = "1.20.5"  # item components: written_book[written_book_content=...]
SNBT_PAGES_FROM = "1.21.5"  # pages are text, not JSON inside a string
SECTION_MAX = 1000  # characters an edited section can hold
PAGE_CHARS = 180  # what fits on a book page with room for wrapping
MAX_PAGES = 50
# The book goes to the console as one long command; stdin has no line limit
# the way chat does, so it gets more room than a typed command.
COMMAND_MAX = 32_000
# Characters a console command can't carry, sent as \u escapes instead.
UNSENDABLE = "`;&|<>$"
GIVE = Action(
    "give {name} {book}",
    done=(r"Gave 1 \[.+\] to {name}\b",),
    failed=(r"No player was found",),
)
QUESTS = "quests"  # the section every guide starts with

# How to use the features that players use with chat commands.
HOW = {
    "money": "Say !shop to see the coin shop and !buy and a number to buy something.",
    "races": "Say !race to see the races and !race and a name to pick yours.",
    "character_cards": (
        "Say !card name, !card class or !card story to fill in your card, !roll 2d6 to roll "
        "dice and !me and an action to act it out."
    ),
}


class GuideError(ValueError):
    """Written for people: shown in the apps and the game as it is."""


def why_not(ctx: ServerContext) -> str | None:
    """Why this server can't get a written book, or None when it can."""
    if ctx.config.server_type.dialect == "bedrock":
        return "Bedrock servers can't give a written book from a command."
    version = ctx.server.mc_version
    if not version:
        return f"Start {ctx.name} once so Command Block can read its Minecraft version."
    if version_key(version) < version_key(OLDEST):
        return f"The player guide needs Minecraft {OLDEST} or newer."
    return None


# -- settings ----------------------------------------------------------------------
def _row(ctx: ServerContext) -> dict[str, Any]:
    row = ctx.db.db.query_one("SELECT * FROM player_guides WHERE server_id = ?", (ctx.server_id,))
    if row is None:
        return {"turned_on": 0, "edits": {}, "reviewed": []}
    return {
        "turned_on": row["turned_on"],
        "edits": json.loads(row["edits"]),
        "reviewed": json.loads(row["reviewed"]),
    }


def _save(ctx: ServerContext, row: dict[str, Any], by: str) -> None:
    ctx.db.db.execute(
        "INSERT INTO player_guides (server_id, turned_on, edits, reviewed, changed_at, "
        "changed_by) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(server_id) DO UPDATE SET "
        "turned_on = excluded.turned_on, edits = excluded.edits, reviewed = excluded.reviewed, "
        "changed_at = excluded.changed_at, changed_by = excluded.changed_by",
        (
            ctx.server_id,
            int(row["turned_on"]),
            json.dumps(row["edits"]),
            json.dumps(sorted(set(row["reviewed"]))),
            time.time(),
            by,
        ),
    )


def is_on(ctx: ServerContext) -> bool:
    return bool(_row(ctx)["turned_on"])


def turn(ctx: ServerContext, on: bool, by: str) -> None:
    """Turning it on counts as reading what's in the guide now; sections
    that come later wait for review."""
    row = _row(ctx)
    row["turned_on"] = on
    if on:
        row["reviewed"] = [*row["reviewed"], *(key for key, _, _ in _generated(ctx))]
    _save(ctx, row, by)


def edit(ctx: ServerContext, key: str, text: str | None, by: str) -> None:
    """text None: keep the section as it is and mark it read. Empty text:
    go back to Command Block's text."""
    if key not in {k for k, _, _ in _generated(ctx)}:
        raise GuideError("That section isn't in the guide now.")
    row = _row(ctx)
    if text is not None:
        text = clean(text)
        if text:
            row["edits"][key] = text
        else:
            row["edits"].pop(key, None)
    row["reviewed"] = [*row["reviewed"], key]
    _save(ctx, row, by)


def clean(text: str) -> str:
    """Paragraphs kept, other control characters and extra spaces dropped."""
    lines = [
        " ".join("".join(c for c in line if c.isprintable()).split()) for line in text.split("\n")
    ]
    text = "\n".join(lines).strip()
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    if len(text) > SECTION_MAX:
        raise GuideError(f"Keep a section to {SECTION_MAX} characters.")
    return text


# -- what the guide says -----------------------------------------------------------
def _generated(ctx: ServerContext) -> list[tuple[str, str, str]]:
    """(key, title, text) for each section, as Command Block writes them."""
    lines = [
        f"Welcome to {ctx.name}! Say !quests in chat to see the quests, and !claim and a "
        "number to join one or to say it's done. Rewards come by themselves.",
    ]
    if ctx.core.quests.ideas_on(ctx.server_id):
        lines.append("Have an idea for a quest? Say !suggest and your idea.")
    lines.append("Lost this book? Say !guide for a new copy.")
    sections = [(QUESTS, "Quests", "\n\n".join(lines))]
    for feature in roleplay.working(ctx):
        how = HOW.get(feature.key)
        if feature.key == "money" and (kept_in := economy.source(ctx)):
            how = f"Money is kept in {kept_in.name} here: /balance shows yours."
        text = feature.sentence + (f"\n\n{how}" if how else "")
        sections.append((feature.key, feature.name, text))
    return sections


def sections(ctx: ServerContext) -> list[dict[str, Any]]:
    """Every section, for the apps: the text players read, Command Block's
    own text, whether someone edited it, and whether it waits for review."""
    row = _row(ctx)
    return [
        {
            "key": key,
            "title": title,
            "text": row["edits"].get(key, text),
            "generated": text,
            "edited": key in row["edits"],
            "review": key not in row["reviewed"],
        }
        for key, title, text in _generated(ctx)
    ]


def pages(ctx: ServerContext) -> list[str]:
    """The book's pages: each section starts a page, long ones carry on."""
    out: list[str] = []
    for section in sections(ctx):
        if section["review"]:
            continue
        page = section["title"] + "\n"
        for line in section["text"].split("\n"):
            page += "\n" if page else ""
            for word in line.split():
                while word:
                    gap = "" if not page or page.endswith("\n") else " "
                    if len(page) + len(gap) + len(word) <= PAGE_CHARS:
                        page, word = page + gap + word, ""
                    elif page.strip():
                        out.append(page.rstrip())
                        page = ""
                    else:  # one word longer than a page
                        out.append(word[:PAGE_CHARS])
                        word = word[PAGE_CHARS:]
        if page.strip():
            out.append(page.rstrip())
    return out[:MAX_PAGES]


def version(book: list[str]) -> str:
    return hashlib.sha256(json.dumps(book).encode()).hexdigest()[:16]


def book_item(book: list[str], minecraft: str) -> str:
    """The written book as /give takes it on this Minecraft version. Every
    character the console can't carry goes as a \\u escape."""

    def text(value: str) -> str:
        out = json.dumps(value)  # ASCII only, with \n and \uXXXX escapes
        for c in UNSENDABLE:
            out = out.replace(c, f"\\u{ord(c):04x}")
        return out

    head = 'title:"Player guide",author:"Command Block"'
    if version_key(minecraft) >= version_key(SNBT_PAGES_FROM):
        listed = ",".join(text(page) for page in book)
    else:  # JSON text inside a single-quoted SNBT string
        listed = ",".join(
            "'" + text(page).replace("\\", "\\\\").replace("'", "\\'") + "'" for page in book
        )
    if version_key(minecraft) >= version_key(COMPONENTS_FROM):
        return f"written_book[written_book_content={{{head},pages:[{listed}]}}]"
    return f"written_book{{{head},pages:[{listed}]}}"


# -- giving it out -----------------------------------------------------------------
async def give(ctx: ServerContext, uuid: str, name: str) -> str:
    """Gives the player the book now and remembers which one they got."""
    if not is_on(ctx):
        raise GuideError(f"The owner hasn't turned on the player guide on {ctx.name}.")
    reason = why_not(ctx)
    if reason:
        raise GuideError(reason)
    book = pages(ctx)
    name = check_name(name, "java")
    command = GIVE.command.format(name=name, book=book_item(book, str(ctx.server.mc_version)))
    while len(command) > COMMAND_MAX and len(book) > 1:  # \u escapes can make a page long
        book = book[:-1]
        command = GIVE.command.format(name=name, book=book_item(book, str(ctx.server.mc_version)))
    await ctx.player_actions.send_built("player_guide", name, command, GIVE, max_length=COMMAND_MAX)
    current = version(pages(ctx))
    ctx.db.db.execute(
        "INSERT INTO player_guide_copies (server_id, uuid, version, offered, given_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id, uuid) DO UPDATE SET "
        "version = excluded.version, offered = excluded.offered, given_at = excluded.given_at",
        (ctx.server_id, uuid, current, current, time.time()),
    )
    return "Here's the player guide."


async def joined(ctx: ServerContext, uuid: str, name: str) -> None:
    """First join: the book. Holding an old copy: told once per new book."""
    if not is_on(ctx) or why_not(ctx):
        return
    copy = ctx.db.db.query_one(
        "SELECT version, offered FROM player_guide_copies WHERE server_id = ? AND uuid = ?",
        (ctx.server_id, uuid),
    )
    try:
        if copy is None:
            await give(ctx, uuid, name)
        else:
            await _offer(ctx, uuid, name, copy)
    except (GuideError, PlayerActionError, CommandError) as exc:
        log.warning("couldn't give the player guide to %s: %s", name, exc)


async def offer_online(ctx: ServerContext) -> None:
    """After the guide changes: players online with an old copy are told."""
    if not is_on(ctx) or why_not(ctx):
        return
    rows = ctx.db.db.query(
        "SELECT p.uuid, p.username, c.version, c.offered FROM players p "
        "JOIN player_guide_copies c ON c.server_id = p.server_id AND c.uuid = p.uuid "
        "WHERE p.server_id = ? AND p.online = 1",
        (ctx.server_id,),
    )
    for row in rows:
        await _offer(ctx, str(row["uuid"]), row["username"], row)


async def _offer(ctx: ServerContext, uuid: str, name: str, copy: dict) -> None:
    current = version(pages(ctx))
    if current in (copy["version"], copy["offered"]):
        return
    ctx.db.db.execute(
        "UPDATE player_guide_copies SET offered = ? WHERE server_id = ? AND uuid = ?",
        (current, ctx.server_id, uuid),
    )
    await ctx.core.quests.whisper(
        ctx, name, "The player guide was updated. Say !guide for the new copy."
    )
