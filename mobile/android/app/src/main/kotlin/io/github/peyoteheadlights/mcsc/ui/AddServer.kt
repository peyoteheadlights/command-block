package io.github.peyoteheadlights.mcsc.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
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
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.AddServer
import io.github.peyoteheadlights.mcsc.core.BringBack
import io.github.peyoteheadlights.mcsc.core.DiagnoseLine
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.Memory
import io.github.peyoteheadlights.mcsc.core.Modpacks
import io.github.peyoteheadlights.mcsc.core.NewServerOptions
import io.github.peyoteheadlights.mcsc.core.Rented
import io.github.peyoteheadlights.mcsc.core.ServerTypeInfo
import io.github.peyoteheadlights.mcsc.core.Tone

/**
 * The "+" on All servers (pages/add-server.js and panels/newserver.js):
 * a new server (Java or Bedrock, the kinds compared, a version, name,
 * color, memory and folder, then Minecraft's rules ticked by the person),
 * one from a modpack file on the phone, one already on the PC, or servers
 * brought back from a backup folder. Nothing
 * is started; the new server opens once it's there.
 */
@Composable
fun AddServerScreen(vm: AppViewModel, onBack: () -> Unit, onOpen: (String) -> Unit, onConnectRented: () -> Unit) {
    val adding = vm.adding
    val colors = LocalColors.current
    var picking by remember { mutableStateOf(false) }
    var pickingBackups by remember { mutableStateOf(false) }
    val compact = compactPhone()
    // Upright phones show New server as two pages: Which Minecraft, then the rest.
    var details by rememberSaveable { mutableStateOf(false) }
    // Only a server this phone asked for; one being made elsewhere just locks Create.
    val settingUp = compact && adding.busy == "create"
    val leave = {
        adding.leave()
        onBack()
    }
    // On upright phones Back goes one page back: details, then the ways, then out.
    val back = {
        when {
            !compact || settingUp || adding.way == null -> leave()
            adding.way == AddServer.NEW && details -> details = false
            else -> {
                details = false
                adding.startOver()
            }
        }
    }
    BackHandler(onBack = back)
    LaunchedEffect(adding.way) { if (adding.way != AddServer.NEW) details = false }
    LaunchedEffect(Unit) {
        if (adding.options.value == null) adding.loadOptions() else adding.resume()
    }
    LaunchedEffect(adding.opened) {
        adding.opened?.let { id ->
            onOpen(id)
            adding.openedShown()
        }
    }
    if (picking) {
        FolderPickerDialog(vm, t("mobile.add.pick_folder"), adding.parent, onPick = {
            picking = false
            adding.parent = it
            adding.typedFolder = null
        }, onDismiss = { picking = false })
    }
    if (pickingBackups) {
        FolderPickerDialog(vm, t("back.folder"), adding.backFolder.ifBlank { null }, onPick = {
            pickingBackups = false
            adding.backFolder = it
        }, onDismiss = { pickingBackups = false })
    }
    if (compact) {
        AddServerPhone(vm, adding, back, onConnectRented, details, onNext = { details = true }, settingUp, onPickBackups = { pickingBackups = true }) { picking = true }
        return
    }
    Scaffold(containerColor = colors.sheet, topBar = { Bar(t("mobile.add.title"), onBack = leave) }) { padding ->
        LazyColumn(contentPadding = ScreenPadding, verticalArrangement = Gap, modifier = Modifier.padding(padding).fillMaxSize()) {
            adding.task?.let { job ->
                item { Note(t("mobile.add.working", "step" to (job.step ?: job.title)), color = colors.text, modifier = Modifier.padding(top = 8.dp)) }
                item { Note(t("mobile.add.leave_ok"), color = colors.text3) }
            }
            adding.options.problem?.let { problem -> item { ProblemNote(problem, onRetry = adding::loadOptions) } }
            val options = adding.options.value
            if (options == null) {
                if (adding.options.problem == null) item { Note(t("mobile.common.loading")) }
                return@LazyColumn
            }
            val way = adding.way
            if (way == null) {
                item { SectionTitle(t("add.ways")) }
                item {
                    Card {
                        Item(t("add.way_new"), info = t("mobile.add.way_new_hint"), onClick = { adding.begin(AddServer.NEW) })
                        Item(t("add.way_modpack"), info = t("mobile.add.way_modpack_hint"), onClick = { adding.begin(AddServer.MODPACK) })
                        Item(t("add.way_have"), info = t("mobile.add.way_have_hint"), onClick = { adding.begin(AddServer.HAVE) })
                        Item(t("back.title"), info = t("mobile.add.way_back_hint"), onClick = { adding.begin(AddServer.BACK) })
                    }
                }
                return@LazyColumn
            }
            item {
                TextButton(onClick = adding::startOver, modifier = Modifier.padding(horizontal = 8.dp)) { Text(t("mobile.add.start_over")) }
            }
            when (way) {
                AddServer.NEW -> newServer(vm, adding, options) { picking = true }
                AddServer.MODPACK -> fromModpack(vm, adding, options) { picking = true }
                AddServer.BACK -> bringBack(vm, adding, options, onPickBackups = { pickingBackups = true }) { picking = true }
                else -> alreadyThere(vm, adding, options) { picking = true }
            }
            adding.addedLines.forEach { line -> item { Note(line, color = colors.text) } }
            adding.added?.let { added ->
                item { Button(onClick = adding::openAdded) { Text(t("mobile.add.open", "name" to added.server.name)) } }
            }
            item { SaidNote(adding.said) }
        }
    }
}

