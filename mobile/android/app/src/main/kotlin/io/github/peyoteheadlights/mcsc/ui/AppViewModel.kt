package io.github.peyoteheadlights.mcsc.ui

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import io.github.peyoteheadlights.mcsc.core.AgentClient
import io.github.peyoteheadlights.mcsc.core.AgentException
import io.github.peyoteheadlights.mcsc.core.AlertState
import io.github.peyoteheadlights.mcsc.core.AlertSync
import io.github.peyoteheadlights.mcsc.core.AppAlert
import io.github.peyoteheadlights.mcsc.core.Community
import io.github.peyoteheadlights.mcsc.core.Compatibility
import io.github.peyoteheadlights.mcsc.core.DeviceAlerts
import io.github.peyoteheadlights.mcsc.core.Invite
import io.github.peyoteheadlights.mcsc.core.InviteLink
import io.github.peyoteheadlights.mcsc.core.KeptWake
import io.github.peyoteheadlights.mcsc.core.LiveFeed
import io.github.peyoteheadlights.mcsc.core.LiveSignal
import io.github.peyoteheadlights.mcsc.core.LoginResult
import io.github.peyoteheadlights.mcsc.core.Me
import io.github.peyoteheadlights.mcsc.core.PairResult
import io.github.peyoteheadlights.mcsc.core.Pairing
import io.github.peyoteheadlights.mcsc.core.PairingLink
import io.github.peyoteheadlights.mcsc.core.PairingParseException
import io.github.peyoteheadlights.mcsc.core.Permissions
import io.github.peyoteheadlights.mcsc.core.ServerListing
import io.github.peyoteheadlights.mcsc.core.ServerRow
import io.github.peyoteheadlights.mcsc.core.ServerStatus
import io.github.peyoteheadlights.mcsc.core.Strings
import io.github.peyoteheadlights.mcsc.core.Wake
import io.github.peyoteheadlights.mcsc.core.WidgetSnapshot
import io.github.peyoteheadlights.mcsc.graph
import io.github.peyoteheadlights.mcsc.push.Push
import io.github.peyoteheadlights.mcsc.widget.Widgets
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json

/** Where the app is before its main screens. */
sealed interface Stage {
    data object Welcome : Stage
    data object Scan : Stage
    data class Type(val problem: Message? = null) : Stage
    data object Checking : Stage
    data class Confirm(val pairing: Pairing, val fingerprint: String) : Stage

    /** A rescanned code for another PC: switching signs out of [current]. */
    data class Switch(val pairing: Pairing, val current: Pairing) : Stage
    data class Problem(val message: Message, val retry: Pairing? = null) : Stage
    data class SignIn(val problem: Message? = null, val busy: Boolean = false) : Stage

    /** A moderator's invite: their name is filled in, they choose a password. */
    data class Invite(val invite: io.github.peyoteheadlights.mcsc.core.Invite, val problem: Message? = null, val busy: Boolean = false) : Stage
    data object Ready : Stage
}

data class ServersUi(
    val list: List<ServerRow> = emptyList(),
    val loaded: Boolean = false,
    val checkedAt: Double? = null,
    val problem: Message? = null,
    val refreshing: Boolean = false,
    /** What Start all, Stop all or a move just did, in words. */
    val said: List<Message> = emptyList(),
)

data class ServerUi(
    val status: ServerStatus? = null,
    val checkedAt: Double? = null,
    /** The last status read failed: the state is unknown. */
    val problem: Message? = null,
    val busyAction: String? = null,
    val done: Message? = null,
    /** The PC refused the last action, in its words. A later read keeps it. */
    val refused: Message? = null,
)

data class PhoneUi(
    val busy: Boolean = false,
    val problem: Message? = null,
)

/** "Wake <PC>": [waking] since it was pressed, then [failed] after 2 minutes. */
data class WakeUi(
    val kept: KeptWake? = null,
    val waking: Boolean = false,
    val failed: Boolean = false,
    val awake: Boolean = false,
)

fun now(): Double = System.currentTimeMillis() / 1000.0

private val wakeJson = Json { ignoreUnknownKeys = true }

private val BACKUP_EVENTS = setOf("backup_completed", "backup_failed", "backup_deleted", "backup_restored", "backup_retention")

class AppViewModel(app: Application) : AndroidViewModel(app) {
    private val graph = app.graph
    private val prefs = graph.prefs

