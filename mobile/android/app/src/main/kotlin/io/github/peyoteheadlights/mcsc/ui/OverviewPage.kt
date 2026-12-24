package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Content
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.ServerForm
import io.github.peyoteheadlights.mcsc.core.ServerRow
import io.github.peyoteheadlights.mcsc.core.ServerStatus
import io.github.peyoteheadlights.mcsc.core.States
import io.github.peyoteheadlights.mcsc.core.Store

/** Diagnose (for those allowed) and the ••• menu: Simple or Technical, and Help. */
@Composable
fun OverviewBarActions(vm: AppViewModel, onOpen: (String) -> Unit, onHelp: () -> Unit) {
    val colors = LocalColors.current
    if (vm.canDo(Permissions.SERVER_DIAGNOSE)) {
        IconButton(onClick = { onOpen("diagnose") }) {
            Icon(CbIcons.diag, contentDescription = t("action.diagnose"), tint = colors.bandText)
        }
    }
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }) {
            Icon(CbIcons.more, contentDescription = t("desktop.more"), tint = colors.bandText)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            for ((technical, key) in listOf(false to "mode.simple", true to "mode.technical")) {
                DropdownMenuItem(
                    text = { Text(t(key)) },
                    leadingIcon = { if (vm.technical == technical) Icon(Icons.Filled.Check, contentDescription = null) },
                    onClick = {
                        open = false
                        vm.chooseTechnical(technical)
                    },
                )
            }
            DropdownMenuItem(text = { Text(t("mobile.about.help")) }, onClick = {
                open = false
                onHelp()
            })
        }
    }
}

/** One of the server's pages in the Overview's list. */
private class PageRow(val route: String, val icon: ImageVector, val titleKey: String, val line: String? = null)

/**
 * The Overview on an upright phone, in the desktop's order: numbers at a
 * glance, the server's pages, then the cards. [top] is the server's name,
 * state and buttons; [notes] what a button did or why a read failed.
 */
