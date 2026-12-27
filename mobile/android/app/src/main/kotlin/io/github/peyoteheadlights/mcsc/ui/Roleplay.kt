package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Boards
import io.github.peyoteheadlights.mcsc.core.Community
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.QuestForm
import io.github.peyoteheadlights.mcsc.core.QuestsPage
import io.github.peyoteheadlights.mcsc.core.Race
import io.github.peyoteheadlights.mcsc.core.RoleplayFeature

/** A Roleplay button that asks "are you sure?" first. */
internal sealed interface RoleplayAsk {
    data class TurnOff(val key: String, val name: String) : RoleplayAsk
    data class MoveMoney(val key: String, val name: String) : RoleplayAsk
    data object EndSeason : RoleplayAsk
}

/**
 * The Roleplay features: starter sets, each feature with Turn on or off and
 * the mods it can use, then Money, Boss events, titles, the leaderboards,
 * Races and character cards for the features that are on.
 */
internal fun LazyListScope.roleplayPart(vm: AppViewModel, quests: QuestPages, page: QuestsPage, compact: Boolean, onAsk: (RoleplayAsk) -> Unit) {
    val busy = quests.busy != null
    item { Heading(t("quests.part.roleplay")) }
    if (!compact) item { Note(t("quests.features"), color = LocalColors.current.text3) }
    if (page.sets.isNotEmpty()) {
        item {
            Card {
                if (!compact) Note(t("quests.sets.intro"), color = LocalColors.current.text3)
                val locked = page.features.any { it.locked != null }
                for (set in page.sets) {
                    Item(set.name, subtitle = set.sentence.ifBlank { null })
                    Buttons(listOf(Press(t("quests.sets.apply", "name" to set.name), { quests.applySet(set.key) }, enabled = !locked)), busy)
                }
                page.skipped?.forEach { Note(t("quests.sets.skipped", "name" to it.name, "reason" to it.reason), color = LocalColors.current.text3) }
            }
        }
    }
    items(page.features, key = { "f${it.key}" }) { f -> FeatureCard(vm, quests, f, onAsk) }
    val on = page.on
    if ("money" in on) item { MoneyCard(quests, page, onAsk) }
    if ("boss_events" in on && page.bosses.isNotEmpty()) item { BossCard(quests, page) }
    if (page.titles.isNotEmpty()) {
        item { Heading(t("quests.titles_held")) }
        item { Card { for (held in page.titles) Note(t("quests.title_held", "player" to held.player, "title" to held.title)) } }
    }
    if (page.boards.season > 0) item { BoardsCard(quests, page.boards, onAsk) }
    if ("races" in on) item { RacesCard(quests, page) }
    val cards = page.cards.filter { it.name.isNotBlank() || it.role.isNotBlank() || it.story.isNotBlank() }
    if ("character_cards" in on && cards.isNotEmpty()) {
        item { Heading(t("quests.cards.title")) }
        item {
            Card {
                for (c in cards) {
                    Note(t("quests.cards.row", "player" to c.player, "name" to c.name.ifBlank { "-" }, "role" to c.role.ifBlank { "-" }, "story" to c.story))
                }
            }
        }
    }
}

@Composable
private fun FeatureCard(vm: AppViewModel, quests: QuestPages, f: RoleplayFeature, onAsk: (RoleplayAsk) -> Unit) {
    val colors = LocalColors.current
    val busy = quests.busy != null
    Card {
        Item("${f.name} · ${t("quests.feature.${f.state}")}", subtitle = f.sentence.ifBlank { null })
        if (vm.technical) {
            Note(if (f.builtIn) t("quests.feature.built_in") else f.mods.joinToString(", "), color = colors.text3)
        }
        f.reason?.let { Note(it, color = colors.text3) }
        f.locked?.let { Note(it, color = colors.warning) }
        for (option in f.options) {
            var line = "${option.name} · ${t("quests.option.${option.state}")}"
            if (option.sentence.isNotBlank()) line += ": ${option.sentence}"
            option.reason?.let { line += " ($it)" }
            Note(line, color = colors.text2)
            if (option.state != "in_use") {
                val usable = f.locked == null && !f.on && option.state == "offered"
                Buttons(listOf(Press(t("quests.option.use"), { quests.turnFeature(f.key, true, option.key) }, enabled = usable)), busy)
            }
        }
        val swap = f.swap
        if (f.on && swap != null && (swap.to.isNotEmpty() || swap.notMoved.isNotEmpty())) {
            Note(t("quests.swap.title"), color = colors.text)
            swap.uses?.let { Note(t("quests.swap.uses", "name" to it), color = colors.text2) }
            if (swap.notMoved.isNotEmpty()) {
                Note(t("quests.swap.not_moved", "players" to swap.notMoved.joinToString(", ")), color = colors.text3)
            }
            Buttons(swap.to.map { to -> Press(t("quests.swap.move", "name" to to.name), { quests.previewSwap(f.key, to.key) }, enabled = f.locked == null) }, busy)
        }
        val press = if (f.on) {
            Press(t("quests.feature.turn_off"), { onAsk(RoleplayAsk.TurnOff(f.key, f.name)) }, danger = true, enabled = f.locked == null)
        } else {
            Press(t("quests.feature.turn_on"), { quests.turnFeature(f.key, true) }, enabled = f.locked == null && f.state != "greyed")
        }
        Buttons(listOf(press), busy)
    }
}

