package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Content
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.ServerForm
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.QuickAction
import io.github.peyoteheadlights.mcsc.core.States
import io.github.peyoteheadlights.mcsc.core.Store
import kotlinx.coroutines.delay

/** Seconds the phone waits after Restart is confirmed, so it can still be cancelled. */
internal const val RESTART_COUNTDOWN = 5

/** One server, in its own color: what it's doing, who's playing, Start,
 * Stop and Restart (the last two ask first), its other screens, and the
 * Overview's cards. */
@Composable
fun ServerScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onOpen: (String) -> Unit, onHelp: () -> Unit) {
    val row = vm.servers.list.firstOrNull { it.id == serverId }
    val ui = vm.server[serverId] ?: ServerUi()
    val status = ui.status
    val pages = vm.pages(serverId)
    // Not current after a failed read: Unknown, with when it was last read.
    val state = if (ui.problem != null) States.UNKNOWN else status?.state ?: row?.state
    // The agent's label and buttons; after a failed read, Unknown and none.
    val label = if (ui.problem != null) "unknown" else status?.label ?: row?.label
    val can = if (ui.problem != null) emptyList<String>() else status?.can ?: row?.can.orEmpty()
    val now = rememberNow()
    var asking by rememberSaveable { mutableStateOf<String?>(null) }
    // Seconds left before a confirmed restart goes; null when none is counting.
    var restartIn by rememberSaveable { mutableStateOf<Int?>(null) }
    LaunchedEffect(restartIn) {
        val left = restartIn ?: return@LaunchedEffect
        if (left == 0) {
            restartIn = null
            vm.act(serverId, "restart")
        } else {
            delay(1000)
            restartIn = left - 1
        }
    }
    val canEdit = vm.canDo(Permissions.SETTINGS_SERVER)
    val compact = compactPhone()
    LaunchedEffect(serverId) { pages.loadCards() }
    // An upright phone's Overview also shows backups, schedules, numbers and what happened.
    LaunchedEffect(serverId, compact, vm.technical) { if (compact) loadOverview(vm, pages) }
    // Read again while the jar checks hold a start, to see when it goes on.
    LaunchedEffect(serverId, status?.checkingJars) {
        while (status?.checkingJars == true) {
            delay(2000)
            vm.refreshServer(serverId)
        }
    }

    // The status mark, for how long, notes on a held restart or start, and the buttons.
    val statusBody: @Composable () -> Unit = {
        val colors = LocalColors.current
        // The status mark (a dot and its word), then for how long.
        Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 4.dp)) {
            StatusMark(label)
            Display.uptime(vm.strings, state, status?.uptime)?.let {
                Text(it, color = colors.text2, style = MaterialTheme.typography.bodyMedium)
            }
        }
        if (state == States.RESTART_PENDING) Note(t("mobile.server.restart_pending"))
        // Changes that wait for a restart, and "Restart when nobody's on".
        Display.restartWaiting(vm.strings, status, vm.canControl())?.let { (words, action) ->
            Note(words)
            action?.let { Actions(listOf(it), busy = ui.busyAction, onAction = { a -> vm.act(serverId, a.action) }) }
        }
        if (status?.checkingJars == true) {
            Note(t("head.checking_jars"), color = colors.warning)
            // Only the owner can skip (agent/api/routes/server.py).
            if (vm.me?.isOwner == true) Presses(listOf(Press(t("action.skip_check"), { vm.skipCheck(serverId) })))
        }
        listOfNotNull(status?.serverTypeName ?: row?.typeName, status?.minecraftVersion ?: row?.minecraftVersion)
            .joinToString(" ").takeIf { it.isNotBlank() }
            ?.let { Note(it, color = colors.text2) }
        Actions(
            Display.actions(can, vm.canControl()),
            busy = ui.busyAction,
            onAction = { action -> if (action.confirm) asking = action.action else vm.act(serverId, action.action) },
        )
        if (vm.me != null && !vm.canControl()) Note(t("mobile.server.not_allowed"), color = colors.text3)
    }
    // What a button did, and why a read failed.
    val notes: LazyListScope.() -> Unit = {
        ui.done?.let { done ->
            item {
                Note(
                    done.text(),
                    color = LocalColors.current.success,
                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                )
            }
        }
        ui.refused?.let { refused -> item { ProblemNote(refused) } }
        ui.problem?.let { problem -> item { ProblemNote(problem, onRetry = { vm.refreshServer(serverId) }) } }
    }

    ServerFrame(
        vm, serverId,
        // An upright phone shows the name big on the page instead.
        title = if (compact) "" else serverName(vm, serverId),
        onBack = onBack,
        refreshing = false,
        onRefresh = {
            vm.refreshServer(serverId)
            pages.loadCards()
            if (compact) loadOverview(vm, pages)
        },
        actions = { if (compact) OverviewBarActions(vm, onOpen, onHelp) },
        overlay = {
            asking?.let { action ->
                Confirm(
                    title = t("confirm.${action}_title"),
                    body = t("confirm.${action}_body"),
                    confirm = t("action.$action"),
                    danger = action == "stop" || action == "force_stop",
                    onConfirm = {
                        asking = null
                        // Restart counts down first, so it can still be cancelled.
                        if (action == "restart") {
                            restartIn = RESTART_COUNTDOWN
                        } else {
                            vm.act(serverId, action)
                        }
                    },
                    onDismiss = { asking = null },
                )
            }
            restartIn?.let { left ->
                Confirm(
                    title = t("confirm.restart_countdown", "seconds" to left.toString()),
                    body = t("confirm.restart_countdown_body"),
                    confirm = t("confirm.restart_now"),
                    danger = false,
                    onConfirm = { restartIn = 0 },
                    onDismiss = { restartIn = null },
                )
            }
        },
    ) {
        if (compact) {
            phoneOverview(vm, row, status, state, pages, onOpen, notes) {
                Column {
                    PageTitle(serverName(vm, serverId))
                    statusBody()
                }
            }
            return@ServerFrame
        }
        item {
            Card(Modifier.padding(top = 8.dp)) { statusBody() }
        }
        notes()
        item { SectionTitle(t("mobile.server.players_now")) }
        item { Players(vm, state, status) }
        if (status != null) {
            items(if (ui.problem == null && state == States.ONLINE) status.players else emptyList(), key = { it.username }) { player ->
                Card {
                    Item(
                        player.username,
                        leading = { Face() },
                        subtitle = player.sessionSeconds?.takeIf { player.sessionStarted != null }?.let {
                            t("mobile.server.player_since", "duration" to Display.duration(vm.strings, it))
                        },
                    )
                }
            }
        }
        ui.checkedAt?.let { at ->
            item { Note(t("mobile.servers.checked", "when" to Display.ago(vm.strings, at, now))) }
        }
        item {
            Card(Modifier.padding(top = 12.dp)) {
                val readsConsole = vm.me?.readsConsole != false
                for ((page, key) in PAGES) {
                    if (readsConsole || page !in CONSOLE_PAGES) Item(t(key), onClick = { onOpen(page) })
                }
                // Mods, Plugins or Packs by server type; vanilla's Mods only makes a modpack.
                Content.kind(row)?.takeIf { Content.shown(row) }?.let { kind -> Item(t(kind.titleKey), onClick = { onOpen("content") }) }
                Item(t("page.game_settings"), onClick = { onOpen("game") })
                if (vm.canDo(Permissions.SERVER_DIAGNOSE)) Item(t("action.diagnose"), onClick = { onOpen("diagnose") })
                if (vm.canDo(Permissions.QUESTS_MANAGE)) Item(t("page.quests"), onClick = { onOpen("quests") })
                if (ServerForm.visible(vm.me)) Item(t("page.server_settings"), onClick = { onOpen("settings") })
                // Only the owner, in Technical, on a community server (agent/store.py).
                if (Store.shown(row, vm.me, vm.technical)) Item(t("desktop.page.store"), onClick = { onOpen("store") })
            }
        }
        joinCard(vm, pages)
        suggestionsCard(vm, pages, canEdit)
        checklistCard(vm, pages, canEdit)
    }
}