fun LazyListScope.phoneOverview(
    vm: AppViewModel,
    row: ServerRow?,
    status: ServerStatus?,
    state: String?,
    pages: ServerPages,
    onOpen: (String) -> Unit,
    notes: LazyListScope.() -> Unit,
    top: @Composable () -> Unit,
) {
    val world = pages.world
    val technical = vm.technical
    val readsConsole = vm.me?.readsConsole != false
    val online = state == States.ONLINE
    val perf = world.performance.value?.takeIf { world.performance.problem == null }
    val strings = vm.strings

    item { top() }
    notes()
    item { Stats(vm, status, online, perf) }

    item { SectionHeading(t("mobile.server.pages")) }
    item {
        val lastBackup = world.backups.value?.backups?.maxByOrNull { it.createdAt ?: 0.0 }
        val nextSchedule = world.schedules.value?.schedules
            ?.filter { it.enabled && it.nextRun != null }?.minByOrNull { it.nextRun ?: 0.0 }
        val tps = perf?.series?.points?.lastOrNull { it.tps != null }?.tps
        val list = buildList {
            add(PageRow("players", CbIcons.players, "desktop.page.players_chat",
                status?.playersOnline?.takeIf { online }?.let { strings.tn("head.players", it) }))
            if (technical && readsConsole) add(PageRow("console", CbIcons.console, "page.console"))
            add(PageRow("backups", CbIcons.backup, "page.backups", lastBackup?.createdAt?.let { Display.dateTime(strings, it) }))
            Content.kind(row)?.takeIf { Content.shown(row) }?.let { add(PageRow("content", CbIcons.mods, it.titleKey)) }
            add(PageRow("schedules", CbIcons.clock, "page.schedules", nextSchedule?.name))
            if (vm.canDo(Permissions.QUESTS_MANAGE)) add(PageRow("quests", CbIcons.quest, "page.quests"))
            if (technical) add(PageRow("performance", CbIcons.perf, "page.performance", tps?.let { t("mobile.servers.tps", "tps" to Display.fixed(it, 1)) }))
            // Only the owner, in Technical, on a community server (agent/store.py).
            if (Store.shown(row, vm.me, technical)) add(PageRow("store", CbIcons.store, "desktop.page.store"))
            // Server settings for those who may see them, else the game's own.
            add(PageRow(if (ServerForm.visible(vm.me)) "settings" else "game", CbIcons.settingsPage, "desktop.page.settings"))
        }
        ListGroup(rows = list.map { page ->
            @Composable {
                ListRow(
                    t(page.titleKey),
                    subtitle = page.line,
                    onClick = { onOpen(page.route) },
                    leading = { Icon(page.icon, contentDescription = null, tint = LocalColors.current.accentInk) },
                )
            }
        })
    }

    joinCard(vm, pages)

    world.backups.value?.takeIf { world.backups.problem == null }?.let { list ->
        val last = list.backups.maxByOrNull { it.createdAt ?: 0.0 }
        item { SectionHeading(t("overview.last_backup")) }
        item {
            Panel {
                Text(Display.dateTime(strings, last?.createdAt), style = LocalType.current.h2, color = LocalColors.current.text)
                last?.sizeBytes?.let { Text(Display.bytes(strings, it), style = LocalType.current.small, color = LocalColors.current.text2) }
                if (vm.canDo(Permissions.BACKUPS_CREATE)) {
                    CbButton(
                        t("action.back_up_now"),
                        onClick = { world.backUp(strings) },
                        kind = ButtonKind.TONAL,
                        icon = CbIcons.backup,
                        enabled = world.busy == null,
                        modifier = Modifier.padding(top = 12.dp),
                    )
                }
                world.said?.let { said ->
                    Text(said.text, style = LocalType.current.small, color = if (said.good) LocalColors.current.success else LocalColors.current.danger)
                }
            }
        }
    }

    item { SectionHeading(t("mobile.server.players_now")) }
    val players = if (online && status?.playersVerified != false) status?.players.orEmpty() else emptyList()
    item {
        if (players.isEmpty()) {
            Text(
                when {
                    !online || status?.playersOnline == null -> t("overview.players_unknown")
                    // Counted but not named: say how many.
                    (status?.playersOnline ?: 0) > 0 -> strings.tn("head.players", status?.playersOnline ?: 0)
                    else -> t("mobile.server.nobody")
                },
                style = LocalType.current.body,
                color = LocalColors.current.text2,
                modifier = Modifier.padding(horizontal = 20.dp),
            )
        } else {
            ListGroup(rows = players.map { player ->
                @Composable {
                    ListRow(
                        player.username,
                        subtitle = player.sessionSeconds?.takeIf { player.sessionStarted != null }?.let {
                            t("mobile.server.player_since", "duration" to Display.duration(strings, it))
                        },
                        leading = { Face() },
                    )
                }
            })
        }
    }

    world.schedules.value?.schedules
        ?.filter { it.enabled && it.nextRun != null }?.minByOrNull { it.nextRun ?: 0.0 }
        ?.let { next ->
            item { SectionHeading(t("overview.next_task")) }
            item {
                ListGroup(rows = listOf(@Composable {
                    ListRow(
                        next.name,
                        subtitle = Display.dateTime(strings, next.nextRun),
                        onClick = { onOpen("schedules") },
                        leading = { Icon(CbIcons.clock, contentDescription = null, tint = LocalColors.current.accentInk) },
                    )
                }))
            }
        }

    if (readsConsole) {
        val events = pages.events.value?.takeIf { pages.events.problem == null }
            ?.filter { Display.worthShowing(it.type, technical) }?.take(3)
        // The link stays even when the read failed: Events and Crashes open from here.
        item { SectionHeading(t("overview.activity"), link = t("overview.open_events"), onLink = { onOpen("events") }) }
        if (events != null) {
            item {
                if (events.isEmpty()) {
                    Text(t("overview.activity_none"), color = LocalColors.current.text2, modifier = Modifier.padding(horizontal = 20.dp))
                } else {
                    val now = rememberNow()
                    ListGroup(rows = events.map { event ->
                        @Composable { ListRow(event.message.ifBlank { event.type }, subtitle = Display.ago(strings, event.ts, now)) }
                    })
                }
            }
        }
        pages.events.problem?.let { problem -> item { ProblemNote(problem, { pages.loadEvents() }) } }
    }

    suggestionsCard(vm, pages, vm.canDo(Permissions.SETTINGS_SERVER))
    checklistCard(vm, pages, vm.canDo(Permissions.SETTINGS_SERVER))

    if (technical) {
        val lines = pages.console.value?.takeIf { pages.console.problem == null }?.takeLast(4)
        if (readsConsole && !lines.isNullOrEmpty()) {
            item { SectionHeading(t("overview.recent_console"), link = t("overview.open_console"), onLink = { onOpen("console") }) }
            item {
                val colors = LocalColors.current
                Surface(
                    color = colors.consoleBg,
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                ) {
                    Column(Modifier.padding(14.dp)) {
                        for (line in lines) {
                            Text(line.raw, style = LocalType.current.small, fontFamily = FontFamily.Monospace, color = colors.text, maxLines = 1)
                        }
                    }
                }
            }
        }
        item { SectionHeading(t("overview.details")) }
        item {
            val details = listOfNotNull(
                (status?.minecraftVersion ?: row?.minecraftVersion)?.let { t("overview.minecraft") to it },
                row?.gamePort?.port?.let { t("overview.port") to it.toString() },
                perf?.current?.diskFreeGb?.let { t("overview.disk_free") to Display.gb(strings, it) },
            )
            ListGroup(rows = details.map { (name, value) ->
                @Composable {
                    ListRow(name, trailing = { Text(value, style = LocalType.current.body, color = LocalColors.current.text2) })
                }
            })
        }
    }
}

