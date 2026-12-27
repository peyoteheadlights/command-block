package io.github.peyoteheadlights.mcsc.ui

import android.net.Uri
import androidx.compose.animation.AnimatedContentTransitionScope
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Icon
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.navigation.NavBackStackEntry
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController

private data class Tab(val route: String, val key: String, val icon: ImageVector)

private val TABS = listOf(
    Tab("servers", "mobile.tab.servers", CbIcons.servers),
    Tab("alerts", "mobile.tab.notifications", CbIcons.bell),
    Tab("settings", "mobile.tab.settings", CbIcons.gear),
)

/** Full-screen forms pushed over a tab: no bottom bar under them. */
private val FORMS = setOf("servers/add", "rented-connect", "server/{id}/schedules/add", "server/{id}/content/modrinth", "server/{id}/quests/new/{which}")

/** The tab a screen belongs to. */
private fun tabOf(route: String?): String = when {
    route == null -> "servers"
    route.startsWith("alerts") -> "alerts"
    route.startsWith("settings") || route == "about" || route == "help" -> "settings"
    else -> "servers"
}

/** How long a page takes to slide in or out. */
private const val SLIDE_MILLIS = 300

/** The signed-in app: Servers, Notifications and Settings. */
@Composable
fun Main(vm: AppViewModel) {
    val nav = rememberNavController()
    val entry by nav.currentBackStackEntryAsState()
    val colors = LocalColors.current

    // A tapped notification: its server, and the Crashes view for a crash
    // alert when this account may read the console.
    val openAlert = { id: String, page: String? ->
        nav.navigate("server/${Uri.encode(id)}") { launchSingleTop = true }
        if (page == "crashes" && vm.readsConsole(id)) nav.navigate("server/${Uri.encode(id)}/crashes") { launchSingleTop = true }
    }
    LaunchedEffect(vm.pendingServer) {
        val id = vm.pendingServer ?: return@LaunchedEffect
        val page = vm.pendingPage
        vm.pendingServer = null
        vm.pendingPage = null
        openAlert(id, page)
    }

    // A tab in the top view: back to the list, then into that server.
    val link = remember(nav) {
        TopViewLink(
            openServer = { id ->
                nav.popBackStack("servers", inclusive = false)
                if (id != null) nav.navigate("server/${Uri.encode(id)}") { launchSingleTop = true }
            },
            addServer = { nav.navigate("servers/add") },
        )
    }

    Scaffold(
        containerColor = colors.sheet,
        bottomBar = {
            val route = entry?.destination?.route
            if (route !in FORMS) {
                // Inside a server, the picked tab takes the server's color.
                val serverId = entry?.arguments?.getString("id")?.takeIf { route?.startsWith("server/") == true }
                val color = serverId?.let { id -> vm.servers.list.firstOrNull { it.id == id }?.color }
                McscTheme(vm.shared, themeName(vm.theme), serverColor = color) {
                    // It slides away while the top view is open, over the desk's copper end.
                    Box(Modifier.background(LocalColors.current.deskWarm).clipToBounds()) {
                        val away by remember(link) { derivedStateOf { (link.binder?.at?.value ?: 0f) > 0f } }
                        Box(
                            Modifier
                                .graphicsLayer { translationY = (link.binder?.at?.value ?: 0f) * size.height }
                                // Off screen, TalkBack skips it.
                                .then(if (away) Modifier.clearAndSetSemantics {} else Modifier),
                        ) {
                            BottomBar(picked = tabOf(route), unread = vm.alerts.unread, onPick = { open(nav, it) })
                        }
                    }
                }
            }
        },
    ) { padding ->
        CompositionLocalProvider(LocalTopView provides link) {
            // A page opened from the top view grows out of its sheet instead of sliding.
            val still = LocalReduceMotion.current
            NavHost(
                nav,
                startDestination = "servers",
                modifier = Modifier.padding(padding),
                // A page slides in from the right over the last one, which
                // moves a third of the way left; back is the same backwards.
                // Changing tabs and "Remove animations" don't slide.
                enterTransition = { if (slides(still || link.grow)) slideInHorizontally(tween(SLIDE_MILLIS)) { it } else EnterTransition.None },
                exitTransition = { if (slides(still || link.grow)) slideOutHorizontally(tween(SLIDE_MILLIS)) { -it / 3 } else ExitTransition.None },
                popEnterTransition = { if (slides(still || link.grow)) slideInHorizontally(tween(SLIDE_MILLIS)) { -it / 3 } else EnterTransition.None },
                popExitTransition = { if (slides(still || link.grow)) slideOutHorizontally(tween(SLIDE_MILLIS)) { it } else ExitTransition.None },
            ) {
                composable("servers") {
                    ServersScreen(
                        vm,
                        onOpen = { nav.navigate("server/${android.net.Uri.encode(it)}") },
                        onAdd = { nav.navigate("servers/add") },
                        onRented = { nav.navigate("rented/${Uri.encode(it)}") },
                        onConnectRented = { nav.navigate("rented-connect") },
                    )
                }
                composable("rented/{id}") { back -> RentedScreen(vm, back.serverId(), onBack = { nav.popBackStack() }) }
                composable("rented-connect") { ConnectPanelScreen(vm, onBack = { nav.popBackStack() }) }
                composable("servers/add") {
                    AddServerScreen(vm, onBack = { nav.popBackStack() }, onOpen = { id ->
                        // The new server opens in place of the "+" screen.
                        nav.popBackStack()
                        nav.navigate("server/${Uri.encode(id)}")
                    }, onConnectRented = { nav.navigate("rented-connect") })
                }
                composable("server/{id}") { back ->
                    val id = back.arguments?.getString("id").orEmpty()
                    ServerScreen(
                        vm, id,
                        onBack = { nav.popBackStack() },
                        onOpen = { page -> nav.navigate("server/${Uri.encode(id)}/$page") },
                        onHelp = { nav.navigate("server/${Uri.encode(id)}/help") },
                    )
                }
                composable("server/{id}/console") { back ->
                    val id = back.serverId()
                    ConsoleScreen(vm, id, onBack = { nav.popBackStack() }, onOlderLogs = { nav.navigate("server/${Uri.encode(id)}/logs") })
                }
                composable("server/{id}/logs") { back ->
                    OlderLogsScreen(vm, back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("server/{id}/chat") { back ->
                    val id = back.serverId()
                    if (compactPhone()) PlayersAndChatScreen(vm, id, onBack = { nav.popBackStack() })
                    else ChatScreen(vm, id, onBack = { nav.popBackStack() })
                }
                composable("server/{id}/players") { back ->
                    val id = back.serverId()
                    if (compactPhone()) PlayersAndChatScreen(vm, id, onBack = { nav.popBackStack() })
                    else PlayersScreen(vm, id, onBack = { nav.popBackStack() }, onChat = { nav.navigate("server/${Uri.encode(id)}/chat") })
                }
                composable("server/{id}/performance") { back ->
                    PerformanceScreen(vm, back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("server/{id}/backups") { back ->
                    val id = back.serverId()
                    BackupsScreen(vm, id, onBack = { nav.popBackStack() }, onRestoreWorld = { nav.navigate("server/${Uri.encode(id)}/world") })
                }
                composable("server/{id}/world") { back ->
                    val id = back.serverId()
                    if (compactPhone()) {
                        BackupsScreen(vm, id, onBack = { nav.popBackStack() }, onRestoreWorld = {}, toWorld = true)
                    } else {
                        WorldRestoreScreen(vm, id, onBack = { nav.popBackStack() })
                    }
                }
                composable("server/{id}/schedules") { back ->
                    val id = back.serverId()
                    SchedulesScreen(vm, id, onBack = { nav.popBackStack() }, onAdd = { nav.navigate("server/${Uri.encode(id)}/schedules/add") })
                }
                composable("server/{id}/schedules/add") { back ->
                    AddScheduleScreen(vm, back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("server/{id}/content") { back ->
                    val id = back.serverId()
                    ContentScreen(
                        vm, id,
                        onBack = { nav.popBackStack() },
                        onChangeType = { nav.navigate("server/${Uri.encode(id)}/settings") },
                        onModrinth = { nav.navigate("server/${Uri.encode(id)}/content/modrinth") },
                    )
                }
                composable("server/{id}/content/modrinth") { back ->
                    ModrinthScreen(vm, back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("server/{id}/game") { back ->
                    val id = back.serverId()
                    if (compactPhone()) {
                        SettingsScreen(
                            vm, id,
                            onBack = { nav.popBackStack() },
                            onFiles = { nav.navigate("server/${Uri.encode(id)}/files") },
                            onRemoved = { nav.popBackStack("servers", inclusive = false) },
                            toGame = true,
                        )
                    } else GameSettingsScreen(vm, id, onBack = { nav.popBackStack() })
                }
                composable("server/{id}/settings") { back ->
                    val id = back.serverId()
                    val onFiles = { nav.navigate("server/${Uri.encode(id)}/files") }
                    // The server is gone: back to All servers, not to its page.
                    val onRemoved = { nav.popBackStack("servers", inclusive = false); Unit }
                    if (compactPhone()) SettingsScreen(vm, id, onBack = { nav.popBackStack() }, onFiles = onFiles, onRemoved = onRemoved, toGame = false)
                    else ServerSettingsScreen(
                        vm, id,
                        onBack = { nav.popBackStack() },
                        onFiles = onFiles,
                        onGame = { nav.navigate("server/${Uri.encode(id)}/game") },
                        onRemoved = onRemoved,
                    )
                }
                composable("server/{id}/store") { back ->
                    val id = back.serverId()
                    StoreScreen(vm, id, onBack = { nav.popBackStack() }, onSettings = { nav.navigate("server/${Uri.encode(id)}/settings") })
                }
                composable("server/{id}/files") { back ->
                    FilesScreen(vm, back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("server/{id}/diagnose") { back ->
                    DiagnoseScreen(vm, back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("server/{id}/quests") { back ->
                    val id = back.serverId()
                    QuestsScreen(vm, id, onBack = { nav.popBackStack() }, onNew = { nav.navigate("server/${Uri.encode(id)}/quests/new/$it") })
                }
                composable("server/{id}/quests/new/{which}") { back ->
                    NewQuestScreen(vm, back.serverId(), back.arguments?.getString("which") ?: "quest", onBack = { nav.popBackStack() })
                }
                composable("server/{id}/events") { back ->
                    val id = back.serverId()
                    val openCrash = { crash: Long -> nav.navigate("server/${Uri.encode(id)}/crashes/$crash") }
                    if (compactPhone()) ActivityScreen(vm, id, crashes = false, onBack = { nav.popBackStack() }, onOpen = openCrash)
                    else EventsScreen(vm, id, onBack = { nav.popBackStack() }, onCrashes = { nav.navigate("server/${Uri.encode(id)}/crashes") })
                }
                composable("server/{id}/crashes") { back ->
                    val id = back.serverId()
                    val openCrash = { crash: Long -> nav.navigate("server/${Uri.encode(id)}/crashes/$crash") }
                    if (compactPhone()) ActivityScreen(vm, id, crashes = true, onBack = { nav.popBackStack() }, onOpen = openCrash)
                    else CrashesScreen(vm, id, onBack = { nav.popBackStack() }, onOpen = openCrash)
                }
                composable("server/{id}/crashes/{crash}") { back ->
                    val crash = back.arguments?.getString("crash")?.toLongOrNull() ?: return@composable
                    CrashScreen(vm, back.serverId(), crash, onBack = { nav.popBackStack() })
                }
                composable("alerts") {
                    NotificationsScreen(vm, onOpenServer = openAlert)
                }
                composable("settings") {
                    SettingsScreen(
                        vm,
                        onAbout = { nav.navigate("about") },
                        onAccount = { nav.navigate("settings/account") },
                        onModerators = { nav.navigate("settings/moderators") },
                        onPc = { nav.navigate("settings/pc") },
                        onDiscord = { nav.navigate("settings/discord") },
                        onPcs = { nav.navigate("settings/pcs") },
                    )
                }
                composable("settings/pcs") { YourPcsScreen(vm, onBack = { nav.popBackStack() }) }
                composable("settings/discord") { DiscordScreen(vm, onBack = { nav.popBackStack() }) }
                composable("settings/account") { AccountScreen(vm, onBack = { nav.popBackStack() }) }
                composable("settings/pc") {
                    PcSettingsScreen(
                        vm,
                        onBack = { nav.popBackStack() },
                        onDevices = { nav.navigate("settings/pc/devices") },
                        onAlerts = { nav.navigate("settings/pc/alerts") },
                    )
                }
                composable("settings/pc/devices") { DevicesScreen(vm, onBack = { nav.popBackStack() }) }
                composable("settings/pc/alerts") { AlertSettingsScreen(vm, onBack = { nav.popBackStack() }) }
                composable("settings/moderators") {
                    ModeratorsScreen(
                        vm,
                        onBack = { nav.popBackStack() },
                        onOpen = { nav.navigate("settings/moderators/${Uri.encode(it)}") },
                        onAdd = { nav.navigate("settings/moderators-add") },
                    )
                }
                composable("settings/moderators-add") {
                    AddModeratorScreen(vm, onBack = { nav.popBackStack() }, onAdded = { name ->
                        // The invite opens in place of the form; back goes to the list.
                        nav.popBackStack()
                        nav.navigate("settings/moderators/${Uri.encode(name)}/invite")
                    })
                }
                composable("settings/moderators/{name}") { back ->
                    val name = back.arguments?.getString("name").orEmpty()
                    ModeratorScreen(
                        vm, name,
                        onBack = { nav.popBackStack() },
                        onServer = { id -> nav.navigate("settings/moderators/${Uri.encode(name)}/server/${Uri.encode(id)}") },
                        onInvite = { nav.navigate("settings/moderators/${Uri.encode(name)}/invite") },
                    )
                }
                composable("settings/moderators/{name}/invite") { back ->
                    InviteScreen(vm, back.arguments?.getString("name").orEmpty(), onDone = { nav.popBackStack() })
                }
                composable("settings/moderators/{name}/server/{id}") { back ->
                    ModeratorServerScreen(vm, back.arguments?.getString("name").orEmpty(), back.serverId(), onBack = { nav.popBackStack() })
                }
                composable("about") { AboutScreen(vm, onBack = { nav.popBackStack() }, onHelp = { nav.navigate("help") }) }
                composable("help") { HelpScreen(onBack = { nav.popBackStack() }) }
                // Help opened from a server's top bar stays in the Servers tab.
                composable("server/{id}/help") { HelpScreen(onBack = { nav.popBackStack() }) }
            }
        }
    }
}

/** Pages slide unless "Remove animations" is on or the page is in another tab. */
private fun AnimatedContentTransitionScope<NavBackStackEntry>.slides(still: Boolean): Boolean =
    !still && tabOf(initialState.destination.route) == tabOf(targetState.destination.route)

/**
 * Servers, Notifications and Settings. The picked tab is drawn in the accent
 * color; on Android a short bar on top of it slides over to the new tab.
 */
@Composable
private fun BottomBar(picked: String, unread: Int, onPick: (String) -> Unit) {
    val colors = LocalColors.current
    val type = LocalType.current
    Column(
        Modifier
            .fillMaxWidth()
            .background(colors.surface)
            .windowInsetsPadding(WindowInsets.navigationBars),
    ) {
        Spacer(Modifier.fillMaxWidth().height(1.5.dp).background(colors.edge))
        BoxWithConstraints(Modifier.fillMaxWidth().height(80.dp)) {
            val width = maxWidth / TABS.size
            val index = TABS.indexOfFirst { it.route == picked }.coerceAtLeast(0)
            val x by animateDpAsState(
                width * index + (width - 28.dp) / 2,
                if (LocalReduceMotion.current) snap() else tween(250),
                label = "tab marker",
            )
            Row(Modifier.fillMaxWidth().fillMaxHeight().selectableGroup()) {
                for (tab in TABS) {
                    val on = tab.route == picked
                    val tint = if (on) colors.accentInk else colors.text2
                    Column(
                        Modifier
                            .weight(1f)
                            .fillMaxHeight()
                            .selectable(selected = on, role = Role.Tab, onClick = { onPick(tab.route) })
                            .padding(top = 10.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        val count = if (tab.route == "alerts") unread else 0
                        BadgedBox(badge = { if (count > 0) Badge { Text(if (count > 99) "99+" else count.toString()) } }) {
                            Icon(tab.icon, contentDescription = null, tint = tint, modifier = Modifier.size(26.dp))
                        }
                        Spacer(Modifier.height(3.dp))
                        Text(t(tab.key), style = type.tab, color = tint, fontWeight = if (on) FontWeight.Bold else FontWeight.Medium)
                    }
                }
            }
            Box(
                Modifier
                    .offset(x = x)
                    .width(28.dp)
                    .height(3.dp)
                    .background(colors.accent, RoundedCornerShape(bottomStart = 3.dp, bottomEnd = 3.dp)),
            )
        }
    }
}

private fun NavBackStackEntry.serverId(): String = arguments?.getString("id").orEmpty()

private fun open(nav: NavHostController, route: String) {
    nav.navigate(route) {
        popUpTo(nav.graph.findStartDestination().id) { saveState = true }
        launchSingleTop = true
        restoreState = true
    }
}
