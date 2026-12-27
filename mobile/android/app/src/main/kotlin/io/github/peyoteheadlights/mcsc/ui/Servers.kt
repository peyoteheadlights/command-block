package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.AddServer
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.Rented
import io.github.peyoteheadlights.mcsc.core.ServerColors
import io.github.peyoteheadlights.mcsc.core.ServerListing
import io.github.peyoteheadlights.mcsc.core.ServerRow
import io.github.peyoteheadlights.mcsc.core.States

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ServersScreen(
    vm: AppViewModel,
    onOpen: (String) -> Unit,
    onAdd: () -> Unit,
    onRented: (String) -> Unit = {},
    onConnectRented: () -> Unit = {},
) {
    val ui = vm.servers
    val colors = LocalColors.current
    val now = rememberNow()
    var search by rememberSaveable { mutableStateOf("") }
    var stopping by remember { mutableStateOf<List<String>?>(null) }
    var grouping by remember { mutableStateOf<ServerRow?>(null) }
    val grouped = ServerListing.grouped(ui.list, search, vm.technical)
    // Simple mode hides Test servers, so counts and notes go by what it shows.
    val inMode = if (vm.technical) ui.list else ui.list.filter { !it.test }
    val shownIds = grouped.flatMap { (_, rows) -> rows.map { it.id } }
    val owner = vm.me?.isOwner != false
    val rentedCount = vm.rented.list.value?.servers?.size ?: 0
    // The search box shows once there are two servers anywhere: here, rented or on other PCs.
    val everywhere = inMode.size + rentedCount + vm.elsewhere.others.sumOf { it.rows?.size ?: 0 }
    // Rented servers: an agent without them answers 404 and none show.
    LaunchedEffect(vm.me?.user) { vm.rented.load() }
    // An upright phone gets the paper page; tablets and phones on their side keep the old one.
    val compact = compactPhone()
    var stopOne by remember { mutableStateOf<String?>(null) }
    Binder(vm, current = null) {
        Scaffold(
            containerColor = colors.sheet,
            topBar = {
                Bar(if (compact) "" else t("mobile.servers.title"), actions = {
                    if (vm.live) {
                        // On the band, so in the band's own text color.
                        Text(t("mobile.servers.live"), color = colors.bandText, modifier = Modifier.padding(end = 16.dp))
                    }
                    if (!compact && AddServer.allowed(vm.me)) {
                        IconButton(onClick = onAdd) { Icon(Icons.Filled.Add, contentDescription = t("mobile.add.title")) }
                    }
                })
            },
        ) { padding ->
            PullToRefreshBox(
                isRefreshing = ui.refreshing,
                onRefresh = {
                    vm.refreshAll()
                    vm.rented.load()
                },
                modifier = Modifier.padding(padding).fillMaxSize(),
            ) {
                LazyColumn(contentPadding = ScreenPadding, verticalArrangement = Gap, modifier = Modifier.fillMaxSize()) {
                    if (compact) {
                        item(key = "title") {
                            PageTitle(t("mobile.servers.title"), ui.checkedAt?.let { t("mobile.servers.checked", "when" to Display.ago(vm.strings, it, now)) })
                        }
                    }
                    ui.problem?.let { problem -> item { ProblemNote(problem, onRetry = { vm.refreshServers() }) } }
                    if (ui.problem?.key == "mobile.error.unreachable" || vm.wake.waking || vm.wake.awake) item { WakeCard(vm) }
                    if (everywhere >= 2) {
                        item {
                            OutlinedTextField(
                                value = search,
                                onValueChange = { search = it },
                                label = { Text(t("servers.search")) },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                            )
                        }
                    }
                    if (inMode.size >= 2) {
                        item {
                            Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedButton(onClick = { vm.allServers("start", shownIds) }, enabled = shownIds.isNotEmpty()) {
                                    Text(t("servers.start_all"))
                                }
                                OutlinedButton(onClick = { stopping = shownIds }, enabled = shownIds.isNotEmpty()) {
                                    Text(t("servers.stop_all"))
                                }
                            }
                        }
                    }
                    items(ui.said) { said -> Note(said.text(LocalStrings.current)) }
                    if (search.isNotBlank() && grouped.isEmpty() && inMode.isNotEmpty()) {
                        item { Note(t("servers.no_match", "search" to search.trim())) }
                    }
                    if (ui.loaded && ui.list.isNotEmpty() && inMode.isEmpty()) {
                        item { Note(t("mobile.servers.tests_hidden")) }
                    }
                    if (ui.loaded && ui.list.isEmpty()) {
                        item {
                            Note(t(if (vm.me?.isOwner == false) "mobile.servers.helper_none" else "servers.none"))
                        }
                    }
                    if (compact && grouped.isNotEmpty()) {
                        item(key = "pc:here") { SectionHeading(vm.elsewhere.hereName(vm.strings)) }
                    } else if (vm.elsewhere.others.isNotEmpty() || (rentedCount > 0 && ui.list.isNotEmpty())) {
                        item(key = "pc:here") { SectionTitle(vm.elsewhere.hereName(vm.strings)) }
                    }
                    for ((group, rows) in grouped) {
                        if (grouped.size > 1 || group.isNotEmpty()) {
                            val name = group.ifEmpty { vm.strings.t("servers.no_group") }
                            item(key = "group:$group") { if (compact) SectionHeading(name) else SectionTitle(name) }
                        }
                        val ids = rows.map { it.id }
                        items(rows, key = { it.id }) { row ->
                            // Read before the last failed attempt: not current, so not shown as if it were.
                            // Each server's box has its edge and buttons in its own color.
                            McscTheme(vm.shared, themeName(vm.theme), serverColor = row.color) {
                                val shown = if (ui.problem != null) row.copy(state = States.UNKNOWN, label = "unknown", can = emptyList(), playersOnline = null, tps = null) else row
                                val arrange: ((String) -> Unit)? = if (!owner) null else { how ->
                                    when (how) {
                                        "group" -> grouping = row
                                        else -> vm.moveServer(row.id, ids, up = how == "up")
                                    }
                                }
                                if (compact) {
                                    val control = vm.me?.forServer(row.id)?.can(Permissions.SERVER_CONTROL) == true
                                    ServerSheetCard(shown, vm.server[row.id], vm.technical, arrange, control, onAction = { action ->
                                        if (action == "start") vm.act(row.id, action) else stopOne = row.id
                                    }) { onOpen(row.id) }
                                } else {
                                    ServerCard(shown, arrange) { onOpen(row.id) }
                                }
                            }
                        }
                    }
                    rentedSection(vm, onOpen = onRented, onConnect = onConnectRented, compact = compact)
                    elsewhereSection(vm, search)
                    if (compact) {
                        val add = AddServer.allowed(vm.me)
                        val rent = Rented.mayConnect(vm.me)
                        if (add || rent) {
                            item(key = "buttons") {
                                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                    if (add) CbButton(t("add.way_new"), onAdd, Modifier.weight(1f), ButtonKind.PLAIN, CbIcons.plus, big = true)
                                    if (rent) CbButton(t("mobile.servers.connect_rented"), onConnectRented, Modifier.weight(1f), ButtonKind.PLAIN, CbIcons.cloud, big = true)
                                }
                            }
                        }
                    } else {
                        ui.checkedAt?.let { at ->
                            item { Note(t("mobile.servers.checked", "when" to Display.ago(vm.strings, at, now))) }
                        }
                        if (ui.loaded) item { Note(t("mobile.servers.more_on_pc"), color = colors.text3) }
                    }
                }
            }
        }
        stopping?.let { ids ->
            val running = ui.list.count { it.id in ids && it.state != States.OFFLINE }
            Confirm(
                title = t("servers.stop_all_title", "n" to running.toString()),
                body = t("servers.stop_all_body"),
                confirm = t("servers.stop_all"),
                danger = true,
                onConfirm = {
                    stopping = null
                    vm.allServers("stop", ids)
                },
                onDismiss = { stopping = null },
            )
        }
        stopOne?.let { id ->
            Confirm(
                title = t("confirm.stop_title"),
                body = t("confirm.stop_body"),
                confirm = t("action.stop"),
                danger = true,
                onConfirm = {
                    stopOne = null
                    vm.act(id, "stop")
                },
                onDismiss = { stopOne = null },
            )
        }
        grouping?.let { row -> GroupDialog(row, onSave = { vm.groupServer(row.id, it) }, onDismiss = { grouping = null }) }
    }
}