/**
 * The upright phone look: the ways as list rows, New server as two pages
 * (which Minecraft, then the rest), and Setting up with its steps.
 */
@Composable
private fun AddServerPhone(
    vm: AppViewModel,
    adding: AddServerPages,
    onBack: () -> Unit,
    onConnectRented: () -> Unit,
    details: Boolean,
    onNext: () -> Unit,
    settingUp: Boolean,
    onPickBackups: () -> Unit,
    onPickFolder: () -> Unit,
) {
    val colors = LocalColors.current
    val way = adding.way
    val title = when {
        settingUp -> adding.name.trim().ifEmpty { adding.task?.title.orEmpty() }
        way == null -> t("mobile.add.title")
        way == AddServer.NEW -> t("add.way_new")
        way == AddServer.MODPACK -> t("add.way_modpack")
        way == AddServer.BACK -> t("back.title")
        else -> t("add.way_have")
    }
    PaperPage(onBack = onBack) { padding ->
        LazyColumn(contentPadding = ScreenPadding, verticalArrangement = Gap, modifier = Modifier.padding(padding).fillMaxSize()) {
            item { PageTitle(title) }
            if (settingUp) {
                settingUpPart(adding)
                return@LazyColumn
            }
            adding.task?.let { job -> item { Note(t("mobile.add.working", "step" to (job.step ?: job.title)), color = LocalColors.current.text) } }
            adding.options.problem?.let { problem -> item { ProblemNote(problem, onRetry = adding::loadOptions) } }
            val options = adding.options.value
            if (options == null) {
                if (adding.options.problem == null) item { Note(t("mobile.common.loading")) }
                return@LazyColumn
            }
            when (way) {
                null -> item { Ways(adding, Rented.mayConnect(vm.me), onConnectRented) }
                AddServer.NEW -> if (details) newServerDetails(vm, adding, options, compact = true, onPickFolder) else newServerKind(vm, adding, options, onNext)
                AddServer.MODPACK -> fromModpack(vm, adding, options, onPickFolder)
                AddServer.BACK -> bringBack(vm, adding, options, onPickBackups, onPickFolder)
                else -> alreadyThere(vm, adding, options, onPickFolder)
            }
            adding.addedLines.forEach { line -> item { Note(line, color = colors.text) } }
            adding.added?.let { added ->
                item { BigButton(t("mobile.add.open", "name" to added.server.name), adding::openAdded) }
            }
            item { SaidNote(adding.said) }
        }
    }
}