    var stage: Stage by mutableStateOf(
        when {
            prefs.pairing == null -> Stage.Welcome
            graph.vault.token() == null -> Stage.SignIn()
            else -> Stage.Ready
        },
    )
        private set

    /** Locked behind the phone's own unlock (fingerprint, face or PIN). */
    var locked: Boolean by mutableStateOf(prefs.unlock && stage == Stage.Ready)
        private set

    var theme: String by mutableStateOf(prefs.theme)
        private set
    var technical: Boolean by mutableStateOf(prefs.technical)
        private set
    var unlock: Boolean by mutableStateOf(prefs.unlock)
        private set
    var lockAlerts: Boolean by mutableStateOf(prefs.lockAlerts)
        private set

    /** The signed-in account, from /auth/me. */
    private var account: Me? by mutableStateOf(null)

    /** Warnings and tips this account hid with "Don't show again", from /auth/me. */
    var hidden: Set<String> by mutableStateOf(emptySet())
        private set

    /** The account on the server whose screen is open: what it may do there. */
    val me: Me? get() = account?.forServer(watching)

    /** Whether this account may read the console and Activity of [serverId]. */
    fun readsConsole(serverId: String): Boolean = account?.forServer(serverId)?.readsConsole != false
    var servers: ServersUi by mutableStateOf(ServersUi())
        private set
    var server: Map<String, ServerUi> by mutableStateOf(emptyMap())
        private set
    var alerts: AlertState by mutableStateOf(graph.alerts.read())
        private set
    var live: Boolean by mutableStateOf(false)
        private set
    var phone: PhoneUi by mutableStateOf(PhoneUi())
        private set

    /** This device's alerts (GET /api/account/alerts); null until read. */
    var deviceAlerts: DeviceAlerts? by mutableStateOf(null)
        private set

    var wake: WakeUi by mutableStateOf(WakeUi(kept = prefs.wake?.let { runCatching { wakeJson.decodeFromString(KeptWake.serializer(), it) }.getOrNull() }))
        private set
    var agentVersion: String? by mutableStateOf(prefs.agentVersion)
        private set

    /** A server to open (from a shortcut, the widget or an alert). */
    var pendingServer: String? by mutableStateOf(null)

    /** The page an alert names (ALERT_PAGES), opened after its server. */
    var pendingPage: String? = null

    /** mcsc://modrinth?..., the browser coming back from Sign in with Modrinth. */
    var modrinthReturn: String? by mutableStateOf(null)

    /** Scanning the code again from Settings, still signed in. */
    var rescanning: Boolean by mutableStateOf(false)
        private set

    val strings: Strings get() = graph.strings
    val shared get() = graph.shared
    val icons get() = graph.icons
    val pairing: Pairing? get() = prefs.pairing
    val user: String? get() = prefs.user

    private var foreground = false
    private var watching: String? by mutableStateOf(null)

    /** The server screens open now, newest last; the same server can be
     * open twice (its home and its Console) while one replaces the other. */
    private val watchers = mutableListOf<String>()
    private val pagesBy = mutableMapOf<String, ServerPages>()

    // The pages that belong to the signed-in account. Made again when it signs
    // out, with their own scope, so nothing of one PC or account shows on the
    // next and an update wait doesn't go on polling the old PC.
    private var accountScope = newAccountScope()

    /** The PC folder picker's listing, shared by every screen that chooses a folder. */
    var folders = FolderBrowser(accountScope, { client() }, { prefs.lastProblem = it.key })
        private set

    /** The "+" on All servers, kept while signed in so setting up shows its progress again. */
    var adding = AddServerPages(accountScope, { client() }, { prefs.lastProblem = it.key }, ::refreshServers)
        private set

    /** Settings > Moderators (owner only). */
    var moderators = ModeratorPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        private set

    /** Settings > Your account. */
    var yourAccount = AccountPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        private set

    /** Settings > PC settings (owner only). */
    var pcSettings = PcPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        private set

    /** Settings > Discord bot (owner only). */
    var discord = DiscordPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        private set

    /** Rented servers on a host's panel (All servers). */
    var rented = RentedPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        private set

    /** The owner's other PCs and their servers (All servers). */
    var elsewhere = ElsewherePages(accountScope, { client() }, graph::clientFor)
        private set

