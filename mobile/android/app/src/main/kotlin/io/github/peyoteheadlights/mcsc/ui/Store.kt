package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import io.github.peyoteheadlights.mcsc.core.Store

/**
 * A server's Store tab, like the desktop app (desktop/store.py): connected
 * or not, the store's link, its packages with prices, Open Tebex, the
 * copy-paste checklist and the Store ranks. The key is typed once and never
 * shown again: the agent keeps it.
 */
@Composable
fun StoreScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onSettings: () -> Unit) {
    val pages = vm.pages(serverId)
    val strings = vm.strings
    val colors = LocalColors.current
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    var key by remember { mutableStateOf("") }
    // own -> the gameplay question, never -> the never-sold list (with Mojang's warning when it changes gameplay).
    var asking by remember { mutableStateOf<String?>(null) }
    var changesGameplay by remember { mutableStateOf(false) }
    var remind by remember { mutableStateOf<List<String>>(emptyList()) }
    LaunchedEffect(serverId) { pages.loadStore() }
    val read = pages.store
    val view = read.value
    val compact = compactPhone()

    ServerFrame(
        vm, serverId,
        title = if (compact) "" else t("desktop.store.title"),
        onBack = onBack,
        refreshing = read.loading,
        onRefresh = pages::loadStore,
        overlay = {
            val never = view?.neverSold.orEmpty().joinToString("\n") { "- $it" }
            when {
                remind.isNotEmpty() -> Confirm(
                    t("desktop.store.remind_title"),
                    t("desktop.store.remind", "names" to remind.joinToString(", ")) + "\n\n" + never,
                    t("desktop.store.got_it"),
                    danger = false,
                    onConfirm = { remind = emptyList() },
                    onDismiss = { remind = emptyList() },
                )
                asking == "own" -> Confirm(
                    t("desktop.store.own_package"), t("desktop.store.gameplay_question"), t("desktop.store.gameplay_yes"),
                    danger = false,
                    onConfirm = { changesGameplay = true; asking = "never" },
                    onDismiss = { changesGameplay = false; asking = "never" },
                    dismiss = t("desktop.store.gameplay_no"),
                )
                asking == "never" -> Confirm(
                    t("desktop.store.own_package"),
                    (if (changesGameplay) view?.gameplayWarning.orEmpty() + "\n\n" else "") + t("desktop.store.never_sold") + "\n" + never,
                    t("desktop.store.got_it"),
                    danger = false,
                    onConfirm = { asking = null },
                    onDismiss = { asking = null },
                )
            }
        },
    ) {
        if (compact) {
            storePage(vm, serverId, key, { key = it.take(200) }, onSettings, { asking = "own" }) { remind = it }
            return@ServerFrame
        }
        item { Note(t("desktop.store.hint")) }
        read.problem?.let { item { ProblemNote(it, onRetry = pages::loadStore) } }
        if (view == null) {
            if (read.problem == null) item { Note(t("mobile.common.loading")) }
            return@ServerFrame
        }
        val usable = Store.usable(view)
        item {
            Card {
                when {
                    !view.offered -> Note(view.reason.orEmpty())
                    view.needsType -> {
                        Note(t("desktop.store.needs_type"), color = colors.text)
                        Item(t("perf.open_settings"), onClick = onSettings)
                    }
                    else -> {
                        Item(t(if (view.connected) "desktop.store.connected" else "desktop.store.not_connected"))
                        view.store.link?.let { Note(t("desktop.store.link", "link" to it)) }
                        Note(t("desktop.store.buy", "command" to view.buyCommand))
                        view.offlineWarning?.let { Note(it, color = colors.danger) }
                        if (view.ranksByHand) Note(t("desktop.store.ranks_by_hand"))
                        val ranks = view.ranks.filter { it.made }.joinToString(", ") { it.name }
                        if (ranks.isNotEmpty()) Note(t("desktop.store.ranks", "ranks" to ranks))
                        Note(t("desktop.store.chat_note"), color = colors.text3)
                        Note(view.fees, color = colors.text3)
                    }
                }
                if (usable) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        PasswordField(key, { key = it.take(200) }, t("desktop.store.key"), hint = t("desktop.store.key_hint"))
                    }
                    Presses(
                        listOf(
                            Press(t("desktop.store.connect"), { pages.connectStore(key, strings) { key = "" } }, enabled = !pages.storeBusy && key.isNotBlank()),
                            Press(t("desktop.store.check"), { pages.checkStore(strings) { remind = it } }, enabled = !pages.storeBusy && view.keySaved),
                            Press(t("desktop.store.own_package"), { asking = "own" }),
                        ),
                    )
                }
                Item(t("desktop.store.open_tebex"), external = true, onClick = { openLink(context, view.openTebex) })
            }
        }
        item { SaidNote(pages.storeSaid) }
        view.packages?.let { packages ->
            item { SectionTitle(t("desktop.store.packages")) }
            item {
                Card {
                    if (packages.isEmpty()) Note(t("desktop.store.no_packages"))
                    for (p in packages) Item(Store.packageLine(view, p))
                }
            }
        }
        if (usable) {
            item { SectionTitle(t("desktop.store.checklist")) }
            item {
                Card {
                    Note(t("desktop.store.checklist_hint"))
                    Text(view.checklist, fontFamily = FontFamily.Monospace, color = colors.text, modifier = Modifier.padding(16.dp))
                    Presses(listOf(Press(t("desktop.copy"), { clipboard.setText(AnnotatedString(view.checklist)) })))
                }
            }
        }
    }
}