/** "Put in a group": servers with the same group name are listed together. */
@Composable
private fun GroupDialog(row: ServerRow, onSave: (String) -> Unit, onDismiss: () -> Unit) {
    var name by remember { mutableStateOf(row.group.orEmpty()) }
    val colors = LocalColors.current
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t("servers.group_title")) },
        text = {
            Column {
                Text(t("servers.group_ask"))
                OutlinedTextField(
                    value = name,
                    onValueChange = { if (it.length <= 40) name = it },
                    label = { Text(t("servers.group_title")) },
                    singleLine = true,
                )
            }
        },
        confirmButton = {
            TextButton(onClick = {
                onSave(name)
                onDismiss()
            }) { Text(t("action.save")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("mobile.common.cancel")) } },
        containerColor = colors.float,
        titleContentColor = colors.text,
        textContentColor = colors.text2,
    )
}

/** Move up, Move down and Put in a group, behind a ••• button. */
@Composable
private fun ArrangeMenu(name: String, arrange: (String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { menu = true }) {
            Icon(Icons.Filled.MoreVert, contentDescription = t("servers.more", "name" to name))
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            for ((how, words) in listOf("up" to "servers.move_up", "down" to "servers.move_down", "group" to "servers.group")) {
                DropdownMenuItem(text = { Text(t(words)) }, onClick = {
                    menu = false
                    arrange(how)
                })
            }
        }
    }
}

