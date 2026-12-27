package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import io.github.peyoteheadlights.mcsc.core.Duplicate
import io.github.peyoteheadlights.mcsc.core.ServerForm

/**
 * The upright phone's one Settings page: Server settings, then Game
 * settings, then Duplicate and Remove at the bottom. Someone who may not
 * see Server settings gets only the game part. [toGame] opens it at the
 * Game settings heading.
 */
@Composable
fun SettingsScreen(vm: AppViewModel, serverId: String, onBack: () -> Unit, onFiles: () -> Unit, onRemoved: () -> Unit, toGame: Boolean) {
    val pages = vm.pages(serverId)
    val setup = pages.setup
    val content = pages.content
    val showServer = ServerForm.visible(vm.me)
    var asking by remember { mutableStateOf<SetupAsk?>(null) }
    var restarting by remember { mutableStateOf(false) }
    // Keyed on showServer too: the owner check can come in after the page opens.
    LaunchedEffect(serverId, showServer) {
        setup.clearSaid()
        content.clearSaid()
        if (showServer) loadServerSettings(vm, setup, copies = true)
        else if (Duplicate.allowed(vm.me)) setup.loadCopyOptions()
        loadGameSettings(content)
    }

    val listState = rememberLazyListState()
    // Opened on the game route: go to the Game settings heading once both
    // parts are in, so the page doesn't jump after.
    var arrived by rememberSaveable { mutableStateOf(!toGame) }
    val ready = (!showServer || setup.settings.value != null || setup.settings.problem != null) &&
        (content.game.value != null || content.game.problem != null)
    LaunchedEffect(arrived, ready) {
        if (!arrived && ready) {
            // Lazy rows only exist once on screen, so step down until the heading shows.
            while (true) {
                val info = listState.layoutInfo
                val heading = info.visibleItemsInfo.firstOrNull { it.key == GAME_HEADING }
                if (heading != null) {
                    listState.scrollToItem(heading.index)
                    break
                }
                val last = info.visibleItemsInfo.lastOrNull()?.index ?: break
                if (last >= info.totalItemsCount - 1) break
                listState.scrollToItem(last + 1)
            }
            arrived = true
        }
    }

    ServerFrame(
        vm, serverId, "", onBack,
        refreshing = setup.settings.loading,
        onRefresh = {
            if (showServer) loadServerSettings(vm, setup, copies = false)
            content.loadGame()
        },
        listState = listState,
        overlay = {
            ServerSettingsAsks(vm, setup, serverId, asking, done = { asking = null }, onRemoved = onRemoved)
            GameRestartAsk(vm, content, serverId, restarting) { restarting = false }
        },
    ) {
        item { PageTitle(t("desktop.page.settings")) }
        if (showServer) {
            item { SectionHeading(t("page.server_settings")) }
            serverSettingsItems(vm, setup, serverId, compact = true, onFiles = onFiles) { asking = it }
        }
        item(key = GAME_HEADING) { SectionHeading(t("page.game_settings")) }
        gameSettingsItems(vm, content, compact = true) { restarting = true }
        settingsBottomButtons(vm, setup, serverId) { asking = it }
    }
}

private const val GAME_HEADING = "game-heading"
