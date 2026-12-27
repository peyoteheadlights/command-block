package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Backup
import io.github.peyoteheadlights.mcsc.core.Backups
import io.github.peyoteheadlights.mcsc.core.BackupSize
import io.github.peyoteheadlights.mcsc.core.ChangeList
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.FolderPicker
import io.github.peyoteheadlights.mcsc.core.Offsite
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.Tone
import io.github.peyoteheadlights.mcsc.core.UndoRedo
import io.github.peyoteheadlights.mcsc.core.WorldImport
import io.github.peyoteheadlights.mcsc.core.WorldPoint
import io.github.peyoteheadlights.mcsc.core.WorldRestore
import io.github.peyoteheadlights.mcsc.core.WorldTimeline

/** A button in a row of them. */
data class Press(val label: String, val onClick: () -> Unit, val danger: Boolean = false, val enabled: Boolean = true)

/** A row of buttons under a card's text, wrapping on a narrow phone. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun Presses(presses: List<Press>) {
    if (presses.isEmpty()) return
    val colors = LocalColors.current
    FlowRow(
        Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 10.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for (press in presses) {
            OutlinedButton(
                onClick = press.onClick,
                enabled = press.enabled,
                colors = ButtonDefaults.outlinedButtonColors(contentColor = if (press.danger) colors.danger else colors.accentInk),
            ) { Text(press.label) }
        }
    }
}

/** What the last button did, read out to screen readers too. */
@Composable
fun SaidNote(said: Said?) {
    val colors = LocalColors.current
    if (said == null) return
    Note(
        said.text,
        color = if (said.good) colors.success else colors.danger,
        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
    )
}

/** A thing to confirm, with its title, words and button. */
private data class Confirming(val title: String, val body: String, val confirm: String, val run: () -> Unit)

/**
 * Back up now, Save world, Undo and Redo, every backup with
 * Check, Download, Restore and Delete, the second copy off the PC, and the
 * worlds. A download goes to a file the person picks, with the sign-in in
 * a header; nothing else ever leaves the PC.
 */
@Composable
fun BackupsScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onRestoreWorld: () -> Unit, toWorld: Boolean = false) {
    val world = vm.pages(serverId).world
    val strings = vm.strings
    val serverName = vm.servers.list.firstOrNull { it.id == serverId }?.name ?: serverId
    var asking by remember { mutableStateOf<Confirming?>(null) }
    var picking by remember { mutableStateOf(false) }
    // The backup waiting for the picker: id, name and size, kept if the
    // screen is rebuilt (the phone turned) while the picker is open.
    var saving by rememberSaveable { mutableStateOf<Triple<Long, String, Long?>?>(null) }
    val save = rememberZipSaver { open, discard ->
        val waiting = saving
        saving = null
        if (waiting == null) {
            // Nothing to put in the file the picker just made: remove it.
            discard()
        } else {
            val (id, name, size) = waiting
            world.download(Backup(id = id, name = name, sizeBytes = size), open, discard, strings)
        }
    }
    LaunchedEffect(serverId) {
        world.loadBackups()
        if (vm.canDo(Permissions.SETTINGS_SERVER)) world.loadSize()
    }
    val download = { backup: Backup ->
        saving = Triple(backup.id, backup.name, backup.sizeBytes)
        save(backup.name)
    }
    val askDelete = { backup: Backup ->
        asking = Confirming(
            strings.t("backups.delete_title", "name" to backup.name),
            strings.t("backups.delete_body"),
            strings.t("backups.delete_confirm"),
        ) { world.delete(backup, strings) }
    }
    val askEmpty = {
        asking = Confirming(strings.t("cleanup.empty_title"), strings.t("cleanup.empty_body"), strings.t("cleanup.empty")) {
            world.cleanupEmpty(strings)
        }
    }
    val dialogs: @Composable () -> Unit = {
        if (picking) {
            FolderPickerDialog(vm, t("offsite.pick_title"), world.offsite?.directory, onPick = {
                picking = false
                world.setOffsite(it, strings)
            }, onDismiss = { picking = false })
        }
        asking?.let { ask ->
            Confirm(ask.title, ask.body, ask.confirm, danger = true, onConfirm = {
                asking = null
                ask.run()
            }, onDismiss = { asking = null })
        }
        world.moving?.let { ask ->
            val (title, body) = ChangeList.ask(strings, ask.direction, ask.change, rememberNow())
            StartAfterDialog(title, body, t("changes.${ask.direction}"), onConfirm = { world.move(it, strings) }, onDismiss = world::cancelMove)
        }
    }
    if (compactPhone()) {
        BackupsPage(vm, serverId, onBack, toWorld, download, askDelete, askEmpty, onChoose = { picking = true }, dialogs)
        return
    }

    ServerFrame(
        vm, serverId,
        title = t("page.backups"),
        onBack = onBack,
        refreshing = false,
        onRefresh = world::loadBackups,
        overlay = {
            dialogs()
            world.restoring?.let { ask ->
                RestoreDialog(vm, ask.backup, ask.willHappen, onRestore = { world.restore(it, strings) }, onDismiss = world::cancelRestore)
            }
        },
    ) {
        val busy = world.busy
        item {
            Presses(
                listOfNotNull(
                    Press(t(if (busy == "backup") "backup.working" else "action.back_up_now"), { world.backUp(strings) }, enabled = busy == null)
                        .takeIf { vm.canDo(Permissions.BACKUPS_CREATE) },
                    Press(t("backups.save_world"), { world.saveWorld(strings) }, enabled = busy == null)
                        .takeIf { vm.canControl() },
                ),
            )
        }
        item { SaidNote(world.said) }
        world.downloading?.let { (name, done, size) ->
            item { DownloadingNote(vm, name, done, size) }
        }
        world.changes?.takeIf { it.undo.isNotEmpty() || it.redo.isNotEmpty() }?.let { lists ->
            item { UndoRedoCard(vm, world, lists, busy) }
        }

        item { SectionTitle(t("backups.list")) }
        val list = world.backups
        emptyOrProblem(Read(list.value?.backups, list.problem, list.loading), "backups.none", "backups.none_hint", onRetry = world::loadBackups)
        items(list.value?.backups.orEmpty(), key = { it.id }) { backup ->
            BackupCard(vm, backup, world.offsite, busy,
                onCheck = { world.check(backup, strings) },
                onDownload = { download(backup) },
                onRestore = { world.askRestore(backup, strings) },
                onCopy = { world.copyAgain(backup, strings) },
                onKeep = { world.keep(backup, backup.kept != true, strings) },
                onOpen = { world.openAsServer(backup, serverName, strings) },
                onDelete = { askDelete(backup) },
            )
        }
        Backups.keeping(strings, list.value?.retention)?.let { item { Note(it, color = LocalColors.current.text3) } }

        if (vm.canDo(Permissions.SETTINGS_SERVER)) leftOutCard(vm, world, busy)
        if (vm.canDo(Permissions.BACKUPS_DELETE)) cleanupCard(vm, world, busy, onEmpty = askEmpty)

        item { SectionTitle(t("page.world")) }
        item { Card { Item(t("world.lead"), onClick = onRestoreWorld) } }

        offsiteCard(vm, world.offsite, busy, onChoose = { picking = true }) { world.offsiteOff(strings) }
        worldsCard(vm, world)
    }
}