@Composable
private fun MoneyCard(quests: QuestPages, page: QuestsPage, onAsk: (RoleplayAsk) -> Unit) {
    val colors = LocalColors.current
    val money = page.money
    val economy = page.economy
    var name by remember(money.name) { mutableStateOf(money.name) }
    var cap by remember(money.dailyCap) { mutableStateOf(money.dailyCap) }
    var shop by remember(money.shop) { mutableStateOf(money.shop) }
    val kept = economy.sources.find { it.key == economy.source }
    val ready = economy.sources.filter { it.reason == null }
    var source by remember(ready) { mutableStateOf(ready.firstOrNull()?.key) }
    Column {
        Heading(t("quests.money.title"))
        Card {
            if (economy.sources.isNotEmpty()) {
                Note(if (kept != null) t("quests.money.kept_in", "name" to kept.name) else t("quests.money.kept_coins"))
            }
            if (kept != null) {
                if (kept.sentence.isNotBlank()) Note(kept.sentence, color = colors.text3)
                if (economy.left.isNotEmpty()) Note(t("quests.money.left", "players" to economy.left.joinToString(", ")), color = colors.text3)
                if (economy.check.isNotEmpty()) {
                    Note(t("quests.money.check", "players" to economy.check.joinToString(", "), "name" to kept.name), color = colors.warning)
                }
            } else {
                for (s in economy.sources) s.reason?.let { Note("${s.name}: $it", color = colors.text3) }
            }
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (kept == null && ready.isNotEmpty()) {
                    val picked = ready.find { it.key == source } ?: ready.first()
                    Picker(t("quests.money.source"), picked.name, ready.map { it.key to it.name }) { source = it }
                    Buttons(listOf(Press(t("quests.money.move"), { onAsk(RoleplayAsk.MoveMoney(picked.key, picked.name)) })), quests.busy != null)
                }
                // The name and shop belong to Command Block's own coins.
                if (kept == null) {
                    Field(t("quests.money.name"), name, 16, enabled = money.renameLocked == null) { name = it }
                    money.renameLocked?.let { Text(it, color = colors.text3) }
                    Tick(t("quests.money.shop"), checked = shop, enabled = money.shopReason == null) { shop = it }
                    money.shopReason?.let { Text(it, color = colors.text3) }
                }
                if (kept == null && money.shopItems.isNotEmpty()) {
                    // map is inline, so t() may be called inside it; joinToString's lambda is not.
                    val items = money.shopItems.map {
                        t("quests.money.item", "count" to it.count, "item" to it.item.removePrefix("minecraft:").replace('_', ' '), "price" to it.price)
                    }.joinToString(", ")
                    Text(t("quests.money.items", "items" to items, "name" to name), color = colors.text3)
                }
                Count(t("quests.money.daily_cap"), cap, 1..(money.maxCap.takeIf { it > 0 } ?: 100_000)) { cap = it }
                Buttons(
                    listOf(Press(t("quests.money.save"), { quests.saveMoney(name.trim(), cap, shop) }, enabled = name.isNotBlank())),
                    quests.busy != null,
                )
            }
        }
    }
}

