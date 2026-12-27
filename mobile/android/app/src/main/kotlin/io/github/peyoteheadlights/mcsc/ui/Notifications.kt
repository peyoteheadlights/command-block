package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.AppAlert
import io.github.peyoteheadlights.mcsc.core.Display

/**
 * The alerts the PC sent since this phone signed in, newest first: the
 * same ones as Discord, email and the lock screen, kept whether or not
 * any of those is on. New ones are marked until the tab is next opened.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NotificationsScreen(vm: AppViewModel, onOpenServer: (String, String?) -> Unit) {
    val colors = LocalColors.current
    val now = rememberNow()
    // What was new when the tab opened stays marked while it is open.
    val newAbove = remember { vm.alerts.readUpTo }
    LaunchedEffect(Unit) {
        vm.catchUpAlerts()
        vm.markAllRead()
    }
    val list = vm.alerts.newestFirst
    val names = vm.servers.list.associate { it.id to it.name }
    fun open(alert: AppAlert) = alert.serverId?.let { onOpenServer(it, alert.page) }
    if (compactPhone()) {
        PaperPage { padding ->
            PullToRefreshBox(
                isRefreshing = false,
                onRefresh = { vm.catchUpAlerts() },
                modifier = Modifier.padding(padding).fillMaxSize(),
            ) {
                LazyColumn(contentPadding = ScreenPadding, verticalArrangement = Gap, modifier = Modifier.fillMaxSize()) {
                    item { PageTitle(t("mobile.tab.notifications")) }
                    if (vm.alerts.unread > 0) item {
                        TextButton(onClick = { vm.markAllRead() }, modifier = Modifier.padding(horizontal = 8.dp)) {
                            Text(t("mobile.alerts.mark_read"), color = colors.accentInk, style = LocalType.current.button)
                        }
                    }
                    if (list.isEmpty()) item { Note(t("mobile.notifications.empty")) }
                    else item {
                        ListGroup(rows = list.map { alert ->
                            @Composable {
                                PhoneAlertRow(vm, alert, isNew = alert.id > newAbove, server = alert.serverId?.let { names[it] ?: it }, now = now) { open(alert) }
                                StartRequestButtons(vm, alert, now)
                            }
                        })
                    }
                }
            }
        }
        return
    }
    Scaffold(
        containerColor = colors.sheet,
        topBar = {
            Bar(t("mobile.tab.notifications"), actions = {
                if (vm.alerts.unread > 0) {
                    TextButton(onClick = { vm.markAllRead() }) { Text(t("mobile.alerts.mark_read")) }
                }
            })
        },
    ) { padding ->
        PullToRefreshBox(
            isRefreshing = false,
            onRefresh = { vm.catchUpAlerts() },
            modifier = Modifier.padding(padding).fillMaxSize(),
        ) {
            LazyColumn(contentPadding = ScreenPadding, verticalArrangement = Gap, modifier = Modifier.fillMaxSize()) {
                if (list.isEmpty()) item { Note(t("mobile.notifications.empty")) }
                items(list, key = { it.id }) { alert ->
                    AlertRow(alert, isNew = alert.id > newAbove, server = alert.serverId?.let { names[it] ?: it }, now = now) { open(alert) }
                    StartRequestButtons(vm, alert, now)
                }
            }
        }
    }
}

/** An alert on an upright phone: a picture for its kind in its color, the
 * desktop's sentence for it (bold while new), and which server and when. */
@Composable
private fun PhoneAlertRow(vm: AppViewModel, alert: AppAlert, isNew: Boolean, server: String?, now: Double, onClick: () -> Unit) {
    val colors = LocalColors.current
    val strings = LocalStrings.current
    val kind = Display.alertKind(alert.event, alert.level)
    val (icon, color) = when (kind) {
        Display.AlertKind.CRASH -> CbIcons.fire to colors.danger
        Display.AlertKind.PLAYERS -> CbIcons.players to colors.accentInk
        Display.AlertKind.BACKUP -> CbIcons.backup to colors.tone(Display.eventTone(alert.level))
        Display.AlertKind.MODS -> CbIcons.mods to colors.tone(Display.eventTone(alert.level))
        Display.AlertKind.LOCK -> CbIcons.shield to colors.danger
        Display.AlertKind.WARN -> CbIcons.warn to colors.tone(Display.eventTone(alert.level))
        Display.AlertKind.NEWS -> CbIcons.bell to colors.accentInk
    }
    ListRow(
        Display.alertSentence(strings, vm.shared.feed, alert),
        subtitle = (server ?: t("mobile.alerts.pc")) + " · " + Display.ago(strings, alert.ts, now),
        onClick = if (alert.serverId != null) onClick else null,
        leading = { Icon(icon, contentDescription = null, tint = color) },
        trailing = if (isNew) {
            {
                val new = t("mobile.alerts.new")
                Box(Modifier.size(8.dp).background(colors.accent, CircleShape).semantics { contentDescription = new })
            }
        } else null,
        bold = isNew,
    )
}

@Composable
private fun AlertRow(alert: AppAlert, isNew: Boolean, server: String?, now: Double, onClick: () -> Unit) {
    val colors = LocalColors.current
    val strings = LocalStrings.current
    val subtitle = listOfNotNull(
        alert.body.takeIf { it.isNotBlank() },
        (server ?: t("mobile.alerts.pc")) + " · " + Display.ago(strings, alert.ts, now),
    ).joinToString("\n")
    Card {
        Item(
            title = alert.title,
            subtitle = subtitle,
            onClick = if (alert.serverId != null) onClick else null,
            leading = {
                Box(Modifier.size(10.dp).background(if (isNew) colors.accent else colors.sheet, CircleShape))
            },
        )
    }
}

/** Start / Say no under a start request from Discord, while it can still
 * be open, for someone who may start that server; then what it did. */
@Composable
private fun StartRequestButtons(vm: AppViewModel, alert: AppAlert, now: Double) {
    vm.startAnswers[alert.id]?.let {
        SaidNote(it)
        return
    }
    if (!vm.answersStartRequest(alert, now)) return
    val waiting = vm.answering != null
    Presses(
        listOf(
            Press(t("desktop.start_request.start"), { vm.answerStartRequest(alert, true) }, enabled = !waiting),
            Press(t("desktop.start_request.no"), { vm.answerStartRequest(alert, false) }, enabled = !waiting),
        ),
    )
}
