package io.github.peyoteheadlights.mcsc.ui

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Switch
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import io.github.peyoteheadlights.mcsc.BuildConfig
import io.github.peyoteheadlights.mcsc.core.DeviceAlerts

private val THEMES = listOf("system", "light", "dark", "graphite", "contrast")

@Composable
fun SettingsScreen(
    vm: AppViewModel,
    onAbout: () -> Unit,
    onAccount: () -> Unit,
    onModerators: () -> Unit,
    onPc: () -> Unit,
    onDiscord: () -> Unit,
    onPcs: () -> Unit,
) {
    val colors = LocalColors.current
    val context = LocalContext.current
    var asking by rememberSaveable { mutableStateOf<String?>(null) }
    val notifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) vm.chooseLockAlerts(true) else vm.lockAlertsBlocked()
    }
    fun turnOnLockAlerts() {
        val needsAsking = Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        if (needsAsking) notifications.launch(Manifest.permission.POST_NOTIFICATIONS) else vm.chooseLockAlerts(true)
    }

    val owner = vm.me?.isOwner == true
    var said: String? by rememberSaveable { mutableStateOf(null) }
    LaunchedEffect(owner) { if (owner) vm.pcSettings.loadUpdate() }
    LaunchedEffect(Unit) { vm.loadDeviceAlerts() }

    if (compactPhone()) {
        PhoneSettings(vm, owner, said, onSaid = { said = it }, onAsk = { asking = it }, onLockAlerts = ::turnOnLockAlerts,
            onAbout, onAccount, onModerators, onPc, onDiscord, onPcs)
    } else Scaffold(containerColor = colors.sheet, topBar = { Bar(t("mobile.settings.title")) }) { padding ->
        LazyColumn(contentPadding = ScreenPadding, modifier = Modifier.padding(padding).fillMaxSize()) {
            item { SectionTitle(t("mobile.settings.people")) }
            item {
                Card {
                    // The owner's password is reset on the PC, and their devices are in PC settings.
                    // Shown until the PC says who this is, so a moderator can always reach it.
                    if (!owner) Item(t("account.title"), subtitle = vm.me?.user ?: vm.user, onClick = onAccount)
                    if (owner) {
                        Item(t("mobile.mod.title"), onClick = onModerators)
                        // A new version shows here too, so the owner sees it without opening PC settings.
                        val update = vm.pcSettings.update?.takeIf { it.available }?.latest?.version
                        Item(
                            t("page.app_settings"),
                            subtitle = update?.let { t("update.available", "version" to it) } ?: t("mobile.pc.hint"),
                            onClick = onPc,
                        )
                        Item(t("discord.title"), subtitle = t("mobile.discord.hint"), onClick = onDiscord)
                    }
                }
            }
            item { SectionTitle(t("mobile.settings.theme")) }
            item {
                Card(Modifier.selectableGroup()) {
                    for (name in THEMES) {
                        Choice(t("theme.$name"), selected = vm.theme == name) { vm.chooseTheme(name) }
                    }
                }
            }
            item { SectionTitle(t("mobile.settings.words")) }
            item {
                Card(Modifier.selectableGroup()) {
                    Choice(t("mode.simple"), t("mode.simple_hint"), selected = !vm.technical) { vm.chooseTechnical(false) }
                    Choice(t("mode.technical"), t("mode.technical_hint"), selected = vm.technical) { vm.chooseTechnical(true) }
                }
            }
            item { SectionTitle(t("streamer.title")) }
            item {
                Card {
                    Item(
                        t("streamer.switch"),
                        info = t("streamer.hint"),
                        trailing = { Switch(checked = StreamerMode.on, onCheckedChange = vm::chooseStreamer) },
                    )
                }
            }
            item {
                Card {
                    Item(t("tips.show_all"), info = said ?: t("tips.show_all_hint"), onClick = {
                        vm.showAllAgain { ok -> said = vm.strings.t(if (ok) "tips.show_all_done" else "tips.show_all_failed") }
                    })
                }
            }
            item { SectionTitle(t("mobile.settings.unlock")) }
            item {
                Card {
                    Item(
                        t("mobile.settings.unlock_on"),
                        info = t("mobile.settings.unlock_hint"),
                        trailing = { Switch(checked = vm.unlock, onCheckedChange = vm::chooseUnlock) },
                    )
                }
            }
            item { SectionTitle(t("mobile.settings.lock_alerts")) }
            item {
                Card {
                    Item(
                        t("mobile.settings.lock_alerts_on"),
                        info = t("mobile.settings.lock_alerts_hint"),
                        trailing = {
                            Switch(
                                checked = vm.lockAlerts,
                                enabled = !vm.phone.busy && BuildConfig.HAS_FIREBASE,
                                onCheckedChange = { on -> if (on) turnOnLockAlerts() else vm.chooseLockAlerts(false) },
                            )
                        },
                    )
                    if (!BuildConfig.HAS_FIREBASE) Note(t("mobile.settings.lock_alerts_not_in_build"), color = colors.text3)
                    vm.phone.problem?.let { Note(it.text(), color = colors.danger) }
                }
            }
            vm.deviceAlerts?.let { chosen ->
                item { SectionTitle(t("desktop.device_alerts.title")) }
                item { DeviceAlertsCard(vm, chosen) }
            }
            item { SectionTitle(t("mobile.settings.this_pc")) }
            item {
                Card {
                    Item(t("mobile.settings.pc_address"), subtitle = vm.pairing?.let { "${it.host}:${it.port}" } ?: t("value.unknown"))
                    Item(t("mobile.settings.pc_version"), subtitle = vm.agentVersion ?: t("value.unknown"))
                    Item(t("mobile.settings.signed_in_as"), subtitle = vm.me?.user ?: vm.user ?: t("value.unknown"))
                    Item(t("mobile.settings.rescan"), info = t("mobile.settings.rescan_hint"), onClick = vm::rescan)
                    Item(t("mobile.settings.sign_out"), onClick = { asking = "sign_out" })
                    Item(t("mobile.settings.forget_pc"), onClick = { asking = "forget_pc" })
                }
            }
            item { SectionTitle(t("mobile.settings.help")) }
            item { Card { Item(t("mobile.about.title"), onClick = onAbout) } }
        }
    }

    when (asking) {
        "sign_out" -> Confirm(
            title = t("mobile.settings.sign_out_title"),
            body = t("mobile.settings.sign_out_body"),
            confirm = t("mobile.settings.sign_out"),
            danger = true,
            onConfirm = {
                asking = null
                vm.signOut()
            },
            onDismiss = { asking = null },
        )
        "forget_pc" -> Confirm(
            title = t("mobile.settings.forget_pc_title"),
            body = t("mobile.settings.forget_pc_body"),
            confirm = t("mobile.settings.forget_pc"),
            danger = true,
            onConfirm = {
                asking = null
                vm.forgetPc()
            },
            onDismiss = { asking = null },
        )
    }
}