@Composable
private fun DownloadingNote(vm: AppViewModel, name: String, done: Long, size: Long?) {
    val share = if (size != null && size > 0) " ${done * 100 / size}%" else " " + Display.bytes(vm.strings, done)
    Note(t("mobile.backups.downloading", "name" to name) + share)
}

/**
 * Backups on a phone held upright: the page title, Back up now, the
 * backups as rows with Restore at their end, then Restore world with
 * every point the world can go back to, the second copy and the worlds.
 * On phones the world route opens this page scrolled to Restore world.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun BackupsPage(
    vm: AppViewModel,
    serverId: String,
    onBack: () -> Unit,
    toWorld: Boolean,
    download: (Backup) -> Unit,
    askDelete: (Backup) -> Unit,
    askEmpty: () -> Unit,
    onChoose: () -> Unit,
    dialogs: @Composable () -> Unit,
) {
    val world = vm.pages(serverId).world
    val strings = vm.strings
    val colors = LocalColors.current
    val serverName = vm.servers.list.firstOrNull { it.id == serverId }?.name ?: serverId
    val part = rememberWorldPart(vm, serverId, world)
    var open by rememberSaveable { mutableStateOf<Long?>(null) }
    var changesOpen by rememberSaveable { mutableStateOf(false) }
    val busy = world.busy
    val canRestore = vm.canDo(Permissions.BACKUPS_RESTORE)
    val backups = world.backups
    val timeline = world.timeline
    val lists = world.changes?.takeIf { it.undo.isNotEmpty() || it.redo.isNotEmpty() }

    // Each part of the page is one row of the list, so the page knows
    // where Restore world starts and can open there.
    val parts = buildList<Pair<String, @Composable () -> Unit>> {
        add("title" to @Composable { PageTitle(t("page.backups")) })
        add("buttons" to @Composable {
            Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (vm.canDo(Permissions.BACKUPS_CREATE)) {
                    CbButton(
                        t(if (busy == "backup") "backup.working" else "action.back_up_now"), { world.backUp(strings) },
                        Modifier.fillMaxWidth(), icon = CbIcons.backup, big = true, enabled = busy == null,
                    )
                }
                if (vm.canControl()) {
                    CbButton(t("backups.save_world"), { world.saveWorld(strings) }, Modifier.fillMaxWidth(), ButtonKind.TONAL, enabled = busy == null)
                }
            }
        })
        add("said" to @Composable {
            SaidNote(world.said)
            if (world.said?.undo == true && canRestore) {
                Presses(listOf(Press(t("changes.undo"), { world.askMove("undo") }, danger = true, enabled = busy == null && world.changes != null)))
            }
            world.downloading?.let { (name, done, size) -> DownloadingNote(vm, name, done, size) }
        })
        add("backups" to @Composable {
            SectionHeading(t("backups.list"))
            val list = backups.value?.backups
            when {
                backups.problem != null -> ProblemNote(backups.problem, world::loadBackups)
                list == null -> Note(t("mobile.common.loading"))
                list.isEmpty() -> ListGroup(rows = listOf { ListRow(t("backups.none")) })
                else -> ListGroup(rows = list.map { backup ->
                    @Composable {
                        BackupRow(vm, backup, busy, canRestore, onOpen = { open = backup.id }) { world.askRestore(backup, strings) }
                    }
                })
            }
            Backups.keeping(strings, backups.value?.retention)?.let { Note(it, color = colors.text3) }
        })
        add("world" to @Composable {
            SectionHeading(t("page.world"), lists?.let { t("changes.title") }) { changesOpen = true }
            WorldRows(vm, world, timeline, canRestore, part.asks)
        })
        add("offsite" to @Composable {
            SectionHeading(t("offsite.title"))
            OffsiteRow(vm, world.offsite, busy, onChoose) { world.offsiteOff(strings) }
        })
        world.worlds.value?.worlds?.let { worlds ->
            add("worlds" to @Composable {
                SectionHeading(t("backups.worlds"))
                val now = rememberNow()
                ListGroup(rows = worlds.map { w -> @Composable {
                    ListRow(
                        w.label,
                        if (!w.exists) t("backups.world_missing") else t("backups.col_modified") + ": " + Display.dateTime(strings, w.modified),
                        trailing = if (vm.technical) {
                            { Text(Display.bytes(strings, w.sizeBytes), style = LocalType.current.small, color = colors.text2) }
                        } else null,
                    )
                    if (vm.technical) {
                        val last = w.lastBackup?.createdAt?.let { Display.ago(strings, it, now) } ?: t("time.never")
                        Note(t("backups.col_last_backup") + ": " + last, color = colors.text3)
                    }
                } })
            })
        }
    }
    val worldAt = parts.indexOfFirst { it.first == "world" }
    val listState = rememberLazyListState()
    // Opened on the world route: go to Restore world once the backups
    // above it are in, so the page doesn't jump after.
    var arrived by rememberSaveable { mutableStateOf(!toWorld) }
    val ready = backups.value != null || backups.problem != null
    LaunchedEffect(arrived, ready) {
        if (!arrived && ready) {
            listState.scrollToItem(worldAt)
            arrived = true
        }
    }

    ServerFrame(
        vm, serverId, "", onBack,
        refreshing = false,
        onRefresh = {
            world.loadBackups()
            world.loadTimeline()
        },
        listState = listState,
        overlay = {
            dialogs()
            WorldDialogs(vm, serverId, world, part.asks)
            world.restoring?.let { ask ->
                RestoreSheet(vm, ask.backup, ask.willHappen, onRestore = { world.restore(it, strings) }, onDismiss = world::cancelRestore)
            }
            val backup = backups.value?.backups?.firstOrNull { it.id == open }
            if (backup != null) {
                BackupSheet(vm, backup, world.offsite, busy, onDismiss = { open = null }) { action ->
                    open = null
                    when (action) {
                        "check" -> world.check(backup, strings)
                        "download" -> download(backup)
                        "copy" -> world.copyAgain(backup, strings)
                        "keep" -> world.keep(backup, backup.kept != true, strings)
                        "open" -> world.openAsServer(backup, serverName, strings)
                        "delete" -> askDelete(backup)
                    }
                }
            }
            if (changesOpen && lists != null && world.moving == null) {
                CbBottomSheet(onDismiss = { changesOpen = false }) {
                    Column(Modifier.padding(bottom = 28.dp)) {
                        Text(
                            t("changes.title"), style = LocalType.current.h1, color = colors.text,
                            modifier = Modifier.padding(horizontal = 20.dp).semantics { heading() },
                        )
                        UndoRedoLines(vm, world, lists, busy)
                    }
                }
            }
        },
    ) {
        parts.forEach { (key, part) -> item(key) { part() } }
        worldImportCards(vm, world, timeline.value, part.bedrock, part.actions, leads = false)
        if (vm.canDo(Permissions.SETTINGS_SERVER)) leftOutCard(vm, world, busy, leads = false)
        if (vm.canDo(Permissions.BACKUPS_DELETE)) cleanupCard(vm, world, busy, onEmpty = askEmpty, leads = false)
    }
}

/** One backup: when, its size, Restore at its end; the row opens the rest. */
@Composable
private fun BackupRow(vm: AppViewModel, backup: Backup, busy: String?, canRestore: Boolean, onOpen: () -> Unit, onRestore: () -> Unit) {
    val strings = vm.strings
    val status = Backups.status(backup.status)
    val date = Display.dateTime(strings, backup.createdAt)
    val restoreLabel = t("backups.restore") + ", " + date
    ListRow(
        date,
        listOfNotNull(
            Display.bytes(strings, backup.sizeBytes),
            backup.includes?.takeIf { vm.technical },
            t("backups.kept").takeIf { backup.kept == true && backup.kind != "season" },
            t(status.key).takeIf { status.tone != Tone.SUCCESS },
        ).joinToString(" · "),
        onClick = onOpen,
        trailing = if (canRestore && Backups.onDisk(backup)) {
            {
                CbButton(
                    t(if (busy == "restore:${backup.id}") "mobile.backups.restore_working" else "backups.restore"),
                    onRestore,
                    Modifier.semantics { contentDescription = restoreLabel },
                    kind = ButtonKind.TONAL,
                    enabled = busy == null,
                )
            }
        } else null,
    )
}

