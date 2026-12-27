package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.sp
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.ChatBuffer
import io.github.peyoteheadlights.mcsc.core.Community
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.PlayerActions
import io.github.peyoteheadlights.mcsc.core.PlayerButtons
import io.github.peyoteheadlights.mcsc.core.PlayerHours
import io.github.peyoteheadlights.mcsc.core.PlayerList
import io.github.peyoteheadlights.mcsc.core.PlayersPage
import io.github.peyoteheadlights.mcsc.core.Permissions

/** A kick or ban waiting for "yes", with its optional reason. */
private data class Asking(val action: String, val name: String)

/**
 * Who is online, everyone seen, and Minecraft's whitelist, operators and
 * bans, with their buttons. Each button is a console command;
 * the app says what the console answered, never that it worked when the
 * console didn't confirm it.
 */
@Composable
fun PlayersScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onChat: () -> Unit = {}) {
    val pages = vm.pages(serverId)
    val canManage = vm.canDo(Permissions.PLAYERS_MANAGE)
    val canOp = vm.canDo(Permissions.PLAYERS_OP)
    var asking by remember { mutableStateOf<Asking?>(null) }
    LaunchedEffect(serverId) {
        pages.loadPlayers()
        pages.loadHours()
        if (canManage) pages.loadCommunity()
    }
    val press: (String, String) -> Unit = { action, name ->
        if (action in PlayerActions.CONFIRM) {
            asking = Asking(action, name)
        } else {
            pages.playerAction(action, name, null)
        }
    }

    ServerFrame(
        vm, serverId,
        title = t("page.players"),
        onBack = onBack,
        refreshing = false,
        onRefresh = {
            pages.loadPlayers()
            pages.loadHours()
            if (canManage) pages.loadCommunity()
        },
        overlay = {
            asking?.let { ask ->
                AskWithReason(ask, onDismiss = { asking = null }) { reason ->
                    asking = null
                    pages.playerAction(ask.action, ask.name, reason)
                }
            }
        },
    ) {
        val problem = pages.players.problem
        val page = pages.players.value
        if (vm.me?.readsConsole != false) item { Card { Item(t("page.chat"), onClick = onChat) } }
        pages.playerProblem?.let { item { ProblemNote(it) } }
        when {
            // What's online now is a current state: not shown after a failed read.
            problem != null -> item { ProblemNote(problem, pages::loadPlayers) }
            page == null -> item { Note(t("mobile.common.loading")) }
            else -> playersPage(vm, pages, page, canManage, canOp, press)
        }
    }
}

private fun LazyListScope.playersPage(
    vm: AppViewModel,
    pages: ServerPages,
    page: PlayersPage,
    canManage: Boolean,
    canOp: Boolean,
    press: (String, String) -> Unit,
) {
    val busy = pages.playerBusy
    item { SectionTitle(Display.onlineNow(vm.strings, page.onlineCount, page.maxPlayers)) }
    if (canManage && page.running == false) item { Note(t("players.start_first"), color = LocalColors.current.text3) }
    if (page.onlineCount == null) {
        item { Note(t("overview.players_unknown_hint")) }
    } else if (page.online.isEmpty()) {
        item { Card { Item(t("players.nobody")) } }
    }
    if (page.onlineCount != null) {
        items(page.online) { player ->
            Card {
                val bedrock = if (player.edition == "bedrock") " · " + t("players.bedrock") else ""
                Item(player.username, subtitle = t("players.col_session") + ": " + Display.playingFor(vm.strings, player) + bedrock, leading = { Face() })
                Buttons(PlayerButtons.forPlayer(player.username, true, page, canManage, canOp), player.username, busy, press)
            }
        }
    }

    val recent = pages.recentActions()
    if (recent.isNotEmpty()) {
        item { SectionTitle(t("players.recent_actions")) }
        item {
            Card {
                for (action in recent) {
                    val state = Display.actionState(action.state)
                    Item(
                        t("players.do_${action.kind}") + " · " + action.name,
                        subtitle = action.message,
                        trailing = { Text(t(state.key), color = LocalColors.current.tone(state.tone)) },
                    )
                }
            }
        }
    }

    if (canManage) item { AddByName(page, canOp, busy, press) }
    pages.hours?.let { hours -> item { HoursCard(vm, hours) } }

    page.lists?.let { lists ->
        listCard("players.whitelist", "players.whitelist_empty", lists.whitelist, "whitelist", canManage, busy, press)
        listCard("players.ops", "players.ops_empty", lists.ops, "ops", canManage && canOp, busy, press)
        listCard("players.banned", "players.banned_empty", lists.banned, "banned", canManage, busy, press)
        item { Note(t("players.whitelist_note"), color = LocalColors.current.text3) }
    }

    if (canManage) communityCards(vm, pages)

    item { SectionTitle(t("players.everyone")) }
    if (page.known.isEmpty()) item { Card { Item(t("players.none"), subtitle = t("players.none_hint")) } }
    items(page.known) { known ->
        val now = rememberNow()
        Card {
            val tags = PlayerButtons.tags(known.username, page).map { t(it) }
            val seen = t("players.col_last") + ": " + Display.ago(vm.strings, known.lastSeen, now)
            val modpack = listOfNotNull(PlayerButtons.modpack(vm.strings, known))
            Item(known.username, subtitle = (listOf(seen) + modpack + tags).joinToString(" · "), leading = { Face() })
            val online = page.online.any { it.username.equals(known.username, ignoreCase = true) }
            Buttons(PlayerButtons.forPlayer(known.username, online, page, canManage, canOp), known.username, busy, press)
        }
    }
    item { Note(t("players.no_ip"), color = LocalColors.current.text3) }
}

