package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.Schedule
import io.github.peyoteheadlights.mcsc.core.Schedules
import kotlinx.serialization.json.JsonObject

/**
 * What runs on its own at set times: each schedule with when it runs next
 * and how its last run went, Turn on or off, Run now and Delete, and a
 * form to add one. Only someone allowed to manage schedules gets the buttons.
 */
@Composable
fun SchedulesScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onAdd: () -> Unit = {}) {
    val world = vm.pages(serverId).world
    val strings = vm.strings
    val canManage = vm.canDo(Permissions.SCHEDULES_MANAGE)
    val compact = compactPhone()
    var deleting by remember { mutableStateOf<Schedule?>(null) }
    LaunchedEffect(serverId) { world.loadSchedules() }

    ServerFrame(
        vm, serverId,
        title = if (compact) "" else t("page.schedules"),
        onBack = onBack,
        refreshing = false,
        onRefresh = world::loadSchedules,
        overlay = {
            world.scheduleDanger?.let { reason ->
                Confirm(
                    title = t("schedules.confirm_title"),
                    body = reason,
                    confirm = t("action.save"),
                    danger = true,
                    onConfirm = { world.answerDanger(true, strings) },
                    onDismiss = { world.answerDanger(false, strings) },
                )
            }
            deleting?.let { schedule ->
                Confirm(
                    title = t("schedules.delete_title", "name" to schedule.name),
                    body = t("schedules.delete_body"),
                    confirm = t("schedules.delete"),
                    danger = true,
                    onConfirm = {
                        deleting = null
                        world.deleteSchedule(schedule, strings)
                    },
                    onDismiss = { deleting = null },
                )
            }
        },
    ) {
        val read = world.schedules
        val tasks = read.value?.tasks.orEmpty()
        val busy = world.busy
        if (compact) {
            item { PageTitle(t("page.schedules")) }
            item { SaidNote(world.said) }
            emptyOrProblem(Read(read.value?.schedules, read.problem, read.loading), "schedules.none", onRetry = world::loadSchedules)
            items(read.value?.schedules.orEmpty(), key = { it.id }) { schedule ->
                ScheduleCard(schedule, tasks, canManage, busy == null, onToggle = { world.toggle(schedule, strings) }, onRun = { world.runNow(schedule, strings) }, onDelete = { deleting = schedule })
            }
            if (canManage && read.value != null) {
                item {
                    CbButton(t("schedules.add"), onAdd, Modifier.fillMaxWidth().padding(16.dp), icon = CbIcons.plus, big = true)
                }
            }
            return@ServerFrame
        }
        item { SaidNote(world.said) }
        // Above the list ("Add one above").
        if (canManage && read.value != null) item { AddSchedule(tasks, busy == "add") { body, added -> world.addSchedule(body, strings, added) } }
        item { SectionTitle(t("schedules.list")) }
        emptyOrProblem(Read(read.value?.schedules, read.problem, read.loading), "schedules.none", "schedules.none_hint", onRetry = world::loadSchedules)
        items(read.value?.schedules.orEmpty(), key = { it.id }) { schedule ->
            val colors = LocalColors.current
            Card {
                Item(
                    schedule.name,
                    subtitle = Schedules.summary(strings, schedule, tasks) + " · " + Schedules.whenText(strings, schedule),
                )
                Note(t("schedules.col_next") + ": " + Schedules.next(strings, schedule))
                Note(t("schedules.col_result") + ": " + (schedule.lastResult ?: "—"), color = colors.text3)
                if (canManage) {
                    Presses(
                        listOf(
                            Press(
                                t(if (schedule.enabled) "schedules.turn_off" else "schedules.turn_on"),
                                { world.toggle(schedule, strings) },
                                enabled = busy == null,
                            ),
                            Press(
                                t("schedules.run_now"),
                                { world.runNow(schedule, strings) },
                                enabled = busy == null,
                            ),
                            Press(t("schedules.delete"), { deleting = schedule }, danger = true, enabled = busy == null),
                        ),
                    )
                }
            }
        }
    }
}

/** One schedule on a phone: its switch at the top, when it runs next and
 * how its last run went, then Run now and Delete. */