/** The ways to add a server as list rows, then Connect a rented server on its own. */
@Composable
private fun Ways(adding: AddServerPages, rented: Boolean, onConnectRented: () -> Unit) {
    val colors = LocalColors.current
    val mark = { icon: ImageVector -> @Composable { Icon(icon, contentDescription = null, tint = colors.accentInk) } }
    Column(verticalArrangement = Gap) {
        SectionHeading(t("add.ways"))
        ListGroup(
            rows = listOf(
                Triple("add.way_new", CbIcons.plus, AddServer.NEW),
                Triple("add.way_modpack", CbIcons.mods, AddServer.MODPACK),
                Triple("add.way_have", CbIcons.folder, AddServer.HAVE),
                Triple("back.title", CbIcons.backup, AddServer.BACK),
            ).map { (key, icon, way) -> @Composable { ListRow(t(key), onClick = { adding.begin(way) }, leading = mark(icon)) } },
        )
        if (rented) {
            ListGroup(Modifier.padding(top = 8.dp), rows = listOf { ListRow(t("desktop.rented.connect"), onClick = onConnectRented, leading = mark(CbIcons.cloud)) })
        }
    }
}

/** Setting up: what the PC is doing now, the steps it finished, and Open, greyed while the PC makes it; the server opens by itself once it's there. */
private fun LazyListScope.settingUpPart(adding: AddServerPages) {
    val job = adding.task
    item {
        Column(Modifier.padding(horizontal = 20.dp), verticalArrangement = Gap) {
            Text(t("mobile.add.working", "step" to (job?.step ?: job?.title ?: adding.stepsSeen.lastOrNull().orEmpty())), color = LocalColors.current.text, fontWeight = FontWeight.Medium)
            // No made-up percentage: the bar only says it's still going, and stands still with animations off.
            if (!LocalReduceMotion.current) LinearProgressIndicator(modifier = Modifier.fillMaxWidth().clearAndSetSemantics {}, color = LocalColors.current.accent)
        }
    }
    val done = adding.stepsSeen.dropLast(1)
    if (done.isNotEmpty()) item { Card { Steps(done.map { DiagnoseLine("", it, ok = true) }, technical = false) } }
    item { BigButton(t("mobile.add.open", "name" to adding.name.trim().ifEmpty { job?.title.orEmpty() }), onClick = {}, enabled = false) }
}

/** The big full-width button the boards end each step with. */
@Composable
private fun BigButton(text: String, onClick: () -> Unit, enabled: Boolean = true) {
    CbButton(text, onClick, Modifier.fillMaxWidth().padding(horizontal = 16.dp), big = true, enabled = enabled)
}

private fun LazyListScope.newServer(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, onPickFolder: () -> Unit) {
    newServerKind(vm, adding, options, onNext = null)
    newServerDetails(vm, adding, options, compact = false, onPickFolder)
}

/** Java or Bedrock and the kind of server. On upright phones this is the
 * first page and [onNext] opens the second; elsewhere [onNext] is null. */
private fun LazyListScope.newServerKind(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, onNext: (() -> Unit)?) {
    val compact = onNext != null
    if (compact) {
        item { SectionHeading(t("new.step_edition")) }
        item {
            ListGroup(
                rows = listOf("java" to "new.java", "bedrock" to "new.bedrock").map { (edition, key) ->
                    @Composable {
                        Box(Modifier.selectable(adding.edition == edition, role = Role.RadioButton) { adding.pickEdition(edition) }) {
                            ListRow(t(key), trailing = { RadioButton(selected = adding.edition == edition, onClick = null) })
                        }
                    }
                },
            )
        }
    } else {
        item { SectionTitle(t("new.step_edition")) }
        item {
            Card {
                for ((edition, key) in listOf("java" to "new.java", "bedrock" to "new.bedrock")) {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(selected = adding.edition == edition, onClick = { adding.pickEdition(edition) })
                        Column {
                            Text(t(key), color = LocalColors.current.text)
                            Text(t("${key}_hint"), color = LocalColors.current.text2)
                        }
                    }
                }
            }
        }
    }
    if (adding.edition == "java") {
        item { Heading(t("new.step_kind")) }
        if (!compact) item { Note(t("new.kind_hint")) }
        for (kind in AddServer.kinds(options)) {
            item {
                if (compact) {
                    KindCard(vm, kind, recommended = kind.id == options.recommended, chosen = adding.type?.id == kind.id) { adding.pickType(kind) }
                    return@item
                }
                Card {
                    Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(kind.name, color = LocalColors.current.text, fontWeight = FontWeight.Medium, modifier = Modifier.weight(1f))
                            if (kind.id == options.recommended) Text(t("new.recommended"), color = LocalColors.current.success)
                        }
                        for ((label, value) in AddServer.rows(vm.strings, kind, vm.technical)) {
                            Text("$label: $value", color = LocalColors.current.text2)
                        }
                        val chosen = adding.type?.id == kind.id
                        OutlinedButton(onClick = { adding.pickType(kind) }, enabled = !chosen) { Text(t(if (chosen) "new.chosen" else "new.choose")) }
                    }
                }
            }
        }
        if (!compact && options.recommended.isNotEmpty()) {
            options.types.firstOrNull { it.id == options.recommended }?.let { item { Note(t("new.rec_why", "name" to it.name), color = LocalColors.current.text3) } }
        }
    } else if (!compact) {
        item { Note(t("new.bedrock_versions"), color = LocalColors.current.text3) }
    }
    if (onNext != null) item { BigButton(t("welcome.next"), onNext, enabled = adding.type != null) }
}