    private fun newAccountScope() = CoroutineScope(viewModelScope.coroutineContext + SupervisorJob(viewModelScope.coroutineContext[Job]))

    /** Drops every page of the account that was signed in. */
    private fun forgetAccountPages() {
        pagesBy.clear()
        accountScope.cancel()
        accountScope = newAccountScope()
        folders = FolderBrowser(accountScope, { client() }, { prefs.lastProblem = it.key })
        adding = AddServerPages(accountScope, { client() }, { prefs.lastProblem = it.key }, ::refreshServers)
        moderators = ModeratorPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        yourAccount = AccountPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        pcSettings = PcPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        discord = DiscordPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        rented = RentedPages(accountScope, { client() }, { prefs.lastProblem = it.key })
        elsewhere = ElsewherePages(accountScope, { client() }, graph::clientFor)
    }

    /** An invite scanned or pasted: opened once the phone is paired with its PC. */
    private var pendingInvite: Invite? = null
    private var feed: LiveFeed? = null
    private var liveJob: Job? = null
    private var refreshJob: Job? = null

    init {
        StreamerMode.rules = shared.streamer
        StreamerMode.on = prefs.streamer
        viewModelScope.launch {
            graph.signedOut.collect {
                // The widget stops showing servers at once, not at its next refresh.
                Widgets.refresh(getApplication())
                stopLive()
                account = null
                lockAlerts = false
                deviceAlerts = null
                wake = WakeUi()
                forgetAccountPages()
                stage = Stage.SignIn(Message("error.session_ended"))
            }
        }
    }

    // ------------------------------------------------------------ pairing
    fun go(next: Stage) {
        stage = next
    }

    /** A scanned code or a typed address, either of which can be a moderator's invite. */
    fun submit(text: String, scanned: Boolean) {
        pendingInvite = InviteLink.parse(text)
        val pairing = try {
            PairingLink.parse(if (pendingInvite != null) InviteLink.url(text)!! else text)
        } catch (e: PairingParseException) {
            stage = if (scanned) Stage.Problem(Message("mobile.scan.not_ours")) else Stage.Type(Message(e.problem.key))
            return
        }
        if (scanned && pairing.fingerprint == null) {
            stage = Stage.Problem(Message("mobile.scan.not_ours"))
            return
        }
        val current = prefs.pairing
        if (rescanning && current != null && !current.samePc(pairing)) {
            stage = Stage.Switch(pairing, current)
            return
        }
        check(pairing)
    }

    /** "Paste invite link" on the welcome screen. */
    fun pasteInvite(text: String?) {
        if (text == null || InviteLink.parse(text) == null) {
            stage = Stage.Type(Message("mobile.invite.paste_empty"))
            return
        }
        submit(text, scanned = false)
    }

    /** "Scan the code again" in Settings: for a renewed certificate. */
    fun rescan() {
        stopLive()
        rescanning = true
        stage = Stage.Scan
    }

    /** Back from a pairing screen: to the app when rescanning, else to the start. */
    fun back() {
        // Rescanning, or an invite opened while signed in: back to the app as it was.
        val signedIn = (rescanning || stage is Stage.Invite) && prefs.pairing != null && graph.vault.token() != null
        rescanning = false
        pendingInvite = null
        stage = if (signedIn) Stage.Ready else Stage.Welcome
        if (signedIn) afterSignIn()
    }

    fun check(pairing: Pairing) {
        stage = Stage.Checking
        viewModelScope.launch { handle(pairing, graph.pairer().check(pairing)) }
    }

    fun confirmFingerprint(pairing: Pairing, fingerprint: String) {
        stage = Stage.Checking
        viewModelScope.launch { handle(pairing, graph.pairer().confirm(pairing, fingerprint)) }
    }

