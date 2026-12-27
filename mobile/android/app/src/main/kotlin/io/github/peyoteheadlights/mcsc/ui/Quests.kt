package io.github.peyoteheadlights.mcsc.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Community
import io.github.peyoteheadlights.mcsc.core.EventsPage
import io.github.peyoteheadlights.mcsc.core.GameEvent
import io.github.peyoteheadlights.mcsc.core.Quest
import io.github.peyoteheadlights.mcsc.core.QuestForm
import io.github.peyoteheadlights.mcsc.core.QuestIdea
import io.github.peyoteheadlights.mcsc.core.QuestsPage
import io.github.peyoteheadlights.mcsc.core.SuggestedQuest
import java.time.ZoneId

/** A button waiting for "yes": end a quest or call off an event. */
private data class Ending(val kind: String, val id: Long, val title: String)

/**
 * Roleplay and Quests for the owner and people with "Manage quests": the
 * quests going on (joined in Discord), claims to approve with their
 * screenshot, ideas from /quest suggest, a new quest, then the Community
 * events with who came, the polls, and a new Community event and poll,
 * then the Roleplay features.
 */
@Composable
fun QuestsScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onNew: (String) -> Unit) {
    val quests = vm.pages(serverId).quests
    var ending by remember { mutableStateOf<Ending?>(null) }
    var asking by remember { mutableStateOf<RoleplayAsk?>(null) }
    val compact = compactPhone()
    LaunchedEffect(serverId) { quests.load() }

    ServerFrame(
        vm, serverId,
        title = if (compact) "" else t("page.quests"),
        onBack = onBack,
        refreshing = false,
        onRefresh = quests::load,
        overlay = {
            ending?.let { e ->
                Confirm(
                    title = t("${e.kind}_title", "title" to e.title),
                    body = t("${e.kind}_body"),
                    confirm = t(e.kind),
                    danger = true,
                    onConfirm = {
                        ending = null
                        if (e.kind == "quests.end") quests.end(e.id) else quests.callOff(e.id)
                    },
                    onDismiss = { ending = null },
                )
            }
            asking?.let { ask ->
                when (ask) {
                    is RoleplayAsk.TurnOff -> Confirm(
                        title = t("quests.feature.off_title", "name" to ask.name),
                        body = t("quests.feature.off_body"),
                        confirm = t("quests.feature.turn_off"),
                        danger = true,
                        onConfirm = { asking = null; quests.turnFeature(ask.key, false) },
                        onDismiss = { asking = null },
                    )
                    is RoleplayAsk.MoveMoney -> Confirm(
                        title = t("quests.money.move_title", "name" to ask.name),
                        body = t("quests.money.move_body", "name" to ask.name),
                        confirm = t("quests.money.move"),
                        danger = true,
                        onConfirm = { asking = null; quests.moveMoney(ask.key, ask.name) },
                        onDismiss = { asking = null },
                    )
                    RoleplayAsk.EndSeason -> Confirm(
                        title = t("quests.boards.end_title"),
                        body = t("quests.boards.end_body"),
                        confirm = t("quests.boards.end"),
                        danger = true,
                        onConfirm = { asking = null; quests.endSeason() },
                        onDismiss = { asking = null },
                    )
                }
            }
            quests.page.value?.let { RoleplayDialogs(quests, it) }
        },
    ) {
        if (compact) item { PageTitle(t("page.quests")) }
        quests.problem?.let { item { ProblemNote(it) } }
        quests.note?.let { item { Note(it.text(), color = LocalColors.current.accentInk) } }
        val page = quests.page.value
        val onEnd = { quest: Quest -> ending = Ending("quests.end", quest.id, quest.title) }
        val onUse = { idea: QuestIdea ->
            quests.form = quests.form.copy(title = idea.title, details = idea.details, suggestionId = idea.id)
            if (compact) onNew("quest")
        }
        val onAdd = { s: SuggestedQuest ->
            quests.form = quests.form.copy(
                title = s.title, details = s.details, kind = s.kind, goal = s.goal,
                count = s.count, repeat = s.repeat, suggestionId = null,
            )
            if (compact) onNew("quest")
        }
        val onCallOff = { event: GameEvent -> ending = Ending("game_events.call_off", event.id, event.title) }
        when {
            quests.page.problem != null -> item { ProblemNote(quests.page.problem!!, quests::load) }
            page == null -> item { Note(t("mobile.common.loading")) }
            compact -> {
                // The board's order: what waits for the owner first.
                claimsPart(quests, page)
                questListPart(vm, quests, page, onEnd)
                item { NewButton(t("quests.new")) { onNew("quest") } }
                ideasPart(quests, page, onUse, onAdd)
            }
            else -> {
                item { GuideBox(page) }
                item { Heading(t("quests.part.quests")) }
                questListPart(vm, quests, page, onEnd)
                claimsPart(quests, page)
                ideasPart(quests, page, onUse, onAdd)
                playerGuide(quests, page.playerGuide)
                item { NewQuest(quests, page) }
                if (vm.technical && page.rewards.isNotEmpty()) item { WaitingRewards(vm, page) }
            }
        }
        if (!compact) item { Heading(t("quests.part.events")) }
        quests.events.problem?.let { item { ProblemNote(it, quests::load) } }
        quests.events.value?.let { events ->
            eventsPart(vm, quests, events, page, onCallOff)
            if (compact) {
                item { NewButton(t("game_events.new")) { onNew("event") } }
                pollsPart(vm, quests, events)
                item { NewButton(t("game_events.new_poll")) { onNew("poll") } }
            } else {
                pollsPart(vm, quests, events)
                item { NewEvent(quests, events, page) }
                item { NewPoll(quests) }
            }
        }
        if (compact && page != null) {
            if (vm.technical && page.rewards.isNotEmpty()) item { WaitingRewards(vm, page) }
            playerGuide(quests, page.playerGuide)
        }
        if (page != null) roleplayPart(vm, quests, page, compact, onAsk = { asking = it })
    }
}