/** A kind of server as a card the person taps to pick: the picked one has
 * the accent ring, pale fill and a tick. TalkBack reads it as one choice. */
@Composable
private fun KindCard(vm: AppViewModel, kind: ServerTypeInfo, recommended: Boolean, chosen: Boolean, onPick: () -> Unit) {
    val colors = LocalColors.current
    Surface(
        color = if (chosen) colors.accentSoft else colors.surface,
        shape = RoundedCornerShape(14.dp),
        border = BorderStroke(if (chosen) 2.dp else 1.dp, if (chosen) colors.accent else colors.edge),
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp)
            .selectable(chosen, role = Role.RadioButton, onClick = onPick)
            .semantics(mergeDescendants = true) {},
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(kind.name, style = LocalType.current.section, color = colors.text, modifier = Modifier.weight(1f, fill = false))
                if (recommended) Tag(t("new.recommended"), Tone.SUCCESS)
                Spacer(Modifier.weight(1f))
                if (chosen) Icon(CbIcons.ok, contentDescription = null, tint = colors.accentInk)
            }
            for ((label, value) in AddServer.rows(vm.strings, kind, vm.technical)) {
                Text("$label: $value", style = LocalType.current.small, color = colors.text2)
            }
        }
    }
}

/** The kind's tip, version, name, folder and memory, Minecraft's rules, then Create. */
private fun LazyListScope.newServerDetails(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, compact: Boolean, onPickFolder: () -> Unit) {
    val kind = adding.type ?: return
    // This kind's tips: always with tips on, else once when it's new to them.
    AddServer.tip(options, kind, vm.hidden)?.let { key -> item { HideableNote(vm, key) } }
    versionStep(vm, adding, compact)
    detailsStep(vm, adding, options, memory = AddServer.memoryShown(kind), compact = compact, onPickFolder = onPickFolder)
    rulesStep(vm, adding, options, kind.edition, compact)
    item {
        val ready = AddServer.ready(adding.name, adding.folder, adding.version?.minecraft, adding.ruled)
        val enabled = ready && adding.busy == null && adding.task == null
        val words = t(if (adding.busy == "create") "new.creating" else "new.create")
        if (compact) {
            BigButton(words, { adding.create(vm.strings) }, enabled)
            return@item
        }
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Gap) {
            Button(onClick = { adding.create(vm.strings) }, enabled = enabled) { Text(words) }
            Text(t("new.create_hint"), color = LocalColors.current.text2)
        }
    }
}