@Composable
private fun BoardsCard(quests: QuestPages, boards: Boards, onAsk: (RoleplayAsk) -> Unit) {
    val colors = LocalColors.current
    val strings = LocalStrings.current
    var names by remember(boards.names) { mutableStateOf(boards.names) }
    var sidebar by remember(boards.sidebar) { mutableStateOf(boards.sidebar) }
    var seasons by remember(boards.seasons) { mutableStateOf(boards.seasons) }
    val sides = listOf("" to t("quests.boards.sidebar_off")) + boards.boards.filter { it.reason == null }.map { it.key to it.name }
    val lengths = listOf("manual" to t("quests.boards.manual"), "monthly" to t("quests.boards.monthly"))
    Column {
        Heading(t("quests.boards.title"))
        Card {
            Note(t("quests.boards.season", "number" to boards.season, "since" to Display.dateTime(strings, boards.startedAt)))
            for (b in boards.boards) Note(Community.boardLine(strings, b), color = if (b.reason != null) colors.text3 else colors.text2)
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Tick(t("quests.boards.names"), checked = names) { names = it }
                val noSidebar = boards.sidebarReason
                if (noSidebar != null) {
                    Text(noSidebar, color = colors.text3)
                } else {
                    Picker(t("quests.boards.sidebar"), sides.find { it.first == sidebar }?.second ?: sides.first().second, sides) { sidebar = it }
                }
                Picker(t("quests.boards.seasons"), lengths.find { it.first == seasons }?.second ?: lengths.first().second, lengths) { seasons = it }
                for (p in boards.past) Text(Community.pastLine(strings, p), color = colors.text3)
            }
            Buttons(
                listOf(
                    Press(t("quests.boards.save"), { quests.saveBoards(names, sidebar, seasons) }),
                    Press(t("quests.boards.end"), { onAsk(RoleplayAsk.EndSeason) }, danger = true),
                ),
                quests.busy != null,
            )
        }
    }
}

@Composable
private fun BossCard(quests: QuestPages, page: QuestsPage) {
    var boss by remember(page.bosses) { mutableStateOf(page.bosses.first().key) }
    var player by remember(page.said) { mutableStateOf("") }
    Column {
        Heading(t("quests.boss.title"))
        Card {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                val picked = page.bosses.find { it.key == boss } ?: page.bosses.first()
                Picker(t("quests.boss.pick"), picked.name, page.bosses.map { it.key to it.name }) { boss = it }
                Field(t("quests.boss.player"), player, 16) { player = it }
                page.said?.let { Text(it, color = LocalColors.current.text3) }
            }
            Buttons(
                listOf(Press(t("quests.boss.summon"), { quests.summonBoss(boss, player.trim()) }, enabled = player.isNotBlank())),
                quests.busy != null,
            )
        }
    }
}

@Composable
private fun RacesCard(quests: QuestPages, page: QuestsPage) {
    val colors = LocalColors.current
    val r = page.races
    var rows by remember(r.races) { mutableStateOf(r.races) }
    var nameTagOnly by remember(r.nameTagOnly) { mutableStateOf(r.nameTagOnly) }
    Column {
        Heading(t("quests.races.title"))
        Card {
            r.note?.let { Note(it, color = colors.text3) }
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                rows.forEachIndexed { i, race ->
                    fun change(new: Race) { rows = rows.toMutableList().also { it[i] = new } }
                    Field(t("quests.races.name"), race.name, 20) { change(race.copy(name = it)) }
                    for (stat in r.stats) {
                        val label = "${race.name.ifBlank { t("quests.races.new_name") }}: ${stat.name} %"
                        Count(label, race.stats[stat.key] ?: 0, -r.most..r.most) { change(race.copy(stats = race.stats + (stat.key to it))) }
                    }
                }
                Tick(t("quests.races.name_tag_only"), checked = nameTagOnly) { nameTagOnly = it }
            }
            Buttons(
                listOf(
                    Press(t("quests.races.add"), { rows = rows + Race(name = "") }, enabled = rows.size < 12),
                    Press(t("quests.races.save"), {
                        // An added row left empty isn't sent, so it goes from the form too.
                        rows = rows.filter { it.key.isNotEmpty() || it.name.isNotBlank() }
                        quests.saveRaces(rows, nameTagOnly)
                    }),
                ),
                quests.busy != null,
            )
            Note(t("quests.races.picks"), color = colors.text)
            if (r.picks.isEmpty()) Note(t("quests.races.no_picks"), color = colors.text3)
            for (pick in r.picks) {
                val race = r.races.find { it.key == pick.race }?.name ?: pick.race
                Item(t("quests.races.pick", "player" to pick.player, "race" to race))
                Buttons(listOf(Press(t("quests.races.reset"), { quests.resetRace(pick.uuid) })), quests.busy != null)
            }
        }
    }
}