/** A big "New ..." button that opens its form as its own page. */
@Composable
private fun NewButton(text: String, onClick: () -> Unit) {
    CbButton(text, onClick, icon = CbIcons.plus, big = true, modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp))
}

/** A heading: the paper look's on upright phones, the older one elsewhere. */
@Composable
internal fun Heading(text: String) {
    if (compactPhone()) SectionHeading(text) else SectionTitle(text)
}

/**
 * New quest, New Community event or New poll ([which] is quest, event or
 * poll) as its own page, opened from the Roleplay and Quests page on
 * upright phones. It goes back once the agent made it.
 */
@Composable
fun NewQuestScreen(vm: AppViewModel, serverId: String, which: String, onBack: () -> Unit) {
    val quests = vm.pages(serverId).quests
    LaunchedEffect(serverId) { if (quests.page.value == null || quests.events.value == null) quests.load() }
    val title = when (which) { "event" -> t("game_events.new"); "poll" -> t("game_events.new_poll"); else -> t("quests.new") }
    ServerFrame(vm, serverId, title = "", onBack = onBack, refreshing = false, onRefresh = quests::load) {
        item { PageTitle(title) }
        quests.problem?.let { item { ProblemNote(it) } }
        val page = quests.page.value
        val events = quests.events.value
        when (which) {
            "quest" -> when {
                quests.page.problem != null -> item { ProblemNote(quests.page.problem!!, quests::load) }
                page == null -> item { Note(t("mobile.common.loading")) }
                else -> item { NewQuest(quests, page, onMade = onBack) }
            }
            else -> when {
                quests.events.problem != null -> item { ProblemNote(quests.events.problem!!, quests::load) }
                events == null -> item { Note(t("mobile.common.loading")) }
                which == "event" -> item { NewEvent(quests, events, page, onMade = onBack) }
                else -> item { NewPoll(quests, onMade = onBack) }
            }
        }
    }
}