    private suspend fun handle(tried: Pairing, result: PairResult) {
        if (result is PairResult.Paired) {
            // A new code for the same PC (a renewed certificate) keeps the
            // sign-in; for any other address it ends here, so it is never
            // sent to another PC.
            val before = prefs.pairing
            if ((before == null || !before.samePc(result.pairing)) && graph.vault.token() != null) leaveOldPc()
            prefs.pairing = result.pairing
            rescanning = false
            val invite = pendingInvite
            if (invite != null) {
                openInvite(invite)
            } else if (graph.vault.token() != null) {
                stage = Stage.Ready
                afterSignIn()
            } else {
                stage = Stage.SignIn()
            }
            return
        }
        stage = when (result) {
            is PairResult.Paired -> Stage.Ready
            is PairResult.ConfirmFingerprint -> Stage.Confirm(result.pairing, result.fingerprint)
            is PairResult.Refused -> {
                prefs.lastProblem = result.problem.key
                val retry = if (result.problem is AgentException.Unreachable) tried else null
                Stage.Problem(Message.of(result.problem), retry)
            }
            is PairResult.Incompatible -> when (val c = result.compatibility) {
                is Compatibility.AgentTooOld -> Stage.Problem(Message("mobile.pair.too_old", mapOf("api" to c.agentApi.toString())))
                is Compatibility.AgentTooNew -> Stage.Problem(Message("mobile.pair.too_new", mapOf("api" to c.agentApi.toString())))
                Compatibility.Ok -> Stage.Problem(Message("mobile.error.not_agent"))
            }
        }
    }

    // ------------------------------------------------------------ sign-in
    fun signIn(username: String, password: String) {
        val client = graph.client() ?: return go(Stage.Welcome)
        stage = Stage.SignIn(busy = true)
        viewModelScope.launch {
            try {
                signedIn(client.login(username.trim(), password, graph.deviceLabel()), username.trim())
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                stage = Stage.SignIn(Message.of(e))
            }
        }
    }

    private fun signedIn(result: LoginResult, username: String) {
        graph.vault.save(result.token)
        prefs.user = result.user ?: username
        // A new sign-in starts the Notifications tab from now.
        graph.alerts.write(AlertState())
        alerts = AlertState()
        locked = false
        stage = Stage.Ready
        afterSignIn()
    }

    /** Asks the PC who the invite is for; a used, cancelled or run-out one says so. */
    private suspend fun openInvite(invite: Invite) {
        val client = graph.client() ?: return go(Stage.Welcome)
        stage = Stage.Checking
        client.invite = invite.token
        try {
            client.checkInvite(invite.token)
            stage = Stage.Invite(invite)
        } catch (e: AgentException) {
            prefs.lastProblem = e.key
            pendingInvite = null
            stage = Stage.Problem(Message.of(e))
        }
    }

    /** The invited moderator chose a password: the account is theirs, and this phone signs in as them. */
    fun acceptInvite(password: String) {
        val current = stage as? Stage.Invite ?: return
        val client = graph.client() ?: return go(Stage.Welcome)
        stage = current.copy(busy = true, problem = null)
        viewModelScope.launch {
            try {
                val result = client.acceptInvite(current.invite.token, password, graph.deviceLabel())
                client.invite = null // used up: the sign-in lets this phone in from now
                // Signed in as someone else before: that sign-in ends here.
                if (graph.vault.token() != null) leaveOldPc()
                pendingInvite = null
                signedIn(result, current.invite.username)
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                stage = current.copy(problem = Message.of(e), busy = false)
            }
        }
    }

    private fun afterSignIn() {
        refreshAll()
        if (foreground) startLive()
    }

    fun signOut() = leave(tellPc = true)

    /** Everyone was signed out from PC settings, this phone too: its sign-in is already gone on the PC. */
    fun signedOutEverywhere(note: Message? = null) = leave(tellPc = false, note = note)

    private fun leave(tellPc: Boolean, note: Message? = null) {
        val client = graph.client()
        viewModelScope.launch {
            var heard = true
            if (tellPc) {
                if (prefs.lockAlerts) runCatching { client?.forgetPhone() }
                heard = client?.logout() ?: true
            }
            stopLive()
            graph.forgetSignIn()
            Widgets.refresh(getApplication())
            account = null
            lockAlerts = false
            deviceAlerts = null
            wake = WakeUi()
            alerts = AlertState()
            forgetAccountPages()
            // The PC still has this phone signed in: say where to end it.
            stage = Stage.SignIn(if (heard) note else Message("mobile.settings.sign_out_not_heard"))
        }
    }

    /** Signs out of the paired PC before pairing with another one. */
    private suspend fun leaveOldPc() {
        val old = graph.client()
        if (prefs.lockAlerts) runCatching { old?.forgetPhone() }
        runCatching { old?.logout() }
        Push.stop(getApplication())
        graph.forgetSignIn()
        Widgets.refresh(getApplication())
        account = null
        lockAlerts = false
        deviceAlerts = null
        wake = WakeUi()
        alerts = AlertState()
        servers = ServersUi()
        server = emptyMap()
        forgetAccountPages()
        agentVersion = null
        prefs.agentVersion = null
    }