/** One backup's other buttons, under its date: Check, Download, a second copy, Keep, Open as a server, Delete. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun BackupSheet(vm: AppViewModel, backup: Backup, offsite: Offsite?, busy: String?, onDismiss: () -> Unit, press: (String) -> Unit) {
    val strings = vm.strings
    val colors = LocalColors.current
    val type = LocalType.current
    val kind = Backups.kind(backup.kind)?.let { t(it.key) } ?: backup.kind ?: t("value.unknown")
    val (copyText, copyTone) = Backups.copy(strings, backup.copy)
    val idle = busy == null
    val buttons = listOfNotNull(
        ("check" to t(if (busy == "check:${backup.id}") "backups.checking" else "backups.verify")),
        ("download" to t("backups.download")).takeIf { vm.canDo(Permissions.BACKUPS_DOWNLOAD) && Backups.onDisk(backup) },
        ("copy" to t(if (busy == "copy:${backup.id}") "offsite.copying" else "offsite.copy_now"))
            .takeIf { Backups.canCopyAgain(backup, offsite, vm.canDo(Permissions.BACKUPS_CREATE)) },
        ("keep" to t(if (backup.kept == true) "backups.unkeep" else "backups.keep"))
            .takeIf { Backups.canKeep(backup, vm.canDo(Permissions.BACKUPS_DELETE)) },
        ("open" to t(if (backup.kind == "season") "season.open" else "backups.open_as_server"))
            .takeIf { Backups.canOpenAsServer(backup, vm.canDo(Permissions.SERVERS_MANAGE)) },
    )
    CbBottomSheet(onDismiss) {
        Column(Modifier.padding(start = 20.dp, end = 20.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.semantics(mergeDescendants = true) {}) {
                Text(
                    if (vm.technical) backup.name else Display.dateTime(strings, backup.createdAt),
                    style = type.h1, color = colors.text, modifier = Modifier.semantics { heading() },
                )
                Text(
                    listOfNotNull(kind, t(Backups.status(backup.status).key), Display.bytes(strings, backup.sizeBytes)).joinToString(" · "),
                    style = type.small, color = colors.text2,
                )
                Text(
                    t("offsite.col") + ": " + copyText,
                    style = type.small, color = if (copyTone == Tone.NEUTRAL) colors.text2 else colors.tone(copyTone),
                )
            }
            for ((action, label) in buttons) {
                CbButton(label, { press(action) }, Modifier.fillMaxWidth(), ButtonKind.TONAL, big = true, enabled = idle)
            }
            if (vm.canDo(Permissions.BACKUPS_DELETE)) {
                CbButton(t("backups.delete"), { press("delete") }, Modifier.fillMaxWidth(), ButtonKind.DANGER, big = true, enabled = idle)
            }
        }
    }
}

/** Restore backup? as a sheet: when and how big, what the agent will do, "start the server after", then yes or no. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun RestoreSheet(vm: AppViewModel, backup: Backup, willHappen: List<String>, onRestore: (Boolean) -> Unit, onDismiss: () -> Unit) {
    val strings = vm.strings
    val colors = LocalColors.current
    val type = LocalType.current
    var startAfter by remember { mutableStateOf(false) }
    CbBottomSheet(onDismiss) {
        Column(Modifier.padding(bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Column(Modifier.padding(horizontal = 20.dp).semantics(mergeDescendants = true) {}) {
                Text(t("backups.restore_title"), style = type.h1, color = colors.text, modifier = Modifier.semantics { heading() })
                Text(
                    listOfNotNull(Display.dateTime(strings, backup.createdAt), Display.bytes(strings, backup.sizeBytes)).joinToString(" · "),
                    style = type.small, color = colors.text2,
                )
                for (step in willHappen) Text("• $step", style = type.body, color = colors.text, modifier = Modifier.padding(top = 6.dp))
            }
            ListGroup(rows = listOf { SwitchRow(t("backups.start_after"), startAfter) { startAfter = it } })
            Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                CbButton(t("backups.restore_confirm"), { onRestore(startAfter) }, Modifier.fillMaxWidth(), ButtonKind.DANGER, big = true)
                CbButton(t("mobile.common.cancel"), onDismiss, Modifier.fillMaxWidth(), ButtonKind.PLAIN, big = true)
            }
        }
    }
}

/** Every point the world can go back to, as rows with Restore at their end. */
@Composable
private fun WorldRows(vm: AppViewModel, world: WorldPages, read: Read<WorldTimeline>, canRestore: Boolean, asks: WorldAsks) {
    val strings = vm.strings
    val colors = LocalColors.current
    val now = rememberNow()
    val timeline = read.value
    val problem = read.problem
    when {
        problem != null -> ProblemNote(problem, world::loadTimeline)
        timeline == null -> Note(t("mobile.common.loading"))
        timeline.points.isEmpty() -> ListGroup(rows = listOf { ListRow(t("world.none")) })
        else -> {
            WorldRestore.blocked(strings, timeline)?.let { Note(it, color = colors.warning) }
            ListGroup(rows = timeline.points.map { point ->
                @Composable {
                    ListRow(
                        WorldRestore.whenLabel(strings, point.createdAt, now),
                        listOfNotNull(
                            WorldRestore.lossLine(strings, point),
                            t("world.tag_safety").takeIf { point.kind == "safety" },
                            t("backup.unchecked").takeIf { !point.checked },
                            "${point.name} · ${Display.bytes(strings, point.sizeBytes)}".takeIf { vm.technical },
                        ).joinToString(" · "),
                        trailing = if (canRestore && point.checked) {
                            {
                                CbButton(
                                    t(if (world.busy == "world:${point.backupId}") "world.working" else "backups.restore"),
                                    { asks.point = point },
                                    kind = ButtonKind.TONAL,
                                    enabled = world.busy == null && timeline.canRestore,
                                )
                            }
                        } else null,
                    )
                }
            })
        }
    }
}