@Composable
private fun ScheduleCard(
    schedule: Schedule,
    tasks: List<String>,
    canManage: Boolean,
    free: Boolean,
    onToggle: () -> Unit,
    onRun: () -> Unit,
    onDelete: () -> Unit,
) {
    val strings = LocalStrings.current
    val colors = LocalColors.current
    val type = LocalType.current
    ListGroup(Modifier.padding(bottom = 12.dp), listOf {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = if (canManage) {
                    Modifier.toggleable(value = schedule.enabled, enabled = free, role = Role.Switch) { onToggle() }
                } else {
                    Modifier.semantics(mergeDescendants = true) {}
                },
            ) {
                Icon(CbIcons.clock, contentDescription = null, tint = colors.accentInk)
                Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
                    Text(schedule.name, style = type.body, color = colors.text, fontWeight = FontWeight.SemiBold)
                    Text(
                        Schedules.summary(strings, schedule, tasks) + " · " + Schedules.whenText(strings, schedule),
                        style = type.small,
                        color = colors.text2,
                    )
                }
                if (canManage) Switch(checked = schedule.enabled, onCheckedChange = null, enabled = free)
            }
            Fact(t("schedules.col_next"), Schedules.next(strings, schedule))
            Fact(t("schedules.col_result"), schedule.lastResult ?: "—")
            if (canManage) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    CbButton(t("schedules.run_now"), onRun, kind = ButtonKind.TONAL, icon = CbIcons.play, enabled = free)
                    CbButton(t("schedules.delete"), onDelete, kind = ButtonKind.PLAIN, enabled = free)
                }
            }
        }
    })
}

/** A label and its value on one line, read as one. */
@Composable
private fun Fact(label: String, value: String) {
    val colors = LocalColors.current
    Row(Modifier.fillMaxWidth().semantics(mergeDescendants = true) {}) {
        Text(label, style = LocalType.current.small, color = colors.text2, modifier = Modifier.weight(1f))
        Text(value, style = LocalType.current.small, color = colors.text)
    }
}