    fun forgetPc() {
        val client = graph.client()
        viewModelScope.launch {
            if (prefs.lockAlerts) runCatching { client?.forgetPhone() }
            client?.logout()
            stopLive()
            Push.stop(getApplication())
            graph.forgetPc()
            Widgets.refresh(getApplication())
            account = null
            lockAlerts = false
            deviceAlerts = null
            wake = WakeUi()
            alerts = AlertState()
            servers = ServersUi()
            server = emptyMap()
            forgetAccountPages()
            agentVersion = null
            stage = Stage.Welcome
        }
    }

    // ------------------------------------------------------------ the lock
    fun lockIfAway(awaySeconds: Double?) {
        if (!unlock || stage != Stage.Ready) return
        if (awaySeconds == null || awaySeconds > LOCK_AFTER) locked = true
    }

    fun unlocked() {
        locked = false
    }

    // ------------------------------------------------------------ reading
    fun foreground(on: Boolean) {
        foreground = on
        if (on && stage == Stage.Ready) {
            refreshAll()
            startLive()
        } else {
            stopLive()
        }
    }

    fun refreshAll() {
        refreshServers()
        watching?.let(::refreshServer)
        catchUpAlerts()
        loadMe()
    }

    private fun client(): AgentClient? = graph.client().takeIf { stage == Stage.Ready }

    fun refreshServers() {
        val client = client() ?: return
        servers = servers.copy(refreshing = true)
        elsewhere.load()
        viewModelScope.launch {
            try {
                val list = client.servers()
                val at = now()
                servers = ServersUi(list.servers, loaded = true, checkedAt = at, said = servers.said)
                graph.widget.write(WidgetSnapshot.read(list, at))
                Widgets.refresh(getApplication())
                Widgets.shortcuts(getApplication(), list.servers)
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                // What was read before stays, marked with when; nothing
                // is passed off as current.
                servers = servers.copy(problem = Message.of(e), refreshing = false)
            }
        }
    }

    /** Start all or Stop all for [ids], the servers shown. */
    fun allServers(action: String, ids: List<String>) {
        val client = client() ?: return
        servers = servers.copy(said = emptyList())
        viewModelScope.launch {
            val said = try {
                val rows = client.allServers(action, ids).servers
                val done = rows.count { it.result in setOf("started", "stopped", "stopping") }
                listOf(
                    if (done > 0) Message("servers.all_done_$action", mapOf("n" to done.toString()))
                    else Message("servers.all_none_$action"),
                ) + rows.filter { it.result == "failed" }.map {
                    Message("servers.all_failed", mapOf("name" to it.name, "reason" to it.detail.orEmpty()))
                }
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                listOf(Message.of(e))
            }
            servers = servers.copy(said = said)
            refreshServers()
        }
    }

    /** Moves [id] one place up or down among [shown] (its group's servers). */
    fun moveServer(id: String, shown: List<String>, up: Boolean) {
        val order = ServerListing.moved(servers.list.map { it.id }, shown, id, up) ?: return
        arrangeServers { it.saveServerOrder(order) }
    }

    fun groupServer(id: String, group: String) = arrangeServers { it.saveServerGroup(id, group.trim()) }

    private fun arrangeServers(call: suspend (AgentClient) -> Unit) {
        val client = client() ?: return
        viewModelScope.launch {
            try {
                call(client)
                servers = servers.copy(said = emptyList())
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                servers = servers.copy(said = listOf(Message.of(e)))
            }
            refreshServers()
        }
    }

    /** A screen of [serverId] opened: the live feed carries its console and chat. */
    fun watch(serverId: String) {
        watchers += serverId
        follow(serverId)
    }

    /** That screen closed. */
    fun unwatch(serverId: String) {
        watchers.remove(serverId)
        follow(watchers.lastOrNull())
    }

    private fun follow(serverId: String?) {
        if (watching == serverId) return
        watching = serverId
        // No server screen open: the feed can stay where it is.
        if (serverId == null) return
        refreshServer(serverId)
        // Switch the open feed to it; reconnect only if it isn't open.
        if (feed?.tail(serverId) != true && foreground && liveJob != null) startLive()
    }