/** The second copy off this PC as one row, its button at the end. */
@Composable
private fun OffsiteRow(vm: AppViewModel, offsite: Offsite?, busy: String?, onChoose: () -> Unit, onTurnOff: () -> Unit) {
    val colors = LocalColors.current
    val canEdit = vm.canDo(Permissions.PC_SETTINGS)
    val canPick = canEdit && FolderPicker.allowed(vm.me)
    val folder = offsite?.directory.orEmpty()
    val line = when {
        offsite == null -> t("value.unknown")
        folder.isEmpty() -> t("offsite.off")
        offsite.unavailable != null -> t("offsite.folder_unavailable", "folder" to folder, "reason" to offsite.unavailable)
        else -> t("offsite.folder_ok", "folder" to folder)
    }
    val rows = listOfNotNull<@Composable () -> Unit>(
        {
            ListRow(
                line,
                offsite?.subfolder?.takeIf { vm.technical },
                leading = { Icon(CbIcons.cloud, contentDescription = null, tint = if (offsite?.unavailable != null) colors.warning else colors.accentInk) },
                trailing = if (canPick && offsite != null) {
                    { CbButton(t(if (folder.isEmpty()) "offsite.choose" else "offsite.change"), onChoose, kind = ButtonKind.TONAL, enabled = busy == null) }
                } else null,
            )
        },
        (@Composable {
            ListRow(
                t(if (busy == "offsite") "action.saving" else "offsite.turn_off"),
                onClick = onTurnOff.takeIf { busy == null },
            )
        }).takeIf { canEdit && folder.isNotEmpty() },
    )
    ListGroup(rows = rows)
    if (canEdit && !canPick) Note(t("mobile.offsite.choose_on_pc"), color = colors.text3)
}