/**
 * When people play: one bar per hour of the day, the average busiest count.
 * An hour never measured is a striped bar that reads Unknown, never 0.
 */
@Composable
private fun HoursCard(vm: AppViewModel, hours: PlayerHours) {
    val colors = LocalColors.current
    val measurer = rememberTextMeasurer()
    val tick = TextStyle(color = colors.text3, fontSize = 11.sp)
    val top = PlayerButtons.hoursTop(hours)
    val described = t("activity.graph") + ". " + PlayerButtons.hoursSummary(vm.strings, hours)
    Card {
        Text(t("activity.title"), color = colors.text, fontWeight = FontWeight.Medium, modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp))
        Canvas(
            Modifier
                .fillMaxWidth()
                .height(140.dp)
                .padding(horizontal = 16.dp, vertical = 8.dp)
                .semantics { contentDescription = described },
        ) {
            val left = 24.dp.toPx()
            val bottom = 18.dp.toPx()
            val h = size.height - bottom
            val slot = (size.width - left) / 24f
            val topLabel = measurer.measure(PlayerButtons.hoursCount(top), tick)
            drawText(topLabel, topLeft = Offset(left - 4.dp.toPx() - topLabel.size.width, 0f))
            val zero = measurer.measure("0", tick)
            drawText(zero, topLeft = Offset(left - 4.dp.toPx() - zero.size.width, h - zero.size.height))
            drawLine(colors.text3.copy(alpha = 0.4f), Offset(left, h), Offset(size.width, h), strokeWidth = 1f)
            for (hour in hours.hours) {
                val x = left + hour.hour * slot + slot * 0.15f
                val w = slot * 0.7f
                val average = hour.average
                if (average == null) {
                    // Not measured: a full-height striped bar.
                    var y = 0f
                    while (y < h) {
                        drawLine(colors.text3.copy(alpha = 0.35f), Offset(x, minOf(h, y + w)), Offset(x + w, y), strokeWidth = 1.5f)
                        y += 6.dp.toPx()
                    }
                } else {
                    val bar = (average / top).toFloat() * h
                    drawRect(colors.accentInk, topLeft = Offset(x, h - bar), size = Size(w, bar))
                }
                if (hour.hour % 6 == 0) {
                    val label = measurer.measure(PlayerButtons.clock(hour.hour), tick)
                    drawText(label, topLeft = Offset(x, size.height - label.size.height))
                }
            }
        }
        Note(PlayerButtons.hoursLine(vm.strings, hours), color = colors.text2, modifier = Modifier.padding(bottom = 12.dp))
    }
}