/** A server on an upright phone: its color down the side, name, status,
 * players, version (and in Technical its port and game speed), and Start
 * or Stop. */
@Composable
private fun ServerSheetCard(
    row: ServerRow,
    ui: ServerUi?,
    technical: Boolean,
    arrange: ((String) -> Unit)?,
    control: Boolean,
    onAction: (String) -> Unit,
    onClick: () -> Unit,
) {
    val colors = LocalColors.current
    val type = LocalType.current
    val strings = LocalStrings.current
    val details = listOfNotNull(
        listOfNotNull(if (row.test) t("test.badge") else null, row.typeName, row.minecraftVersion).joinToString(" ").ifBlank { null },
        row.gamePort?.port?.takeIf { technical }?.let { t("mobile.servers.port", "port" to it.toString()) },
        row.tps?.takeIf { technical }?.let { t("mobile.servers.tps", "tps" to Display.fixed(it, 1)) },
    ).joinToString(" · ")
    // The one button: Start when it can start, else Stop when it can stop.
    val action = Display.actions(row.can, control).map { it.action }.firstOrNull { it == "start" || it == "stop" }
    Card {
        Row(Modifier.height(IntrinsicSize.Min)) {
            Box(Modifier.width(6.dp).fillMaxHeight().background(hexColor(ServerColors.badge(row.color)?.first) ?: colors.neutral))
            Column(Modifier.weight(1f)) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).padding(start = 14.dp, top = 6.dp, bottom = 10.dp),
                ) {
                    Column(Modifier.weight(1f).padding(top = 8.dp)) {
                        Text(row.name, style = type.h2, color = colors.text)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            StatusMark(row.label)
                            if (row.state == States.ONLINE) {
                                Text(t("servers.players") + ": " + Display.players(strings, row.playersOnline, row.maxPlayers), color = colors.text2, style = type.small)
                            }
                        }
                        if (details.isNotBlank()) Text(details, color = colors.text2, style = type.small)
                    }
                    if (arrange != null) ArrangeMenu(row.name, arrange) else Spacer(Modifier.width(14.dp))
                }
                val busy = ui?.busyAction
                if (action != null) {
                    CbButton(
                        t(when (busy) { null -> "action.$action"; "start" -> "action.starting"; else -> "action.stopping" }),
                        { onAction(action) },
                        Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp),
                        kind = if (action == "start") ButtonKind.PRIMARY else ButtonKind.PLAIN,
                        enabled = busy == null,
                    )
                }
                ui?.refused?.let { Note(it.text(), color = colors.danger, modifier = Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp)) }
            }
        }
    }
}

@Composable
private fun ServerCard(row: ServerRow, arrange: ((String) -> Unit)?, onClick: () -> Unit) {
    val colors = LocalColors.current
    Card {
        Item(
            title = row.name,
            subtitle = listOfNotNull(if (row.test) t("test.badge") else null, row.typeName, row.minecraftVersion).joinToString(" ").ifBlank { null },
            onClick = onClick,
            leading = { ServerDot(row.color) },
            trailing = if (arrange == null) null else {
                { ArrangeMenu(row.name, arrange) }
            },
        )
        Row(
            Modifier.fillMaxWidth().padding(start = 42.dp, end = 16.dp, bottom = 14.dp),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            StatusMark(row.label)
            if (row.state == States.ONLINE) {
                Text(
                    t("servers.players") + ": " + Display.players(LocalStrings.current, row.playersOnline, row.maxPlayers),
                    color = colors.text2,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
    }
}