/** The quests going on, then the chains they make. */
private fun LazyListScope.questListPart(vm: AppViewModel, quests: QuestPages, page: QuestsPage, onEnd: (Quest) -> Unit) {
    val roles = page.roleNames
    if (!page.bot) item { Note(t("quests.no_bot"), color = LocalColors.current.text3) }
    item { Heading(t("quests.list")) }
    if (page.quests.isEmpty()) item { Card { Item(t("quests.none")) } }
    items(page.quests, key = { "q${it.id}" }) { quest ->
        Card {
            Item("${quest.id}. ${quest.title}", subtitle = Community.questLine(vm.strings, quest, roles, page.money.name))
            if (quest.details.isNotBlank()) Note(quest.details, color = LocalColors.current.text3)
            if (quest.story.isNotBlank()) Note(t("quests.story_told", "story" to quest.story), color = LocalColors.current.text3)
            Community.goalLine(vm.strings, quest)?.let { line ->
                Column(Modifier.padding(horizontal = 16.dp)) {
                    LinearProgressIndicator(progress = { ((quest.total ?: 0).toFloat() / quest.count.coerceAtLeast(1)).coerceAtMost(1f) }, modifier = Modifier.fillMaxWidth())
                    Text(line)
                }
            }
            Note(Community.membersLine(vm.strings, quest), color = LocalColors.current.text3)
            quest.paused?.let { Note(it, color = LocalColors.current.warning) }
            Buttons(listOf(Press(t("quests.end"), { onEnd(quest) }, danger = true)), quests.busy != null)
        }
    }
    if (page.chains.isNotEmpty()) {
        item { Heading(t("quests.chains")) }
        item { Card { Column(Modifier.padding(16.dp)) { page.chains.forEach { Text(Community.chainLine(vm.strings, it)) } } } }
    }
}

/** "Done" claims waiting for an Approve or Refuse. */
private fun LazyListScope.claimsPart(quests: QuestPages, page: QuestsPage) {
    if (page.claims.isNotEmpty()) item { Heading(t("quests.claims")) }
    items(page.claims, key = { "c${it.id}" }) { claim ->
        Card {
            Item(t("quests.claim", "name" to claim.discordName, "title" to claim.title), subtitle = claim.note?.takeIf { it.isNotBlank() })
            quests.screenshot?.takeIf { it.first == claim.id }?.let { (_, bytes) -> Screenshot(bytes) }
            val presses = listOfNotNull(
                Press(t("quests.approve"), { quests.answerClaim(claim.id, true) }),
                Press(t("quests.refuse"), { quests.answerClaim(claim.id, false) }),
                claim.screenshot?.takeIf { quests.screenshot?.first != claim.id }?.let {
                    Press(t("quests.see_screenshot"), { quests.showScreenshot(claim.id) })
                },
            )
            Buttons(presses, quests.busy != null)
        }
    }
}

/** Ideas from players and suggested quests; [onUse] and [onAdd] copy one into the new quest. */
private fun LazyListScope.ideasPart(quests: QuestPages, page: QuestsPage, onUse: (QuestIdea) -> Unit, onAdd: (SuggestedQuest) -> Unit) {
    item {
        Card {
            Item(t("quests.player_ideas"), trailing = {
                Switch(checked = page.playerIdeas, enabled = quests.busy == null, onCheckedChange = quests::letPlayersSuggest)
            })
        }
    }
    if (page.suggestions.isNotEmpty()) item { Heading(t("quests.ideas")) }
    items(page.suggestions, key = { "i${it.id}" }) { idea ->
        Card {
            Item(idea.title, subtitle = t("quests.idea_from", "name" to idea.discordName, "details" to idea.details))
            Buttons(
                listOf(
                    Press(t("quests.make_it"), { onUse(idea) }),
                    Press(t("quests.turn_down"), { quests.turnDown(idea.id) }),
                ),
                quests.busy != null,
            )
        }
    }
    if (page.suggested.isNotEmpty()) {
        item { Heading(t("quests.suggested")) }
        item { if (!compactPhone()) Note(t("quests.suggested_intro"), color = LocalColors.current.text3) }
    }
    items(page.suggested, key = { "s${it.key}" }) { s ->
        Card {
            Item(s.title, subtitle = t("quests.suggested_from", "name" to s.from, "details" to s.details))
            Buttons(
                listOf(
                    Press(t("quests.add"), { onAdd(s) }),
                    Press(t("quests.dismiss"), { quests.dismissSuggested(s.key) }),
                ),
                quests.busy != null,
            )
        }
    }
}