private fun LazyListScope.versionStep(vm: AppViewModel, adding: AddServerPages, compact: Boolean) {
    item { Heading(t("new.step_version")) }
    item {
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                val read = adding.versions
                read.problem?.let { Text(it.text(vm.strings), color = LocalColors.current.danger) }
                val versions = read.value
                if (versions == null) {
                    if (read.problem == null) Text(t("mobile.common.loading"), color = LocalColors.current.text2)
                    return@Column
                }
                if (!compact) versions.source?.let { Text(t("new.version_hint", "source" to it), color = LocalColors.current.text2) }
                val choices = adding.choices()
                Picker(
                    t("new.version"),
                    adding.version?.minecraft ?: t("mobile.version.pick"),
                    choices.map { it.minecraft to if (it.stable) it.minecraft else vm.strings.t("new.snapshot_option", "version" to it.minecraft) },
                    adding::pickVersion,
                )
                if (versions.snapshots && compact) {
                    SwitchRow(t("new.show_snapshots"), adding.snapshots, onChange = adding::showSnapshots)
                } else if (versions.snapshots) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(t("new.show_snapshots"), color = LocalColors.current.text, modifier = Modifier.weight(1f))
                        Switch(checked = adding.snapshots, onCheckedChange = adding::showSnapshots)
                    }
                }
                val loaders = adding.version?.loaders.orEmpty()
                if (adding.type?.picksLoader == true && loaders.isNotEmpty()) {
                    Picker(t("new.loader_choice"), adding.loader ?: loaders.first(), loaders.map { it to it }, adding::pickLoader)
                    if (!compact) Text(t("new.loader_hint"), color = LocalColors.current.text2)
                }
            }
        }
    }
}

private fun LazyListScope.detailsStep(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, memory: Boolean, compact: Boolean = false, onPickFolder: () -> Unit) {
    item { Heading(t("new.step_details")) }
    item {
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                OutlinedTextField(
                    value = adding.name,
                    onValueChange = { adding.name = it.take(60) },
                    label = { Text(t("add.name")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                folderField(vm, adding, t("new.folder"), t("new.folder_hint").takeUnless { compact }, onPickFolder)
                Picker(
                    t("welcome.who_question"),
                    t(AddServer.PLAYED_BY.firstOrNull { it.first == adding.playedBy }?.second ?: "welcome.for_unset"),
                    listOf("" to vm.strings.t("welcome.for_unset")) + AddServer.PLAYED_BY.map { (value, key) -> value to vm.strings.t(key) },
                ) { adding.playedBy = it }
                if (AddServer.namesAsked(adding.playedBy)) {
                    OutlinedTextField(
                        value = adding.players,
                        onValueChange = { adding.players = it },
                        label = { Text(t("new.players")) },
                        placeholder = { Text(t("new.players_placeholder")) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (!compact) Text(t("new.players_hint"), color = LocalColors.current.text2)
                }
                if (memory) adding.memoryMb?.let { mb ->
                    Text(t("new.memory"), color = LocalColors.current.text)
                    // Upright phones: a slider that stops at every whole GB the PC has.
                    val marks = (1..maxOf(1, (options.totalMb ?: 65536) / 1024)).map { it * 1024 }
                    if (compact && marks.size > 1) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            SnapSlider(mb, marks, t("new.memory"), Memory::gb, onChange = { adding.memoryMb = it }, modifier = Modifier.weight(1f))
                            Text(Memory.gb(mb), color = LocalColors.current.text, modifier = Modifier.padding(start = 8.dp))
                        }
                    } else {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(onClick = { adding.nudgeMemory(-512) }) { Text(t("mobile.add.less")) }
                            Text(Memory.gb(mb), color = LocalColors.current.text)
                            OutlinedButton(onClick = { adding.nudgeMemory(512) }) { Text(t("mobile.add.more")) }
                        }
                    }
                }
            }
            ColorPicker(options.palette.map { it.id to it.hex }, adding.color, locked = false, hint = !compact) { adding.color = it }
        }
    }
}

