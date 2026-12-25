package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.peyoteheadlights.mcsc.core.AgentClient
import io.github.peyoteheadlights.mcsc.core.AgentException
import io.github.peyoteheadlights.mcsc.core.Community
import io.github.peyoteheadlights.mcsc.core.DownloadCard
import io.github.peyoteheadlights.mcsc.core.EventForm
import io.github.peyoteheadlights.mcsc.core.EventsPage
import io.github.peyoteheadlights.mcsc.core.PollForm
import io.github.peyoteheadlights.mcsc.core.QuestForm
import io.github.peyoteheadlights.mcsc.core.QuestsPage
import io.github.peyoteheadlights.mcsc.core.Race
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.time.ZoneId

/**
 * One server's Roleplay and Quests: the quests and their board, "done"
 * claims to approve, ideas from /quest suggest, a new quest, the events
 * with their attendance, the polls, and the Roleplay features with their
 * Money, Boss events and Races. The agent checks every value and the
 * "Manage quests" (and for turning features on or off, "Manage mods") permission again.
 */
class QuestPages(
    val serverId: String,
    private val scope: CoroutineScope,
    private val client: () -> AgentClient?,
    private val noted: (AgentException) -> Unit,
) {
    var page: Read<QuestsPage> by mutableStateOf(Read())
        private set
    var events: Read<EventsPage> by mutableStateOf(Read())
        private set

    /** The new quest's form, kept here so an idea's Make it can fill it from the page. */
    var form: QuestForm by mutableStateOf(QuestForm())

    /** "end:3", "claim:4", "make" while that button works. */
    var busy: String? by mutableStateOf(null)
        private set
    var problem: Message? by mutableStateOf(null)
        private set

    /** What a Save, Move or Summon did, shown until the next button. */
    var note: Message? by mutableStateOf(null)
        private set

    /** The feature key and mod of the Mod used preview that's open. */
    private var swapping: Pair<String, String?>? = null

    /** What the agent said was wrong with the new quest, kept by the form. */
    var formProblem: Message? by mutableStateOf(null)
        private set

    /** The one claim screenshot shown (claim id and the picture's bytes);
     * showing another lets this one go, so a long session keeps one picture. */
    var screenshot: Pair<Long, ByteArray>? by mutableStateOf(null)
        private set

    fun load() {
        val c = client() ?: return
        page = page.copy(loading = true)
        events = events.copy(loading = true)
        scope.launch {
            page = try { Read(c.quests(serverId)) } catch (e: AgentException) {
                noted(e)
                page.copy(problem = Message.of(e), loading = false)
            }
            events = try { Read(c.questEvents(serverId)) } catch (e: AgentException) {
                noted(e)
                events.copy(problem = Message.of(e), loading = false)
            }
        }
    }

    /** [done] runs once the agent made it, to empty the form. */
    fun make(form: QuestForm, done: () -> Unit) = quests("make") { c ->
        formProblem = null
        try {
            c.makeQuest(serverId, Community.questBody(form, page.value ?: QuestsPage())).also { done() }
        } catch (e: AgentException.Failed) {
            formProblem = Message.of(e)
            null
        }
    }

    fun end(questId: Long) = quests("end:$questId") { it.endQuest(serverId, questId) }

    fun answerClaim(claimId: Long, approve: Boolean) = quests("claim:$claimId") { it.answerClaim(serverId, claimId, approve) }

    fun turnDown(ideaId: Long) = quests("idea:$ideaId") { it.turnDownIdea(serverId, ideaId) }

    fun dismissSuggested(key: String) = quests("suggested:$key") { it.dismissSuggested(serverId, key) }

    fun giveGuide(on: Boolean) = quests("guide") { it.giveGuide(serverId, on) }

    /** [text] null marks the section looked at; "" goes back to Command Block's words. */
    fun editGuide(key: String, text: String?) = quests("guide:$key") { it.editGuide(serverId, key, text) }

    fun letPlayersSuggest(on: Boolean) = quests("ideas") { it.letPlayersSuggest(serverId, on) }

    /** Turning on may bring back a download card instead; [mod] picks one of the feature's options. */
    fun turnFeature(key: String, on: Boolean, mod: String? = null) =
        quests("feature:$key") { it.turnFeature(serverId, key, on, mod) }

    fun applySet(key: String) = quests("set:$key") { it.applySet(serverId, key) }

    /** Install on the download card: a whole starter set's, or one feature's. */
    fun install(card: DownloadCard) {
        closeDialog()
        quests("install") { c -> card.set?.let { c.installSet(serverId, it, card.id) } ?: c.installFeature(serverId, card.feature, card.id) }
    }

    /** Asks for the Mod used preview; nothing moves until [swap]. */
    fun previewSwap(key: String, mod: String?) = quests("swap:$key") { c ->
        c.swapFeature(serverId, key, mod, null, confirm = false).also { swapping = key to mod }
    }

    fun swap() {
        val (key, mod) = swapping ?: return
        val card = page.value?.card?.id
        closeDialog()
        quests("swap:$key") { c ->
            c.swapFeature(serverId, key, mod, card, confirm = true).also { done ->
                swapping = null
                done.swapped?.let {
                    note = Message(
                        "quests.swap.done",
                        mapOf("to" to it.to, "moved" to it.moved.toString(), "again" to it.again.toString()),
                    )
                }
            }
        }
    }

    /** Cancel on the download card or the Mod used preview: nothing was downloaded or moved. */
    fun forget() {
        swapping = null
        closeDialog()
    }

    /** Closes the card or preview, so a problem from the agent shows on the page behind it. */
    private fun closeDialog() {
        page = page.copy(value = page.value?.copy(card = null, preview = null, skipped = null))
    }

    fun saveMoney(name: String, dailyCap: Int, shop: Boolean) = quests("money") { c ->
        c.saveMoney(serverId, name, dailyCap, shop).also { note = Message("quests.money.saved") }
    }

    /** Only after the owner confirmed: the coins leave the scoreboard. */
    fun moveMoney(source: String, name: String) = quests("money:move") { c ->
        c.moveMoney(serverId, source).also {
            note = Message("quests.money.moved", mapOf("count" to (it.moved?.moved ?: 0).toString(), "name" to name))
        }
    }

    fun saveBoards(names: Boolean, sidebar: String, seasons: String) = quests("boards") { c ->
        c.saveBoards(serverId, names, sidebar, seasons).also { note = Message("quests.boards.saved") }
    }

    /** Only after the owner confirmed: place 1 on each board gets its title, then the boards restart. */
    fun endSeason() = quests("boards:end") { c ->
        c.endSeason(serverId).also { note = Message("quests.boards.ended") }
    }

    fun summonBoss(boss: String, player: String) = quests("boss") { it.summonBoss(serverId, boss, player) }

    fun saveRaces(races: List<Race>, nameTagOnly: Boolean) = quests("races") { c ->
        c.saveRaces(serverId, Community.racesBody(races, nameTagOnly)).also { note = Message("quests.races.saved") }
    }

    fun resetRace(uuid: String) = quests("race:$uuid") { it.resetRace(serverId, uuid) }

    fun showScreenshot(claimId: Long) = work("shot:$claimId") { c ->
        val shot = c.claimScreenshot(serverId, claimId)
        val bytes = runCatching { java.util.Base64.getDecoder().decode(shot.image) }.getOrNull()
        if (bytes == null) problem = Message("quests.screenshot_unreadable") else screenshot = claimId to bytes
    }

    /** A new Community event or poll; [done] empties its form. A time that can't be read says so here. */
    fun makeEvent(form: EventForm, done: () -> Unit) = made("event", Community.eventBody(form, ZoneId.systemDefault()), done) { c, body ->
        c.makeEvent(serverId, body)
    }

    fun makePoll(form: PollForm, done: () -> Unit) = made("poll", Community.pollBody(form, ZoneId.systemDefault()), done) { c, body ->
        c.makePoll(serverId, body)
    }

    /** What the agent said was wrong with the new Community event or poll ("event" or "poll"). */
    var eventProblem: Pair<String, Message>? by mutableStateOf(null)
        private set

    private fun made(which: String, body: JsonObject?, done: () -> Unit, call: suspend (AgentClient, JsonObject) -> EventsPage) {
        if (body == null) {
            eventProblem = which to Message("mobile.quests.when_hint")
            return
        }
        work("make:$which") { c ->
            eventProblem = null
            try {
                events = Read(call(c, body))
                done()
            } catch (e: AgentException.Failed) {
                eventProblem = which to Message.of(e)
            }
        }
    }

    fun callOff(eventId: Long) = events("event:$eventId") { it.callOffEvent(serverId, eventId) }

    fun approve(eventId: Long) = events("event:$eventId") { it.approveAttendance(serverId, eventId) }

    fun fix(eventId: Long, discordId: String, attended: Boolean) =
        events("fix:$eventId:$discordId") { it.fixAttendance(serverId, eventId, discordId, attended) }

    fun closePoll(pollId: Long) = events("poll:$pollId") { it.closePoll(serverId, pollId) }

    private fun quests(name: String, call: suspend (AgentClient) -> QuestsPage?) = work(name) { c ->
        call(c)?.let { page = Read(it) }
    }

    private fun events(name: String, call: suspend (AgentClient) -> EventsPage) = work(name) { c ->
        events = Read(call(c))
    }

    /** One button at a time; what went wrong stays in [problem]. */
    private fun work(name: String, call: suspend (AgentClient) -> Unit) {
        val c = client() ?: return
        if (busy != null) return
        busy = name
        problem = null
        note = null
        scope.launch {
            try {
                call(c)
            } catch (e: AgentException) {
                noted(e)
                problem = Message.of(e)
            } finally {
                busy = null
            }
        }
    }
}