/** The upright phone's Settings tab, in the order of the desktop's settings. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PhoneSettings(
    vm: AppViewModel,
    owner: Boolean,
    said: String?,
    onSaid: (String) -> Unit,
    onAsk: (String) -> Unit,
    onLockAlerts: () -> Unit,
    onAbout: () -> Unit,
    onAccount: () -> Unit,
    onModerators: () -> Unit,
    onPc: () -> Unit,
    onDiscord: () -> Unit,
    onPcs: () -> Unit,
) {
    val colors = LocalColors.current
    val unknown = t("value.unknown")
    PaperPage { padding ->
        LazyColumn(contentPadding = ScreenPadding, verticalArrangement = Gap, modifier = Modifier.padding(padding).fillMaxSize()) {
            item { PageTitle(t("mobile.settings.title")) }
            item { SectionHeading(t("mobile.settings.people")) }
            item {
                // The owner's own account lives on the PC, so owners get Moderators and others get Account.
                ListGroup(
                    rows = if (owner) {
                        listOf<@Composable () -> Unit>({ ListRow(t("mobile.mod.title"), onClick = onModerators) })
                    } else {
                        listOf<@Composable () -> Unit>({ ListRow(t("account.title"), subtitle = vm.me?.user ?: vm.user, onClick = onAccount) })
                    },
                )
            }
            if (owner) {
                item {
                    val update = vm.pcSettings.update?.takeIf { it.available }?.latest?.version
                    ListGroup(
                        rows = listOf<@Composable () -> Unit>(
                            { ListRow(t("page.app_settings"), subtitle = update?.let { t("update.available", "version" to it) }, onClick = onPc) },
                            { ListRow(t("discord.title"), onClick = onDiscord) },
                            { ListRow(t("desktop.pcs.title"), onClick = onPcs) },
                        ),
                    )
                }
            }
            item { SectionHeading(t("mobile.settings.theme")) }
            item {
                ListGroup(
                    Modifier.selectableGroup(),
                    rows = THEMES.map { name -> @Composable { Choice(t("theme.$name"), selected = vm.theme == name) { vm.chooseTheme(name) } } },
                )
            }
            item { SectionHeading(t("mobile.settings.words")) }
            item {
                SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                    for ((index, technical) in listOf(false, true).withIndex()) {
                        SegmentedButton(
                            selected = vm.technical == technical,
                            onClick = { vm.chooseTechnical(technical) },
                            shape = SegmentedButtonDefaults.itemShape(index, 2),
                            icon = {},
                        ) { Text(t(if (technical) "mode.technical" else "mode.simple")) }
                    }
                }
            }
            item {
                ListGroup(
                    Modifier.padding(top = 12.dp),
                    rows = listOf<@Composable () -> Unit>(
                        { SwitchRow(t("streamer.title"), StreamerMode.on, onChange = vm::chooseStreamer) },
                        { SwitchRow(t("mobile.settings.unlock"), vm.unlock, onChange = vm::chooseUnlock) },
                        {
                            SwitchRow(
                                t("mobile.settings.lock_alerts"),
                                vm.lockAlerts,
                                enabled = !vm.phone.busy && BuildConfig.HAS_FIREBASE,
                            ) { on -> if (on) onLockAlerts() else vm.chooseLockAlerts(false) }
                        },
                    ),
                )
            }
            if (!BuildConfig.HAS_FIREBASE) item { Note(t("mobile.settings.lock_alerts_not_in_build"), color = colors.text3) }
            vm.phone.problem?.let { item { Note(it.text(), color = colors.danger) } }
            item {
                ListGroup(
                    rows = listOf {
                        ListRow(t("tips.show_all"), subtitle = said, titleColor = colors.accentInk, onClick = {
                            vm.showAllAgain { ok -> onSaid(vm.strings.t(if (ok) "tips.show_all_done" else "tips.show_all_failed")) }
                        })
                    },
                )
            }
            vm.deviceAlerts?.let { chosen ->
                item { SectionHeading(t("desktop.device_alerts.title")) }
                item { DeviceAlertsGroup(vm, chosen) }
            }
            item { SectionHeading(t("mobile.settings.this_pc")) }
            item {
                ListGroup(
                    rows = listOf<@Composable () -> Unit>(
                        { ListRow(t("mobile.settings.pc_address"), trailing = { RowValue(vm.pairing?.let { "${it.host}:${it.port}" } ?: unknown) }) },
                        { ListRow(t("mobile.settings.pc_version"), trailing = { RowValue(vm.agentVersion ?: unknown) }) },
                        { ListRow(t("mobile.settings.signed_in_as"), trailing = { RowValue(vm.me?.user ?: vm.user ?: unknown) }) },
                    ),
                )
            }
            item {
                ListGroup(
                    rows = listOf<@Composable () -> Unit>(
                        { ListRow(t("mobile.settings.rescan"), titleColor = colors.accentInk, leading = { RowIcon(CbIcons.qr) }, onClick = vm::rescan) },
                        { ListRow(t("mobile.settings.sign_out"), titleColor = colors.accentInk, onClick = { onAsk("sign_out") }) },
                        { ListRow(t("mobile.settings.forget_pc"), titleColor = colors.danger, onClick = { onAsk("forget_pc") }) },
                    ),
                )
            }
            item {
                ListGroup(rows = listOf { ListRow(t("mobile.about.title"), leading = { RowIcon(CbIcons.help) }, onClick = onAbout) })
            }
        }
    }
}

/** A row's value at its end, in the quieter text color. */
@Composable
internal fun RowValue(text: String) {
    Text(text, style = LocalType.current.body, color = LocalColors.current.text2)
}