    /** What the Console, Chat, Players, Activity and Crashes screens show. */
    fun pages(serverId: String): ServerPages = pagesBy.getOrPut(serverId) {
        ServerPages(serverId, viewModelScope, { client() }, { prefs.lastProblem = it.key }, ::refreshServers)
    }

    /** A server's pages only if a screen has already made them, so a
     * glance (the top view) reads what is there without fetching more. */
    fun loadedPages(serverId: String): ServerPages? = pagesBy[serverId]

    fun canDo(permission: String): Boolean = me?.can(permission) == true

    fun refreshServer(serverId: String) {
        val client = client() ?: return
        viewModelScope.launch {
            try {
                val status = client.status(serverId)
                update(serverId) { it.copy(status = status, checkedAt = now(), problem = null) }
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                update(serverId) { it.copy(problem = Message.of(e)) }
            }
        }
    }

    fun act(serverId: String, action: String) {
        val client = client() ?: return
        // A fast second tap doesn't send it twice.
        if (server[serverId]?.busyAction != null) return
        update(serverId) { it.copy(busyAction = action, done = null, refused = null) }
        viewModelScope.launch {
            try {
                client.serverAction(serverId, action)
                update(serverId) { it.copy(busyAction = null, done = Message("mobile.server.done_${action.replace('-', '_')}")) }
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                update(serverId) { it.copy(busyAction = null, refused = Message.of(e)) }
            }
            refreshServer(serverId)
            refreshServers()
        }
    }

    fun skipCheck(serverId: String) {
        val client = client() ?: return
        viewModelScope.launch {
            try {
                client.skipCheck(serverId)
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                update(serverId) { it.copy(problem = Message.of(e)) }
            }
            refreshServer(serverId)
        }
    }

    private fun update(serverId: String, change: (ServerUi) -> ServerUi) {
        server = server + (serverId to change(server[serverId] ?: ServerUi()))
    }

    fun canControl(): Boolean = me?.can(Permissions.SERVER_CONTROL) == true

    private fun loadMe() {
        val client = client() ?: return
        viewModelScope.launch {
            runCatching { client.me() }.onSuccess {
                account = it
                hidden = it.hidden.toSet()
                prefs.user = it.user
                alerts = graph.alerts.update { state -> state.onlyFor(it) }
                keepWake(client, it)
            }
            runCatching { client.version() }.onSuccess {
                agentVersion = it.version
                prefs.agentVersion = it.version
            }
        }
    }

    // ------------------------------------------------------------ alerts
    fun catchUpAlerts() {
        val client = client() ?: return
        viewModelScope.launch {
            try {
                val caughtUp = AlertSync { after, limit -> client.alerts(after, limit) }.catchUp(graph.alerts.read())
                // Marks set while this read waited (Mark all read) are kept.
                alerts = graph.alerts.update { current -> (account?.let(caughtUp::onlyFor) ?: caughtUp).keepingMarks(current) }
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
            }
        }
    }

    /** Read here is read on the PC too, so the desktop app's count and the
     * donation card know (an older agent without the route is left alone). */
    fun markAllRead() {
        alerts = graph.alerts.update { it.markAllRead() }
        val upTo = alerts.readUpTo
        val client = client() ?: return
        if (upTo <= 0) return
        viewModelScope.launch { runCatching { client.markAlertsRead(upTo) } }
    }

    /** What Start or Say no on each start request alert did, by alert id. */
    var startAnswers: Map<Long, Said> by mutableStateOf(emptyMap())
        private set
    var answering: Long? by mutableStateOf(null)
        private set

    /** Start (the Start button's own start) or Say no to a start request from Discord. */
    fun answerStartRequest(alert: AppAlert, start: Boolean) {
        val client = client() ?: return
        val serverId = alert.serverId ?: return
        if (answering != null) return
        answering = alert.id
        viewModelScope.launch {
            val said = try {
                Said(Community.answered(strings, client.answerStartRequest(serverId, start).answer), good = true)
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                Said(Message.of(e).text(strings), good = false)
            }
            // Only the newest few: the list is the last 200 alerts.
            startAnswers = (startAnswers + (alert.id to said)).entries.toList().takeLast(20).associate { it.key to it.value }
            answering = null
            refreshServer(serverId)
        }
    }

