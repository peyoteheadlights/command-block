package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.AgentClient
import io.github.peyoteheadlights.mcsc.core.AgentException
import io.github.peyoteheadlights.mcsc.core.OtherPcs
import io.github.peyoteheadlights.mcsc.core.Pairing
import io.github.peyoteheadlights.mcsc.core.ServerListing
import io.github.peyoteheadlights.mcsc.core.ServerRow
import io.github.peyoteheadlights.mcsc.core.Strings
import io.github.peyoteheadlights.mcsc.core.YourPc
import io.github.peyoteheadlights.mcsc.core.YourPcs
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/** One of the owner's other PCs on All servers: its servers, or why they aren't there. */
data class PcServers(val pc: YourPc, val rows: List<ServerRow>? = null, val problem: Message? = null)

/**
 * The owner's other PCs (Your PCs) on All servers, like the desktop app:
 * the paired agent lists them, then each one is asked for its servers with
 * this same sign-in, pinned to the fingerprint the paired agent gave.
 */
class ElsewherePages(
    private val scope: CoroutineScope,
    private val client: () -> AgentClient?,
    private val clientFor: (Pairing) -> AgentClient,
) {
    var pcs: YourPcs by mutableStateOf(YourPcs())
        private set
    var others: List<PcServers> by mutableStateOf(emptyList())
        private set
    var said: Message? by mutableStateOf(null)
        private set
    private var askedAt = 0L

    /** Asks again only every [EVERY_MS] unless [now] is set. */
    fun load(now: Boolean = false) {
        val c = client() ?: return
        val at = System.currentTimeMillis()
        if (!now && at - askedAt < EVERY_MS) return
        askedAt = at
        scope.launch {
            // A PC list that can't be read (an older agent, a moderator) shows no other PCs.
            val list = try { c.yourPcs() } catch (e: AgentException) { return@launch }
            pcs = list
            val reachable = OtherPcs.reachable(list)
            others = reachable.map { pc -> others.firstOrNull { it.pc.id == pc.id }?.copy(pc = pc) ?: PcServers(pc) }
            for (pc in reachable) {
                launch {
                    val found = try {
                        PcServers(pc, rows = clientFor(OtherPcs.pairing(pc)).servers().servers)
                    } catch (e: AgentException) {
                        PcServers(pc, problem = Message.of(e))
                    }
                    others = others.map { if (it.pc.id == pc.id) found else it }
                }
            }
        }
    }

    fun act(pc: YourPc, row: ServerRow, action: String) {
        said = null
        scope.launch {
            try {
                clientFor(OtherPcs.pairing(pc)).serverAction(row.id, action)
            } catch (e: AgentException) {
                said = Message.of(e)
            }
            load(now = true)
        }
    }

    fun hereName(strings: Strings): String = OtherPcs.hereName(strings, pcs)

    companion object {
        const val EVERY_MS = 30_000L
    }
}

/** Each other PC's servers under its name; only Start, Stop or Force stop from here. */
fun LazyListScope.elsewhereSection(vm: AppViewModel, search: String) {
    val pages = vm.elsewhere
    pages.said?.let { said -> item { ProblemNote(said) } }
    for (other in pages.others) {
        item(key = "pc:${other.pc.id}") { SectionTitle(other.pc.name) }
        val rows = other.rows?.filter { ServerListing.matches(it, search) && (vm.technical || !it.test) }
        when {
            other.problem != null -> item { ProblemNote(other.problem) }
            other.rows == null -> item { Note(t("desktop.pcs.loading")) }
            other.rows.isEmpty() -> item { Note(t("servers.none")) }
            else -> items(rows.orEmpty(), key = { "pc:${other.pc.id}:${it.id}" }) { row ->
                val (action, can) = OtherPcs.mainAction(row)
                Card {
                    Item(title = row.name, subtitle = row.minecraftVersion, leading = { ServerDot(row.color) })
                    Row(Modifier.fillMaxWidth().padding(start = 42.dp, end = 16.dp, bottom = 4.dp)) { StatusMark(row.label) }
                    Presses(listOf(Press(t("action.$action"), { pages.act(other.pc, row, action) }, danger = action == "force_stop", enabled = can)))
                }
            }
        }
    }
}