@Composable
private fun folderField(vm: AppViewModel, adding: AddServerPages, label: String, hint: String?, onPickFolder: () -> Unit) {
    val colors = LocalColors.current
    Text(label, color = colors.text)
    if (vm.technical) {
        OutlinedTextField(
            value = adding.typedFolder ?: adding.folder,
            onValueChange = { adding.typedFolder = it },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
    } else {
        Text(
            adding.folder.ifEmpty { vm.strings.t("mobile.add.no_folder") },
            color = if (adding.folder.isEmpty()) colors.text2 else colors.text,
        )
    }
    OutlinedButton(onClick = onPickFolder) { Text(t("mobile.add.pick_folder")) }
    if (hint != null) Text(hint, color = colors.text2)
}

private fun LazyListScope.rulesStep(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, edition: String, compact: Boolean = false) {
    item { Heading(t("new.step_rules")) }
    val bedrock = edition == "bedrock"
    if (compact) {
        // The rules as link rows and the tick as one more row, with no lines explaining them.
        item {
            val context = LocalContext.current
            val links = listOfNotNull(
                "new.eula_link" to if (bedrock) options.bedrock.eulaUrl else options.eulaUrl,
                ("new.privacy_link" to options.bedrock.privacyUrl).takeIf { bedrock },
            )
            ListGroup(
                rows = links.map { (key, url) ->
                    @Composable { ListRow(t(key), onClick = { openLink(context, url) }, trailing = { Icon(CbIcons.link, contentDescription = null, tint = LocalColors.current.accentInk) }) }
                } + listOf<@Composable () -> Unit>({ Tick(t(AddServer.ruleKey(edition)), checked = adding.ruled) { adding.ruled = it } }),
            )
        }
        return
    }
    item {
        val context = LocalContext.current
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                Text(t(if (bedrock) "new.bedrock_terms_intro" else "new.eula_intro"), color = LocalColors.current.text)
                TextButton(onClick = { openLink(context, if (bedrock) options.bedrock.eulaUrl else options.eulaUrl) }) { Text(t("new.eula_link")) }
                if (bedrock) TextButton(onClick = { openLink(context, options.bedrock.privacyUrl) }) { Text(t("new.privacy_link")) }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = adding.ruled, onCheckedChange = { adding.ruled = it })
                    Text(t(AddServer.ruleKey(edition)), color = LocalColors.current.text)
                }
            }
        }
    }
}

private fun LazyListScope.fromModpack(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, onPickFolder: () -> Unit) {
    item {
        val strings = vm.strings
        val pick = rememberFilePicker { adding.inspect(it, strings) }
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                if (adding.busy == "inspect") Text(t("mobile.content.reading"), color = LocalColors.current.text2)
                OutlinedButton(onClick = pick, enabled = adding.busy == null) { Text(t("mobile.content.modpack_choose")) }
                OutlinedTextField(
                    value = adding.packQuery,
                    onValueChange = { adding.packQuery = it.take(100) },
                    label = { Text(t("pack.find_placeholder")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedButton(onClick = { adding.findPacks(strings) }, enabled = adding.busy == null && adding.packQuery.isNotBlank()) {
                    Text(t(if (adding.busy == "find") "mods.searching" else "pack.find"))
                }
            }
        }
    }
    adding.packsFound?.let { found ->
        item {
            val strings = vm.strings
            Card {
                Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                    for (problem in found.problems) Text(problem, color = LocalColors.current.text2, modifier = Modifier.padding(horizontal = 16.dp))
                    if (found.hits.isEmpty()) Text(t("mods.nothing_found"), color = LocalColors.current.text2, modifier = Modifier.padding(horizontal = 16.dp))
                    else Text(t("pack.find_pick"), color = LocalColors.current.text2, modifier = Modifier.padding(horizontal = 16.dp))
                    for (hit in found.hits) {
                        Item(hit.title, subtitle = Modpacks.about(strings, hit), onClick = { adding.readFound(hit, strings) })
                    }
                }
            }
        }
    }
    val inspected = adding.pack ?: return
    val pack = inspected.pack
    item {
        val strings = vm.strings
        val unknown = strings.t("value.unknown")
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                Text(t("mobile.add.pack_name", "name" to pack.name.ifBlank { unknown }), color = LocalColors.current.text, fontWeight = FontWeight.Medium)
                Text(t("pack.minecraft") + ": " + (pack.minecraftVersion ?: unknown), color = LocalColors.current.text2)
                Text(t("pack.loader") + ": " + listOfNotNull(pack.typeName, pack.loaderVersion).joinToString(" ").ifBlank { unknown }, color = LocalColors.current.text2)
                Text(t("pack.files") + ": " + t("pack.files_value", "count" to pack.downloadCount, "size" to Display.bytes(strings, pack.downloadBytes)), color = LocalColors.current.text2)
                for (problem in pack.problems) Text("• $problem", color = LocalColors.current.danger)
                if (pack.clientOnly.isNotEmpty()) Text(t("pack.client_only", "names" to pack.clientOnly.joinToString(", ")), color = LocalColors.current.text2)
                for (note in Modpacks.notes(vm.strings, pack)) Text(note, color = LocalColors.current.warning)
            }
        }
    }
    if (!pack.canImport) return
    detailsStep(vm, adding, options, memory = true, onPickFolder = onPickFolder)
    rulesStep(vm, adding, options, "java")
    item {
        val ready = AddServer.ready(adding.name, adding.folder, pack.minecraftVersion, adding.ruled)
        Button(
            onClick = { adding.createFromPack(vm.strings) },
            enabled = ready && adding.busy == null && adding.task == null,
            modifier = Modifier.padding(horizontal = 16.dp),
        ) { Text(t(if (adding.busy == "create") "new.creating" else "new.create")) }
    }
}