    /** Whether this account may answer that alert's start request now. */
    fun answersStartRequest(alert: AppAlert, now: Double): Boolean =
        Community.answersStartRequest(alert, now, account?.forServer(alert.serverId)?.can(Permissions.SERVER_CONTROL) == true)

    // ------------------------------------------------------------ live feed
    private fun startLive() {
        stopLive()
        val client = client() ?: return
        liveJob = viewModelScope.launch {
            var wait = 2_000L
            while (true) {
                val current = LiveFeed(client, graph.vault::token)
                feed = current
                current.connect(watching).collect { signal ->
                    when (signal) {
                        LiveSignal.Ready -> {
                            live = true
                            wait = 2_000L
                        }
                        is LiveSignal.Changed -> {
                            // The agent sends "alert" for every alert it keeps.
                            soon(alertsToo = signal.type == "alert")
                            changed(signal)
                        }
                        is LiveSignal.Console -> signal.serverId?.let { pagesBy[it] }?.onConsoleLine(signal.line)
                        is LiveSignal.Chat -> signal.serverId?.let { pagesBy[it] }?.onChat(signal.message)
                        is LiveSignal.ConsoleTail -> pagesBy[signal.serverId]?.onConsoleTail(signal.lines)
                        is LiveSignal.Task -> {
                            adding.onTask(signal.job)
                            signal.serverId?.let { pagesBy[it] }?.let { pages ->
                                pages.content.onTask(signal.job)
                                pages.world.onTask(signal.job)
                                pages.setup.onTask(signal.job)
                            }
                        }
                        is LiveSignal.Closed -> {
                            live = false
                            // A 401 here signs the app out; anything else, try again.
                            runCatching { client.me() }
                        }
                        is LiveSignal.Lost -> live = false
                        LiveSignal.SignedOut -> live = false
                    }
                }
                live = false
                if (stage != Stage.Ready) break
                delay(wait)
                wait = (wait * 2).coerceAtMost(30_000L)
            }
        }
    }

    private fun stopLive() {
        liveJob?.cancel()
        liveJob = null
        feed = null
        live = false
    }

    /** An event for the Activity screens, and a fresh read of what it changed. */
    private fun changed(signal: LiveSignal.Changed) {
        val row = signal.event
        if (row != null) pagesBy.values.forEach { it.onEvent(row) }
        val pages = signal.serverId?.let { pagesBy[it] } ?: return
        when (signal.type) {
            "player_joined", "player_left", "player_action" -> if (pages.players.loaded) pages.loadPlayers()
            "server_crashed" -> if (pages.crashes.loaded) pages.loadCrashes()
            // Asked from Discord while the screen is open.
            "discord_link_request", "whitelist_form", "new_address" -> if (pages.links != null || pages.whitelist != null) pages.loadCommunity()
            "quest_claim", "quest_suggested", "event_attendance" -> if (pages.quests.page.loaded) pages.quests.load()
            // The Still fit? check finished a few seconds after the change.
            "mod_fit" -> if (pages.content.mods.loaded) pages.content.loadMods()
        }
        // Started or stopped: Players and Chat say whether their buttons
        // work now, so they read it again rather than keep the old answer.
        if (signal.type == "state") {
            if (pages.players.loaded) pages.loadPlayers()
            if (pages.chat.loaded) pages.loadChat()
            // Restore world needs the server off.
            if (pages.world.timeline.loaded) pages.world.loadTimeline()
        }
        // A backup made or removed elsewhere (a schedule, the desktop app).
        if (signal.type in BACKUP_EVENTS && pages.world.backups.loaded && pages.world.busy == null) {
            pages.world.loadBackups()
            if (pages.world.timeline.loaded) pages.world.loadTimeline()
        }
        if (signal.type == "schedule_finished" && pages.world.schedules.loaded) pages.world.loadSchedules()
    }

    /** Many events can come at once (a server starting): read once after. */
    private fun soon(alertsToo: Boolean) {
        refreshJob?.cancel()
        refreshJob = viewModelScope.launch {
            delay(800)
            refreshServers()
            watching?.let(::refreshServer)
            if (alertsToo) catchUpAlerts()
        }
    }

    // ------------------------------------------------------------ settings
    fun chooseTheme(name: String) {
        prefs.theme = name
        theme = name
    }

    fun chooseTechnical(on: Boolean) {
        prefs.technical = on
        graph.strings.technical = on
        technical = on
    }