private fun LazyListScope.playerGuide(quests: QuestPages, guide: io.github.peyoteheadlights.mcsc.core.PlayerGuide) {
    item { Heading(t("quests.book.title")) }
    item {
        Card {
            if (!compactPhone()) Note(t("quests.book.intro"), color = LocalColors.current.text3)
            Item(t("quests.book.on"), trailing = {
                Switch(
                    checked = guide.on,
                    enabled = quests.busy == null && (guide.whyNot == null || guide.on),
                    onCheckedChange = quests::giveGuide,
                )
            })
            guide.whyNot?.let { Note(it, color = LocalColors.current.text3) }
        }
    }
    if (!guide.on) return
    items(guide.sections, key = { "g${it.key}" }) { s ->
        var words by rememberSaveable(s.key, s.text) { mutableStateOf(s.text) }
        Card {
            Item(s.title, subtitle = if (s.review) t("quests.book.review") else null)
            OutlinedTextField(
                value = words,
                onValueChange = { words = it.take(1000) },
                label = { Text(t("quests.book.words", "title" to s.title)) },
                modifier = Modifier.fillMaxWidth(),
            )
            Buttons(
                listOfNotNull(
                    Press(t("quests.book.save"), { quests.editGuide(s.key, words) }),
                    if (s.review) Press(t("quests.book.fine"), { quests.editGuide(s.key, null) }) else null,
                    if (s.edited) Press(t("quests.book.reset"), { quests.editGuide(s.key, "") }) else null,
                ),
                quests.busy != null,
            )
        }
    }
}

/** "How quests work on this server", with Learn more for the longer words. */
@Composable
private fun GuideBox(page: QuestsPage) {
    var more by rememberSaveable { mutableStateOf(false) }
    var words = t("quests.guide.${page.guide}")
    if (page.crossplay) words += " " + t("quests.guide.crossplay")
    Card {
        Item(t("quests.guide.title"), subtitle = words)
        if (more) Note(t("quests.guide.more"), color = LocalColors.current.text3)
        else TextButton(onClick = { more = true }, modifier = Modifier.padding(horizontal = 8.dp)) { Text(t("help.learn_more")) }
    }
}

/** Rewards the server hasn't confirmed yet, for Technical mode. */
@Composable
private fun WaitingRewards(vm: AppViewModel, page: QuestsPage) {
    Column {
        Heading(t("quests.rewards_waiting"))
        Card {
            for (reward in page.rewards) Note(Community.waitingLine(vm.strings, reward, page.roleNames, page.money.name))
        }
    }
}

/** A claim's screenshot, made smaller than the phone's screen before it is drawn. */
@Composable
private fun Screenshot(bytes: ByteArray) {
    val image = remember(bytes) {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        var sample = 1
        while (bounds.outWidth / sample > SHOT_WIDTH) sample *= 2
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap()
    }
    if (image == null) {
        Note(t("quests.screenshot_unreadable"), color = LocalColors.current.danger)
    } else {
        Image(image, contentDescription = t("quests.see_screenshot"), modifier = Modifier.fillMaxWidth().padding(16.dp))
    }
}

/** Wide enough for any phone screen; the full picture stays on the PC. */
private const val SHOT_WIDTH = 1080

/** The new quest's form, kept in [QuestPages.form] so an idea's "Make it"
 * can fill it. On upright phones it is its own page, so it has no heading
 * or hints, and [onMade] runs once the agent made the quest. */