/**
 * The Store on a phone held upright: the store and its ranks in one row,
 * the packages with their prices, Add your own package, then the Tebex key
 * with Check my store and Open Tebex, and the steps to copy.
 */
private fun LazyListScope.storePage(
    vm: AppViewModel,
    serverId: String,
    key: String,
    onKey: (String) -> Unit,
    onSettings: () -> Unit,
    onOwn: () -> Unit,
    onRemind: (List<String>) -> Unit,
) {
    val pages = vm.pages(serverId)
    val read = pages.store
    item { PageTitle(t("desktop.store.title")) }
    read.problem?.let { item { ProblemNote(it, onRetry = pages::loadStore) } }
    val view = read.value
    if (view == null) {
        if (read.problem == null) item { Note(t("mobile.common.loading")) }
        return
    }
    val usable = Store.usable(view)
    item {
        val colors = LocalColors.current
        when {
            !view.offered -> ListGroup(rows = listOf { ListRow(view.reason.orEmpty(), leading = { StoreIcon() }) })
            view.needsType -> ListGroup(rows = listOf { ListRow(t("desktop.store.needs_type"), t("perf.open_settings"), onClick = onSettings, leading = { StoreIcon() }) })
            else -> Column {
                val ranks = view.ranks.filter { it.made }.joinToString(", ") { it.name }
                ListGroup(
                    rows = listOf {
                        ListRow(
                            view.store.link?.let { t("desktop.store.link", "link" to it) }
                                ?: t(if (view.connected) "desktop.store.connected" else "desktop.store.not_connected"),
                            listOfNotNull(
                                view.store.link?.let { t(if (view.connected) "desktop.store.connected" else "desktop.store.not_connected") },
                                t("desktop.store.ranks", "ranks" to ranks).takeIf { ranks.isNotEmpty() },
                                t("desktop.store.buy", "command" to view.buyCommand),
                            ).joinToString("\n"),
                            leading = { StoreIcon() },
                        )
                    },
                )
                view.offlineWarning?.let { Note(it, color = colors.danger, modifier = Modifier.padding(horizontal = 4.dp)) }
                if (view.ranksByHand) Note(t("desktop.store.ranks_by_hand"))
            }
        }
    }
    item { SaidNote(pages.storeSaid) }
    view.packages?.let { packages ->
        item { SectionHeading(t("desktop.store.packages")) }
        item {
            ListGroup(
                rows = if (packages.isEmpty()) listOf { ListRow(t("desktop.store.no_packages")) }
                else packages.map { p ->
                    @Composable {
                        val price = Store.price(view, p)
                        ListRow(
                            p.name,
                            p.rank?.let { id -> "✓ " + (view.ranks.firstOrNull { it.id == id }?.name ?: id) },
                            trailing = if (price != null) { { Text(price, style = LocalType.current.body, color = LocalColors.current.text) } } else null,
                        )
                    }
                },
            )
        }
    }
    if (usable) {
        item {
            CbButton(t("desktop.store.own_package"), onOwn, Modifier.fillMaxWidth().padding(16.dp), icon = CbIcons.plus, big = true)
        }
    }
    item {
        val context = LocalContext.current
        val strings = vm.strings
        Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (usable) {
                PasswordField(key, onKey, t("desktop.store.key"))
                CbButton(
                    t("desktop.store.connect"), { pages.connectStore(key, strings) { onKey("") } },
                    Modifier.fillMaxWidth(), enabled = !pages.storeBusy && key.isNotBlank(),
                )
                CbButton(
                    t("desktop.store.check"), { pages.checkStore(strings, onRemind) },
                    Modifier.fillMaxWidth(), ButtonKind.TONAL, enabled = !pages.storeBusy && view.keySaved,
                )
            }
            CbButton(t("desktop.store.open_tebex"), { openLink(context, view.openTebex) }, Modifier.fillMaxWidth(), ButtonKind.PLAIN, icon = CbIcons.link)
        }
    }
    if (usable) {
        item {
            val clipboard = LocalClipboardManager.current
            SectionHeading(t("desktop.store.checklist"), t("desktop.copy")) { clipboard.setText(AnnotatedString(view.checklist)) }
        }
        item {
            ListGroup(rows = listOf {
                Text(
                    view.checklist, fontFamily = FontFamily.Monospace, style = LocalType.current.small,
                    color = LocalColors.current.text, modifier = Modifier.padding(16.dp),
                )
            })
        }
    }
}

/** The store picture at the start of the store's row. */
@Composable
private fun StoreIcon() {
    Icon(CbIcons.store, contentDescription = null, tint = LocalColors.current.accentInk, modifier = Modifier.size(24.dp))
}