/** The Undo and Redo lists (changesCard in backups.js): the newest change,
 * the one undone last, and the next few Undo would go on to. */
@Composable
private fun UndoRedoCard(vm: AppViewModel, world: WorldPages, lists: UndoRedo, busy: String?) {
    Column {
        SectionTitle(t("changes.title"))
        Card { UndoRedoLines(vm, world, lists, busy) }
    }
}

/** What Undo and Redo would do next, and their buttons. */
@Composable
private fun UndoRedoLines(vm: AppViewModel, world: WorldPages, lists: UndoRedo, busy: String?) {
    val strings = vm.strings
    val colors = LocalColors.current
    val now = rememberNow()
    val canRestore = vm.canDo(Permissions.BACKUPS_RESTORE)
    Column {
        Note(ChangeList.next(strings, lists, now), color = colors.text, modifier = Modifier.padding(top = 10.dp))
        ChangeList.nextRedo(strings, lists, now)?.let { Note(it, color = colors.text) }
        val later = ChangeList.later(strings, lists, now)
        if (later.isNotEmpty()) Note(t("changes.then") + "\n" + later.joinToString("\n") { "• $it" })
        val laterRedo = ChangeList.laterRedo(strings, lists, now)
        if (laterRedo.isNotEmpty()) Note(t("mobile.changes.then_redo") + "\n" + laterRedo.joinToString("\n") { "• $it" })
        lists.blockedBy?.let { Note(t("world.busy", "job" to it), color = colors.warning) }
        if (canRestore) {
            Presses(
                listOf(
                    Press(t("changes.undo"), { world.askMove("undo") }, danger = true,
                        enabled = busy == null && ChangeList.canMove(lists, "undo", canRestore)),
                    Press(t("changes.redo"), { world.askMove("redo") }, danger = true,
                        enabled = busy == null && ChangeList.canMove(lists, "redo", canRestore)),
                ),
            )
        }
    }
}

@Composable
private fun BackupCard(
    vm: AppViewModel,
    backup: Backup,
    offsite: Offsite?,
    busy: String?,
    onCheck: () -> Unit,
    onDownload: () -> Unit,
    onRestore: () -> Unit,
    onCopy: () -> Unit,
    onKeep: () -> Unit,
    onOpen: () -> Unit,
    onDelete: () -> Unit,
) {
    val strings = vm.strings
    val colors = LocalColors.current
    val kind = Backups.kind(backup.kind)?.let { t(it.key) } ?: backup.kind ?: t("value.unknown")
    val status = Backups.status(backup.status)
    val (copyText, copyTone) = Backups.copy(strings, backup.copy)
    val idle = busy == null
    Card {
        Item(
            if (vm.technical) backup.name else Display.dateTime(strings, backup.createdAt),
            subtitle = listOfNotNull(
                kind,
                t("backups.kept").takeIf { backup.kept == true && backup.kind != "season" },
                t(status.key),
                Display.bytes(strings, backup.sizeBytes),
                Display.dateTime(strings, backup.createdAt).takeIf { vm.technical },
            ).joinToString(" · "),
        )
        Note(t("offsite.col") + ": " + copyText, color = if (copyTone == Tone.NEUTRAL) colors.text2 else colors.tone(copyTone))
        Presses(
            listOfNotNull(
                Press(t(if (busy == "check:${backup.id}") "backups.checking" else "backups.verify"), onCheck, enabled = idle),
                Press(t("backups.download"), onDownload, enabled = idle)
                    .takeIf { vm.canDo(Permissions.BACKUPS_DOWNLOAD) && Backups.onDisk(backup) },
                Press(t(if (busy == "restore:${backup.id}") "mobile.backups.restore_working" else "backups.restore"), onRestore, enabled = idle)
                    .takeIf { vm.canDo(Permissions.BACKUPS_RESTORE) && Backups.onDisk(backup) },
                Press(t(if (busy == "copy:${backup.id}") "offsite.copying" else "offsite.copy_now"), onCopy, enabled = idle)
                    .takeIf { Backups.canCopyAgain(backup, offsite, vm.canDo(Permissions.BACKUPS_CREATE)) },
                Press(t(if (backup.kept == true) "backups.unkeep" else "backups.keep"), onKeep, enabled = idle)
                    .takeIf { Backups.canKeep(backup, vm.canDo(Permissions.BACKUPS_DELETE)) },
                Press(t(if (backup.kind == "season") "season.open" else "backups.open_as_server"), onOpen, enabled = idle)
                    .takeIf { Backups.canOpenAsServer(backup, vm.canDo(Permissions.SERVERS_MANAGE)) },
                Press(t("backups.delete"), onDelete, danger = true, enabled = idle)
                    .takeIf { vm.canDo(Permissions.BACKUPS_DELETE) },
            ),
        )
    }
}