@Composable
private fun NewQuest(quests: QuestPages, page: QuestsPage, onMade: () -> Unit = {}) {
    val colors = LocalColors.current
    val compact = compactPhone()
    val form = quests.form
    val onChange = { f: QuestForm -> quests.form = f }
    val kinds = page.kinds.ifEmpty { listOf("playtime") }
    val kind = form.kind.takeIf { it in kinds } ?: kinds.first()
    val roles = page.roleNames.entries.sortedBy { it.value.lowercase() }
    Column {
        if (!compact) SectionTitle(t("quests.new"))
        Card {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Field(t("quests.title"), form.title, 80) { onChange(form.copy(title = it)) }
                Field(t("quests.details"), form.details, 300) { onChange(form.copy(details = it)) }
                Picker(t("quests.kind"), t("quests.kind.$kind"), kinds.map { it to t("quests.kind.$it") }) { onChange(form.copy(kind = it)) }
                val names = when (kind) { "job" -> page.jobs; "skill" -> page.skills; else -> emptyList() }
                // Phones show only the job or skill names, the one part of the hint that is data.
                if (!compact) Text(Community.goalHint(LocalStrings.current, kind, page.kinds, names), color = colors.text3)
                else if (names.isNotEmpty()) Text(t("quests.goal_hint.${kind}_names", "names" to names.joinToString(", ")), color = colors.text3)
                if (Community.needsGoal(kind)) Field(t("quests.goal"), form.goal, 100) { onChange(form.copy(goal = it)) }
                if (Community.needsCount(kind)) Count(t("quests.count"), form.count, 1..100_000) { onChange(form.copy(count = it)) }
                Picker(t("quests.repeat"), t("quests.repeat_pick.${form.repeat}"), Community.REPEATS.map { it to t("quests.repeat_pick.$it") }) {
                    onChange(form.copy(repeat = it))
                }
                val none = "" to t("quests.starts_after_none")
                if (!form.shared) Picker(
                    t("quests.starts_after"),
                    page.quests.firstOrNull { it.id == form.after }?.let { "${it.id}. ${it.title}" } ?: none.second,
                    listOf(none) + page.quests.map { "${it.id}" to "${it.id}. ${it.title}" },
                ) { onChange(form.copy(after = it.toLongOrNull())) }
                if (form.after != null) {
                    Field(t("quests.story"), form.story, 300) { onChange(form.copy(story = it)) }
                    Item(t("quests.choice"), trailing = { Switch(checked = form.choice, onCheckedChange = { onChange(form.copy(choice = it)) }) })
                }
                if (!compact) Text(t("quests.chain_hint"), color = colors.text3)
                if (form.after == null) {
                    Item(t("quests.shared"), trailing = { Switch(checked = form.shared, onCheckedChange = { onChange(form.copy(shared = it)) }) })
                    if (!compact) Text(t("quests.shared_hint"), color = colors.text3)
                }
                Text(t("quests.rewards_title"), color = colors.text)
                if (!compact) Text(t("quests.rewards_hint"), color = colors.text3)
                if (page.bot && roles.isNotEmpty()) {
                    val none = "" to t("quests.reward_none")
                    Picker(
                        t("quests.reward_role"),
                        form.roleId?.let { page.roleNames[it] } ?: none.second,
                        listOf(none) + roles.map { it.key to it.value },
                    ) { onChange(form.copy(roleId = it.ifEmpty { null })) }
                }
                Field(t("quests.reward_item"), form.item, 100) { onChange(form.copy(item = it)) }
                if (form.item.isNotBlank()) Count(t("quests.reward_item_count"), form.itemCount, 1..64) { onChange(form.copy(itemCount = it)) }
                Count(t("quests.reward_xp"), form.xpLevels, 0..30) { onChange(form.copy(xpLevels = it)) }
                Count(t("quests.reward_level_xp"), form.levelXp, 0..500) { onChange(form.copy(levelXp = it)) }
                RoleplayRewardFields(page, form, onChange)
                Field(t("quests.last_day"), form.lastDay, 10) { onChange(form.copy(lastDay = it)) }
                val lastDayOk = Community.lastDayOk(form.lastDay)
                if (!compact || !lastDayOk) Text(t("mobile.quests.last_day_hint"), color = if (lastDayOk) colors.text3 else colors.danger)
                quests.formProblem?.let { Text(it.text(), color = colors.danger) }
                val make: () -> Unit = {
                    // The job and skill pickers have no "none": the first is picked until another is.
                    val sent = form.copy(kind = kind, job = form.job?.takeIf { it in page.jobs } ?: page.jobs.firstOrNull(), skill = form.skill?.takeIf { it in page.skills } ?: page.skills.firstOrNull())
                    quests.make(sent) { onChange(QuestForm()); onMade() }
                }
                val ready = quests.busy == null && form.title.isNotBlank() && lastDayOk
                if (compact) CbButton(t("quests.create"), make, big = true, enabled = ready, modifier = Modifier.fillMaxWidth())
                else Button(onClick = make, enabled = ready) { Text(t("quests.create")) }
            }
        }
    }
}

@Composable
internal fun Field(label: String, value: String, max: Int, enabled: Boolean = true, onChange: (String) -> Unit) {
    OutlinedTextField(
        value = value,
        onValueChange = { onChange(it.take(max)) },
        label = { Text(label) },
        enabled = enabled,
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
    )
}