/** Players, game speed, memory and CPU; a number only once it was read. */
@Composable
private fun Stats(vm: AppViewModel, status: ServerStatus?, online: Boolean, perf: io.github.peyoteheadlights.mcsc.core.Performance?) {
    val technical = vm.technical
    val points = perf?.series?.points.orEmpty()
    val last = points.lastOrNull { it.tps != null }
    val tiles = listOfNotNull(
        status?.playersOnline?.takeIf { online }?.let { n ->
            Tile(
                t("overview.players"),
                status?.maxPlayers?.let { vm.strings.t("servers.players_of", "n" to n, "max" to it) } ?: n.toString(),
                null,
                points.mapNotNull { it.players },
            )
        },
        last?.tps?.takeIf { online }?.let { tps ->
            Tile(
                t("overview.speed"),
                "${Display.fixed(tps, 1)} ${t("overview.speed_unit")}",
                last?.mspt?.let { t("overview.mspt_now", "ms" to Display.fixed(it, 0)) }.takeIf { technical },
                points.mapNotNull { it.tps },
            )
        },
        Display.memory(perf?.current?.procRamMb)?.takeIf { online }?.let { used ->
            Tile(
                t("overview.memory"),
                used,
                Display.memory(perf?.memoryLimitMb)?.let { t("overview.of_limit", "limit" to it) },
                points.mapNotNull { it.procRamMb },
            )
        },
        perf?.current?.cpuPercent?.let { cpu ->
            Tile(t("overview.cpu"), Display.pct(vm.strings, cpu), t("overview.cpu_note"), points.mapNotNull { it.cpuPercent })
        },
    )
    if (tiles.isEmpty()) return
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        for (pair in tiles.chunked(2)) {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                for (tile in pair) StatTile(tile, technical, Modifier.weight(1f))
                if (pair.size == 1) Box(Modifier.weight(1f))
            }
        }
    }
}

private class Tile(val name: String, val value: String, val note: String?, val line: List<Double>)

@Composable
private fun StatTile(tile: Tile, technical: Boolean, modifier: Modifier) {
    val colors = LocalColors.current
    val type = LocalType.current
    Surface(
        color = colors.surface,
        shape = RoundedCornerShape(14.dp),
        border = androidx.compose.foundation.BorderStroke(1.dp, colors.edge),
        modifier = modifier.semantics(mergeDescendants = true) {},
    ) {
        Column(Modifier.padding(14.dp)) {
            Text(tile.name, style = type.small, color = colors.text2)
            Text(tile.value, style = type.h2, color = colors.text)
            tile.note?.let { Text(it, style = type.small, color = colors.text3) }
            // Technical draws the last hours as a small line.
            if (technical && tile.line.size > 1) Spark(tile.line, Modifier.padding(top = 6.dp).fillMaxWidth().height(22.dp))
        }
    }
}

@Composable
private fun Spark(values: List<Double>, modifier: Modifier) {
    val color = LocalColors.current.accent
    Canvas(modifier) {
        val low = values.min()
        val span = (values.max() - low).takeIf { it > 0 } ?: 1.0
        val path = Path()
        values.forEachIndexed { i, v ->
            val p = Offset(size.width * i / (values.size - 1), (size.height * (1 - (v - low) / span)).toFloat())
            if (i == 0) path.moveTo(p.x, p.y) else path.lineTo(p.x, p.y)
        }
        drawPath(path, color, style = Stroke(width = 1.5.dp.toPx()))
    }
}

/** A white box with a thin edge, for one card's lines. */
@Composable
private fun Panel(content: @Composable () -> Unit) {
    val colors = LocalColors.current
    Surface(
        color = colors.surface,
        shape = RoundedCornerShape(14.dp),
        border = androidx.compose.foundation.BorderStroke(1.dp, colors.edge),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
    ) {
        Column(Modifier.padding(16.dp)) { content() }
    }
}