/** Undo or Redo: what goes back and what would be lost, "start the server after", then yes or no. */
@Composable
private fun StartAfterDialog(title: String, body: String, confirm: String, onConfirm: (Boolean) -> Unit, onDismiss: () -> Unit) {
    val colors = LocalColors.current
    var startAfter by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column {
                Text(body)
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 10.dp)) {
                    Checkbox(checked = startAfter, onCheckedChange = { startAfter = it })
                    Text(t("backups.start_after"))
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { onConfirm(startAfter) }, colors = ButtonDefaults.textButtonColors(contentColor = colors.danger)) {
                Text(confirm)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("mobile.common.cancel")) } },
        containerColor = colors.float,
        titleContentColor = colors.text,
        textContentColor = colors.text2,
    )
}

/** What the agent says a restore will do, "start the server after", then yes or no. */
@Composable
private fun RestoreDialog(vm: AppViewModel, backup: Backup, willHappen: List<String>, onRestore: (Boolean) -> Unit, onDismiss: () -> Unit) {
    val colors = LocalColors.current
    var startAfter by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t("backups.restore_title")) },
        text = {
            Column {
                Text(t("backups.restore_question", "name" to backup.name, "when" to Display.dateTime(vm.strings, backup.createdAt)))
                for (step in willHappen) Text("• $step", modifier = Modifier.padding(top = 6.dp))
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 10.dp)) {
                    Checkbox(checked = startAfter, onCheckedChange = { startAfter = it })
                    Text(t("backups.start_after"))
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { onRestore(startAfter) }, colors = ButtonDefaults.textButtonColors(contentColor = colors.danger)) {
                Text(t("backups.restore_confirm"))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("mobile.common.cancel")) } },
        containerColor = colors.float,
        titleContentColor = colors.text,
        textContentColor = colors.text2,
    )
}

private fun LazyListScope.offsiteCard(vm: AppViewModel, offsite: Offsite?, busy: String?, onChoose: () -> Unit, onTurnOff: () -> Unit) {
    item { SectionTitle(t("offsite.title")) }
    item {
        val colors = LocalColors.current
        val canEdit = vm.canDo(Permissions.PC_SETTINGS)
        Card {
            Note(t("offsite.lead"), color = colors.text, modifier = Modifier.padding(top = 10.dp))
            val folder = offsite?.directory.orEmpty()
            when {
                offsite == null -> Note(t("value.unknown"))
                folder.isEmpty() -> Note(t("offsite.off"))
                offsite.unavailable != null ->
                    Note(t("offsite.folder_unavailable", "folder" to folder, "reason" to offsite.unavailable), color = colors.warning)
                else -> Note(t("offsite.folder_ok", "folder" to folder))
            }
            if (vm.technical) offsite?.subfolder?.let { Note(it, color = colors.text3) }
            // Choosing a folder needs the PC folder picker, which is the owner's.
            val canPick = canEdit && FolderPicker.allowed(vm.me)
            if (canEdit && !canPick) Note(t("mobile.offsite.choose_on_pc"), color = colors.text3)
            if (canEdit && offsite != null) {
                Presses(
                    listOfNotNull(
                        Press(t(if (folder.isEmpty()) "offsite.choose" else "offsite.change"), onChoose, enabled = busy == null).takeIf { canPick },
                        Press(t(if (busy == "offsite") "action.saving" else "offsite.turn_off"), onTurnOff, enabled = busy == null)
                            .takeIf { folder.isNotEmpty() },
                    ),
                )
            }
        }
    }
}

/** Left out of backups: what a backup weighs now, each folder left out
 * with "Back it up again", and map tiles that could be left out. */
