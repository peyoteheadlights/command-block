"""One server's quests (agent/quests.py): make and end them, approve
"done" claims, answer quest ideas, and see the rewards not given yet. All of
it takes "Manage quests" (quests.manage); turning a roleplay feature on or
off, or swapping the mod it uses, takes "Manage mods" (mods.manage) too. The Money settings (the coins'
name, the daily cap, the coin shop) take "Manage quests"; moving the coins
into an economy plugin takes "Manage mods" too. The leaderboard settings
and ending a season take "Manage quests"."""

from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, HTTPException, Request

from ... import (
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
from ...jobs import JobConflict
from ...quests import QuestError, allowed_kinds
from ...security.auth import AuthError, Principal
from ...security.permissions import MODS_MANAGE, QUESTS_MANAGE, check, require
from ..deps import audit, get_server
from ..errors import DOMAIN_ERRORS
from ..responses import QuestScreenshot, QuestsPage
from .models import (
    BoardSettings,
    BossSummon,
    FeatureInstall,
    FeatureSwap,
    FeatureTurn,
    GuideSection,
    GuideTurn,
    MoneySettings,
    MoneySource,
    NewQuest,
    PlayerIdeas,
    QuestAnswer,
    RaceSettings,
    SeasonEnd,
    SuggestedDismiss,
)

router = APIRouter(prefix="/quests")

FEATURE_ERRORS: tuple[type[Exception], ...] = (roleplay.RoleplayError, *DOMAIN_ERRORS)
SWAP_ERRORS: tuple[type[Exception], ...] = (modswap.SwapError, *FEATURE_ERRORS)


def suggested_of(ctx) -> list[dict]:
    return modquests.suggested(ctx, allowed_kinds(ctx), ctx.core.quests.taken_keys(ctx.server_id))


def page_of(ctx, principal: Principal) -> dict:
    from ...discord import layout

    quests, bot = ctx.core.quests, ctx.core.discord
    board = quests.board(ctx.server_id)
    connected = bot is not None and bot.connected
    guilds = []
    if connected:
        for gid, guild in bot.guilds.items():
            if ctx.server_id in layout.servers_of(ctx.db, gid):
                roles = (bot.reports.get(gid) or {}).get("roles") or []
                guilds.append(
                    {
                        **guild,
                        "roles": [
                            {"id": r["id"], "name": r["name"]} for r in roles if r["id"] != gid
                        ],
                        "levels": bot.levels_of(gid),
                    }
                )
    return {
        "quests": board,
        "chains": quests.chains(board),
        "claims": [
            {k: v for k, v in c.items() if k not in ("channel_id", "discord_id")}
            for c in quests.claims(ctx.server_id)
        ],
        "suggestions": [
            {k: v for k, v in s.items() if k != "channel_id"}
            for s in quests.suggestions(ctx.server_id)
        ],
        "player_ideas": quests.ideas_on(ctx.server_id),
        "suggested": suggested_of(ctx),
        "player_guide": {
            "on": playerguide.is_on(ctx),
            "why_not": playerguide.why_not(ctx),
            "sections": playerguide.sections(ctx),
        },
        "rewards": quests.rewards(ctx.server_id),
        "kinds": allowed_kinds(ctx),
        "features": [
            {
                **row,
                "options": roleplay_mods.options(ctx, row["key"]),
                "swap": modswap.row(ctx, row["key"]),
            }
            for row in roleplay.listed(ctx, locked_reason(ctx, principal))
        ],
        "sets": [
            {
                "key": s.key,
                "name": s.name,
                "sentence": s.sentence,
                "features": [roleplay.FEATURES[k].name for k in s.features],
            }
            for s in roleplay.STARTER_SETS.values()
        ],
        "jobs": joblevels.job_names(ctx),
        "skills": skillsmagic.skill_names(ctx),
        "spells": skillsmagic.spell_items(ctx),
        "money": coins.page(ctx),
        "boards": quests.boards.page(ctx),
        "economy": economy.page(ctx),
        **roleplay_extras.page(ctx),
        **characters.page(ctx),
        "bot": connected,
        "guilds": guilds,
        **guide_of(ctx),
    }


def locked_reason(ctx, principal: Principal) -> str | None:
    """Why this account can't turn roleplay features on or off, or None."""
    try:
        check(principal, MODS_MANAGE, ctx.server_id)
    except AuthError:
        return "Turning roleplay features on or off needs Manage mods too."
    return None


def guide_of(ctx) -> dict:
    """Which guide box the page shows: by what the server adds on, and
    whether Bedrock players join through Geyser."""
    server_type = ctx.config.server_type
    if server_type.edition == "bedrock":
        guide = "bedrock"
    else:
        guide = server_type.content or "vanilla"
    return {"guide": guide, "crossplay": roleplay_mods.crossplay(ctx)}


async def checked_rewards(ctx, given) -> list[dict]:
    """Rewards as templates; a Discord role (quests and events) must be one
    that gives no power in Discord, checked with Discord."""
    from ...discord.bot import Refused

    rewards = [r.model_dump(exclude_none=True) for r in given]
    for reward in rewards:
        if reward["kind"] != "role":
            continue
        bot = ctx.core.discord
        if bot is None or not bot.connected:
            raise HTTPException(status_code=409, detail="The bot has to be connected first.")
        try:
            await bot.reward_role(ctx.server_id, reward.get("role_id", ""))
        except Refused as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    return rewards


async def run(work):
    try:
        return await work
    except QuestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("", response_model=QuestsPage)
async def list_quests(
    principal: Principal = Depends(require(QUESTS_MANAGE)), ctx=Depends(get_server)
):
    await roleplay_mods.look_up(ctx)
    return page_of(ctx, principal)


@router.post("", response_model=QuestsPage)
async def make_quest(
    payload: NewQuest,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Rewards only from the templates (ADR 0004)."""
    rewards = await checked_rewards(ctx, payload.rewards)
    made = await run(
        ctx.core.quests.make(ctx, {**payload.model_dump(), "rewards": rewards}, principal.user)
    )
    audit(ctx, request, "quest_make", target=made["title"])
    return page_of(ctx, principal)


@router.delete("/{quest_id}", response_model=QuestsPage)
async def end_quest(
    quest_id: int,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Ends it now; who finished it still counts for stacked roles."""
    try:
        quest = ctx.core.quests.end(ctx.server_id, quest_id)
    except QuestError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    audit(ctx, request, "quest_end", target=quest["title"])
    return page_of(ctx, principal)


@router.post("/claims/{claim_id}", response_model=QuestsPage)
async def answer_claim(
    claim_id: int,
    payload: QuestAnswer,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    await run(
        ctx.core.quests.answer_claim(ctx, claim_id, payload.answer == "approve", principal.user)
    )
    return page_of(ctx, principal)


@router.get("/claims/{claim_id}/screenshot", response_model=QuestScreenshot)
async def claim_screenshot(
    claim_id: int,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    try:
        path = ctx.core.quests.screenshot(ctx.server_id, claim_id)
    except QuestError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if path is None:
        raise HTTPException(status_code=404, detail="That claim has no screenshot.")
    return {"type": path.suffix[1:], "image": base64.b64encode(path.read_bytes()).decode()}


@router.delete("/suggestions/{suggestion_id}", response_model=QuestsPage)
async def turn_down(
    suggestion_id: int,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    try:
        asked = ctx.core.quests.drop_suggestion(ctx.server_id, suggestion_id)
    except QuestError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    ctx.core.quests.tell(
        asked, f'thanks for the idea "{asked["title"]}". It isn\'t a quest this time.'
    )
    audit(ctx, request, "quest_idea_no", target=asked["title"])
    return page_of(ctx, principal)


@router.post("/suggested/dismiss", response_model=QuestsPage)
async def dismiss_suggested(
    payload: SuggestedDismiss,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Hides one suggested quest on this server for good. Only a quest
    offered right now can be dismissed."""
    offered = {s["key"]: s for s in suggested_of(ctx)}
    if payload.key not in offered:
        raise HTTPException(status_code=404, detail="That suggested quest isn't offered now.")
    ctx.core.quests.dismiss(ctx.server_id, payload.key, principal.user)
    audit(ctx, request, "quest_suggested_dismiss", target=offered[payload.key]["title"])
    return page_of(ctx, principal)


@router.put("/ideas", response_model=QuestsPage)
async def player_ideas(
    payload: PlayerIdeas,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Turns "Let players suggest quests" on or off. Ideas already sent stay
    in the list."""
    ctx.core.quests.let_players_suggest(ctx.server_id, payload.on, principal.user)
    audit(ctx, request, "quest_ideas_on" if payload.on else "quest_ideas_off")
    return page_of(ctx, principal)


@router.put("/guide", response_model=QuestsPage)
async def player_guide(
    payload: GuideTurn,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Turns "Give players a guide" on or off. The sections in it now count
    as read; ones that come later wait for review."""
    playerguide.turn(ctx, payload.on, principal.user)
    audit(ctx, request, "player_guide_on" if payload.on else "player_guide_off")
    await playerguide.offer_online(ctx)
    return page_of(ctx, principal)


@router.put("/guide/sections/{key}", response_model=QuestsPage)
async def player_guide_section(
    key: str,
    payload: GuideSection,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Saves a section's text (empty: Command Block's text again), or with
    no text marks it read as it is. Either way it goes into the book, and
    players online with an old copy are told."""
    try:
        playerguide.edit(ctx, key, payload.text, principal.user)
    except playerguide.GuideError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit(ctx, request, "player_guide_section", target=key)
    await playerguide.offer_online(ctx)
    return page_of(ctx, principal)


@router.put("/features/{key}", response_model=QuestsPage)
async def turn_feature(
    key: str,
    payload: FeatureTurn,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Off pauses the feature's quests (progress and rewards are kept); on
    again resumes them. A feature that needs a plugin or mod not here yet
    answers with a download card instead, and stays off until Install.
    ``mod`` picks one of the feature's options (like Origins for Races)."""
    check(principal, MODS_MANAGE, ctx.server_id)
    try:
        feature = roleplay.FEATURES.get(key)
        if feature is None:
            raise HTTPException(
                status_code=404, detail="There's no roleplay feature with that name."
            )
        option = roleplay_mods.option_of(ctx, key, payload.mod) if payload.on else None
        if (
            payload.on
            and key in roleplay_mods.OPTIONS
            and key in roleplay.turned_on(ctx)
            and roleplay_mods.chosen(ctx, key) != (option.key if option else None)
        ):
            then = f", then turn it on with {option.name}" if option else " to change what it uses"
            raise roleplay.RoleplayError(f"Turn {feature.name} off first{then}.")
        if payload.on and roleplay_mods.needed(ctx, key, payload.mod):
            if (reason := roleplay.why_not(ctx, feature)) is not None:
                raise roleplay.RoleplayError(f"{feature.name} can't run on {ctx.name}: {reason}")
            card = await roleplay_mods.card(ctx, key, payload.mod)
            if card is not None:
                return {**page_of(ctx, principal), "card": card}
            roleplay_mods.note_here(ctx, key, payload.mod)
        elif payload.on and key in roleplay_mods.OPTIONS:  # its own, built in
            roleplay_mods.choose(ctx, key, None)
        if not payload.on and roleplay_mods.needs_files(ctx, key):
            await ctx.mod_change(
                f"Turning off {feature.name}",
                lambda: roleplay_mods.turn_off(ctx, key, principal.user),
                principal.user,
            )
        else:
            roleplay.turn(ctx, key, payload.on, principal.user)
    except JobConflict:
        raise
    except FEATURE_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    audit(
        ctx,
        request,
        "roleplay_feature_on" if payload.on else "roleplay_feature_off",
        target=feature.name,
    )
    if payload.on:  # rewards that waited while it was off
        ctx.core.quests.spawn(ctx.core.quests.give_waiting(ctx))
    if key == "races":  # stats on or back to normal
        ctx.core.quests.characters.sync_everyone(ctx)
    return page_of(ctx, principal)


@router.post("/features/{key}/install", response_model=QuestsPage)
async def install_feature(
    key: str,
    payload: FeatureInstall,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Install on a download card: adds the files it lists through the
    Mods tab's download path, then turns the feature on. When anything
    fails, nothing it added stays and the feature stays off."""
    check(principal, MODS_MANAGE, ctx.server_id)
    feature = roleplay.FEATURES.get(key)
    if feature is None:
        raise HTTPException(status_code=404, detail="There's no roleplay feature with that name.")
    try:
        await ctx.mod_change(
            f"Adding what {feature.name} needs",
            lambda: roleplay_mods.install(ctx, key, payload.card, principal.user),
            principal.user,
        )
    except JobConflict:
        raise
    except FEATURE_ERRORS as exc:
        detail = f"{feature.name} wasn't turned on: {exc}"
        audit(
            ctx, request, "roleplay_feature_on", target=feature.name, result="failed", detail=detail
        )
        raise HTTPException(status_code=400, detail=detail) from None
    audit(ctx, request, "roleplay_feature_on", target=feature.name)
    ctx.core.quests.spawn(ctx.core.quests.give_waiting(ctx))
    return page_of(ctx, principal)


@router.post("/features/{key}/swap", response_model=QuestsPage)
async def swap_feature(
    key: str,
    payload: FeatureSwap,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Mod used: without confirm, the preview of every player's data before
    and after (and the download card when the new mod isn't here). With
    confirm, the swap behind a "Before swapping <feature> mod" backup."""
    check(principal, MODS_MANAGE, ctx.server_id)
    feature = roleplay.FEATURES.get(key)
    if feature is None:
        raise HTTPException(status_code=404, detail="There's no roleplay feature with that name.")
    try:
        if not payload.confirm:
            shown = modswap.preview(ctx, key, payload.mod)
            card = await roleplay_mods.card(ctx, key, payload.mod)
            return {**page_of(ctx, principal), "preview": shown, "card": card}
        swapped = await modswap.swap(ctx, key, payload.mod, payload.card, principal.user)
    except JobConflict:
        raise
    except SWAP_ERRORS as exc:
        if payload.confirm:
            audit(
                ctx,
                request,
                "roleplay_mod_swap",
                target=feature.name,
                result="failed",
                detail=str(exc),
            )
        raise HTTPException(status_code=400, detail=str(exc)) from None
    detail = (
        f"to={payload.mod or swapped['to']}; moved={swapped['moved']}; left={len(swapped['left'])}"
    )
    audit(ctx, request, "roleplay_mod_swap", target=feature.name, detail=detail)
    if key == "races":  # stats on or back to normal
        ctx.core.quests.characters.sync_everyone(ctx)
    return {**page_of(ctx, principal), "swapped": swapped}


@router.put("/money", response_model=QuestsPage)
async def change_money(
    payload: MoneySettings,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """A new name for the coins takes effect at the next payment (Java
    renames the scoreboard; Bedrock keeps the first name)."""
    try:
        now = coins.change(ctx, payload.model_dump(), principal.user)
    except coins.CoinsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    audit(ctx, request, "money_settings", target=now["name"])
    return page_of(ctx, principal)


@router.put("/boards", response_model=QuestsPage)
async def change_boards(
    payload: BoardSettings,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Show names on boards, the sidebar's board and when seasons end."""
    try:
        now = leaderboards.change(ctx, payload.model_dump(), principal.user)
    except leaderboards.BoardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    boards = ctx.core.quests.boards
    ctx.core.quests.spawn(boards.show(ctx))
    detail = f"names={now['names']}; sidebar={now['sidebar'] or 'off'}; seasons={now['seasons']}"
    audit(ctx, request, "board_settings", detail=detail)
    return page_of(ctx, principal)


@router.post("/boards/season", response_model=QuestsPage)
async def end_season(
    payload: SeasonEnd,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Ends the season now: the top players get their titles and every
    board starts again. Nobody loses anything."""
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="Ending the season needs a yes first.")
    ended = await ctx.core.quests.boards.end_season(ctx, principal.user)
    audit(ctx, request, "season_ended", target=f"Season {ended['season']}")
    return page_of(ctx, principal)


@router.post("/money/source", response_model=QuestsPage)
async def pick_money_source(
    payload: MoneySource,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Keeps the money in an economy plugin from now on: every player's
    coins move into it behind a "Before moving coins" backup, and each
    payment is checked by reading the balance back. Restoring that backup
    brings the built-in coins back."""
    check(principal, MODS_MANAGE, ctx.server_id)
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="Moving the coins needs a yes first.")
    try:
        moved = await economy.pick(ctx, payload.source, principal.user)
    except economy.EconomyError as exc:
        audit(ctx, request, "money_source", target=payload.source, result="failed", detail=str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from None
    detail = f"moved={moved['moved']}; left={len(moved['left'])}; check={len(moved['check'])}"
    audit(ctx, request, "money_source", target=payload.source, detail=detail)
    ctx.core.quests.spawn(ctx.core.quests.give_waiting(ctx))
    return {**page_of(ctx, principal), "moved": moved}


@router.post("/bosses", response_model=QuestsPage)
async def summon_boss(
    payload: BossSummon,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Summons a boss from the fixed list next to an online player (Boss
    events roleplay feature, Java)."""
    try:
        said = await ctx.core.quests.extras.summon(ctx, payload.boss, payload.player)
    except roleplay_extras.ExtrasError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    audit(ctx, request, "boss_summoned", target=f"{payload.boss} next to {payload.player}")
    return {**page_of(ctx, principal), "said": said}


@router.put("/races", response_model=QuestsPage)
async def change_races(
    payload: RaceSettings,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Renames, adds or changes races (Races roleplay feature). Online
    players get their new stats right away."""
    try:
        now = characters.change(ctx, payload.model_dump(), principal.user)
    except characters.CharactersError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    audit(ctx, request, "race_settings", target=", ".join(r["name"] for r in now["races"]))
    ctx.core.quests.characters.sync_everyone(ctx)
    return page_of(ctx, principal)


@router.delete("/races/picks/{uuid}", response_model=QuestsPage)
async def reset_race(
    uuid: str,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Lets a player pick their race again; their stats go back to normal."""
    try:
        name = characters.reset(ctx, uuid)
    except characters.CharactersError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    audit(ctx, request, "race_reset", target=name)
    ctx.core.quests.spawn(ctx.core.quests.characters.sync(ctx, uuid))
    return page_of(ctx, principal)


def _starter(key: str) -> roleplay.StarterSet:
    starter = roleplay.STARTER_SETS.get(key)
    if starter is None:
        raise HTTPException(status_code=404, detail="There's no starter set with that name.")
    return starter


def _after_set(ctx, before: set[str]) -> None:
    """What turning features on does, for the ones a set just turned on."""
    added = roleplay.turned_on(ctx) - before
    if added:  # rewards that waited while they were off
        ctx.core.quests.spawn(ctx.core.quests.give_waiting(ctx))
    if "races" in added:
        ctx.core.quests.characters.sync_everyone(ctx)


async def _set_extras(ctx, starter: roleplay.StarterSet, by: str) -> None:
    """The quest chain and the board names that come with a set."""
    await ctx.core.quests.add_chain(ctx, starter, by)
    if starter.names is not None:
        leaderboards.change(ctx, {"names": starter.names}, by)


@router.post("/sets/{key}", response_model=QuestsPage)
async def apply_set(
    key: str,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Ticks a starter set's features. When any needs a plugin or mod not
    here yet, answers with one download card for the whole set and nothing
    is turned on until Install; otherwise they're turned on now."""
    check(principal, MODS_MANAGE, ctx.server_id)
    starter = _starter(key)
    before = roleplay.turned_on(ctx)
    try:
        card, skipped = await roleplay_mods.set_card(ctx, key, principal.user)
    except FEATURE_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if card is not None:
        return {**page_of(ctx, principal), "card": card}
    audit(ctx, request, "roleplay_set_on", target=starter.name)
    _after_set(ctx, before)
    await _set_extras(ctx, starter, principal.user)
    return {**page_of(ctx, principal), "skipped": skipped}


@router.post("/sets/{key}/install", response_model=QuestsPage)
async def install_set(
    key: str,
    payload: FeatureInstall,
    request: Request,
    principal: Principal = Depends(require(QUESTS_MANAGE)),
    ctx=Depends(get_server),
):
    """Install on a starter set's download card."""
    check(principal, MODS_MANAGE, ctx.server_id)
    starter = _starter(key)
    before = roleplay.turned_on(ctx)
    try:
        await ctx.mod_change(
            f"Adding what the {starter.name} starter set needs",
            lambda: roleplay_mods.install_set(ctx, key, payload.card, principal.user),
            principal.user,
        )
    except JobConflict:
        raise
    except FEATURE_ERRORS as exc:
        detail = f"The {starter.name} starter set wasn't fully turned on: {exc}"
        audit(ctx, request, "roleplay_set_on", target=starter.name, result="failed", detail=detail)
        _after_set(ctx, before)
        raise HTTPException(status_code=400, detail=detail) from None
    audit(ctx, request, "roleplay_set_on", target=starter.name)
    _after_set(ctx, before)
    await _set_extras(ctx, starter, principal.user)
    return page_of(ctx, principal)