/** A whole number kept inside [range]; an empty box reads as the lowest (or 0 when the range goes below 0). */
@Composable
internal fun Count(label: String, value: Int, range: IntRange, onChange: (Int) -> Unit) {
    var typed by rememberSaveable(label) { mutableStateOf(value.toString()) }
    LaunchedEffect(value) { if (typed.toIntOrNull() != value) typed = value.toString() }
    OutlinedTextField(
        value = typed,
        onValueChange = { text ->
            typed = text.filterIndexed { i, c -> c.isDigit() || (c == '-' && i == 0 && range.first < 0) }.take(6)
            onChange((typed.toIntOrNull() ?: 0.coerceIn(range)).coerceIn(range))
        },
        label = { Text(label) },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        modifier = Modifier.fillMaxWidth(),
    )
}

private fun LazyListScope.eventsPart(
    vm: AppViewModel,
    quests: QuestPages,
    events: EventsPage,
    page: QuestsPage?,
    onCallOff: (GameEvent) -> Unit,
) {
    val roles = page?.roleNames.orEmpty()
    item { Heading(t("game_events.list")) }
    if (events.events.isEmpty()) item { Card { Item(t("game_events.none")) } }
    items(events.events, key = { "e${it.id}" }) { event ->
        Card {
            Item(event.title, subtitle = Community.eventLine(vm.strings, event, roles))
            if (event.details.isNotBlank()) Note(event.details, color = LocalColors.current.text3)
            Note(Community.answersLine(vm.strings, event), color = LocalColors.current.text3)
            if (Community.canCallOff(event)) {
                Buttons(listOf(Press(t("game_events.call_off"), { onCallOff(event) }, danger = true)), quests.busy != null)
            }
            if (event.state in Community.ATTENDANCE_STATES) WhoCame(vm, quests, event)
        }
    }
}

private fun LazyListScope.pollsPart(vm: AppViewModel, quests: QuestPages, events: EventsPage) {
    item { Heading(t("game_events.polls")) }
    if (events.polls.isEmpty()) item { Card { Item(t("game_events.no_polls")) } }
    items(events.polls, key = { "p${it.id}" }) { poll ->
        Card {
            Item(poll.question, subtitle = Community.pollCounts(poll))
            Note(Community.pollState(vm.strings, poll), color = LocalColors.current.text3)
            if (poll.open) Buttons(listOf(Press(t("game_events.close_poll"), { quests.closePoll(poll.id) })), quests.busy != null)
        }
    }
}

/** A new Community event; like [NewQuest], its own page on upright phones. */
@Composable
private fun NewEvent(quests: QuestPages, events: EventsPage, page: QuestsPage?, onMade: () -> Unit = {}) {
    val colors = LocalColors.current
    val compact = compactPhone()
    var form by remember { mutableStateOf(Community.eventForm(System.currentTimeMillis() / 1000.0, ZoneId.systemDefault())) }
    val kinds = Community.EVENT_KINDS.filter { it in events.kinds.ifEmpty { Community.EVENT_KINDS } }
    val roles = page?.roleNames.orEmpty().entries.sortedBy { it.value.lowercase() }
    Column {
        if (!compact) SectionTitle(t("game_events.new"))
        Card {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Field(t("quests.title"), form.title, 80) { form = form.copy(title = it) }
                Field(t("quests.details"), form.details, 300) { form = form.copy(details = it) }
                Picker(t("game_events.kind"), t("game_events.kind.${form.kind}"), kinds.map { it to t("game_events.kind.$it") }) { form = form.copy(kind = it) }
                if (!compact) Text(Community.eventGoalHint(LocalStrings.current, form.kind, events.kinds), color = colors.text3)
                if (form.kind == "advancement") Field(t("game_events.goal"), form.goal, 100) { form = form.copy(goal = it) }
                Field(t("game_events.starts"), form.starts, 16) { form = form.copy(starts = it) }
                Field(t("game_events.ends"), form.ends, 16) { form = form.copy(ends = it) }
                if (!compact) Text(t("mobile.quests.when_hint"), color = colors.text3)
                Tick(t("game_events.start_server"), checked = form.startServer) { form = form.copy(startServer = it) }
                Text(t("quests.rewards_title"), color = colors.text)
                if (!compact) Text(t("game_events.rewards_hint"), color = colors.text3)
                if (page?.bot == true && roles.isNotEmpty()) {
                    val none = "" to t("quests.reward_none")
                    Picker(t("quests.reward_role"), form.roleId?.let { page.roleNames[it] } ?: none.second, listOf(none) + roles.map { it.key to it.value }) {
                        form = form.copy(roleId = it.ifEmpty { null })
                    }
                }
                Field(t("quests.reward_item"), form.item, 100) { form = form.copy(item = it) }
                if (form.item.isNotBlank()) Count(t("quests.reward_item_count"), form.itemCount, 1..64) { form = form.copy(itemCount = it) }
                Count(t("quests.reward_xp"), form.xpLevels, 0..30) { form = form.copy(xpLevels = it) }
                Count(t("quests.reward_level_xp"), form.levelXp, 0..500) { form = form.copy(levelXp = it) }
                quests.eventProblem?.takeIf { it.first == "event" }?.let { Text(it.second.text(), color = colors.danger) }
                val make: () -> Unit = { quests.makeEvent(form) { form = Community.eventForm(System.currentTimeMillis() / 1000.0, ZoneId.systemDefault()); onMade() } }
                val ready = quests.busy == null && form.title.isNotBlank()
                if (compact) CbButton(t("game_events.create"), make, big = true, enabled = ready, modifier = Modifier.fillMaxWidth())
                else Button(onClick = make, enabled = ready) { Text(t("game_events.create")) }
            }
        }
    }
}