/** The phone page for a new schedule; it goes back once it's saved. */
@Composable
fun AddScheduleScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit) {
    val world = vm.pages(serverId).world
    val strings = vm.strings
    LaunchedEffect(serverId) { if (world.schedules.value == null) world.loadSchedules() }
    // Goes back only while this page is still open.
    var saved by remember { mutableStateOf(false) }
    LaunchedEffect(saved) { if (saved) onBack() }
    ServerFrame(
        vm, serverId, "", onBack,
        refreshing = false,
        onRefresh = world::loadSchedules,
        overlay = {
            world.scheduleDanger?.let { reason ->
                Confirm(
                    title = t("schedules.confirm_title"),
                    body = reason,
                    confirm = t("action.save"),
                    danger = true,
                    onConfirm = { world.answerDanger(true, strings) },
                    onDismiss = { world.answerDanger(false, strings) },
                )
            }
        },
    ) {
        val read = world.schedules
        item { PageTitle(t("schedules.add")) }
        item { SaidNote(world.said) }
        read.problem?.let { problem -> item { ProblemNote(problem, world::loadSchedules) } }
        read.value?.let { list ->
            item {
                AddSchedule(list.tasks, world.busy == "add", compact = true) { body, added ->
                    world.addSchedule(body, strings, { added(); saved = true })
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AddSchedule(
    tasks: List<String>,
    adding: Boolean,
    compact: Boolean = false,
    onAdd: ((Boolean) -> JsonObject, () -> Unit) -> Unit,
) {
    val strings = LocalStrings.current
    val colors = LocalColors.current
    val choices = Schedules.stepTasks(tasks, strings.technical)
    var name by rememberSaveable { mutableStateOf("") }
    val steps = remember { mutableStateListOf(Schedules.Step(choices.firstOrNull().orEmpty())) }
    var kind by rememberSaveable { mutableStateOf(Schedules.KINDS.first()) }
    var expr by rememberSaveable { mutableStateOf("") }
    var keepGoing by rememberSaveable { mutableStateOf(false) }
    var onlyIfRunning by rememberSaveable { mutableStateOf(false) }
    var skipWhenEmpty by rememberSaveable { mutableStateOf(false) }
    val save = {
        val sent = steps.toList()
        onAdd({ confirm ->
            Schedules.newBody(strings, name, sent, kind, expr, tasks, keepGoing, onlyIfRunning, skipWhenEmpty, confirm)
        }) {
            name = ""
            expr = ""
            steps.clear()
            steps.add(Schedules.Step(choices.firstOrNull().orEmpty()))
        }
    }
    val ready = !adding && steps.all { it.task.isNotEmpty() } && expr.isNotBlank()
    if (compact) {
        val field = Modifier.fillMaxWidth().padding(horizontal = 16.dp)
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = name,
                onValueChange = { name = it.take(Schedules.NAME_LENGTH) },
                label = { Text(t("schedules.name")) },
                placeholder = { Text(t("schedules.name_placeholder")) },
                singleLine = true,
                modifier = field,
            )
            SectionHeading(t("schedules.repeat"))
            ListGroup(
                modifier = Modifier.selectableGroup(),
                rows = Schedules.kinds(strings.technical).map { option ->
                    @Composable {
                        val label = t(Schedules.kindKey(option))
                        Box(
                            Modifier
                                .selectable(selected = kind == option, role = Role.RadioButton) { kind = option }
                                .clearAndSetSemantics { contentDescription = label },
                        ) {
                            ListRow(label, trailing = { RadioButton(selected = kind == option, onClick = null) })
                        }
                    }
                },
            )
            OutlinedTextField(
                value = expr,
                onValueChange = { expr = it.take(Schedules.EXPR_LENGTH) },
                label = { Text(t("schedules.when")) },
                placeholder = { Text(t("schedules.when_placeholder")) },
                leadingIcon = { Icon(CbIcons.clock, contentDescription = null, tint = colors.accentInk) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                modifier = field.padding(top = 8.dp),
            )
            SectionHeading(t("schedules.task"))
            steps.forEachIndexed { index, step ->
                StepFields(step, choices, tasks, canRemove = steps.size > 1, modifier = field, onChange = { steps[index] = it }) { steps.removeAt(index) }
            }
            TextButton(
                onClick = { steps.add(Schedules.Step(choices.firstOrNull().orEmpty())) },
                enabled = steps.size < Schedules.MAX_STEPS,
                modifier = Modifier.padding(horizontal = 8.dp),
            ) {
                Icon(CbIcons.plus, contentDescription = null, tint = colors.accentInk)
                Text(t("schedules.add_step"), color = colors.accentInk, modifier = Modifier.padding(start = 8.dp))
            }
            ListGroup(
                rows = buildList<@Composable () -> Unit> {
                    if (steps.size > 1) add(@Composable { SwitchRow(t("schedules.keep_going"), keepGoing) { keepGoing = it } })
                    add(@Composable { SwitchRow(t("schedules.only_if_running"), onlyIfRunning) { onlyIfRunning = it } })
                    add(@Composable { SwitchRow(t("schedules.skip_when_empty"), skipWhenEmpty) { skipWhenEmpty = it } })
                },
            )
            CbButton(t(if (adding) "action.saving" else "action.save"), save, field.padding(vertical = 8.dp), big = true, enabled = ready)
        }
        return
    }
    Column {
        SectionTitle(t("schedules.add"))
        Card {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it.take(Schedules.NAME_LENGTH) },
                    label = { Text(t("schedules.name")) },
                    placeholder = { Text(t("schedules.name_placeholder")) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(t("schedules.task"), color = colors.text2, modifier = Modifier.semantics { heading() })
                steps.forEachIndexed { index, step ->
                    StepFields(step, choices, tasks, canRemove = steps.size > 1, onChange = { steps[index] = it }) { steps.removeAt(index) }
                }
                TextButton(
                    onClick = { steps.add(Schedules.Step(choices.firstOrNull().orEmpty())) },
                    enabled = steps.size < Schedules.MAX_STEPS,
                ) { Text(t("schedules.add_step")) }
                if (steps.size > 1) Tick(t("schedules.keep_going"), keepGoing) { keepGoing = it }
                Tick(t("schedules.only_if_running"), onlyIfRunning) { onlyIfRunning = it }
                Tick(t("schedules.skip_when_empty"), skipWhenEmpty) { skipWhenEmpty = it }
                Text(t("schedules.repeat"), color = colors.text2, modifier = Modifier.semantics { heading() })
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (option in Schedules.kinds(strings.technical)) {
                        FilterChip(selected = kind == option, onClick = { kind = option }, label = { Text(t(Schedules.kindKey(option))) })
                    }
                }
                OutlinedTextField(
                    value = expr,
                    onValueChange = { expr = it.take(Schedules.EXPR_LENGTH) },
                    label = { Text(t("schedules.when")) },
                    placeholder = { Text(t("schedules.when_placeholder")) },
                    supportingText = { Text(t("schedules.when_hint")) },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(
                    onClick = save,
                    enabled = ready,
                    colors = ButtonDefaults.buttonColors(containerColor = colors.accent, contentColor = colors.accentText),
                ) { Text(t(if (adding) "action.saving" else "schedules.create")) }
            }
        }
    }
}

/** One step's task picker and the boxes that task needs. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StepFields(
    step: Schedules.Step,
    choices: List<String>,
    tasks: List<String>,
    canRemove: Boolean,
    modifier: Modifier = Modifier,
    onChange: (Schedules.Step) -> Unit,
    onRemove: () -> Unit,
) {
    val strings = LocalStrings.current
    FlowRow(modifier, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        for (option in choices) {
            FilterChip(
                selected = step.task == option,
                onClick = { onChange(step.copy(task = option)) },
                label = { Text(Schedules.taskName(strings, option, tasks)) },
            )
        }
    }
    Schedules.wordsKey(step.task)?.let { key ->
        OutlinedTextField(
            value = step.words,
            onValueChange = { onChange(step.copy(words = it)) },
            label = { Text(t(key)) },
            singleLine = true,
            modifier = modifier.fillMaxWidth(),
        )
    }
    if (step.task == "backup") {
        OutlinedTextField(
            value = step.after,
            onValueChange = { onChange(step.copy(after = it)) },
            label = { Text(t("schedules.after")) },
            singleLine = true,
            modifier = modifier.fillMaxWidth(),
        )
    }
    if (canRemove) {
        TextButton(onClick = onRemove, modifier = modifier) { Text(t("schedules.remove_step")) }
    }
}