    /** "Don't show again": hidden here at once, and on the agent for every device. */
    fun hide(key: String) {
        hidden = hidden + key
        val client = client() ?: return
        viewModelScope.launch { runCatching { client.hide(key) } }
    }

    /** "Show all warnings again"; [done] says whether the agent took it. */
    fun showAllAgain(done: (Boolean) -> Unit) {
        val client = client() ?: return
        viewModelScope.launch {
            val ok = runCatching { client.showAllAgain() }.isSuccess
            if (ok) hidden = emptySet()
            done(ok)
        }
    }

    fun chooseStreamer(on: Boolean) {
        prefs.streamer = on
        StreamerMode.on = on
    }

    fun chooseUnlock(on: Boolean) {
        prefs.unlock = on
        unlock = on
    }

    /** Lock-screen alerts on or off for this phone's sign-in. */
    fun chooseLockAlerts(on: Boolean) {
        val client = client() ?: return
        phone = PhoneUi(busy = true)
        viewModelScope.launch {
            try {
                if (on) {
                    if (!client.phone().configured) {
                        phone = PhoneUi(problem = Message("mobile.settings.lock_alerts_not_set_up"))
                        return@launch
                    }
                    val token = Push.token(getApplication())
                    if (token == null) {
                        phone = PhoneUi(problem = Message("mobile.settings.lock_alerts_no_play"))
                        return@launch
                    }
                    client.registerPhone(token, "android", graph.deviceLabel())
                    alerts = graph.alerts.update { it.nothingOlderToNotify() }
                } else {
                    client.forgetPhone()
                    Push.stop(getApplication())
                }
                prefs.lockAlerts = on
                lockAlerts = on
                phone = PhoneUi()
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                phone = PhoneUi(problem = Message.of(e))
            }
        }
    }

    fun lockAlertsBlocked() {
        phone = PhoneUi(problem = Message("mobile.settings.lock_alerts_blocked"))
    }

    fun loadDeviceAlerts() {
        val client = client() ?: return
        viewModelScope.launch { runCatching { client.deviceAlerts() }.onSuccess { deviceAlerts = it } }
    }

    /** Follow the shared list ([own] false), or only [events] on this phone. */
    fun chooseDeviceAlerts(own: Boolean, events: Set<String>) {
        val client = client() ?: return
        phone = PhoneUi(busy = true)
        viewModelScope.launch {
            try {
                deviceAlerts = client.chooseDeviceAlerts(own, events)
                phone = PhoneUi()
            } catch (e: AgentException) {
                prefs.lastProblem = e.key
                phone = PhoneUi(problem = Message.of(e))
            }
        }
    }

    // ------------------------------------------------------------ Wake-on-LAN
    /** While the PC answers, keep what waking it needs (the owner, or a
     * moderator with "Start the agent"); anyone else keeps nothing. */
    private suspend fun keepWake(client: AgentClient, me: Me) {
        val allowed = me.isOwner || Permissions.AGENT_START in me.accountPermissions.orEmpty()
        val kept = if (allowed) runCatching { Wake.keep(client, wake.kept) }.getOrNull() ?: return else null
        prefs.wake = kept?.let { wakeJson.encodeToString(KeptWake.serializer(), it) }
        wake = WakeUi(kept = kept, awake = wake.waking)
    }

    /** "Wake <PC>": the signal on this network ([signal]: the phone may reach
     * it) and the request to the helping PC, then checks for 2 minutes. */
    fun wakePc(signal: Boolean) {
        val kept = wake.kept ?: return
        wake = WakeUi(kept = kept, waking = true)
        viewModelScope.launch {
            runCatching { withContext(Dispatchers.IO) { Wake.send(kept, signal) } }
            val until = now() + WAKE_WAIT
            while (now() < until && wake.waking) {
                delay(5_000)
                val client = graph.client() ?: break
                if (runCatching { client.health() }.isSuccess) {
                    wake = WakeUi(kept = kept, awake = true)
                    refreshAll()
                    return@launch
                }
            }
            if (wake.waking) wake = WakeUi(kept = kept, failed = true)
        }
    }

    companion object {
        /** Seconds away before the app asks for the unlock again. */
        const val LOCK_AFTER = 60.0

        /** How long "Waking..." waits for the PC, like the desktop app. */
        const val WAKE_WAIT = 120.0
    }
}