/** A small icon at the start of a row. */
@Composable
internal fun RowIcon(icon: ImageVector) {
    Icon(icon, contentDescription = null, tint = LocalColors.current.accentInk, modifier = Modifier.size(22.dp))
}

/** The phone's alert choices as switch rows. */
@Composable
private fun DeviceAlertsGroup(vm: AppViewModel, chosen: DeviceAlerts) {
    val on = chosen.events.filterValues { it }.keys
    val own: @Composable () -> Unit = {
        SwitchRow(t("desktop.device_alerts.own"), chosen.own, enabled = !vm.phone.busy) { vm.chooseDeviceAlerts(it, on) }
    }
    val events = if (!chosen.own) emptyList() else chosen.events.map { (event, picked) ->
        @Composable {
            SwitchRow(t("alert_event.$event"), picked, enabled = !vm.phone.busy) {
                vm.chooseDeviceAlerts(true, if (it) on + event else on - event)
            }
        }
    }
    ListGroup(rows = listOf(own) + events)
}

/** The shared list from PC settings, or this phone's own choice of alerts
 * (kept with this sign-in on the PC; lock screen and the Notifications tab alike). */
@Composable
private fun DeviceAlertsCard(vm: AppViewModel, chosen: DeviceAlerts) {
    val on = chosen.events.filterValues { it }.keys
    Card {
        Item(
            t("desktop.device_alerts.own"),
            info = t("desktop.device_alerts.own_hint"),
            trailing = {
                Switch(checked = chosen.own, enabled = !vm.phone.busy, onCheckedChange = { vm.chooseDeviceAlerts(it, on) })
            },
        )
        if (chosen.own) {
            for ((event, picked) in chosen.events) {
                Item(
                    t("alert_event.$event"),
                    trailing = {
                        Switch(
                            checked = picked,
                            enabled = !vm.phone.busy,
                            onCheckedChange = { vm.chooseDeviceAlerts(true, if (it) on + event else on - event) },
                        )
                    },
                )
            }
        }
    }
}

@Composable
private fun Choice(title: String, subtitle: String? = null, selected: Boolean, onSelect: () -> Unit) {
    androidx.compose.foundation.layout.Box(
        Modifier.selectable(selected = selected, role = Role.RadioButton, onClick = onSelect),
    ) {
        Item(title, info = subtitle, trailing = { RadioButton(selected = selected, onClick = null) })
    }
}