private fun LazyListScope.alreadyThere(vm: AppViewModel, adding: AddServerPages, options: NewServerOptions, onPickFolder: () -> Unit) {
    item { SectionTitle(t("add.existing")) }
    item {
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                Text(t("add.existing_hint"), color = LocalColors.current.text2)
                OutlinedTextField(
                    value = adding.name,
                    onValueChange = { adding.name = it.take(60) },
                    label = { Text(t("add.name")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Picker(
                    t("add.kind"),
                    adding.type?.name ?: t("mobile.version.pick"),
                    options.types.map { it.id to it.name },
                ) { id -> options.types.firstOrNull { it.id == id }?.let(adding::pickType) }
                Text(t("add.kind_hint"), color = LocalColors.current.text2)
                folderField(vm, adding, t("add.folder"), t("add.existing_hint"), onPickFolder)
                if (vm.technical) {
                    OutlinedTextField(
                        value = adding.jar,
                        onValueChange = { adding.jar = it.take(180) },
                        label = { Text(t("add.jar")) },
                        supportingText = { Text(t("add.jar_hint")) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                Button(
                    onClick = { adding.add(vm.strings) },
                    enabled = adding.busy == null && adding.type != null && adding.name.isNotBlank() && adding.folder.isNotBlank(),
                ) { Text(t(if (adding.busy == "add") "add.adding" else "add.submit")) }
            }
        }
    }
}

private fun LazyListScope.bringBack(
    vm: AppViewModel,
    adding: AddServerPages,
    options: NewServerOptions,
    onPickBackups: () -> Unit,
    onPickFolder: () -> Unit,
) {
    item { SectionTitle(t("back.title")) }
    item {
        val strings = vm.strings
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                Text(t("back.intro"), color = LocalColors.current.text2)
                OutlinedTextField(
                    value = adding.backFolder,
                    onValueChange = { adding.backFolder = it.take(260) },
                    label = { Text(t("back.folder")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedButton(onClick = onPickBackups) { Text(t("mobile.add.pick_folder")) }
                OutlinedButton(onClick = { adding.readBackups(strings) }, enabled = adding.busy == null && adding.backFolder.isNotBlank()) {
                    Text(t(if (adding.busy == "back_read") "bring.reading" else "bring.read"))
                }
            }
        }
    }
    val found = adding.backFound ?: return
    item {
        val strings = vm.strings
        Card {
            Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                for (server in found) {
                    Tick(
                        server.name,
                        checked = adding.backTicked[server.id] == true,
                        subtitle = BringBack.about(strings, server, Display.dateTime(strings, server.backupAt)),
                        enabled = server.problem == null,
                    ) { adding.backTicked[server.id] = it }
                    if (server.problem == null && BringBack.needsVersion(server)) {
                        OutlinedTextField(
                            value = adding.backVersions[server.id].orEmpty(),
                            onValueChange = { adding.backVersions[server.id] = it.take(64) },
                            label = { Text(t("back.version")) },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                        )
                    }
                }
            }
        }
    }
    item {
        Card {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Gap) {
                folderField(vm, adding, t("back.where"), t("back.where_hint"), onPickFolder)
            }
        }
    }
    rulesStep(vm, adding, options, "java")
    item {
        Button(
            onClick = { adding.bringBack(vm.strings) },
            enabled = adding.busy == null,
            modifier = Modifier.padding(horizontal = 16.dp),
        ) { Text(t("back.button")) }
    }
}