@Composable
private fun NewPoll(quests: QuestPages, onMade: () -> Unit = {}) {
    val colors = LocalColors.current
    val compact = compactPhone()
    var form by remember { mutableStateOf(Community.pollForm(System.currentTimeMillis() / 1000.0, ZoneId.systemDefault())) }
    Column {
        if (!compact) SectionTitle(t("game_events.new_poll"))
        Card {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Field(t("game_events.question"), form.question, 150) { form = form.copy(question = it) }
                form.answers.forEachIndexed { i, answer ->
                    Field(t("game_events.answer", "n" to i + 1), answer, 55) { typed ->
                        form = form.copy(answers = form.answers.toMutableList().also { it[i] = typed })
                    }
                }
                if (!compact) Text(t("game_events.answers_hint"), color = colors.text3)
                Field(t("game_events.closes"), form.closes, 16) { form = form.copy(closes = it) }
                if (!compact) Text(t("mobile.quests.when_hint"), color = colors.text3)
                quests.eventProblem?.takeIf { it.first == "poll" }?.let { Text(it.second.text(), color = colors.danger) }
                val make: () -> Unit = { quests.makePoll(form) { form = Community.pollForm(System.currentTimeMillis() / 1000.0, ZoneId.systemDefault()); onMade() } }
                val ready = quests.busy == null && form.question.isNotBlank() && form.answers.count { it.isNotBlank() } >= 2
                if (compact) CbButton(t("game_events.create_poll"), make, big = true, enabled = ready, modifier = Modifier.fillMaxWidth())
                else Button(onClick = make, enabled = ready) { Text(t("game_events.create_poll")) }
            }
        }
    }
}

/** Who came: ticks, changeable for 7 days after the end; Approve for a list to OK. */
@Composable
private fun WhoCame(vm: AppViewModel, quests: QuestPages, event: GameEvent) {
    val hint = if (event.state == "approving") "game_events.approve_hint" else "game_events.fix_hint"
    if (event.attendance.isEmpty()) Note(t("game_events.nobody"), color = LocalColors.current.text3)
    else if (!compactPhone()) Note(t(hint), color = LocalColors.current.text3)
    for (person in event.attendance) {
        Tick(
            Community.personLine(vm.strings, person),
            checked = person.attended,
            enabled = event.fixable && quests.busy == null,
        ) { quests.fix(event.id, person.discordId, it) }
    }
    if (event.state == "approving") {
        Buttons(listOf(Press(t("game_events.approve"), { quests.approve(event.id) })), quests.busy != null)
    }
}

/** The card's buttons, all waiting while one of them works. */
@Composable
internal fun Buttons(presses: List<Press>, busy: Boolean) = Presses(presses.map { it.copy(enabled = it.enabled && !busy) })
