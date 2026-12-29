"""Suggested quests: ready-made quests Command Block offers from what this
server has. Each one is a quest form filled in for a moderator, never a
quest on its own: Add puts it in the new quest form, Dismiss hides it for
this server.

Where they come from:

- Mods (Fabric, Forge, NeoForge): each jar's own advancements
  (data/<mod>/advancement/ or advancements/, with names from the jar's
  en_us.json) become "Earn the advancement" quests, and the item each
  advancement shows becomes a "Have the item" quest.
- Roleplay features that are on: "Reach level 10" in each skill (Skills)
  and job (Jobs).

The list is worked out from the mods folder each time the page loads, so a
mod added or removed shows at once. A jar is only opened again when its
size or time changes. Only goals this server can count are offered: an
advancement needs the world's stats files, an item needs Java's clear
command, a skill or job needs its feature on and working.
"""

from __future__ import annotations

import json
import logging
import re
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..mods.jarinfo import read_mod_jar
from . import joblevels, roleplay, skillsmagic

if TYPE_CHECKING:
    from ..core import ServerContext

log = logging.getLogger("msc.modquests")

ADVANCEMENT_RE = re.compile(r"^data/([a-z0-9_.-]+)/advancements?/([a-z0-9_./-]+)\.json$")
ID_RE = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")
FRAMES = {"challenge": 0, "goal": 1, "task": 2}  # the harder ones first
PER_MOD = 3  # advancements, and as many items, from one mod
FEATURE_LEVEL = 10
MOST = 40  # in the whole list
MEMBER_MAX = 256 * 1024  # a bigger advancement or lang file is skipped
MEMBERS_MOST = 2000  # advancement files read from one jar


def _json(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> Any:
    if info.file_size > MEMBER_MAX:
        return None
    try:
        return json.loads(zf.read(info).decode("utf-8", errors="replace"), strict=False)
    except Exception:  # an odd jar member (packing, password, nesting) is just skipped
        log.debug("Skipped %s", info.filename, exc_info=True)
        return None


def _a(name: str) -> str:
    return "an" if name[:1].lower() in "aeiou" else "a"


def _words(value: Any, lang: dict[str, str]) -> str:
    """An advancement's title or description: plain text, {"text": ...}
    or {"translate": key} looked up in the jar's own en_us.json."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("translate"), str):
            return str(lang.get(value["translate"]) or value.get("fallback") or "")
        if isinstance(value.get("text"), str):
            return value["text"]
    return ""


@lru_cache(maxsize=4096)
def _from_jar(path: str, _size: int, _mtime: int) -> tuple[str, tuple[dict[str, Any], ...]]:
    """The mod's name and its advancements worth a quest, best first. Size
    and time are part of the cache key, so a changed jar is read again."""
    try:
        name = read_mod_jar(Path(path), compute_hash=False).name or Path(path).stem
        with zipfile.ZipFile(path) as zf:
            members = zf.infolist()
            lang: dict[str, str] = {}
            for info in members:
                if re.match(r"^assets/[a-z0-9_.-]+/lang/en_us\.json$", info.filename):
                    found = _json(zf, info)
                    if isinstance(found, dict):
                        lang.update({k: v for k, v in found.items() if isinstance(v, str)})
            out: list[dict[str, Any]] = []
            for info in [m for m in members if ADVANCEMENT_RE.match(m.filename)][:MEMBERS_MOST]:
                ns, where = ADVANCEMENT_RE.match(info.filename).groups()  # type: ignore[union-attr]
                if ns == "minecraft" or where.startswith("recipes/"):
                    continue
                data = _json(zf, info)
                if not isinstance(data, dict):
                    continue
                display = data.get("display")
                # A root is the tab itself ("Welcome to ..."); a hidden one is a secret.
                if not isinstance(display, dict) or display.get("hidden") or not data.get("parent"):
                    continue
                title = " ".join(_words(display.get("title"), lang).split())
                icon = display.get("icon")
                icon = icon if isinstance(icon, dict) else {}
                item = str(icon.get("id") or icon.get("item") or "").lower()
                item_name = lang.get(f"item.{item.replace(':', '.')}") or lang.get(
                    f"block.{item.replace(':', '.')}"
                )
                if not title:
                    continue
                out.append(
                    {
                        "id": f"{ns}:{where}",
                        "title": title,
                        "details": " ".join(_words(display.get("description"), lang).split()),
                        "frame": FRAMES.get(str(display.get("frame")), 2),
                        "item": item
                        if item_name and item.split(":")[0] == ns and ID_RE.match(item)
                        else "",
                        "item_name": item_name or "",
                    }
                )
    except Exception as exc:  # one broken jar must not break the Quests page
        log.debug("can't read advancements from %s: %s", path, exc)
        return Path(path).stem, ()
    out = [a for a in out if ID_RE.match(a["id"])]
    out.sort(key=lambda a: (a["frame"], a["id"]))
    return name, tuple(out)


def _from_mods(ctx: ServerContext, kinds: list[str]) -> list[dict[str, Any]]:
    if ctx.config.server_type.content != "mods" or not {"advancement", "items"} & set(kinds):
        return []
    try:
        jars = sorted(p for p in Path(ctx.mods.mods_dir).glob("*.jar") if p.is_file())
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for jar in jars:
        try:
            stat = jar.stat()
        except OSError:
            continue
        mod, found = _from_jar(str(jar), stat.st_size, stat.st_mtime_ns)
        if "advancement" in kinds:
            for a in found[:PER_MOD]:
                out.append(
                    {
                        "title": f"Earn {a['title']}"[:80],
                        "details": a["details"][:300],
                        "kind": "advancement",
                        "goal": a["id"],
                        "count": 1,
                        "from": mod,
                    }
                )
        if "items" in kinds:
            items = list({a["item"]: a for a in found if a["item"]}.values())[:PER_MOD]
            for a in items:
                out.append(
                    {
                        "title": f"Get {_a(a['item_name'])} {a['item_name']}"[:80],
                        "details": "Have one in your inventory.",
                        "kind": "items",
                        "goal": a["item"],
                        "count": 1,
                        "from": mod,
                    }
                )
    return out


def _from_features(ctx: ServerContext, kinds: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for kind, names in (
        ("skill", skillsmagic.skill_names),
        ("job", joblevels.job_names),
    ):
        feature = roleplay.feature_of(kind)
        if kind not in kinds or feature is None:
            continue
        for name in names(ctx):
            out.append(
                {
                    "title": f"Reach level {FEATURE_LEVEL}"
                    if name == "level"  # LevelZ has one level per player
                    else f"Reach {name.replace('_', ' ').title()} level {FEATURE_LEVEL}",
                    "details": f"A {feature.name} goal.",
                    "kind": kind,
                    "goal": name,
                    "count": FEATURE_LEVEL,
                    "from": feature.name,
                }
            )
    return out


def key_of(kind: str, goal: str) -> str:
    return f"{kind}|{goal}"


def suggested(ctx: ServerContext, kinds: list[str], taken: set[str]) -> list[dict[str, Any]]:
    """Ready-made quests for this server. ``kinds`` are the goals it can
    count; ``taken`` are keys already made into a quest or dismissed."""
    out = []
    for s in _from_features(ctx, kinds) + _from_mods(ctx, kinds):
        key = key_of(s["kind"], s["goal"])
        if key not in taken:
            out.append({"key": key, "repeat": "once", **s})
            taken.add(key)
    return out[:MOST]