/** One of Minecraft's lists, with Remove on each name for someone allowed. */
private fun LazyListScope.listCard(
    titleKey: String,
    emptyKey: String,
    list: PlayerList?,
    kind: String,
    canRemove: Boolean,
    busy: String?,
    press: (String, String) -> Unit,
) {
    item { SectionTitle(t(titleKey)) }
    item {
        val colors = LocalColors.current
        Card {
            val players = list?.players
            when {
                players == null -> Item(list?.reason ?: t("value.unknown"))
                players.isEmpty() -> Item(t(emptyKey))
                else -> players.forEach { entry ->
                    val name = entry.name
                    val reason = entry.reason?.takeIf { kind == "banned" && it.isNotBlank() }
                    if (name == null) {
                        // Bedrock: an operator known only by Xbox number.
                        Item(entry.uuid ?: t("value.unknown"), subtitle = t("players.xuid_only"))
                    } else {
                        val action = PlayerButtons.removeFrom(kind)
                        Item(
                            name,
                            subtitle = reason?.let { t("players.col_reason") + ": " + it },
                            trailing = {
                                if (canRemove) {
                                    TextButton(onClick = { press(action, name) }, enabled = busy == null) {
                                        Text(t("players.do_$action"), color = colors.accentInk)
                                    }
                                }
                            },
                        )
                    }
                }
            }
            list?.file?.let { Note(t("players.from_file", "file" to it), color = colors.text3) }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Buttons(actions: List<String>, name: String, busy: String?, press: (String, String) -> Unit) {
    if (actions.isEmpty()) return
    val colors = LocalColors.current
    FlowRow(
        Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 10.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for (action in actions) {
            val danger = action == PlayerActions.KICK || action == PlayerActions.BAN
            OutlinedButton(
                onClick = { press(action, name) },
                enabled = busy == null,
                colors = ButtonDefaults.outlinedButtonColors(contentColor = if (danger) colors.danger else colors.accentInk),
            ) { Text(t(if (busy == "$action:$name") "players.sending" else "players.do_$action")) }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AddByName(page: PlayersPage, canOp: Boolean, busy: String?, press: (String, String) -> Unit) {
    val colors = LocalColors.current
    var name by rememberSaveable { mutableStateOf("") }
    val typed = name.trim()
    val bad = typed.isNotEmpty() && !PlayerButtons.validName(typed, page.edition)
    Column {
        SectionTitle(t("players.add_title"))
        Card {
            OutlinedTextField(
                value = name,
                onValueChange = { name = it.take(32) },
                label = { Text(t("players.add_name")) },
                singleLine = true,
                isError = bad,
                supportingText = {
                    Text(
                        if (!bad) t("players.add_hint")
                        else t(if (page.edition == "bedrock") "players.bad_gamertag" else "players.bad_name"),
                    )
                },
                modifier = Modifier.fillMaxWidth().padding(16.dp),
            )
            val actions = listOfNotNull(
                PlayerActions.WHITELIST_ADD,
                PlayerActions.OP.takeIf { canOp && page.edition != "bedrock" },
                PlayerActions.BAN.takeIf { page.bans != false },
            )
            FlowRow(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                for (action in actions) {
                    OutlinedButton(
                        onClick = {
                            press(action, typed)
                            if (action !in PlayerActions.CONFIRM) name = ""
                        },
                        enabled = busy == null && typed.isNotEmpty() && !bad,
                        colors = ButtonDefaults.outlinedButtonColors(
                            contentColor = if (action == PlayerActions.BAN) colors.danger else colors.accentInk,
                        ),
                    ) { Text(t("players.do_$action")) }
                }
            }
            if (page.edition == "bedrock" && canOp) Note(t("players.bedrock_op_online"), color = colors.text3)
        }
    }
}

/** Kick or ban: asks first, with an optional reason the player sees. */
@Composable
private fun AskWithReason(ask: Asking, onDismiss: () -> Unit, onConfirm: (String) -> Unit) {
    val colors = LocalColors.current
    var reason by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t("players.${ask.action}_title", "name" to ask.name)) },
        text = {
            Column {
                Text(t("players.${ask.action}_body", "name" to ask.name))
                OutlinedTextField(
                    value = reason,
                    onValueChange = { reason = it.take(PlayerButtons.REASON_LENGTH) },
                    label = { Text(t("players.reason")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
                )
            }
        },
        confirmButton = {
            TextButton(
                onClick = { onConfirm(reason) },
                colors = ButtonDefaults.textButtonColors(contentColor = colors.danger),
            ) { Text(t("players.do_${ask.action}")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("mobile.common.cancel")) } },
        containerColor = colors.float,
        titleContentColor = colors.text,
        textContentColor = colors.text2,
    )
}

/**
 * Linked accounts (Discord members and their Minecraft accounts, with
 * Bedrock players' link requests to approve) and the whitelist help:
 * requests to join from Discord, addresses an IP whitelist add-on turned
 * away (always partly hidden), and what an offline-mode server uses.
 * Shown once there is something in them.
 */
private fun LazyListScope.communityCards(vm: AppViewModel, pages: ServerPages) {
    val busy = pages.playerBusy != null
    pages.links?.takeIf { it.links.isNotEmpty() || it.requests.isNotEmpty() }?.let { links ->
        item { SectionTitle(t("discord.links.title")) }
        items(links.requests, key = { "r${it.id}" }) { request ->
            var picked by remember(request.id) { mutableStateOf(Community.likelyPlayer(request, links.players)?.uuid) }
            Card {
                Item(t("discord.links.asks", "member" to request.discordName, "name" to request.name))
                if (links.players.isEmpty()) {
                    Note(t("discord.links.no_players"), color = LocalColors.current.text3)
                } else {
                    Column(Modifier.padding(horizontal = 16.dp)) {
                        Picker(
                            t("discord.links.pick"),
                            links.players.firstOrNull { it.uuid == picked }?.name ?: t("value.unknown"),
                            links.players.map { it.uuid to it.name },
                        ) { picked = it }
                    }
                }
                Presses(
                    listOf(
                        Press(t("discord.links.approve"), { pages.answerLink(request.id, true, picked) }, enabled = !busy && picked != null),
                        Press(t("discord.links.refuse"), { pages.answerLink(request.id, false, null) }, enabled = !busy),
                    ),
                )
            }
        }
        item {
            Card {
                for (link in links.links) {
                    Item(
                        Community.linkLine(vm.strings, link),
                        trailing = {
                            TextButton(onClick = { pages.unlink(link.uuid) }, enabled = !busy) {
                                Text(t("discord.links.remove"), color = LocalColors.current.accentInk)
                            }
                        },
                    )
                }
            }
        }
    }
    val help = pages.whitelist ?: return
    val note = Community.whitelistNote(vm.strings, help)
    if (note == null && help.forms.isEmpty() && help.addresses.isEmpty()) return
    item { SectionTitle(t("whitelist.title")) }
    note?.let { item { Note(it, color = if (help.addon == null) LocalColors.current.danger else LocalColors.current.text2) } }
    items(help.forms, key = { "f${it.id}" }) { form ->
        Card {
            Item(t("whitelist.asks", "member" to form.discordName, "name" to form.name, "why" to form.why))
            Presses(
                listOf(
                    Press(t("discord.links.approve"), { pages.answerForm(form.id, true) }, enabled = !busy),
                    Press(t("discord.links.refuse"), { pages.answerForm(form.id, false) }, enabled = !busy),
                ),
            )
        }
    }
    items(help.addresses, key = { "a${it.id}" }) { address ->
        Card {
            Item(Community.addressLine(vm.strings, address))
            Presses(
                listOfNotNull(
                    Press(t("whitelist.allow"), { pages.answerAddress(address.id, true) }, enabled = !busy).takeIf { address.state == "new" },
                    Press(t("whitelist.ignore"), { pages.answerAddress(address.id, false) }, enabled = !busy).takeIf { address.state == "new" },
                    Press(t("whitelist.remove"), { pages.removeAddress(address.id) }, enabled = !busy),
                ),
            )
        }
    }
    if (help.addresses.isNotEmpty()) item { Note(t("whitelist.addresses_hint", "addon" to (help.ipAddon ?: "")), color = LocalColors.current.text3) }
}

/**
 * Upright phones: Players and chat on one page. Online players first, then
 * the chat (for anyone who reads the console), then Minecraft's lists and
 * everyone seen. A player row opens a sheet with that player's buttons.
 */
@Composable
fun PlayersAndChatScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit) {
    val pages = vm.pages(serverId)
    val canManage = vm.canDo(Permissions.PLAYERS_MANAGE)
    val canOp = vm.canDo(Permissions.PLAYERS_OP)
    val readsChat = vm.me?.readsConsole != false
    var asking by remember { mutableStateOf<Asking?>(null) }
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    val load = {
        pages.loadPlayers()
        pages.loadHours()
        if (canManage) pages.loadCommunity()
        if (readsChat) pages.loadChat()
    }
    LaunchedEffect(serverId) { load() }
    val press: (String, String) -> Unit = { action, name ->
        open = null
        if (action in PlayerActions.CONFIRM) asking = Asking(action, name) else pages.playerAction(action, name, null)
    }
    val page = pages.players.value

    ServerFrame(
        vm, serverId, "", onBack,
        refreshing = false,
        onRefresh = load,
        overlay = {
            val name = open
            if (name != null && page != null && pages.players.problem == null) {
                PlayerSheet(vm, name, page, canManage, canOp, pages.playerBusy, onDismiss = { open = null }, press = press)
            }
            asking?.let { ask ->
                AskWithReason(ask, onDismiss = { asking = null }) { reason ->
                    asking = null
                    pages.playerAction(ask.action, ask.name, reason)
                }
            }
        },
    ) {
        item { PageTitle(t("desktop.page.players_chat")) }
        pages.playerProblem?.let { item { ProblemNote(it) } }
        val problem = pages.players.problem
        when {
            problem != null -> item { ProblemNote(problem, pages::loadPlayers) }
            page == null -> item { Note(t("mobile.common.loading")) }
            else -> {
                onlineGroup(vm, pages, page) { open = it }
                if (canManage && page.running == false) item { Note(t("players.start_first"), color = LocalColors.current.text3) }
            }
        }
        if (readsChat) item { ChatPart(pages, vm.canDo(Permissions.CHAT_SEND)) }
        if (page == null || problem != null) return@ServerFrame
        page.lists?.let { item { ListsPart(vm, page, canManage, canOp, pages.playerBusy, press) } }
        if (canManage) communityCards(vm, pages)
        item { SectionHeading(t("players.everyone")) }
        item {
            val now = rememberNow()
            val rows = page.known.map { known ->
                @Composable {
                    val seen = t("players.col_last") + ": " + Display.ago(vm.strings, known.lastSeen, now)
                    val extra = listOfNotNull(PlayerButtons.modpack(vm.strings, known)) + PlayerButtons.tags(known.username, page).map { t(it) }
                    ListRow(
                        known.username,
                        subtitle = (listOf(seen) + extra).joinToString(" · "),
                        onClick = { open = known.username },
                        leading = { Face() },
                    )
                }
            }
            ListGroup(rows = rows.ifEmpty { listOf(@Composable { ListRow(t("players.none")) }) })
        }
        pages.hours?.let { hours -> item { HoursCard(vm, hours) } }
    }
}

private fun LazyListScope.onlineGroup(vm: AppViewModel, pages: ServerPages, page: PlayersPage, onOpen: (String) -> Unit) {
    item { SectionHeading(Display.onlineNow(vm.strings, page.onlineCount, page.maxPlayers)) }
    item {
        val colors = LocalColors.current
        val rows: List<@Composable () -> Unit> = when {
            page.onlineCount == null -> listOf { ListRow(t("value.unknown")) }
            page.online.isEmpty() -> listOf { ListRow(t("players.nobody")) }
            else -> page.online.map { player ->
                @Composable {
                    val bedrock = if (player.edition == "bedrock") " · " + t("players.bedrock") else ""
                    ListRow(
                        player.username,
                        subtitle = t("players.col_session") + ": " + Display.playingFor(vm.strings, player) + bedrock,
                        onClick = { onOpen(player.username) },
                        leading = { Face() },
                        trailing = { Icon(CbIcons.more, contentDescription = null, tint = colors.text2) },
                    )
                }
            }
        }
        ListGroup(rows = rows)
    }
    val recent = pages.recentActions()
    if (recent.isNotEmpty()) {
        item { SectionHeading(t("players.recent_actions")) }
        item {
            val colors = LocalColors.current
            ListGroup(rows = recent.map { action ->
                @Composable {
                    val state = Display.actionState(action.state)
                    ListRow(
                        t("players.do_${action.kind}") + " · " + action.name,
                        subtitle = action.message,
                        trailing = { Text(t(state.key), color = colors.tone(state.tone)) },
                    )
                }
            })
        }
    }
}

/** One player: who they are, what is known about them, and their buttons. Ban asks first. */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
private fun PlayerSheet(
    vm: AppViewModel,
    name: String,
    page: PlayersPage,
    canManage: Boolean,
    canOp: Boolean,
    busy: String?,
    onDismiss: () -> Unit,
    press: (String, String) -> Unit,
) {
    val colors = LocalColors.current
    val type = LocalType.current
    val now = rememberNow()
    val online = page.online.firstOrNull { it.username.equals(name, ignoreCase = true) }
    val known = page.known.firstOrNull { it.username.equals(name, ignoreCase = true) }
    val strings = vm.strings
    CbBottomSheet(onDismiss) {
        Column(Modifier.padding(start = 20.dp, end = 20.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.semantics(mergeDescendants = true) {}) {
                Face(56.dp)
                Column(Modifier.padding(start = 14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.Center) {
                        Text(name, style = type.h2, color = colors.text)
                        for (tag in PlayerButtons.tags(name, page)) Tag(t(tag))
                    }
                    val line = online?.let { t("players.col_session") + ": " + Display.playingFor(strings, it) }
                        ?: t("players.col_last") + ": " + Display.ago(strings, known?.lastSeen, now)
                    Text(line, style = type.small, color = colors.text2)
                }
            }
            if (known != null) {
                val stats = listOf(
                    t("players.col_total") to (known.totalSecondsLive?.let { Display.duration(strings, it) } ?: t("value.unknown")),
                    t("players.col_sessions") to (known.sessions?.toString() ?: t("value.unknown")),
                    t("players.col_first") to Display.ago(strings, known.firstSeen, now),
                    t("players.col_last") to Display.ago(strings, known.lastSeen, now),
                )
                for (pair in stats.chunked(2)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        for ((label, value) in pair) {
                            Column(Modifier.weight(1f).semantics(mergeDescendants = true) {}) {
                                Text(label, style = type.small, color = colors.text2)
                                Text(value, style = type.body, color = colors.text)
                            }
                        }
                    }
                }
            }
            val (ban, rest) = PlayerButtons.forPlayer(name, online != null, page, canManage, canOp).partition { it == PlayerActions.BAN }
            if (rest.isNotEmpty()) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (action in rest) {
                        CbButton(
                            t(if (busy == "$action:$name") "players.sending" else "players.do_$action"),
                            onClick = { press(action, name) },
                            kind = ButtonKind.PLAIN,
                            enabled = busy == null,
                        )
                    }
                }
            }
            if (ban.isNotEmpty()) {
                CbButton(
                    t("players.do_ban"),
                    onClick = { press(PlayerActions.BAN, name) },
                    modifier = Modifier.fillMaxWidth(),
                    kind = ButtonKind.DANGER,
                    big = true,
                    enabled = busy == null,
                )
            }
        }
    }
}

/** The live chat in a console-coloured box, newest at the bottom, with a field to answer as Server. */
@Composable
private fun ChatPart(pages: ServerPages, canSend: Boolean) {
    val colors = LocalColors.current
    val messages = pages.chat.value
    var text by rememberSaveable { mutableStateOf("") }
    val scroll = rememberScrollState()
    LaunchedEffect(messages?.lastOrNull()) {
        // Wait one frame so the new line is measured before scrolling to it.
        withFrameNanos { }
        scroll.scrollTo(scroll.maxValue)
    }
    val send = { if (!pages.chatSending && text.isNotBlank()) pages.sendChat(text) { text = "" } }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionHeading(t("page.chat"))
        pages.chat.problem?.let { ProblemNote(it, pages::loadChat) }
        Surface(
            color = colors.consoleBg,
            shape = RoundedCornerShape(14.dp),
            border = BorderStroke(1.dp, colors.edge),
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        ) {
            Column(Modifier.heightIn(max = 240.dp).verticalScroll(scroll).padding(vertical = 8.dp)) {
                when {
                    messages == null -> Note(t("mobile.common.loading"))
                    messages.isEmpty() -> Note(t("chat.empty"))
                    else -> messages.forEach { ChatLine(it) }
                }
            }
        }
        if (canSend) {
            pages.chatProblem?.let { Note(it.text(), color = colors.danger) }
            if (pages.chatRunning == false) Note(t("chat.offline"), color = colors.text3)
            OutlinedTextField(
                value = text,
                onValueChange = { if (it.length <= ChatBuffer.MAX_LENGTH) text = it },
                placeholder = { Text(t("chat.placeholder")) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { send() }),
                trailingIcon = {
                    IconButton(onClick = send, enabled = !pages.chatSending && text.isNotBlank()) {
                        Icon(CbIcons.send, contentDescription = t("chat.send"), tint = colors.accentInk)
                    }
                },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
            )
        }
    }
}