private fun LazyListScope.leftOutCard(vm: AppViewModel, world: WorldPages, busy: String?, leads: Boolean = true) {
    item { SectionTitle(t("leftout.title")) }
    item {
        val strings = vm.strings
        val colors = LocalColors.current
        val size: BackupSize? = world.size.value
        var typed by rememberSaveable { mutableStateOf("") }
        Card {
            if (leads) Note(t("leftout.lead"), color = colors.text, modifier = Modifier.padding(top = 10.dp))
            when {
                size != null -> Note(
                    t("leftout.size", "size" to Display.bytes(strings, size.totalBytes), "free" to Display.bytes(strings, size.freeBytes)),
                    color = colors.text,
                )
                world.size.loading -> Note(t("leftout.measuring"))
                else -> world.size.problem?.let { Note(it.text(strings), color = colors.danger) }
            }
            if (size != null && size.excluded.isEmpty()) Note(t("leftout.none"))
            for (folder in size?.excluded.orEmpty()) {
                Item(folder.path, subtitle = Display.bytes(strings, folder.sizeBytes))
                Presses(listOf(Press(t("leftout.put_back"), { world.saveExcludes(Backups.excludes(size, remove = folder.path), strings) }, enabled = busy == null)))
            }
            for (tip in size?.suggested.orEmpty()) {
                Item(t("leftout.suggest", "name" to (tip.name ?: ""), "path" to tip.path, "size" to Display.bytes(strings, tip.sizeBytes)))
                Presses(listOf(Press(t("leftout.leave_out"), { world.saveExcludes(Backups.excludes(size, add = tip.path), strings) }, enabled = busy == null)))
            }
            if (vm.technical && size != null) {
                OutlinedTextField(
                    value = typed,
                    onValueChange = { typed = it },
                    label = { Text(t("leftout.path_hint")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                )
                Presses(listOf(Press(t("leftout.leave_out"), {
                    world.saveExcludes(Backups.excludes(size, add = typed), strings)
                    typed = ""
                }, enabled = busy == null && typed.isNotBlank())))
            }
            Presses(listOf(Press(t("leftout.measure"), world::loadSize, enabled = !world.size.loading)))
        }
    }
}

/** Clean up: shown first, ticked, moved to the bin; Undo and Empty now. */
private fun LazyListScope.cleanupCard(vm: AppViewModel, world: WorldPages, busy: String?, onEmpty: () -> Unit, leads: Boolean = true) {
    item { SectionTitle(t("cleanup.title")) }
    item {
        val strings = vm.strings
        val colors = LocalColors.current
        val found = world.cleanup.value
        Card {
            if (leads) Note(t("cleanup.lead", "days" to 7), color = colors.text, modifier = Modifier.padding(top = 10.dp))
            world.cleanup.problem?.let { Note(it.text(strings), color = colors.danger) }
            if (found != null && found.items.isEmpty()) Note(t("cleanup.nothing"))
            for (item in found?.items.orEmpty()) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 8.dp)) {
                    Checkbox(
                        checked = item.path in world.picked,
                        onCheckedChange = { on -> world.picked = if (on) world.picked + item.path else world.picked - item.path },
                    )
                    Text(Backups.cleanupLine(strings, item, vm.technical), color = colors.text)
                }
            }
            if (found?.dimensionsChecked == false) Note(t("cleanup.dimensions_unknown"), color = colors.text3)
            val bin = found?.bin.orEmpty()
            if (bin.isNotEmpty()) {
                val until = bin.mapNotNull { it.emptiesAt }.minOrNull()
                Note(t("cleanup.bin", "size" to Display.bytes(strings, bin.sumOf { it.sizeBytes ?: 0L }), "when" to Display.dateTime(strings, until)))
            }
            Presses(
                listOfNotNull(
                    Press(t("cleanup.look"), world::loadCleanup, enabled = busy == null && !world.cleanup.loading),
                    Press(t("cleanup.move"), { world.cleanUp(strings) }, enabled = busy == null && world.picked.isNotEmpty())
                        .takeIf { found?.items.orEmpty().isNotEmpty() },
                    Press(t("cleanup.undo_last"), { world.cleanupUndo(world.lastBatch ?: bin.first().batch, strings) }, enabled = busy == null)
                        .takeIf { bin.isNotEmpty() },
                    Press(t("cleanup.empty"), onEmpty, danger = true, enabled = busy == null).takeIf { bin.isNotEmpty() },
                ),
            )
        }
    }
}

private fun LazyListScope.worldsCard(vm: AppViewModel, world: WorldPages) {
    val read = world.worlds
    val worlds = read.value?.worlds ?: return
    item { SectionTitle(t("backups.worlds")) }
    item {
        val strings = vm.strings
        val now = rememberNow()
        Card {
            for (w in worlds) {
                val last = w.lastBackup?.createdAt?.let { Display.ago(strings, it, now) } ?: t("time.never")
                val lastText = if (vm.technical && w.lastBackup?.name != null) "${w.lastBackup?.name} ($last)" else last
                Item(
                    w.label,
                    subtitle = if (!w.exists) t("backups.world_missing")
                    else listOf(
                        Display.bytes(strings, w.sizeBytes),
                        t("backups.col_modified") + ": " + Display.dateTime(strings, w.modified),
                        t("backups.col_last_backup") + ": " + lastText,
                    ).joinToString(" · "),
                )
            }
        }
    }
}

/** What the Restore world part is asking about, for its dialogs. */
class WorldAsks {
    var point: WorldPoint? by mutableStateOf(null)
    var stopping by mutableStateOf(false)
    var pickingFolder by mutableStateOf(false)
    var season by mutableStateOf(false)
}

/** The Restore world part's reads and buttons: the points are read again
 * when the server starts or stops, since importing needs it off. */
class WorldPart(val asks: WorldAsks, val bedrock: Boolean, val actions: WorldImportActions)

@Composable
fun rememberWorldPart(vm: AppViewModel, serverId: String, world: WorldPages): WorldPart {
    val strings = vm.strings
    val context = LocalContext.current
    val asks = remember { WorldAsks() }
    val bedrock = vm.servers.list.firstOrNull { it.id == serverId }?.edition == "bedrock"
    val pickZip = rememberFilePicker { world.sendWorld(it, strings) }
    val state = vm.server[serverId]?.status?.state
    LaunchedEffect(serverId, state) { world.loadTimeline() }
    LaunchedEffect(serverId, bedrock) { if (!bedrock && WorldImport.canImport(vm.me)) world.loadSaves() }
    return WorldPart(
        asks, bedrock,
        WorldImportActions(
            pickZip = pickZip,
            pickFolder = { asks.pickingFolder = true },
            stop = { asks.stopping = true },
            newSeason = { asks.season = true },
            takeHome = {
                world.takeHome(sharedFolder(context, "world"), strings) { shareFile(context, it, strings.t("mobile.download.share_title")) }
            },
        ),
    )
}