/** The Overview's extra reads on an upright phone: only what this person may see. */
private fun loadOverview(vm: AppViewModel, pages: ServerPages) {
    pages.world.loadBackups()
    pages.world.loadSchedules()
    pages.world.loadNumbers()
    if (vm.me?.readsConsole != false) {
        pages.loadEvents()
        if (vm.technical) pages.loadConsole()
    }
}

/** The server's own screens, and their titles. */
/** What "See the Console and Activity" lets a moderator open. */
private val CONSOLE_PAGES = setOf("console", "chat", "events", "crashes")

private val PAGES = listOf(
    "console" to "page.console",
    "chat" to "page.chat",
    "players" to "page.players",
    "performance" to "page.performance",
    "backups" to "page.backups",
    "world" to "page.world",
    "schedules" to "page.schedules",
    "events" to "page.events",
    "crashes" to "page.crashes",
)

@Composable
private fun Players(vm: AppViewModel, state: String?, status: io.github.peyoteheadlights.mcsc.core.ServerStatus?) {
    val text = when {
        state != States.ONLINE -> null
        status?.playersOnline == null -> t("overview.players_unknown")
        status.playersOnline == 0 -> t("mobile.server.nobody")
        else -> vm.strings.tn("head.players", status.playersOnline ?: 0)
    }
    if (text != null) Note(text)
}

@Composable
private fun Actions(actions: List<QuickAction>, busy: String?, onAction: (QuickAction) -> Unit) {
    if (actions.isEmpty()) return
    val colors = LocalColors.current
    Row(
        Modifier.fillMaxWidth().padding(16.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        for (action in actions) {
            val label = t(action.labelKey)
            val modifier = Modifier.weight(1f).height(48.dp)
            if (action.danger) {
                OutlinedButton(
                    onClick = { onAction(action) },
                    enabled = busy == null,
                    modifier = modifier,
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.danger),
                ) { Text(label, style = MaterialTheme.typography.labelLarge) }
            } else {
                Button(onClick = { onAction(action) }, enabled = busy == null, modifier = modifier) {
                    Text(label, style = MaterialTheme.typography.labelLarge)
                }
            }
        }
    }
}