/** Whitelist, ops and banned players, one at a time, with Remove on each and a field to add by name. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ListsPart(vm: AppViewModel, page: PlayersPage, canManage: Boolean, canOp: Boolean, busy: String?, press: (String, String) -> Unit) {
    val colors = LocalColors.current
    val lists = page.lists ?: return
    val kinds = listOf("whitelist" to "players.whitelist", "ops" to "players.ops", "banned" to "players.banned")
    var kind by rememberSaveable { mutableStateOf("whitelist") }
    var name by rememberSaveable { mutableStateOf("") }
    val list = when (kind) {
        "ops" -> lists.ops
        "banned" -> lists.banned
        else -> lists.whitelist
    }
    val canRemove = canManage && (kind != "ops" || canOp)
    val add = when (kind) {
        "ops" -> PlayerActions.OP.takeIf { canOp && page.edition != "bedrock" }
        "banned" -> PlayerActions.BAN.takeIf { page.bans != false }
        else -> PlayerActions.WHITELIST_ADD
    }?.takeIf { canManage }
    val typed = name.trim()
    val bad = typed.isNotEmpty() && !PlayerButtons.validName(typed, page.edition)
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionHeading(t("mobile.players.lists"))
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            kinds.forEachIndexed { index, (key, label) ->
                SegmentedButton(
                    selected = kind == key,
                    onClick = { kind = key },
                    shape = SegmentedButtonDefaults.itemShape(index, kinds.size),
                    icon = {},
                ) { Text(t(label), maxLines = 1) }
            }
        }
        val players = list?.players
        val rows: List<@Composable () -> Unit> = when {
            players == null -> listOf { ListRow(list?.reason ?: t("value.unknown")) }
            players.isEmpty() -> listOf { ListRow(t("players.${kind}_empty")) }
            else -> players.map { entry ->
                @Composable {
                    val who = entry.name
                    if (who == null) {
                        ListRow(entry.uuid ?: t("value.unknown"), subtitle = t("players.xuid_only"))
                    } else {
                        val action = PlayerButtons.removeFrom(kind)
                        val label = t("players.do_$action")
                        ListRow(
                            who,
                            subtitle = entry.reason?.takeIf { kind == "banned" && it.isNotBlank() }?.let { t("players.col_reason") + ": " + it },
                            leading = { Face() },
                            trailing = {
                                if (canRemove) {
                                    IconButton(onClick = { press(action, who) }, enabled = busy == null) {
                                        Icon(CbIcons.bad, contentDescription = "$label: $who", tint = colors.text2)
                                    }
                                }
                            },
                        )
                    }
                }
            }
        }
        ListGroup(rows = rows)
        if (vm.technical) list?.file?.let { Note(t("players.from_file", "file" to it), color = colors.text3) }
        if (add != null) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
            ) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it.take(32) },
                    placeholder = { Text(t("players.add_title")) },
                    singleLine = true,
                    isError = bad,
                    supportingText = if (bad) {
                        { Text(t(if (page.edition == "bedrock") "players.bad_gamertag" else "players.bad_name")) }
                    } else null,
                    modifier = Modifier.weight(1f),
                )
                CbButton(
                    t("mobile.players.add"),
                    onClick = {
                        press(add, typed)
                        if (add !in PlayerActions.CONFIRM) name = ""
                    },
                    kind = ButtonKind.TONAL,
                    enabled = busy == null && typed.isNotEmpty() && !bad,
                )
            }
        }
    }
}