/** The Restore world part's questions: go back to a point, stop first, new season, a folder, the world read. */
@Composable
fun WorldDialogs(vm: AppViewModel, serverId: String, world: WorldPages, asks: WorldAsks) {
    val strings = vm.strings
    val now = rememberNow()
    asks.point?.let { point ->
        Confirm(
            title = t("world.confirm_title", "when" to WorldRestore.whenLabel(strings, point.createdAt, now)),
            body = t("world.confirm_body", "loss" to WorldRestore.lossLine(strings, point)) + "\n\n" + t("world.confirm_safety"),
            confirm = t("world.confirm_action"),
            danger = true,
            onConfirm = {
                asks.point = null
                world.restoreWorld(point, strings)
            },
            onDismiss = { asks.point = null },
        )
    }
    if (asks.stopping) {
        Confirm(
            title = t("confirm.stop_title"),
            body = t("confirm.stop_body"),
            confirm = t("action.stop"),
            danger = true,
            onConfirm = {
                asks.stopping = false
                vm.act(serverId, "stop")
            },
            onDismiss = { asks.stopping = false },
        )
    }
    if (asks.season) {
        Confirm(
            title = t("season.confirm_title", "name" to (vm.servers.list.firstOrNull { it.id == serverId }?.name ?: serverId)),
            body = t("season.confirm_body"),
            confirm = t("season.button"),
            danger = true,
            onConfirm = {
                asks.season = false
                world.newSeason(strings)
            },
            onDismiss = { asks.season = false },
        )
    }
    if (asks.pickingFolder) {
        FolderPickerDialog(vm, t("import.pick_title"), null, onPick = {
            asks.pickingFolder = false
            world.pickWorldFolder(it, strings)
        }, onDismiss = { asks.pickingFolder = false })
    }
    world.worldRead?.let { read ->
        WorldReadDialog(vm, read, onReplace = { world.importWorld(strings) }, onCancel = world::forgetWorld)
    }
}

/**
 * Restore world: the world as it was at a point in time. Every point is a
 * backup the agent checked; going back makes a backup of the world as it
 * is now first, and the server has to be off. Upright phones show this as
 * a part of Backups instead.
 */
@Composable
fun WorldRestoreScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit) {
    val world = vm.pages(serverId).world
    val strings = vm.strings
    val part = rememberWorldPart(vm, serverId, world)

    ServerFrame(
        vm, serverId,
        title = t("page.world"),
        onBack = onBack,
        refreshing = false,
        onRefresh = world::loadTimeline,
        overlay = {
            WorldDialogs(vm, serverId, world, part.asks)
            world.moving?.let { ask ->
                val (title, body) = ChangeList.ask(strings, ask.direction, ask.change, rememberNow())
                StartAfterDialog(title, body, t("changes.${ask.direction}"), onConfirm = { world.move(it, strings) }, onDismiss = world::cancelMove)
            }
        },
    ) {
        item { Note(t("world.lead"), color = LocalColors.current.text, modifier = Modifier.padding(top = 8.dp)) }
        item { SaidNote(world.said) }
        if (world.said?.undo == true && vm.canDo(Permissions.BACKUPS_RESTORE)) item {
            Presses(listOf(Press(t("changes.undo"), { world.askMove("undo") }, danger = true, enabled = world.busy == null && world.changes != null)))
        }
        worldPoints(vm, world, part.asks)
        worldImportCards(vm, world, world.timeline.value, part.bedrock, part.actions)
    }
}

/** The points the world can go back to, each a checked backup. */
private fun LazyListScope.worldPoints(vm: AppViewModel, world: WorldPages, asks: WorldAsks) {
    val strings = vm.strings
    val read = world.timeline
    val timeline = read.value
    val problem = read.problem
    when {
        problem != null -> item { ProblemNote(problem, world::loadTimeline) }
        timeline == null -> item { Note(t("mobile.common.loading")) }
        timeline.points.isEmpty() -> item { Card { Item(t("world.none"), subtitle = t("world.none_hint")) } }
        else -> {
            WorldRestore.blocked(strings, timeline)?.let { why -> item { Note(why, color = LocalColors.current.warning) } }
            val canRestore = vm.canDo(Permissions.BACKUPS_RESTORE)
            items(timeline.points, key = { it.backupId }) { point ->
                val colors = LocalColors.current
                val now = rememberNow()
                val tags = listOfNotNull(
                    t("world.tag_safety").takeIf { point.kind == "safety" },
                    t("backup.unchecked").takeIf { !point.checked },
                )
                Card {
                    Item(
                        WorldRestore.whenLabel(strings, point.createdAt, now),
                        subtitle = (listOf(WorldRestore.lossLine(strings, point)) + tags).joinToString(" · "),
                    )
                    if (vm.technical) Note("${point.name} · ${Display.bytes(strings, point.sizeBytes)}", color = colors.text3)
                    when {
                        !point.checked -> Note(t("world.not_offered"), color = colors.text3)
                        canRestore -> Presses(
                            listOf(
                                Press(
                                    t(if (world.busy == "world:${point.backupId}") "world.working" else "world.go_back"),
                                    { asks.point = point },
                                    danger = true,
                                    enabled = world.busy == null && timeline.canRestore,
                                ),
                            ),
                        )
                    }
                }
            }
            item { Note(t("world.footer"), color = LocalColors.current.text3) }
        }
    }
}