/** The new quest form's Roleplay rewards: each only while its feature is on. */
@Composable
internal fun RoleplayRewardFields(page: QuestsPage, form: QuestForm, onChange: (QuestForm) -> Unit) {
    val can = Community.roleplayRewards(page)
    val none = t("quests.reward_none")
    if (can.money) Count(t("quests.reward_money"), form.money, 0..page.money.maxReward) { onChange(form.copy(money = it)) }
    if (can.title) Field(t("quests.reward_title"), form.rewardTitle, 24) { onChange(form.copy(rewardTitle = it)) }
    if (can.trophy) {
        Picker(t("quests.reward_trophy"), page.bosses.find { it.key == form.trophy }?.name ?: none, listOf("" to none) + page.bosses.map { it.key to it.name }) {
            onChange(form.copy(trophy = it.ifEmpty { null }))
        }
    }
    if (can.events) {
        val events = page.entryEvents
        Picker(t("quests.reward_entry"), events.find { it.id == form.entryEvent }?.title ?: none, listOf("" to none) + events.map { it.id.toString() to it.title }) {
            onChange(form.copy(entryEvent = it.toLongOrNull()))
        }
        Tick(t("quests.reward_double"), checked = form.doubleHour) { onChange(form.copy(doubleHour = it)) }
    }
    if (can.jobs) {
        val job = form.job?.takeIf { it in page.jobs } ?: page.jobs.first()
        Picker(t("quests.reward_job"), job, page.jobs.map { it to it }) { onChange(form.copy(job = it)) }
        Count(t("quests.reward_job_xp"), form.jobXp, 0..100_000) { onChange(form.copy(jobXp = it)) }
    }
    if (can.boost) {
        Count(t("quests.reward_job_boost"), form.jobBoost, 0..100) { onChange(form.copy(jobBoost = it)) }
        Count(t("quests.reward_job_minutes"), form.jobMinutes, 5..120) { onChange(form.copy(jobMinutes = it)) }
    }
    if (can.claimBlocks) Count(t("quests.reward_claim_blocks"), form.claimBlocks, 0..10_000) { onChange(form.copy(claimBlocks = it)) }
    if (can.skills) {
        val skill = form.skill?.takeIf { it in page.skills } ?: page.skills.first()
        Picker(t("quests.reward_skill"), skill, page.skills.map { it to it }) { onChange(form.copy(skill = it)) }
        Count(t("quests.reward_skill_xp"), form.skillXp, 0..10_000) { onChange(form.copy(skillXp = it)) }
    }
    if (can.spell) {
        Picker(t("quests.reward_spell"), form.spell ?: none, listOf("" to none) + page.spells.map { it to it }) {
            onChange(form.copy(spell = it.ifEmpty { null }))
        }
    }
}

/** The download card and the Mod used preview: nothing is downloaded or moved until the owner says yes. */
@Composable
internal fun RoleplayDialogs(quests: QuestPages, page: QuestsPage) {
    val strings = LocalStrings.current
    val card = page.card
    val preview = page.preview
    when {
        preview != null -> Confirm(
            title = t("quests.swap.preview_title", "feature" to preview.feature, "from" to preview.from, "to" to preview.to),
            body = Community.swapWords(strings, preview, card),
            confirm = t("quests.swap.confirm"),
            danger = true,
            onConfirm = quests::swap,
            onDismiss = quests::forget,
        )
        card?.problem != null -> Confirm(
            title = t("quests.card.title", "name" to card.name),
            body = card.problem!!,
            confirm = t("mobile.common.close"),
            danger = false,
            onConfirm = quests::forget,
            onDismiss = quests::forget,
        )
        card != null -> Confirm(
            title = t("quests.card.title", "name" to card.name),
            body = Community.cardWords(strings, card),
            confirm = t("quests.card.install"),
            danger = false,
            onConfirm = { quests.install(card) },
            onDismiss = quests::forget,
        )
    }
}
