package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.History
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SmallFloatingActionButton
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Surface
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.ConsoleBuffer
import io.github.peyoteheadlights.mcsc.core.ConsoleCommands
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.LevelChip
import io.github.peyoteheadlights.mcsc.core.LineLook
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.ServerListing

/**
 * The server's console: the newest lines, live, with a filter and level
 * chips. The owner gets a command box (commands go to Minecraft only,
 * never Windows; risky ones ask first) and Clear. Helpers read only.
 */
@Composable
fun ConsoleScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onOlderLogs: () -> Unit) {
    val pages = vm.pages(serverId)
    val canSend = vm.canDo(Permissions.CONSOLE_SEND)
    val compact = compactPhone()
    var filter by rememberSaveable { mutableStateOf("") }
    var chip by rememberSaveable { mutableStateOf(LevelChip.ALL) }
    // The typed command and the Up history stay in memory only.
    var command by remember { mutableStateOf("") }
    var back by remember { mutableIntStateOf(0) }
    var editing by remember { mutableStateOf(false) }
    var buttonsSaved by remember { mutableStateOf(false) }
    val sent: () -> Unit = {
        command = ""
        back = 0
        buttonsSaved = false
    }
    LaunchedEffect(serverId) {
        pages.loadConsole()
        if (canSend) {
            pages.loadCommands()
            pages.loadButtons()
        }
    }

    val all = pages.console.value
    val lines = ConsoleBuffer.shown(all.orEmpty(), filter, chip)
    val list = rememberLazyListState()
    var following by remember { mutableStateOf(true) }
    val atBottom by remember {
        derivedStateOf {
            val info = list.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull()
            last == null || last.index >= info.totalItemsCount - 1
        }
    }
    // Scrolling up stops following; reaching the bottom starts it again.
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress && list.lastScrolledBackward }.collect { if (it) following = false }
    }
    LaunchedEffect(list) {
        snapshotFlow { atBottom }.collect { if (it) following = true }
    }
    // The page title on upright phones, the filter row, and a problem note
    // when there is one, come before the lines.
    val header = (if (compact) 1 else 0) + (if (pages.console.problem != null) 2 else 1)
    LaunchedEffect(lines.lastOrNull(), following) {
        if (following && lines.isNotEmpty()) list.scrollToItem(header + lines.size - 1)
    }

    ServerFrame(
        vm, serverId,
        title = if (compact) "" else t("page.console"),
        onBack = onBack,
        refreshing = false,
        onRefresh = pages::loadConsole,
        listState = list,
        actions = {
            TextButton(onClick = onOlderLogs) { Text(t("console.older_logs")) }
            if (canSend && pages.buttons != null) {
                TextButton(onClick = {
                    pages.forgetButtonsProblem()
                    buttonsSaved = false
                    editing = true
                }) { Text(t("buttons.edit")) }
            }
            if (canSend) TextButton(onClick = pages::clearConsole) { Text(t("console.clear")) }
        },
        bottomBar = {
            if (canSend) {
                CommandBox(
                    command = command,
                    onChange = { if (it.length <= ConsoleCommands.MAX_LENGTH) command = it },
                    busy = pages.sending,
                    problem = pages.commandProblem,
                    hasHistory = pages.history.isNotEmpty(),
                    completions = ServerListing.completions(pages.commands, command),
                    buttons = pages.buttons.orEmpty().map { it.name to it.command },
                    saved = buttonsSaved,
                    onButton = { pages.submitCommand(it) { buttonsSaved = false } },
                    onPrevious = {
                        val history = pages.history
                        if (history.isNotEmpty()) {
                            back = (back + 1).coerceAtMost(history.size)
                            command = history[history.size - back]
                        }
                    },
                    onSend = { pages.submitCommand(command, sent) },
                    compact = compact,
                )
            } else {
                Surface(color = LocalColors.current.surface) {
                    Note(t("mobile.console.owner_only"), modifier = Modifier.navigationBarsPadding().padding(vertical = 8.dp))
                }
            }
        },
        overlay = {
            if (!following && lines.isNotEmpty()) {
                SmallFloatingActionButton(
                    onClick = { following = true },
                    modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = 16.dp),
                    containerColor = LocalColors.current.float,
                    contentColor = LocalColors.current.accentInk,
                ) { Text(t("mobile.console.jump"), modifier = Modifier.padding(horizontal = 14.dp)) }
            }
            if (editing) {
                ButtonsEditor(
                    start = ServerListing.buttonsText(pages.buttons.orEmpty()),
                    problem = pages.buttonsProblem,
                    saving = pages.savingButtons,
                    onSave = { text ->
                        pages.saveButtons(text) {
                            editing = false
                            buttonsSaved = true
                        }
                    },
                    onDismiss = { editing = false },
                )
            }
            pages.asking?.let { step ->
                Confirm(
                    title = t("console.run_title", "command" to step.command),
                    body = step.reason,
                    confirm = t("console.run"),
                    danger = true,
                    onConfirm = { pages.confirmCommand(sent) },
                    onDismiss = pages::cancelCommand,
                )
            }
        },
    ) {
        if (compact) item { PageTitle(t("page.console")) }
        item {
            Column {
                OutlinedTextField(
                    value = filter,
                    onValueChange = { filter = it },
                    label = { Text(t("console.filter_label")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
                )
                Row(
                    Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    for (option in LevelChip.entries) {
                        FilterChip(selected = chip == option, onClick = { chip = option }, label = { Text(t(option.key)) })
                    }
                }
            }
        }
        val problem = pages.console.problem
        when {
            problem != null -> item { ProblemNote(problem, pages::loadConsole) }
            all == null -> item { Note(t("mobile.common.loading")) }
            all.isEmpty() && compact -> item { Note(t("console.empty")) }
            all.isEmpty() -> item { Card { Item(t("console.empty"), subtitle = t("console.empty_hint")) } }
            lines.isEmpty() && compact -> item { Note(t("console.no_match")) }
            lines.isEmpty() -> item {
                Card { Item(t("console.no_match"), subtitle = t("console.no_match_hint", "filter" to filter.trim())) }
            }
        }
        items(lines) { line ->
            val colors = LocalColors.current
            Text(
                line.raw,
                fontFamily = FontFamily.Monospace,
                style = MaterialTheme.typography.bodySmall,
                color = when (ConsoleBuffer.look(line)) {
                    LineLook.WARNING -> colors.warning
                    LineLook.DANGER -> colors.danger
                    LineLook.COMMAND -> colors.accentInk
                    LineLook.PLAIN -> colors.text
                },
                modifier = Modifier.fillMaxWidth()
                    .then(if (compact) Modifier.background(colors.consoleBg) else Modifier)
                    .padding(horizontal = 16.dp),
            )
        }
    }
}

@Composable
private fun CommandBox(
    command: String,
    onChange: (String) -> Unit,
    busy: Boolean,
    problem: Message?,
    hasHistory: Boolean,
    completions: List<String>,
    buttons: List<Pair<String, String>>,
    saved: Boolean,
    onButton: (String) -> Unit,
    onPrevious: () -> Unit,
    onSend: () -> Unit,
    compact: Boolean = false,
) {
    val colors = LocalColors.current
    Surface(color = colors.surface) {
        Column(Modifier.navigationBarsPadding().imePadding().padding(vertical = 6.dp)) {
            problem?.let { Note(it.text(), color = colors.danger) }
            if (saved) Note(t("buttons.saved"))
            if (buttons.isNotEmpty()) {
                // The owner's own buttons: a tap sends the command, risky ones ask first.
                Row(
                    Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    for ((name, line) in buttons) {
                        AssistChip(onClick = { onButton(line) }, enabled = !busy, label = { Text(name) })
                    }
                }
            }
            if (completions.isNotEmpty()) {
                // The server's own command names: a tap finishes the first word.
                Row(
                    Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    for (name in completions) {
                        SuggestionChip(onClick = { onChange("$name ") }, label = { Text(name) })
                    }
                }
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
            ) {
                if (hasHistory) {
                    IconButton(onClick = onPrevious) {
                        Icon(Icons.Outlined.History, contentDescription = t("mobile.console.previous"), tint = colors.text2)
                    }
                }
                OutlinedTextField(
                    value = command,
                    onValueChange = onChange,
                    placeholder = { Text(t("console.command_placeholder")) },
                    label = if (compact) null else {
                        { Text(t("console.command_label")) }
                    },
                    singleLine = true,
                    textStyle = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send, autoCorrectEnabled = false),
                    keyboardActions = KeyboardActions(onSend = { if (!busy) onSend() }),
                    modifier = Modifier.weight(1f),
                )
                if (compact) {
                    IconButton(onClick = onSend, enabled = !busy && command.isNotBlank()) {
                        Icon(CbIcons.send, contentDescription = t(if (busy) "console.sending" else "console.send"), tint = colors.accentInk)
                    }
                } else {
                    Button(
                        onClick = onSend,
                        enabled = !busy && command.isNotBlank(),
                        modifier = Modifier.padding(start = 8.dp),
                    ) { Text(t(if (busy) "console.sending" else "console.send")) }
                }
            }
            if (!compact) Note(t("console.hint"), color = colors.text3)
        }
    }
}

/** The buttons as text, one "Name: command" a line; the agent checks each command on Save. */
@Composable
private fun ButtonsEditor(start: String, problem: Message?, saving: Boolean, onSave: (String) -> Unit, onDismiss: () -> Unit) {
    val colors = LocalColors.current
    var text by remember { mutableStateOf(start) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t("buttons.edit")) },
        text = {
            Column {
                Text(t("buttons.edit_hint"))
                OutlinedTextField(
                    value = text,
                    onValueChange = { text = it },
                    textStyle = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace),
                    keyboardOptions = KeyboardOptions(autoCorrectEnabled = false),
                    minLines = 4,
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                )
                problem?.let { Note(it.text(), color = colors.danger) }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(text) }, enabled = !saving) { Text(t("buttons.save")) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("mobile.common.cancel")) } },
        containerColor = colors.float,
        titleContentColor = colors.text,
        textContentColor = colors.text2,
    )
}

/**
 * Older logs: Minecraft's own log files in the server's logs folder
 * (latest.log and the zipped older ones), read-only. The list first; a
 * tapped file shows its lines, and Back goes back to the list.
 */
@Composable
fun OlderLogsScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit) {
    val pages = vm.pages(serverId)
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(serverId) { pages.loadLogFiles() }
    LaunchedEffect(open) { pages.openLog(open) }
    val back: () -> Unit = {
        val reading = open != null
        open = null
        if (!reading) onBack()
    }
    ServerFrame(
        vm, serverId,
        title = open ?: t("console.older_title"),
        onBack = back,
        refreshing = pages.logFiles.loading,
        onRefresh = pages::loadLogFiles,
    ) {
        val name = open
        if (name == null) {
            val files = pages.logFiles
            when {
                files.problem != null -> item { ProblemNote(files.problem, pages::loadLogFiles) }
                files.value == null -> item { Note(t("console.older_loading")) }
                files.value.isEmpty() -> item { Note(t("console.older_none")) }
            }
            items(files.value.orEmpty()) { file ->
                Card { Item(file.name, subtitle = Display.bytes(LocalStrings.current, file.size), onClick = { open = file.name }) }
            }
        } else {
            val text = pages.logText
            text.problem?.let { problem -> item { ProblemNote(problem) { pages.openLog(name) } } }
            if (text.value?.cut == true) item { Note(t("console.older_cut")) }
            items(text.value?.lines.orEmpty()) { line ->
                Text(
                    line,
                    fontFamily = FontFamily.Monospace,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                )
            }
        }
    }
}
