package io.github.peyoteheadlights.mcsc.core

import java.io.IOException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException
import javax.net.ssl.X509TrustManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.withContext
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.nullable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

/** Why a request to the agent didn't give an answer. Each has a strings key. */
sealed class AgentException(val key: String, message: String? = null) : Exception(message ?: key) {
    /** No answer at all: the PC is off or asleep, the agent isn't running,
     * or this phone isn't on Tailscale (the offline screen). */
    class Unreachable : AgentException("mobile.error.unreachable")

    /** The PC presented a different certificate from the one paired with. */
    class CertificateChanged(val presented: String?) : AgentException("mobile.error.certificate_changed")

    /** The PC's own certificate (the one paired with) has expired. */
    class CertificateExpired(val presented: String?) : AgentException("mobile.error.certificate_expired")

    /** A typed address whose certificate the phone doesn't trust. */
    class CertificateNotTrusted(val presented: String?) : AgentException("mobile.error.certificate_untrusted")

    /** Something answered, but not this app's agent. */
    class NotAnAgent : AgentException("mobile.error.not_agent")

    /** The sign-in ended (signed out on the PC, a helper removed, expired). */
    class SignedOut : AgentException("error.session_ended")

    /** Sign-in refused: the agent's own words ("Wrong username or password"). */
    class SignInRefused(val reason: String) : AgentException("mobile.error.sign_in", reason)

    /** The account isn't allowed to do that (403), in the agent's words. */
    class NotAllowed(val reason: String) : AgentException("mobile.error.not_allowed", reason)

    /** Work the agent answers only once done (a backup, a restore) gave no
     * answer in time. It may still be running on the PC; the screen reads
     * it again when the PC says it finished. */
    class StillWorking : AgentException("mobile.error.still_working")

    /** The meeting point couldn't lead to the PC: it isn't connected there,
     * outside connections are paused (until [time]), too many apps... */
    class MeetingPoint(key: String, val time: String? = null) : AgentException(key)

    /** Any other refusal, in the agent's words, with its error number.
     * A form the agent refused also has each value's reason, by key. */
    class Failed(
        val status: Int,
        val reason: String?,
        val requestId: String?,
        val problems: Map<String, String> = emptyMap(),
    ) : AgentException("mobile.error.failed", reason)
}

/** Writing a download into the phone's own file failed (the phone is
 * full, or the place picked stopped taking it): not the PC's fault. */
class SaveFileException(cause: IOException) : IOException(cause.message, cause)

/** Lines the client may log: method, path and status. Never headers, bodies
 * or the token; tests/NoSecretsTest checks that. */
fun interface AgentLog {
    fun line(text: String)
}

/**
 * Talks to one paired PC over HTTPS with the certificate check from
 * [PinnedTrust]. [token] is read for every request, from the phone's secure
 * storage; [onSignedOut] is called on a 401, so the app forgets the token
 * and locks itself out at once.
 *
 * With a home Wi-Fi address or a meeting point in the pairing, it tries the
 * PC at home first (1.5 s), then at its address (5 s), then through the
 * meeting point ([rtc] gives WebRTC). Every call goes the way that worked;
 * a dropped connection makes the next call pick again.
 */
class AgentClient(
    val pairing: Pairing,
    private val token: () -> String?,
    private val onSignedOut: () -> Unit = {},
    private val log: AgentLog = AgentLog { },
    strict: Boolean = false,
    private val baseClient: OkHttpClient = OkHttpClient(),
    systemTrust: X509TrustManager = PinnedTrust.systemTrustManager(),
    /** How long work the agent answers only when done may take. */
    private val slowSeconds: Long = SLOW_SECONDS,
    private val rtc: Rtc? = null,
) {
    val trust = PinnedTrust(pairing.fingerprint, strict, systemTrust, pairing.ca, pairing.pcId)

    /** Where to try the PC, in order: a host and how long to wait for it;
     * a null host is the meeting point. */
    private class Way(val host: String?, val millis: Long)

    private val ways: List<Way> = buildList {
        pairing.home?.takeIf { !it.equals(pairing.host, ignoreCase = true) }?.let { add(Way(it, 1_500)) }
        add(Way(pairing.host, 5_000))
        if (rtc != null && pairing.meetingPoint != null && pairing.pcId != null && pairing.ca != null) add(Way(null, 15_000))
    }

    private val direct: OkHttpClient = trust.applyTo(baseClient.newBuilder())
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        // Stopping a server waits until Minecraft has saved and exited.
        .callTimeout(150, TimeUnit.SECONDS)
        .build()

    val http: OkHttpClient = if (ways.size == 1) direct else direct.newBuilder().addInterceptor(Interceptor { chain ->
        val (host, port) = reach()
        val request = chain.request()
        try {
            chain.proceed(request.newBuilder().url(request.url.newBuilder().host(host).port(port).build()).build())
        } catch (e: IOException) {
            if (!chain.call().isCanceled()) lost(host to port)
            throw e
        }
    }).build()

    private val lock = Any()
    private var chosen: Pair<String, Int>? = null
    @Volatile private var tunnel: MeetingPointTunnel? = null
    @Volatile private var closed = false

    /** The way calls go now, picked again when there is none. */
    private fun reach(): Pair<String, Int> = synchronized(lock) {
        // A meeting point tunnel whose WebRTC dropped (the PC slept) is picked again.
        chosen?.takeIf { tunnel?.working != false }?.let { return it }
        var problem: AgentException? = null
        for (way in ways) {
            try {
                val place = if (way.host == null) "127.0.0.1" to tunnelPort() else way.host to pairing.port
                val probe = direct.newBuilder()
                    .connectTimeout(way.millis, TimeUnit.MILLISECONDS)
                    .readTimeout(way.millis, TimeUnit.MILLISECONDS)
                    .build()
                val url = pairing.origin.toHttpUrl().newBuilder()
                    .host(place.first).port(place.second).encodedPath("/api/health").build()
                probe.newCall(Request.Builder().url(url).build()).execute().close()
                if (way.host != null) closeTunnel()
                chosen = place
                return place
            } catch (e: IOException) {
                if (way.host == null) closeTunnel()
                var found = translate(e)
                // Another network can have something else on the home address.
                if (way.host != null && way.host == pairing.home && isCertificate(found)) found = AgentException.Unreachable()
                // A wrong certificate stays the answer while the other ways
                // can't reach the PC either.
                if (problem == null || !isCertificate(problem)) problem = found
            }
        }
        throw NoWayException(problem ?: AgentException.Unreachable())
    }

    private fun tunnelPort(): Int {
        tunnel?.takeIf { it.working }?.let { return it.port }
        closeTunnel()
        if (closed) throw NoWayException(AgentException.Unreachable())
        val made = MeetingPointTunnel(pairing.meetingPoint!!, pairing.pcId!!, pairing.ca!!, rtc!!, baseClient, token = token, key = ::meetingDigest)
        tunnel = made
        if (closed) made.close() // close() came while this was being made
        return made.open()
    }

    /** An invite being opened, before its sign-in: the meeting point lets it in. */
    @Volatile var invite: String? = null

    private fun meetingDigest(): String? =
        (token() ?: invite)?.let { MeetingPointTunnel.sha256(it.toByteArray()) } ?: pairing.key

    private fun closeTunnel() {
        tunnel?.close()
        tunnel = null
    }

    private fun lost(place: Pair<String, Int>) = synchronized(lock) {
        if (chosen == place) chosen = null
    }

    /** Closes the meeting point's way for good. Doesn't wait for a call
     * that is finding a way right now: that call fails instead. */
    fun close() {
        closed = true
        tunnel?.close()
    }

    private fun isCertificate(e: AgentException) = e is AgentException.CertificateChanged ||
        e is AgentException.CertificateExpired || e is AgentException.CertificateNotTrusted

    /** For work the agent answers only when it is done (a backup, a
     * restore): it sends nothing until then, so after [slowSeconds] with no
     * answer the app says the PC may still be working ([AgentException.StillWorking]). */
    private val slowHttp: OkHttpClient = http.newBuilder()
        .readTimeout(slowSeconds, TimeUnit.SECONDS)
        .callTimeout(0, TimeUnit.SECONDS)
        // Sending it again after a dropped connection could start a second
        // backup, and the error from the second try hides that the PC got the first.
        .retryOnConnectionFailure(false)
        .build()

    private val files: OkHttpClient = http.newBuilder()
        .readTimeout(2, TimeUnit.MINUTES)
        .callTimeout(0, TimeUnit.SECONDS)
        .build()

    private val jsonType = "application/json".toMediaType()

    suspend fun health(): Health = get("/api/health", Health.serializer(), signedIn = false)

    suspend fun login(username: String, password: String, device: String): LoginResult {
        val body = buildJsonObject {
            put("username", username)
            put("password", password)
            put("device", device)
            put("label", device)
            // The app always keeps the sign-in, behind its own unlock.
            put("remember", true)
            // Kept until signed out, not for the browser's set number of days.
            put("phone", true)
        }
        return call(post("/api/auth/login", body), LoginResult.serializer(), signedIn = false)
    }

    /** False when the PC didn't hear it: its sign-in for this phone stays until it is signed out there. */
    suspend fun logout(): Boolean = try {
        call(post("/api/auth/logout", JsonObject(emptyMap())), JsonObject.serializer())
        true
    } catch (e: AgentException.SignedOut) {
        true
    } catch (e: AgentException) {
        false
    }

    suspend fun me(): Me = get("/api/auth/me", Me.serializer())

    suspend fun servers(): ServerList = get("/api/servers", ServerList.serializer())

    /** Start all or Stop all ([action] "start" or "stop") for [ids], the
     * servers shown. The agent skips the ones this account may not control. */
    suspend fun allServers(action: String, ids: List<String>): AllServersAction {
        require(action in setOf("start", "stop")) { "Not an action the app offers: $action" }
        val body = buildJsonObject { put("ids", JsonArray(ids.map(::JsonPrimitive))) }
        return call(post("/api/servers/$action-all", body), AllServersAction.serializer(), slow = action == "stop")
    }

    /** The order of All servers, first to last (the owner's, the same on every app). */
    suspend fun saveServerOrder(ids: List<String>) {
        val body = buildJsonObject { put("ids", JsonArray(ids.map(::JsonPrimitive))) }
        call(request("/api/servers/order").put(body.toBody()).build(), JsonObject.serializer())
    }

    /** The heading [serverId] is under on All servers; empty takes it out of its group. */
    suspend fun saveServerGroup(serverId: String, group: String) {
        val body = buildJsonObject { put("group", group) }
        call(request("${server(serverId)}/group").put(body.toBody()).build(), JsonObject.serializer())
    }

    suspend fun status(serverId: String): ServerStatus =
        get("/api/servers/${path(serverId)}/status", ServerStatus.serializer())

    /** start, stop or restart. */
    suspend fun serverAction(serverId: String, action: String): ServerAction {
        require(action in QUICK_ACTIONS) { "Not an action the app offers: $action" }
        // Force stop is a stop the agent ends without the console.
        val body = if (action == "force_stop") buildJsonObject { put("force", true) } else JsonObject(emptyMap())
        val route = if (action == "force_stop") "stop" else action
        return call(
            post("/api/servers/${path(serverId)}/server/$route", body),
            ServerAction.serializer(),
        )
    }

    /** Skip on "Checking jars...": the start goes on without waiting. Owner only. */
    suspend fun skipCheck(serverId: String): Ok =
        call(post("/api/servers/${path(serverId)}/server/skip-check", JsonObject(emptyMap())), Ok.serializer())

    suspend fun alerts(after: Long?, limit: Int = 50): AppAlerts {
        val query = buildString {
            append("?limit=").append(limit)
            if (after != null) append("&after=").append(after)
        }
        return get("/api/alerts$query", AppAlerts.serializer())
    }

    suspend fun phone(): AppPhone = get("/api/app/phone", AppPhone.serializer())

    suspend fun registerPhone(pushToken: String, platform: String, label: String): AppPhone {
        val body = buildJsonObject {
            put("token", pushToken)
            put("platform", platform)
            put("label", label)
        }
        return call(request("/api/app/phone").put(body.toBody()).build(), AppPhone.serializer())
    }

    suspend fun forgetPhone(): AppPhone =
        call(request("/api/app/phone").delete().build(), AppPhone.serializer())

    /** The alerts this device gets: the shared list, or its own choice. */
    suspend fun deviceAlerts(): DeviceAlerts = get("/api/account/alerts", DeviceAlerts.serializer())

    /** [own] false: follow the shared list again; true: only [events]. */
    suspend fun chooseDeviceAlerts(own: Boolean, events: Collection<String>): DeviceAlerts {
        val body = buildJsonObject {
            put("own", own)
            put("events", JsonArray(events.sorted().map(::JsonPrimitive)))
        }
        return call(request("/api/account/alerts").put(body.toBody()).build(), DeviceAlerts.serializer())
    }

    /** What this device keeps to wake the PC once it sleeps (Wake-on-LAN). */
    suspend fun wakeInfo(): WakeInfo = get("/api/wake", WakeInfo.serializer())

    /** A new wake key for this device, shown once (the old one stops working). */
    suspend fun wakeKey(): WakeKey = call(post("/api/wake/key", JsonObject(emptyMap())), WakeKey.serializer())

    suspend fun version(): VersionInfo = get("/api/version", VersionInfo.serializer())

    // ------------------------------------------------------------------
    // One server's screens. Every route is the agent's own, with its
    // permissions; the agent refuses whatever the account may not do.

    /** The newest [lines] console lines (the agent keeps up to 500 here). */
    suspend fun consoleLog(serverId: String, lines: Int = 500): ConsoleLog =
        get("${server(serverId)}/logs?lines=${lines.coerceIn(1, 500)}", ConsoleLog.serializer())

    /** Empties the agent's console view; Minecraft's log files stay. */
    /** The last Diagnose server run, or the one running; null before the first. */
    suspend fun diagnosis(serverId: String): Diagnosis? =
        get("${server(serverId)}/server/diagnose", Diagnosis.serializer().nullable)

    suspend fun startDiagnose(serverId: String, goAhead: Boolean, mods: Boolean?): DiagnoseStarted =
        call(post("${server(serverId)}/server/diagnose", Diagnose.startBody(goAhead, mods)), DiagnoseStarted.serializer())

    /** Apply all ("all"), Apply safe ("safe") or Deny all ("none"). */
    suspend fun diagnoseChanges(serverId: String, pick: String): DiagnoseStarted =
        call(post("${server(serverId)}/server/diagnose/changes", Diagnose.pickBody(pick)), DiagnoseStarted.serializer())

    suspend fun clearConsole(serverId: String): Ok =
        call(post("${server(serverId)}/logs/clear", JsonObject(emptyMap())), Ok.serializer())

    /** Whether a command can be sent, and why it would need asking first. */
    suspend fun checkCommand(serverId: String, command: String): CommandCheck =
        get("${server(serverId)}/server/command/check?command=${path(command)}", CommandCheck.serializer())

    /** Writes one line to Minecraft's console (never a shell). [confirm]
     * only after the person said yes to the danger the check named. */
    suspend fun sendCommand(serverId: String, command: String, confirm: Boolean): CommandSent {
        val body = buildJsonObject {
            put("command", command)
            put("confirm", confirm)
        }
        return call(post("${server(serverId)}/server/command", body), CommandSent.serializer())
    }

    suspend fun chat(serverId: String, lines: Int = 200): ChatLog =
        get("${server(serverId)}/chat?lines=${lines.coerceIn(1, 400)}", ChatLog.serializer())

    /** Says [message] in the game as Server. It shows in the chat when the
     * console prints it back, so the app never adds it itself. */
    suspend fun sendChat(serverId: String, message: String): ChatSent =
        call(post("${server(serverId)}/chat", buildJsonObject { put("message", message) }), ChatSent.serializer())

    suspend fun players(serverId: String): PlayersPage = get("${server(serverId)}/players", PlayersPage.serializer())

    /** Players online by hour of the day, for the "When people play" graph. */
    suspend fun playerHours(serverId: String): PlayerHours = get("${server(serverId)}/players/hours", PlayerHours.serializer())

    /** One of the player buttons. [confirm] is for kick and ban, after asking. */
    suspend fun playerAction(serverId: String, action: String, name: String, reason: String?, confirm: Boolean): PlayerActionResult {
        require(action in PlayerActions.ALL) { "Not a player action: $action" }
        val body = buildJsonObject {
            put("action", action)
            put("name", name)
            put("reason", reason?.takeIf { it.isNotBlank() })
            put("confirm", confirm)
        }
        return call(post("${server(serverId)}/players/actions", body), PlayerActionResult.serializer())
    }

    suspend fun playerActionStatus(serverId: String, actionId: String): PlayerActionStatus =
        get("${server(serverId)}/players/actions/${path(actionId)}", PlayerActionStatus.serializer())

    /** This server's events and the PC's own, newest first. */
    suspend fun events(serverId: String, limit: Int = 200): EventList =
        get("${server(serverId)}/events?limit=${limit.coerceIn(1, 500)}", EventList.serializer())

    suspend fun crashes(serverId: String, limit: Int = 50): CrashList =
        get("${server(serverId)}/crashes?limit=${limit.coerceIn(1, 200)}", CrashList.serializer())

    suspend fun crash(serverId: String, crashId: Long): Crash = get("${server(serverId)}/crashes/$crashId", Crash.serializer())

    suspend fun recommendations(serverId: String): Recommendations =
        get("${server(serverId)}/recommendations", Recommendations.serializer())

    /** snooze, dismiss or restore; the answer is the new list. */
    suspend fun recommendationAction(serverId: String, recId: String, action: String): Recommendations {
        require(action in REC_ACTIONS) { "Not a suggestion action: $action" }
        return call(
            post("${server(serverId)}/recommendations/${path(recId)}", buildJsonObject { put("action", action) }),
            Recommendations.serializer(),
        )
    }

    suspend fun gettingStarted(serverId: String): Checklist =
        get("${server(serverId)}/getting-started", Checklist.serializer())

    suspend fun hideGettingStarted(serverId: String): Checklist =
        call(post("${server(serverId)}/getting-started/dismiss", JsonObject(emptyMap())), Checklist.serializer())

    /** How friends join. Can take a few seconds: the PC asks Tailscale. */
    suspend fun join(serverId: String): JoinInfo = get("${server(serverId)}/join", JoinInfo.serializer())

    /** "Let friends join from the internet": its state, the switch and the outside tests. */
    suspend fun internet(serverId: String): InternetReach = get("${server(serverId)}/internet", InternetReach.serializer())

    suspend fun setInternet(serverId: String, on: Boolean): InternetReach = call(
        request("${server(serverId)}/internet").put(buildJsonObject { put("on", on) }.toBody()).build(),
        InternetReach.serializer(),
        slow = true,
    )

    /** mcsrvstat.us pings it; [allow] once the owner said yes to sending the address there. */
    suspend fun testInternet(serverId: String, allow: Boolean): InternetReach = call(
        post("${server(serverId)}/internet/test", buildJsonObject { put("allow_mcsrvstat", allow) }),
        InternetReach.serializer(),
        slow = true,
    )

    /** What this phone's own ping over mobile data found. */
    suspend fun phoneTest(serverId: String, address: String, port: Int, works: Boolean): InternetReach = call(
        post("${server(serverId)}/internet/phone-test", buildJsonObject {
            put("address", address)
            put("port", port)
            put("works", works)
        }),
        InternetReach.serializer(),
    )

    /** playit.gg on the server's PC, for this server's tunnels (agent/playit.py). */
    suspend fun playit(serverId: String): PlayitState = get("${server(serverId)}/playit", PlayitState.serializer())

    /** [action] is use, reconnect or stop. Installing it is the desktop app's job. */
    suspend fun playitAction(serverId: String, action: String): PlayitState = call(
        post("${server(serverId)}/playit/$action", JsonObject(emptyMap())),
        PlayitState.serializer(),
        slow = true,
    )

    /** mcsrvstat.us pings the tunnel's address; [allow] as for testInternet. */
    /** A plain Bedrock server behind WaterdogPE: playit's config.yml box (holds the tunnel's token). */
    suspend fun setUpWaterdog(serverId: String, box: String): PlayitState = call(
        post("${server(serverId)}/playit-bedrock", buildJsonObject { put("box", box) }),
        PlayitState.serializer(),
    )

    suspend fun stopWaterdog(serverId: String): PlayitState =
        call(request("${server(serverId)}/playit-bedrock").delete().build(), PlayitState.serializer())

    suspend fun testPlayit(serverId: String, allow: Boolean): PlayitState = call(
        post("${server(serverId)}/playit-test", buildJsonObject { put("allow_mcsrvstat", allow) }),
        PlayitState.serializer(),
        slow = true,
    )

    /** This PC's DuckDNS and No-IP names (agent/ddns.py). Saved only after the site said yes. */
    suspend fun ddns(): DdnsState = get("/api/ddns", DdnsState.serializer())

    suspend fun saveDuckDns(name: String, token: String): DdnsState = call(
        request("/api/ddns/duckdns").put(buildJsonObject {
            put("name", name)
            put("token", token)
        }.toBody()).build(),
        DdnsState.serializer(),
        slow = true,
    )

    suspend fun saveNoIp(name: String, username: String, password: String): DdnsState = call(
        request("/api/ddns/noip").put(buildJsonObject {
            put("name", name)
            put("username", username)
            put("password", password)
        }.toBody()).build(),
        DdnsState.serializer(),
        slow = true,
    )

    /** The owner confirmed the No-IP name on noip.com: 30 more days. */
    suspend fun noIpConfirmed(): DdnsState = call(post("/api/ddns/noip/confirmed", JsonObject(emptyMap())), DdnsState.serializer())

    /** [kind] is duckdns or noip. */
    suspend fun removeDdns(kind: String): DdnsState = call(request("/api/ddns/$kind").delete().build(), DdnsState.serializer())

    // ------------------------------------------------------------------
    // Backups, Restore world, Schedules and Performance. Making a backup,
    // a restore and Run now answer only once the work is done, which can
    // take minutes for a big world, so those wait as long as it takes.

    suspend fun backups(serverId: String): BackupList = get("${server(serverId)}/backups", BackupList.serializer())

    suspend fun backUp(serverId: String): BackupMade =
        call(post("${server(serverId)}/backups", JsonObject(emptyMap())), BackupMade.serializer(), slow = true)

    /** Opens the archive on the PC and checks it, now. */
    suspend fun checkBackup(serverId: String, backupId: Long): BackupCheck =
        get("${server(serverId)}/backups/$backupId/verify", BackupCheck.serializer(), slow = true)

    /** Without [confirm], only what would happen; nothing changes. */
    suspend fun restoreBackup(serverId: String, backupId: Long, confirm: Boolean, startAfter: Boolean = false): Restored =
        call(
            post("${server(serverId)}/backups/$backupId/restore", Backups.restoreBody(confirm, startAfter)),
            Restored.serializer(),
            slow = confirm,
        )

    suspend fun deleteBackup(serverId: String, backupId: Long): BackupDeleted =
        call(request("${server(serverId)}/backups/$backupId").delete().build(), BackupDeleted.serializer())

    /** Copies one backup to the second-copy folder (again). */
    suspend fun copyBackup(serverId: String, backupId: Long): BackupCopied =
        call(post("${server(serverId)}/backups/$backupId/copy", JsonObject(emptyMap())), BackupCopied.serializer(), slow = true)

    suspend fun offsite(serverId: String): Offsite = get("${server(serverId)}/backups/offsite", Offsite.serializer())

    /** Keep this backup (or stop keeping it): the clean-up never deletes a kept one. */
    suspend fun keepBackup(serverId: String, backupId: Long, keep: Boolean): BackupKept =
        call(post("${server(serverId)}/backups/$backupId/keep", buildJsonObject { put("keep", keep) }), BackupKept.serializer())

    /** How big a backup would be now; walks the world on the PC. */
    suspend fun backupSize(serverId: String): BackupSize =
        get("${server(serverId)}/backups/size", BackupSize.serializer(), slow = true)

    /** What the clean-up offers, and what's in its bin. Nothing changes. */
    suspend fun cleanup(serverId: String): CleanupList =
        get("${server(serverId)}/cleanup", CleanupList.serializer(), slow = true)

    /** Moves the picked items into the clean-up bin as one batch. */
    suspend fun cleanUp(serverId: String, paths: List<String>): CleanupDone = call(
        post("${server(serverId)}/cleanup", buildJsonObject { put("paths", JsonArray(paths.map { JsonPrimitive(it) })) }),
        CleanupDone.serializer(),
        slow = true,
    )

    suspend fun cleanupUndo(serverId: String, batch: String): CleanupUndone =
        call(post("${server(serverId)}/cleanup/undo", buildJsonObject { put("batch", batch) }), CleanupUndone.serializer(), slow = true)

    /** Empties the whole bin for good. */
    suspend fun cleanupEmpty(serverId: String): CleanupEmptied =
        call(post("${server(serverId)}/cleanup/empty", JsonObject(emptyMap())), CleanupEmptied.serializer(), slow = true)

    /** Turns second copies off. Choosing a folder needs the PC's folder list. */
    suspend fun turnOffsiteOff(serverId: String): Offsite = call(
        request("${server(serverId)}/backups/offsite").put(buildJsonObject { put("directory", "") }.toBody()).build(),
        Offsite.serializer(),
    )

    /** Chooses the folder for second copies; the agent checks it first. */
    suspend fun setOffsite(serverId: String, directory: String): OffsiteSaved = call(
        request("${server(serverId)}/backups/offsite").put(buildJsonObject { put("directory", directory) }.toBody()).build(),
        OffsiteSaved.serializer(),
    )

    // ------------------------------------------------------------ moderators
    suspend fun moderators(): ModeratorList = get("/api/accounts", ModeratorList.serializer())

    /** A new moderator with no password: the answer carries their invite. */
    suspend fun addModerator(username: String, servers: List<String>?, permissions: Set<String>): ModeratorAdded {
        val body = buildJsonObject {
            put("username", username)
            if (servers != null) put("servers", JsonArray(servers.map(::JsonPrimitive)))
            put("permissions", JsonArray(permissions.sorted().map(::JsonPrimitive)))
        }
        return call(post("/api/accounts", body), ModeratorAdded.serializer())
    }

    /** "Save for this server", "Save for…", "Apply to all": built by [Moderators]. */
    suspend fun saveModerator(username: String, body: JsonObject): ModeratorChanged =
        call(request("/api/accounts/${path(username)}").put(body.toBody()).build(), ModeratorChanged.serializer())

    /** A new invite; with [forgetPassword] the owner's Reset password, which signs them out. */
    suspend fun inviteModerator(username: String, forgetPassword: Boolean): InviteCode =
        call(post("/api/accounts/${path(username)}/invite", buildJsonObject { put("forget_password", forgetPassword) }), InviteCode.serializer())

    suspend fun cancelInvite(username: String): Ok =
        call(request("/api/accounts/${path(username)}/invite").delete().build(), Ok.serializer())

    suspend fun removeModerator(username: String): ModeratorRemoved =
        call(request("/api/accounts/${path(username)}").delete().build(), ModeratorRemoved.serializer())

    /** Who an invite is for. No sign-in: the invite is what lets them in. */
    suspend fun checkInvite(token: String): InviteCheck =
        call(post("/api/invite/check", buildJsonObject { put("token", token) }), InviteCheck.serializer(), signedIn = false)

    /** Chooses the password an invite is for and signs this phone in. */
    suspend fun acceptInvite(token: String, password: String, device: String): LoginResult {
        val body = buildJsonObject {
            put("token", token)
            put("password", password)
            put("device", device)
        }
        return call(post("/api/invite/accept", body), LoginResult.serializer(), signedIn = false)
    }

    /** A moderator's own password; their other devices are signed out. */
    suspend fun changePassword(current: String, new: String): Ok =
        call(post("/api/account/password", buildJsonObject { put("current", current); put("new", new) }), Ok.serializer())

    /** Signed-in devices: the owner's list has everyone's, a moderator's their own. */
    suspend fun devices(): DeviceList = get("/api/sessions", DeviceList.serializer())

    suspend fun signOutDevice(id: String): Ok =
        call(request("/api/sessions/${path(id)}").delete().build(), Ok.serializer())

    // ------------------------------------------------------------ your PCs (owner only)
    suspend fun yourPcs(): YourPcs = get("/api/pcs", YourPcs.serializer())

    /** "Allow <PC> to join your account?" The PC refuses an allow from a sign-in newer than the ask. */
    suspend fun answerJoin(id: String, allow: Boolean): JoinAnswer =
        call(post("/api/pcs/joins/${path(id)}/${if (allow) "allow" else "refuse"}", JsonObject(emptyMap())), JoinAnswer.serializer())

    /** A reset made on another PC becomes the owner password everywhere; owner sign-ins end. */
    suspend fun confirmReset(pc: String): Ok =
        call(post("/api/pcs/resets/${path(pc)}/confirm", JsonObject(emptyMap())), Ok.serializer())

    // ------------------------------------------------------------ PC settings (owner only)
    /** Signs every device out, this phone too. */
    suspend fun signEveryoneOut(): SessionsRevoked =
        call(post("/api/security/revoke-sessions", JsonObject(emptyMap())), SessionsRevoked.serializer())

    suspend fun pcSettings(): PcSettingsView = get("/api/settings", PcSettingsView.serializer())

    /** Saves [updates] as built by [PcSettings.changes]; each refused one comes back with why. */
    suspend fun savePcSettings(updates: JsonObject): SettingsSaved =
        call(request("/api/settings").put(buildJsonObject { put("updates", updates) }.toBody()).build(), SettingsSaved.serializer())

    suspend fun maintenance(on: Boolean): MaintenanceSet =
        call(post("/api/maintenance", buildJsonObject { put("enabled", on) }), MaintenanceSet.serializer())

    /** "discord" or "email". */
    suspend fun testAlert(channel: String): TestAlert =
        call(post("/api/notifications/test?channel=${path(channel)}", JsonObject(emptyMap())), TestAlert.serializer(), slow = true)

    suspend fun appsReach(): AppsReach = get("/api/apps-reach", AppsReach.serializer())

    /** Turning Tailscale on needs the PC (it installs and signs in there), so the phones only turn it off. */
    suspend fun setAppsReach(relay: Boolean? = null, tailscaleOff: Boolean = false, moderatorsDirect: Boolean? = null): AppsReach =
        call(
            request("/api/apps-reach").put(
                buildJsonObject {
                    relay?.let { put("relay", it) }
                    moderatorsDirect?.let { put("moderators_direct", it) }
                    if (tailscaleOff) put("tailscale", false)
                }.toBody(),
            ).build(),
            AppsReach.serializer(),
        )

    suspend fun power(): PowerStatus = get("/api/power", PowerStatus.serializer())

    /** Asks Windows whether this app starts with it. It only checks. */
    suspend fun startupCheck(): StartupReport = get("/api/system/startup", StartupReport.serializer(), slow = true)

    suspend fun updates(): UpdateStatus = get("/api/updates", UpdateStatus.serializer())

    suspend fun checkForUpdate(): UpdateStatus = call(post("/api/updates/check", JsonObject(emptyMap())), UpdateStatus.serializer(), slow = true)

    /** The checks before updating: the version, and who is playing. */
    suspend fun updateChecks(): UpdateStatus = get("/api/updates/preflight", UpdateStatus.serializer())

    /** Starts the update; the PC restarts this app, so it stops answering for a while. */
    suspend fun installUpdate(): UpdateStarted = call(post("/api/updates/install", JsonObject(emptyMap())), UpdateStarted.serializer())

    suspend fun oldCopy(): OldCopyStatus = get("/api/updates/old-copy", OldCopyStatus.serializer())

    suspend fun removeOldCopy(): OldCopyRemoved = call(post("/api/updates/old-copy/remove", JsonObject(emptyMap())), OldCopyRemoved.serializer())

    suspend fun exportSizes(): ExportSizes = get("/api/export", ExportSizes.serializer())

    /** Starts Export everything into a folder on the PC (body from [PcSettings.exportBody]). */
    suspend fun startExport(body: JsonObject): ExportStarted = call(post("/api/export", body), ExportStarted.serializer())

    suspend fun exportJob(id: String): ExportJob = get("/api/jobs/${path(id)}", ExportJob.serializer())

    /** The files a help file would hold, before it is made. */
    suspend fun helpFiles(): HelpFiles = get("/api/help-bundle", HelpFiles.serializer())

    suspend fun makeHelpFile(): HelpFileMade =
        call(post("/api/help-bundle", buildJsonObject { put("confirm", true) }), HelpFileMade.serializer(), slow = true)

    /** Streams the help file into [out], as [downloadBackup] does, for the share menu. */
    suspend fun downloadHelpFile(made: HelpFileMade, out: java.io.OutputStream): Long =
        downloadZip("/api/help-bundle/${path(made.token)}?filename=${path(made.filename)}", out, { _, _ -> })

    /** "Don't show again" on a warning or tip, for this account on every device. */
    suspend fun hide(key: String): Hidden = call(post("/api/account/hidden", buildJsonObject { put("key", key) }), Hidden.serializer())

    /** PC settings' "Show all warnings again". */
    suspend fun showAllAgain(): Hidden = call(request("/api/account/hidden").delete().build(), Hidden.serializer())

    suspend fun newServerOptions(): NewServerOptions = get("/api/new-server/options", NewServerOptions.serializer())

    /** Downloads and sets up a new server as a task; it isn't started. */
    suspend fun createServer(new: NewServerRequest): ServerCreated = call(
        post("/api/new-server", buildJsonObject {
            put("name", new.name)
            put("directory", new.directory)
            put("type", new.type)
            put("minecraft_version", new.minecraft)
            new.loader?.let { put("loader_version", it) }
            new.memoryMb?.let { put("memory_mb", it) }
            new.color?.let { put("color", it) }
            put("eula_accepted", new.eulaAccepted)
            put("played_by", new.playedBy)
            put("players", JsonArray(new.players.map(::JsonPrimitive)))
        }),
        ServerCreated.serializer(),
        slow = true,
    )

    /** Puts a server folder already on the PC on the list; nothing in it changes. */
    suspend fun addServer(name: String, directory: String, type: String, jar: String): ServerAdded = call(
        post("/api/servers", buildJsonObject {
            put("name", name)
            put("directory", directory)
            put("type", type)
            put("jar", jar)
        }),
        ServerAdded.serializer(),
    )

    /** The servers whose off-PC copies are in [folder] on the PC. Only read. */
    suspend fun readBackupFolder(folder: String): BackupFolderServers = call(
        post("/api/bring-back/read", buildJsonObject { put("folder", folder.trim()) }),
        BackupFolderServers.serializer(),
        slow = true,
    )

    /** Rebuilds one server from its newest copy in [folder], as a task. [minecraft]: only when its copies don't say. */
    suspend fun bringBack(folder: String, server: BackedUpServer, directory: String, minecraft: String?, eulaAccepted: Boolean): DuplicateStarted = call(
        post("/api/bring-back", buildJsonObject {
            put("folder", folder.trim())
            put("server", server.id)
            put("name", server.name)
            put("directory", directory)
            minecraft?.trim()?.takeIf { it.isNotEmpty() }?.let { put("minecraft_version", it) }
            put("eula_accepted", eulaAccepted)
        }),
        DuplicateStarted.serializer(),
    )

    /** Makes a new server from a pack already read by [inspectModpack]. [ownJars]: its own jars were shown and said yes to. */
    suspend fun modpackServer(token: String, name: String, directory: String, memoryMb: Int?, color: String?, eulaAccepted: Boolean, ownJars: Boolean = false): ServerCreated = call(
        post("/api/modpacks/${path(token)}/new-server", buildJsonObject {
            put("name", name)
            put("directory", directory)
            memoryMb?.let { put("memory_mb", it) }
            color?.let { put("color", it) }
            put("eula_accepted", eulaAccepted)
            put("own_jars", ownJars)
        }),
        ServerCreated.serializer(),
        slow = true,
    )

    /** The folders inside [path] on the PC, or the drives and shortcuts when null. */
    suspend fun folders(path: String?): FolderListing =
        get(if (path.isNullOrEmpty()) "/api/folders" else "/api/folders?path=${path(path)}", FolderListing.serializer())

    /**
     * Streams a backup's zip into [out], with the sign-in in a header (never
     * in the address), and returns the bytes written. [progress] gets the
     * bytes so far and the size, when the PC said it. A failure writing to
     * [out] is a [SaveFileException], not the PC's.
     */
    suspend fun downloadBackup(
        serverId: String,
        backupId: Long,
        out: java.io.OutputStream,
        progress: (Long, Long?) -> Unit = { _, _ -> },
    ): Long = downloadZip("${server(serverId)}/backups/$backupId/download", out, progress)

    /** Streams the world packed by [packWorld] into [out], as [downloadBackup] does. */
    suspend fun downloadWorld(
        serverId: String,
        packed: WorldPacked,
        out: java.io.OutputStream,
        progress: (Long, Long?) -> Unit = { _, _ -> },
    ): Long = downloadZip(
        "${server(serverId)}/world/download/${path(packed.token)}?filename=${path(packed.filename)}", out, progress,
    )

    private suspend fun downloadZip(
        path: String,
        out: java.io.OutputStream,
        progress: (Long, Long?) -> Unit,
        type: String = "application/zip",
    ): Long = withContext(Dispatchers.IO) {
        val current = token() ?: throw AgentException.SignedOut()
        val request = Request.Builder().url(pairing.origin + path).header("Authorization", "Bearer $current").get().build()
        val response = try {
            files.newCall(request).execute()
        } catch (e: IOException) {
            log.line("GET ${request.url.encodedPath} -> no answer")
            throw translate(e)
        }
        response.use {
            log.line("GET ${request.url.encodedPath} -> ${it.code}")
            if (!it.isSuccessful || !it.header("Content-Type").orEmpty().startsWith(type)) {
                read(it, request, JsonObject.serializer(), signedIn = true)
                throw AgentException.NotAnAgent()
            }
            val body = it.body ?: throw AgentException.NotAnAgent()
            val size = body.contentLength().takeIf { n -> n >= 0 }
            var written = 0L
            body.byteStream().use { input ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val n = try {
                        input.read(buffer)
                    } catch (e: IOException) {
                        throw translate(e)
                    }
                    if (n < 0) break
                    try {
                        out.write(buffer, 0, n)
                    } catch (e: IOException) {
                        throw SaveFileException(e)
                    }
                    written += n
                    progress(written, size)
                }
            }
            if (size != null && written != size) throw AgentException.Unreachable()
            written
        }
    }

    /** Sends a world's zip (or .mcworld) and says what it is. Nothing is
     * replaced until [importWorld]; [forgetWorld] throws it away. */
    suspend fun uploadWorld(serverId: String, file: PickedFile, progress: (Long, Long?) -> Unit = { _, _ -> }): WorldRead {
        val job = currentCoroutineContext()[Job]
        val sending = upload("${server(serverId)}/world/import/upload", file) { sent, size ->
            // Cancelled: stop sending, and the agent throws away the part it got.
            if (job?.isActive == false) throw IOException("Cancelled")
            progress(sent, size)
        }
        return call(sending, WorldRead.serializer(), slow = true)
    }

    /** Reads a world folder on the PC (one from the folder picker or single-player's saves). */
    suspend fun pickWorldFolder(serverId: String, path: String): WorldRead =
        call(post("${server(serverId)}/world/import/folder", buildJsonObject { put("path", path) }), WorldRead.serializer(), slow = true)

    /** Single-player's worlds on the PC. */
    suspend fun savedWorlds(serverId: String): SavedWorlds = get("${server(serverId)}/world/saves", SavedWorlds.serializer())

    /** Replaces this server's world with the one read; a backup is taken first. */
    suspend fun importWorld(serverId: String, token: String): WorldImported {
        val body = buildJsonObject {
            put("token", token)
            put("confirm", true)
        }
        return call(post("${server(serverId)}/world/import", body), WorldImported.serializer(), slow = true)
    }

    /** Stops the server, backs it all up as a season and clears the world; an empty [seed] is a random one. */
    suspend fun newSeason(serverId: String, seed: String, announce: Boolean): NewSeason {
        val body = buildJsonObject {
            put("seed", seed.trim())
            put("announce", announce)
            put("confirm", true)
        }
        return call(post("${server(serverId)}/world/new-season", body), NewSeason.serializer(), slow = true)
    }

    suspend fun forgetWorld(serverId: String, token: String): Ok =
        call(request("${server(serverId)}/world/import/${path(token)}").delete().build(), Ok.serializer())

    /** Packs this server's world as a zip for single-player; [downloadWorld] fetches it. */
    suspend fun packWorld(serverId: String): WorldPacked =
        call(post("${server(serverId)}/world/download", JsonObject(emptyMap())), WorldPacked.serializer(), slow = true)

    suspend fun worlds(serverId: String): WorldList = get("${server(serverId)}/worlds", WorldList.serializer())

    /** Asks Minecraft to save the world now (save-all flush). */
    suspend fun saveWorld(serverId: String): Requested =
        call(post("${server(serverId)}/worlds/save", JsonObject(emptyMap())), Requested.serializer())

    suspend fun worldTimeline(serverId: String): WorldTimeline =
        get("${server(serverId)}/world/timeline", WorldTimeline.serializer())

    /** Puts back only the world from that backup; the server must be off. */
    suspend fun restoreWorld(serverId: String, backupId: Long): Restored {
        val body = buildJsonObject {
            put("backup_id", backupId)
            put("confirm", true)
        }
        return call(post("${server(serverId)}/world/undo", body), Restored.serializer(), slow = true)
    }

    /** Every server's tasks running now, including a new server being set up. */
    suspend fun runningJobs(): JobList = get("/api/jobs?running=true", JobList.serializer())

    /** This server's recent tasks, newest first. */
    suspend fun jobs(serverId: String, limit: Int = 20): JobList =
        get("/api/jobs?server_id=${path(serverId)}&limit=${limit.coerceIn(1, 200)}", JobList.serializer())

    /** The server's Undo and Redo lists. */
    suspend fun changes(serverId: String): UndoRedo = get("${server(serverId)}/changes", UndoRedo.serializer())

    /** Reverses the newest change ("undo") or puts back the one undone last
     * ("redo"). The server stops for it; [startAfter] starts it again. */
    suspend fun moveChange(serverId: String, direction: String, startAfter: Boolean): ChangeMoved {
        require(direction == "undo" || direction == "redo")
        val body = buildJsonObject { put("start_after", startAfter) }
        return call(post("${server(serverId)}/changes/$direction", body), ChangeMoved.serializer(), slow = true)
    }

    suspend fun schedules(serverId: String): ScheduleList = get("${server(serverId)}/schedules", ScheduleList.serializer())

    suspend fun addSchedule(serverId: String, body: JsonObject): ScheduleSaved =
        call(post("${server(serverId)}/schedules", body), ScheduleSaved.serializer())

    suspend fun updateSchedule(serverId: String, scheduleId: Long, body: JsonObject): ScheduleSaved =
        call(request("${server(serverId)}/schedules/$scheduleId").put(body.toBody()).build(), ScheduleSaved.serializer())

    suspend fun deleteSchedule(serverId: String, scheduleId: Long): Ok =
        call(request("${server(serverId)}/schedules/$scheduleId").delete().build(), Ok.serializer())

    suspend fun runSchedule(serverId: String, scheduleId: Long): ScheduleRan =
        call(post("${server(serverId)}/schedules/$scheduleId/run", JsonObject(emptyMap())), ScheduleRan.serializer(), slow = true)

    /** The graphs' samples for the last [hours] (1 to 168), the values now
     * and, with [storage], the disk use (slow: the PC walks the server folder). */
    suspend fun performance(serverId: String, hours: Int, storage: Boolean = true): Performance =
        get("${server(serverId)}/performance?hours=${hours.coerceIn(1, 168)}&storage=$storage", Performance.serializer())

    /** The health checks. Can take a few seconds: the PC asks Tailscale. */
    suspend fun serverHealth(serverId: String): ServerHealth =
        get("${server(serverId)}/health/server", ServerHealth.serializer())

    // ------------------------------------------------------------------
    // Mods / Plugins / Packs and Game settings. Mods change only while the
    // server is stopped; the agent refuses otherwise, in its own words.
    // Installs, updates and imports answer once done, so they wait.

    suspend fun mods(serverId: String): ModList = get("${server(serverId)}/mods", ModList.serializer())

    /** "On all servers": who needs each mod on every server this account sees. */
    suspend fun modSides(): ModSides = get("/api/mod-sides", ModSides.serializer())

    /** Turns a mod or plugin on or off without removing it. [how] is for a running
     *  server: "live" (PlugManX reloads it) or "restart" (stop, change, start). */
    suspend fun setModEnabled(serverId: String, filename: String, enabled: Boolean, how: String? = null): ModChanged =
        call(post("${server(serverId)}/mods/${if (enabled) "enable" else "disable"}", fileBody(filename, how)), ModChanged.serializer(), slow = how != null)

    /** Server, Players or Both. Players moves the jar out of the mods folder. */
    suspend fun setModSide(serverId: String, filename: String, side: String): ModSideChanged {
        val body = buildJsonObject {
            put("filename", filename)
            put("side", side)
        }
        return call(post("${server(serverId)}/mods/side", body), ModSideChanged.serializer())
    }

    /** A mod, resource pack or shader pack for players only. A file no site lists is
     *  refused with a "confirm" problem (the warning) until [confirm] is true. */
    suspend fun uploadForPlayers(serverId: String, file: PickedFile, confirm: Boolean = false): PlayerFileAdded =
        call(upload("${server(serverId)}/mods/player-only/upload?confirm=$confirm", file), PlayerFileAdded.serializer(), slow = true)

    /** A missing player-only file, downloaded again from Modrinth and checked by its hash. */
    suspend fun fetchForPlayers(serverId: String, filename: String): PlayerFileAdded =
        call(post("${server(serverId)}/mods/player-only/fetch", fileBody(filename)), PlayerFileAdded.serializer(), slow = true)

    suspend fun setPlayerOnlyOptions(serverId: String, options: PlayerOnlyOptions): PlayerOnlyOptions {
        val body = buildJsonObject {
            put("backup", options.backup)
            put("skip_listed", options.skipListed)
        }
        return call(post("${server(serverId)}/mods/player-only/options", body), PlayerOnlyOptions.serializer())
    }

    suspend fun removeForPlayers(serverId: String, filename: String): Ok =
        call(post("${server(serverId)}/mods/player-only/remove", fileBody(filename)), Ok.serializer())

    /** What else needs a mod, asked before removing it. */
    suspend fun modImpact(serverId: String, filename: String): ModImpact =
        get("${server(serverId)}/mods/impact?filename=${path(filename)}", ModImpact.serializer())

    /** Removes a mod; its file is kept so it can be put back. */
    suspend fun removeMod(serverId: String, filename: String, how: String? = null): ModRemoved =
        call(post("${server(serverId)}/mods/remove", fileBody(filename, how)), ModRemoved.serializer(), slow = how != null)

    suspend fun updateMod(serverId: String, filename: String, versionId: String?, how: String? = null): ModUpdated {
        val body = buildJsonObject {
            put("filename", filename)
            put("version_id", versionId)
            if (how != null) put("how", how)
        }
        return call(post("${server(serverId)}/mods/update", body), ModUpdated.serializer(), slow = true)
    }

    /** The copies of a mod kept on this server, newest first. */
    suspend fun modVersions(serverId: String, modId: String): ModVersions =
        get("${server(serverId)}/mods/versions/${path(modId)}", ModVersions.serializer())

    suspend fun rollBackMod(serverId: String, modId: String, archivePath: String): ModRolledBack {
        val body = buildJsonObject {
            put("mod_id", modId)
            put("archive_path", archivePath)
        }
        return call(post("${server(serverId)}/mods/rollback", body), ModRolledBack.serializer())
    }

    suspend fun modHistory(serverId: String, limit: Int = 100): ModHistory =
        get("${server(serverId)}/mods/history?limit=${limit.coerceIn(1, 500)}", ModHistory.serializer())

    /** The jar check's last results. Checks nothing. */
    suspend fun jarScan(serverId: String): JarScanReport =
        get("${server(serverId)}/mods/scan", JarScanReport.serializer())

    /** Checks every jar again, on Modrinth and CurseForge too. */
    suspend fun scanJars(serverId: String): JarScanReport =
        call(post("${server(serverId)}/mods/scan", JsonObject(emptyMap())), JarScanReport.serializer(), slow = true)

    suspend fun putBackJar(serverId: String, id: String): JarScanUndone =
        call(post("${server(serverId)}/mods/scan/undo", buildJsonObject { put("id", id) }), JarScanUndone.serializer())

    /** "That was me": clears the changed-outside warning of [filename]. */
    suspend fun jarChangedOk(serverId: String, filename: String): JarScanReport =
        call(post("${server(serverId)}/mods/scan/changed", buildJsonObject { put("filename", filename) }), JarScanReport.serializer())

    /** [askFirst] and [updateHoldDays] (0 to 14) are the owner's only. */
    suspend fun jarScanOptions(
        serverId: String,
        weekly: Boolean? = null,
        onChange: Boolean? = null,
        beforeStart: Boolean? = null,
        askFirst: Boolean? = null,
        updateHoldDays: Int? = null,
    ): JarScanReport {
        val body = buildJsonObject {
            weekly?.let { put("weekly", it) }
            onChange?.let { put("on_change", it) }
            beforeStart?.let { put("before_start", it) }
            askFirst?.let { put("ask_first", it) }
            updateHoldDays?.let { put("update_hold_days", it) }
        }
        return call(post("${server(serverId)}/mods/scan/options", body), JarScanReport.serializer())
    }

    /** The deep scan's checks, the scan running now and its last results. Scans nothing. */
    suspend fun deepScan(serverId: String): DeepScanReport =
        get("${server(serverId)}/mods/deepscan", DeepScanReport.serializer())

    /** Starts a deep scan: [scope] is "jar" (with [filename]), "mods" or "folder". */
    suspend fun runDeepScan(serverId: String, scope: String, scanners: List<String>, filename: String? = null): DeepScanReport {
        val body = buildJsonObject {
            put("scope", scope)
            put("scanners", JsonArray(scanners.map { JsonPrimitive(it) }))
            filename?.let { put("filename", it) }
        }
        return call(post("${server(serverId)}/mods/deepscan", body), DeepScanReport.serializer())
    }

    /** [schedule] is "off", "daily" or "weekly", [time] "HH:MM", [day] "mon" to "sun". */
    suspend fun deepScanOptions(
        serverId: String,
        beforeStart: Boolean? = null,
        schedule: String? = null,
        time: String? = null,
        day: String? = null,
    ): DeepScanReport {
        val body = buildJsonObject {
            beforeStart?.let { put("before_start", it) }
            schedule?.let { put("schedule", it) }
            time?.let { put("time", it) }
            day?.let { put("day", it) }
        }
        return call(post("${server(serverId)}/mods/deepscan/options", body), DeepScanReport.serializer())
    }

    /** Saves the owner's own VirusTotal key once VirusTotal takes it. The key is never sent back. */
    suspend fun saveVirusTotalKey(serverId: String, key: String): DeepScanReport =
        call(post("${server(serverId)}/mods/deepscan/virustotal", buildJsonObject { put("key", key) }), DeepScanReport.serializer())

    suspend fun removeVirusTotalKey(serverId: String): DeepScanReport =
        call(request("${server(serverId)}/mods/deepscan/virustotal").delete().build(), DeepScanReport.serializer())

    suspend fun deepScanQuarantine(serverId: String, root: String, path: String): DeepScanReport =
        call(
            post("${server(serverId)}/mods/deepscan/quarantine", buildJsonObject { put("root", root); put("path", path) }),
            DeepScanReport.serializer(),
        )

    /** What Update all would change, checked on Modrinth now. */
    suspend fun updateAllPlan(serverId: String): UpdateAllPlan =
        get("${server(serverId)}/mods/update-all", UpdateAllPlan.serializer(), slow = true)

    /** Updates the ticked ones as one change (one backup, all or nothing). */
    suspend fun updateAll(serverId: String, body: JsonObject): UpdateAllResult =
        call(post("${server(serverId)}/mods/update-all", body), UpdateAllResult.serializer(), slow = true)

    /** Hides the "Still fit?" card until the next change checks again. */
    suspend fun hideFit(serverId: String): Ok =
        call(post("${server(serverId)}/mods/fit/hide", JsonObject(emptyMap())), Ok.serializer())

    /** Modrinth results that fit this server's type and Minecraft version. */
    suspend fun searchMods(serverId: String, query: String, offset: Int = 0): ModSearch =
        get("${server(serverId)}/mods/search?q=${path(query)}&limit=$SEARCH_PAGE&offset=${offset.coerceAtLeast(0)}", ModSearch.serializer())

    suspend fun modProject(serverId: String, slug: String): ModProject =
        get("${server(serverId)}/mods/project/${path(slug)}", ModProject.serializer())

    suspend fun installMod(serverId: String, slug: String, versionId: String?, withDependencies: Boolean, how: String? = null): ModInstalled {
        val body = buildJsonObject {
            put("project", slug)
            put("version_id", versionId)
            put("install_dependencies", withDependencies)
            if (how != null) put("how", how)
        }
        return call(post("${server(serverId)}/mods/install", body), ModInstalled.serializer(), slow = true)
    }

    suspend fun dependencies(serverId: String): DependencyReport =
        get("${server(serverId)}/mods/dependencies", DependencyReport.serializer())

    /** What installing the missing ones would download. Nothing is yet. */
    suspend fun planDependencies(serverId: String): DependencyPlan =
        call(post("${server(serverId)}/mods/dependencies/plan", JsonObject(emptyMap())), DependencyPlan.serializer())

    suspend fun installDependencies(serverId: String): DependencyInstall =
        call(post("${server(serverId)}/mods/dependencies/install", JsonObject(emptyMap())), DependencyInstall.serializer(), slow = true)

    /** Adds a mod or plugin file (.jar) picked on the phone. A file no site lists is
     *  refused with a "confirm" problem (the warning) until [confirm] is true. */
    suspend fun uploadMod(serverId: String, file: PickedFile, confirm: Boolean = false, how: String? = null): ModUploaded =
        call(upload("${server(serverId)}/mods/upload?confirm=$confirm${if (how != null) "&how=$how" else ""}", file), ModUploaded.serializer(), slow = true)

    /** What a pasted link offers: a GitHub release's files, or "download it in your browser".
     *  Nothing is downloaded. */
    suspend fun readModLink(serverId: String, url: String): ModLink =
        call(post("${server(serverId)}/mods/link", buildJsonObject { put("url", url) }), ModLink.serializer(), slow = true)

    /** Adds the picked file of a read link; refused with a "confirm" problem like [uploadMod]. */
    suspend fun addModLink(serverId: String, versionId: String, confirm: Boolean = false, how: String? = null): ModUploaded {
        val body = buildJsonObject {
            put("version_id", versionId)
            put("confirm", confirm)
            if (how != null) put("how", how)
        }
        return call(post("${server(serverId)}/mods/link/add", body), ModUploaded.serializer(), slow = true)
    }

    /** Takes a mod off Needs you without adding it. */
    suspend fun dismissNeedsYou(serverId: String, project: String): Ok =
        call(post("${server(serverId)}/mods/needs-you/dismiss", buildJsonObject { put("project", project) }), Ok.serializer())

    /** Reads a modpack (.mrpack); with [serverId], also what importing it there would do. */
    suspend fun inspectModpack(serverId: String?, file: PickedFile): ModpackInspected = call(
        upload(if (serverId == null) "/api/modpacks/inspect" else "/api/modpacks/inspect?server_id=${path(serverId)}", file),
        ModpackInspected.serializer(),
        slow = true,
    )

    /** Modrinth's and CurseForge's modpacks side by side, each named. */
    suspend fun searchModpacks(query: String): ModSearch =
        get("/api/modpacks/search?q=${path(query)}&limit=$SEARCH_PAGE", ModSearch.serializer())

    /** Downloads a found modpack's newest release and reads it like a picked file. */
    suspend fun fetchModpack(hit: ModrinthHit, serverId: String?): ModpackInspected {
        val body = buildJsonObject {
            put("project", hit.projectId.orEmpty())
            put("server_id", serverId.orEmpty())
        }
        return call(post("/api/modpacks/${Modpacks.site(hit)}", body), ModpackInspected.serializer(), slow = true)
    }

    /** Throws away a modpack read but not imported. */
    suspend fun forgetModpack(token: String): Ok =
        call(request("/api/modpacks/${path(token)}").delete().build(), Ok.serializer())

    /** [ownJars]: the pack's own jars were shown and said yes to. */
    suspend fun importModpack(serverId: String, token: String, ownJars: Boolean = false): ModpackImported {
        val body = buildJsonObject {
            put("token", token)
            put("confirm", true)
            put("own_jars", ownJars)
        }
        return call(post("${server(serverId)}/modpack", body), ModpackImported.serializer(), slow = true)
    }

    /** Downloads the linked modpack's new version and says what Modpack update changes. */
    suspend fun previewModpackUpdate(serverId: String, versionId: String?): ModpackUpdatePreview {
        val body = buildJsonObject { put("version_id", versionId) }
        return call(post("${server(serverId)}/modpack/update/preview", body), ModpackUpdatePreview.serializer(), slow = true)
    }

    /** Modpack update: one backup, all or nothing, one Undo. */
    suspend fun updateModpack(serverId: String, token: String, usePackConfigs: Boolean, ownJars: Boolean = false): ModpackUpdated {
        val body = buildJsonObject {
            put("token", token)
            put("use_pack_configs", usePackConfigs)
            put("confirm", true)
            put("own_jars", ownJars)
        }
        return call(post("${server(serverId)}/modpack/update", body), ModpackUpdated.serializer(), slow = true)
    }

    /** Unlink: the server keeps its mods and stops following the modpack. */
    suspend fun unlinkModpack(serverId: String): Ok =
        call(request("${server(serverId)}/modpack/link").delete().build(), Ok.serializer())

    /** What Make a modpack offers: name, next version, config files, players' loaders. */
    suspend fun makeModpackOptions(serverId: String): ModpackMakeOptions =
        get("${server(serverId)}/modpack/make", ModpackMakeOptions.serializer())

    /** Makes a modpack from this server, as a task; [downloadModpack] fetches it. */
    suspend fun makeModpack(serverId: String, make: MakeModpack): ModpackMade {
        val body = buildJsonObject {
            put("name", make.name)
            put("version", make.version)
            put("leave_out_server_only", make.leaveOutServerOnly)
            put("configs", JsonArray(make.configs.map { JsonPrimitive(it) }))
            put("players_loader", make.playersLoader)
            put("required", make.required)
            make.chatLine?.let { put("chat_line", buildJsonObject { put("on", it.on); put("text", it.text) }) }
            make.titleScreen?.let {
                put("title_screen", buildJsonObject {
                    put("button", buildJsonObject { put("on", it.button.on); put("address", it.button.address) })
                    put("flavor_text", buildJsonObject { put("on", it.flavorText.on); put("text", it.flavorText.text) })
                    put("background", buildJsonObject { put("on", it.background.on) })
                })
            }
        }
        return call(post("${server(serverId)}/modpack/make", body), ModpackMade.serializer(), slow = true)
    }

    /** The title-screen background (a PNG picked on the phone) for the next modpacks. */
    suspend fun uploadTitleBackground(serverId: String, file: PickedFile): ModpackMakeOptions =
        call(upload("${server(serverId)}/modpack/title-background", file), ModpackMakeOptions.serializer(), slow = true)

    /** Streams the made modpack into [out], as [downloadBackup] does, for the share menu. */
    suspend fun downloadModpack(
        serverId: String,
        made: ModpackMade,
        out: java.io.OutputStream,
        progress: (Long, Long?) -> Unit = { _, _ -> },
    ): Long = downloadZip("${server(serverId)}/modpack/made/${path(made.token)}", out, progress)

    /** The Discord bot posts the made modpack in this server's chat channels. */
    suspend fun postModpack(serverId: String, token: String): ModpackPosted =
        call(post("${server(serverId)}/modpack/made/discord", buildJsonObject { put("token", token) }), ModpackPosted.serializer())

    /** The download link and the server resource pack. */
    suspend fun downloadLink(serverId: String): DownloadLink =
        get("${server(serverId)}/download-link", DownloadLink.serializer())

    /** Turns the download link on (a new link) or off (the old link stops). Owner only. */
    suspend fun setDownloadLink(serverId: String, on: Boolean): DownloadLink =
        call(post("${server(serverId)}/download-link", buildJsonObject { put("on", on) }), DownloadLink.serializer(), slow = true)

    /** A new link: the old one stops working at once. */
    suspend fun newDownloadLink(serverId: String): DownloadLink =
        call(post("${server(serverId)}/download-link/new", buildJsonObject {}), DownloadLink.serializer(), slow = true)

    /** A resource pack (.zip) picked on the phone, served by the download link. */
    suspend fun uploadResourcePack(serverId: String, file: PickedFile, required: Boolean): DownloadLink =
        call(upload("${server(serverId)}/resource-pack/upload?required=$required", file), DownloadLink.serializer(), slow = true)

    /** A resource pack someone else hosts, with the site's SHA-1 when it gives one. */
    suspend fun setResourcePackLink(serverId: String, url: String, sha1: String, required: Boolean): DownloadLink {
        val body = buildJsonObject {
            put("url", url)
            put("sha1", sha1)
            put("required", required)
        }
        return call(post("${server(serverId)}/resource-pack", body), DownloadLink.serializer(), slow = true)
    }

    /** "Players must accept the resource pack". */
    suspend fun setResourcePackRequired(serverId: String, required: Boolean): DownloadLink =
        call(post("${server(serverId)}/resource-pack", buildJsonObject { put("required", required) }), DownloadLink.serializer(), slow = true)

    suspend fun removeResourcePack(serverId: String): DownloadLink =
        call(request("${server(serverId)}/resource-pack").delete().build(), DownloadLink.serializer(), slow = true)

    /** The anti-cheat picker. Installing goes through [installMod] and [uploadMod]. */
    suspend fun antiCheat(serverId: String): AntiCheat = get("${server(serverId)}/anticheat", AntiCheat.serializer())

    /** The Far view card. */
    suspend fun farView(serverId: String): FarView = get("${server(serverId)}/far-view", FarView.serializer())

    /** Far view off ("off") or to "distanthorizons" / "voxy": installs what it needs. The server must be stopped. */
    suspend fun chooseFarView(serverId: String, choice: String): FarViewChanged =
        call(post("${server(serverId)}/far-view", buildJsonObject { put("choice", choice) }), FarViewChanged.serializer(), slow = true)

    suspend fun farViewOptions(serverId: String, unvisited: Boolean, loadAhead: Boolean, radius: Int, world: String): FarView {
        val body = buildJsonObject {
            put("unvisited", unvisited)
            put("load_ahead", loadAhead)
            put("radius", radius)
            put("world", world)
        }
        return call(post("${server(serverId)}/far-view/options", body), FarView.serializer())
    }

    /** Deletes the far-view data; it's built again from the world. */
    suspend fun rebuildFarView(serverId: String): FarViewRebuilt =
        call(post("${server(serverId)}/far-view/rebuild", buildJsonObject {}), FarViewRebuilt.serializer(), slow = true)

    /** The "Put it on Modrinth" card. */
    suspend fun modrinth(serverId: String): ModrinthShare = get("${server(serverId)}/modrinth", ModrinthShare.serializer())

    /** Modrinth's sign-in page; it comes back to the app as mcsc://modrinth. Owner only. */
    suspend fun modrinthSignIn(): ModrinthSignInStarted =
        call(post("/api/modrinth/sign-in", buildJsonObject { put("return_to", "phone") }), ModrinthSignInStarted.serializer())

    /** The code Modrinth gave: the PC swaps it and keeps the sign-in. */
    suspend fun modrinthFinish(code: String, state: String): ModrinthAccount {
        val body = buildJsonObject {
            put("code", code)
            put("state", state)
        }
        return call(post("/api/modrinth/sign-in/finish", body), ModrinthAccount.serializer(), slow = true)
    }

    suspend fun modrinthSignOut(): ModrinthAccount =
        call(post("/api/modrinth/sign-out", buildJsonObject {}), ModrinthAccount.serializer())

    /** The newest modpack up as a draft; [slug] and [summary] only the first time. */
    suspend fun modrinthUpload(serverId: String, slug: String, summary: String): ModrinthShare {
        val body = buildJsonObject {
            put("slug", slug)
            put("summary", summary)
        }
        return call(post("${server(serverId)}/modrinth/upload", body), ModrinthShare.serializer(), slow = true)
    }

    /** One own jar of the newest modpack as its own Modrinth mod (a draft). */
    suspend fun modrinthOwnJar(serverId: String, path: String, slug: String, summary: String): ModrinthShare {
        val body = buildJsonObject {
            put("path", path)
            put("slug", slug)
            put("summary", summary)
        }
        return call(post("${server(serverId)}/modrinth/own-jar", body), ModrinthShare.serializer(), slow = true)
    }

    /** The Modrinth Server Project's link (empty: forget it). */
    suspend fun modrinthServerProject(serverId: String, link: String): ModrinthShare =
        call(post("${server(serverId)}/modrinth/server-project", buildJsonObject { put("link", link) }), ModrinthShare.serializer(), slow = true)

    /** A Bedrock server's behavior and resource packs. */
    suspend fun addons(serverId: String): AddonList = get("${server(serverId)}/addons", AddonList.serializer())

    suspend fun uploadAddon(serverId: String, file: PickedFile): AddonResult =
        call(upload("${server(serverId)}/addons/upload", file), AddonResult.serializer(), slow = true)

    suspend fun setAddonsRequired(serverId: String, required: Boolean): AddonResult = call(
        request("${server(serverId)}/addons/required").put(buildJsonObject { put("required", required) }.toBody()).build(),
        AddonResult.serializer(),
    )

    suspend fun setAddonEnabled(serverId: String, uuid: String, enabled: Boolean): AddonResult = call(
        request("${server(serverId)}/addons/${path(uuid)}").put(buildJsonObject { put("enabled", enabled) }.toBody()).build(),
        AddonResult.serializer(),
    )

    suspend fun removeAddon(serverId: String, uuid: String): AddonResult =
        call(request("${server(serverId)}/addons/${path(uuid)}").delete().build(), AddonResult.serializer())

    /** Every game rule as the running server says it; none while it's stopped. */
    suspend fun gameRules(serverId: String): GameRules =
        get("${server(serverId)}/gamerules", GameRules.serializer(), slow = true)

    /** Changes [rules] (name to true/false or a number), or applies [preset]. */
    suspend fun saveGameRules(serverId: String, rules: JsonObject, preset: String? = null): GameRulesSaved {
        val body = buildJsonObject {
            put("rules", rules)
            if (preset != null) put("preset", preset)
        }
        return call(request("${server(serverId)}/gamerules").put(body.toBody()).build(), GameRulesSaved.serializer(), slow = true)
    }

    /** The commands the running server's help lists; empty while it's stopped. */
    suspend fun consoleCommands(serverId: String): CommandList =
        get("${server(serverId)}/console/commands", CommandList.serializer())

    /** The Console page's named buttons. */
    suspend fun commandButtons(serverId: String): CommandButtons =
        get("${server(serverId)}/command-buttons", CommandButtons.serializer())

    /** Replaces this server's buttons; the agent checks each command. */
    suspend fun saveCommandButtons(serverId: String, buttons: List<CommandButton>): CommandButtons {
        val body = buildJsonObject {
            put("buttons", JsonArray(buttons.map { buildJsonObject { put("name", it.name); put("command", it.command) } }))
        }
        return call(request("${server(serverId)}/command-buttons").put(body.toBody()).build(), CommandButtons.serializer())
    }

    /** Minecraft's own log files (logs/), newest first. */
    suspend fun logFiles(serverId: String): LogFiles = get("${server(serverId)}/logs/files", LogFiles.serializer())

    /** One folder of the server's folder (owner only). */
    suspend fun serverFiles(serverId: String, folder: String): ServerFiles =
        get("${server(serverId)}/files?path=${path(folder)}", ServerFiles.serializer())

    /** Streams one file of the server's folder into [out], as [downloadBackup] does. */
    suspend fun downloadServerFile(serverId: String, file: String, out: java.io.OutputStream): Long =
        downloadZip("${server(serverId)}/files/download?path=${path(file)}", out, { _, _ -> }, type = "application/octet-stream")

    /** Puts [file] into [folder] of the server's folder; never over a file that's there. */
    suspend fun uploadServerFile(serverId: String, folder: String, file: PickedFile): ServerFileUploaded =
        call(upload("${server(serverId)}/files/upload?path=${path(folder)}", file), ServerFileUploaded.serializer(), slow = true)

    /** The graphs' points for [hours] as CSV text, for a spreadsheet. */
    suspend fun performanceCsv(serverId: String, hours: Int): PerformanceCsv =
        get("${server(serverId)}/performance/csv?hours=${hours.coerceIn(1, 168)}", PerformanceCsv.serializer())

    /** One of them, read-only. */
    suspend fun logFile(serverId: String, name: String): LogFileText =
        get("${server(serverId)}/logs/files/${path(name)}", LogFileText.serializer())

    suspend fun gameSettings(serverId: String): GameSettings =
        get("${server(serverId)}/game-settings", GameSettings.serializer())

    /** Saves only [values], the ones changed. A refused one comes back as
     * [AgentException.Failed] with each value's reason in its problems. */
    suspend fun saveGameSettings(serverId: String, values: JsonObject): GameSettingsSaved = call(
        request("${server(serverId)}/game-settings").put(buildJsonObject { put("values", values) }.toBody()).build(),
        GameSettingsSaved.serializer(),
    )

    /** The server icon, as base64 PNG, or null when there is none. */
    suspend fun serverIcon(serverId: String): String? =
        get("${server(serverId)}/server-icon", ServerIcon.serializer()).png

    /** A new server icon: a 64 x 64 PNG in base64 (the app resizes it first). */
    suspend fun saveServerIcon(serverId: String, png: String): ServerIconSaved = call(
        request("${server(serverId)}/server-icon").put(buildJsonObject { put("png", png) }.toBody()).build(),
        ServerIconSaved.serializer(),
    )

    suspend fun removeServerIcon(serverId: String): ServerIconSaved =
        call(request("${server(serverId)}/server-icon").delete().build(), ServerIconSaved.serializer())

    /** Saves the whole server.properties as typed in Technical mode. The
     * agent still checks the known keys, and writes nothing when one fails. */
    suspend fun saveGameSettingsText(serverId: String, text: String): GameSettingsSaved = call(
        request("${server(serverId)}/game-settings/raw").put(buildJsonObject { put("text", text) }.toBody()).build(),
        GameSettingsSaved.serializer(),
    )

    // ------------------------------------------------------------ setup
    suspend fun serverSettings(serverId: String): ServerSettings =
        get("${server(serverId)}/settings", ServerSettings.serializer())

    /** Saves [updates] (only what changed). Refused keys come back in
     * [ServerSettingsSaved.rejected] with the agent's reason. */
    suspend fun saveServerSettings(serverId: String, updates: JsonObject): ServerSettingsSaved = call(
        request("${server(serverId)}/settings").put(buildJsonObject { put("updates", updates) }.toBody()).build(),
        ServerSettingsSaved.serializer(),
    )

    suspend fun memory(serverId: String): MemoryOverview =
        get("${server(serverId)}/memory", MemoryOverview.serializer())

    /** Sets only the -Xmx limit; used from the next start. */
    suspend fun setMemory(serverId: String, mb: Int): MemoryOverview = call(
        request("${server(serverId)}/memory").put(buildJsonObject { put("memory_mb", mb) }.toBody()).build(),
        MemoryOverview.serializer(),
    )

    suspend fun serverTypes(): ServerTypes = get("/api/server-types", ServerTypes.serializer())

    /** The versions a type offers, from its official source (read through the PC). */
    suspend fun typeVersions(typeId: String): TypeVersions =
        get("/api/server-types/${path(typeId)}/versions", TypeVersions.serializer(), slow = true)

    suspend fun serverVersion(serverId: String): ServerVersion =
        get("${server(serverId)}/version", ServerVersion.serializer())

    /** What a change would do, before anything happens. */
    suspend fun versionPreflight(serverId: String, type: String, minecraft: String, loader: String?): VersionPreflight = call(
        request("${server(serverId)}/version/preflight").post(versionBody(type, minecraft, loader, confirm = false).toBody()).build(),
        VersionPreflight.serializer(),
        slow = true,
    )

    /** Stops the server, takes a backup, installs and checks; answers once done. */
    suspend fun changeVersion(serverId: String, type: String, minecraft: String, loader: String?): VersionChanged = call(
        request("${server(serverId)}/version").post(versionBody(type, minecraft, loader, confirm = true).toBody()).build(),
        VersionChanged.serializer(),
        slow = true,
    )

    suspend fun rollBackVersion(serverId: String): VersionRolledBack = call(
        request("${server(serverId)}/version/roll-back").post(JsonObject(emptyMap()).toBody()).build(),
        VersionRolledBack.serializer(),
        slow = true,
    )

    /** Only ever sent from the person's own tick. */
    suspend fun acceptEula(serverId: String): EulaAccepted = call(
        request("${server(serverId)}/eula").post(JsonObject(emptyMap()).toBody()).build(),
        EulaAccepted.serializer(),
    )

    private fun versionBody(type: String, minecraft: String, loader: String?, confirm: Boolean) = buildJsonObject {
        put("type", type)
        put("minecraft_version", minecraft)
        if (loader != null) put("loader_version", loader)
        put("confirm", confirm)
    }

    suspend fun crossplay(serverId: String): CrossplayInfo =
        get("${server(serverId)}/crossplay", CrossplayInfo.serializer())

    /** Installs or moves aside Geyser and Floodgate; the server must be stopped. */
    suspend fun setCrossplay(serverId: String, enabled: Boolean, port: Int?): CrossplayInfo = call(
        request("${server(serverId)}/crossplay").put(buildJsonObject {
            put("enabled", enabled)
            if (port != null) put("port", port)
        }.toBody()).build(),
        CrossplayInfo.serializer(),
        slow = true,
    )

    /** The MCXboxBroadcast add-on; on only after the risks were shown. */
    suspend fun setConsoleFriends(serverId: String, enabled: Boolean): CrossplayInfo = call(
        request("${server(serverId)}/crossplay/console-friends").put(buildJsonObject {
            put("enabled", enabled)
            put("accept_risks", enabled)
        }.toBody()).build(),
        CrossplayInfo.serializer(),
        slow = true,
    )

    suspend fun duplicateOptions(serverId: String): DuplicateOptions =
        get("${server(serverId)}/duplicate", DuplicateOptions.serializer())

    /** Starts the copy as a task; the new server appears once it is checked. */
    suspend fun duplicate(serverId: String, name: String, directory: String, world: String, fromBackup: Long? = null): DuplicateStarted = call(
        request("${server(serverId)}/duplicate").post(buildJsonObject {
            put("name", name)
            put("directory", directory)
            put("world", world)
            // Restore as a new server: the backup's world, settings and add-ons.
            if (fromBackup != null) put("from_backup", fromBackup)
        }.toBody()).build(),
        DuplicateStarted.serializer(),
    )

    suspend fun setColor(serverId: String, color: String): ColorSaved = call(
        request("${server(serverId)}/color").put(buildJsonObject { put("color", color) }.toBody()).build(),
        ColorSaved.serializer(),
    )

    // ------------------------------------------------------------ the Discord bot (Phase 11)
    /** Every alert up to [upTo] read, on every device of this account. */
    suspend fun markAlertsRead(upTo: Long): AlertsRead =
        call(post("/api/alerts/read", buildJsonObject { put("up_to", upTo) }), AlertsRead.serializer())

    /** Start (the Start button's own start) or Say no to the server's open start request. */
    suspend fun answerStartRequest(serverId: String, start: Boolean): StartRequestAnswered = call(
        post("${server(serverId)}/start-request", buildJsonObject { put("answer", if (start) "start" else "no") }),
        StartRequestAnswered.serializer(),
    )

    /** The bot's state and each Discord server's check (owner only). */
    suspend fun discord(): DiscordStatus = get("/api/discord", DiscordStatus.serializer())

    suspend fun checkDiscord(): DiscordStatus =
        call(post("/api/discord/check", JsonObject(emptyMap())), DiscordStatus.serializer(), slow = true)

    suspend fun setRemoveOnLeave(guildId: String, on: Boolean): DiscordStatus = call(
        request("/api/discord/guilds/${path(guildId)}/options").put(buildJsonObject { put("remove_on_leave", on) }.toBody()).build(),
        DiscordStatus.serializer(),
    )

    /** The bot's token, from Discord's developer portal (owner only; never sent back). */
    suspend fun setDiscordToken(token: String): DiscordStatus = call(
        request("/api/discord/token").put(buildJsonObject { put("token", token.trim()) }.toBody()).build(),
        DiscordStatus.serializer(),
        slow = true,
    )

    suspend fun removeDiscordToken(): DiscordStatus =
        call(request("/api/discord/token").delete().build(), DiscordStatus.serializer(), slow = true)

    /** "Set up this Discord server" for these Minecraft servers: only what's missing is made. */
    suspend fun setUpDiscord(guildId: String, servers: List<String>): DiscordSetupDone = call(
        post("/api/discord/guilds/${path(guildId)}/setup", buildJsonObject { put("servers", JsonArray(servers.map(::JsonPrimitive))) }),
        DiscordSetupDone.serializer(),
        slow = true,
    )

    /** Which channel does what; [body] from [Community.channelBody]. */
    suspend fun tieChannel(guildId: String, body: JsonObject): DiscordStatus = call(
        request("/api/discord/guilds/${path(guildId)}/channels").put(body.toBody()).build(),
        DiscordStatus.serializer(),
        slow = true,
    )

    /** "ping" or "private". */
    suspend fun setReminders(guildId: String, how: String): DiscordStatus = call(
        request("/api/discord/guilds/${path(guildId)}/options").put(buildJsonObject { put("reminders", how) }.toBody()).build(),
        DiscordStatus.serializer(),
    )

    /** Level settings; [body] from [Community.levelsBody]. */
    suspend fun setLevels(guildId: String, body: JsonObject): DiscordLevels = call(
        request("/api/discord/guilds/${path(guildId)}/levels").put(body.toBody()).build(),
        DiscordLevels.serializer(),
        slow = true,
    )

    suspend fun discordLinks(serverId: String): DiscordLinks = get("${server(serverId)}/discord-links", DiscordLinks.serializer())

    suspend fun unlink(serverId: String, uuid: String): DiscordLinks =
        call(request("${server(serverId)}/discord-links/${path(uuid)}").delete().build(), DiscordLinks.serializer())

    /** A Bedrock player's link request: approve as [uuid] (one of the recent players), or refuse. */
    suspend fun answerLinkRequest(serverId: String, requestId: Long, approve: Boolean, uuid: String?): DiscordLinks = call(
        post("${server(serverId)}/discord-links/requests/$requestId", buildJsonObject {
            put("answer", if (approve) "approve" else "refuse")
            put("uuid", uuid)
        }),
        DiscordLinks.serializer(),
    )

    suspend fun whitelistHelp(serverId: String): WhitelistHelp = get("${server(serverId)}/whitelist", WhitelistHelp.serializer())

    /** Approve sends the whitelist command: "Sent" until the console says so. */
    suspend fun answerWhitelistForm(serverId: String, formId: Long, approve: Boolean): WhitelistHelp = call(
        post("${server(serverId)}/whitelist/forms/$formId", buildJsonObject { put("answer", if (approve) "approve" else "refuse") }),
        WhitelistHelp.serializer(),
    )

    suspend fun answerAddress(serverId: String, addressId: Long, allow: Boolean): WhitelistHelp = call(
        post("${server(serverId)}/whitelist/addresses/$addressId", buildJsonObject { put("answer", if (allow) "allow" else "ignore") }),
        WhitelistHelp.serializer(),
    )

    suspend fun removeAddress(serverId: String, addressId: Long): WhitelistHelp =
        call(request("${server(serverId)}/whitelist/addresses/$addressId").delete().build(), WhitelistHelp.serializer())

    suspend fun quests(serverId: String): QuestsPage = get("${server(serverId)}/quests", QuestsPage.serializer())

    /** A new quest, its body from [Community.questBody]. */
    suspend fun makeQuest(serverId: String, body: JsonObject): QuestsPage =
        call(post("${server(serverId)}/quests", body), QuestsPage.serializer())

    suspend fun endQuest(serverId: String, questId: Long): QuestsPage =
        call(request("${server(serverId)}/quests/$questId").delete().build(), QuestsPage.serializer())

    suspend fun answerClaim(serverId: String, claimId: Long, approve: Boolean): QuestsPage = call(
        post("${server(serverId)}/quests/claims/$claimId", buildJsonObject { put("answer", if (approve) "approve" else "refuse") }),
        QuestsPage.serializer(),
    )

    suspend fun claimScreenshot(serverId: String, claimId: Long): QuestScreenshot =
        get("${server(serverId)}/quests/claims/$claimId/screenshot", QuestScreenshot.serializer())

    suspend fun turnDownIdea(serverId: String, ideaId: Long): QuestsPage =
        call(request("${server(serverId)}/quests/suggestions/$ideaId").delete().build(), QuestsPage.serializer())

    suspend fun dismissSuggested(serverId: String, key: String): QuestsPage =
        call(post("${server(serverId)}/quests/suggested/dismiss", buildJsonObject { put("key", key) }), QuestsPage.serializer())

    suspend fun giveGuide(serverId: String, on: Boolean): QuestsPage = call(
        request("${server(serverId)}/quests/guide").put(buildJsonObject { put("on", on) }.toBody()).build(),
        QuestsPage.serializer(),
    )

    /** New words for a guide section; null only marks it looked at, "" goes back to Command Block's words. */
    suspend fun editGuide(serverId: String, key: String, text: String?): QuestsPage = call(
        request("${server(serverId)}/quests/guide/sections/${path(key)}").put(buildJsonObject { put("text", text) }.toBody()).build(),
        QuestsPage.serializer(),
    )

    suspend fun letPlayersSuggest(serverId: String, on: Boolean): QuestsPage = call(
        request("${server(serverId)}/quests/ideas").put(buildJsonObject { put("on", on) }.toBody()).build(),
        QuestsPage.serializer(),
    )

    /** Turns a Roleplay feature on (with [mod], one of its options) or off. Turning on may
     * only bring back a download card; turning off can take a while when files are removed. */
    suspend fun turnFeature(serverId: String, key: String, on: Boolean, mod: String? = null): QuestsPage = call(
        request("${server(serverId)}/quests/features/${path(key)}").put(buildJsonObject { put("on", on); put("mod", mod) }.toBody()).build(),
        QuestsPage.serializer(),
        slow = true,
    )

    /** Downloads what a feature's card lists, then turns it on. */
    suspend fun installFeature(serverId: String, key: String, card: String): QuestsPage = call(
        post("${server(serverId)}/quests/features/${path(key)}/install", buildJsonObject { put("card", card) }),
        QuestsPage.serializer(),
        slow = true,
    )

    /** Mod used: without [confirm] only the preview (and a card) comes back; [mod] null is the feature's own. */
    suspend fun swapFeature(serverId: String, key: String, mod: String?, card: String?, confirm: Boolean): QuestsPage = call(
        post(
            "${server(serverId)}/quests/features/${path(key)}/swap",
            buildJsonObject { put("mod", mod); put("card", card); put("confirm", confirm) },
        ),
        QuestsPage.serializer(),
        slow = true,
    )

    /** Ticks a starter set's features; may bring back a card for the whole set. */
    suspend fun applySet(serverId: String, key: String): QuestsPage =
        call(post("${server(serverId)}/quests/sets/${path(key)}", JsonObject(emptyMap())), QuestsPage.serializer())

    suspend fun installSet(serverId: String, key: String, card: String): QuestsPage = call(
        post("${server(serverId)}/quests/sets/${path(key)}/install", buildJsonObject { put("card", card) }),
        QuestsPage.serializer(),
        slow = true,
    )

    suspend fun saveMoney(serverId: String, name: String, dailyCap: Int, shop: Boolean): QuestsPage = call(
        request("${server(serverId)}/quests/money")
            .put(buildJsonObject { put("name", name.trim()); put("daily_cap", dailyCap); put("shop", shop) }.toBody()).build(),
        QuestsPage.serializer(),
    )

    /** Moves every player's coins to [source]; only asked after the owner confirmed. */
    suspend fun moveMoney(serverId: String, source: String): QuestsPage = call(
        post("${server(serverId)}/quests/money/source", buildJsonObject { put("source", source); put("confirm", true) }),
        QuestsPage.serializer(),
        slow = true,
    )

    /** Leaderboard settings; a value left null stays as it is. */
    suspend fun saveBoards(serverId: String, names: Boolean, sidebar: String, seasons: String): QuestsPage = call(
        request("${server(serverId)}/quests/boards")
            .put(buildJsonObject { put("names", names); put("sidebar", sidebar); put("seasons", seasons) }.toBody()).build(),
        QuestsPage.serializer(),
    )

    /** Ends the season; only asked after the owner confirmed. */
    suspend fun endSeason(serverId: String): QuestsPage = call(
        post("${server(serverId)}/quests/boards/season", buildJsonObject { put("confirm", true) }),
        QuestsPage.serializer(),
    )

    suspend fun summonBoss(serverId: String, boss: String, player: String): QuestsPage = call(
        post("${server(serverId)}/quests/bosses", buildJsonObject { put("boss", boss); put("player", player.trim()) }),
        QuestsPage.serializer(),
    )

    /** The races, their body from [Community.racesBody]. */
    suspend fun saveRaces(serverId: String, body: JsonObject): QuestsPage =
        call(request("${server(serverId)}/quests/races").put(body.toBody()).build(), QuestsPage.serializer())

    /** Lets a player pick their race again. */
    suspend fun resetRace(serverId: String, uuid: String): QuestsPage =
        call(request("${server(serverId)}/quests/races/picks/${path(uuid)}").delete().build(), QuestsPage.serializer())

    suspend fun questEvents(serverId: String): EventsPage = get("${server(serverId)}/quests/events", EventsPage.serializer())

    /** A new Community event or poll; the body from [Community.eventBody] or [Community.pollBody]. */
    suspend fun makeEvent(serverId: String, body: JsonObject): EventsPage =
        call(post("${server(serverId)}/quests/events", body), EventsPage.serializer())

    suspend fun makePoll(serverId: String, body: JsonObject): EventsPage =
        call(post("${server(serverId)}/quests/polls", body), EventsPage.serializer())

    suspend fun callOffEvent(serverId: String, eventId: Long): EventsPage =
        call(request("${server(serverId)}/quests/events/$eventId").delete().build(), EventsPage.serializer())

    /** The suggested attendance list is right: the rewards go out. */
    suspend fun approveAttendance(serverId: String, eventId: Long): EventsPage =
        call(post("${server(serverId)}/quests/events/$eventId/approve", JsonObject(emptyMap())), EventsPage.serializer())

    suspend fun fixAttendance(serverId: String, eventId: Long, discordId: String, attended: Boolean): EventsPage = call(
        request("${server(serverId)}/quests/events/$eventId/attendance/${path(discordId)}")
            .put(buildJsonObject { put("attended", attended) }.toBody()).build(),
        EventsPage.serializer(),
    )

    suspend fun closePoll(serverId: String, pollId: Long): EventsPage =
        call(request("${server(serverId)}/quests/polls/$pollId").delete().build(), EventsPage.serializer())

    // ------------------------------------------------------------------
    /** Takes a server off the list. Nothing on the PC is deleted. */
    suspend fun removeServer(serverId: String): ServerRemoved =
        call(request(server(serverId)).delete().build(), ServerRemoved.serializer())

    // ------------------------------------------------------- rented servers
    /** Rented servers this account may see; panels only for the owner. */
    suspend fun rented(): RentedList = get("/api/rented", RentedList.serializer())

    private fun panelBody(address: String, key: String, servers: List<String> = emptyList()) = buildJsonObject {
        put("address", address.trim())
        put("key", key.trim())
        // The owner ticked "Let Command Block talk to this panel".
        put("allow_host", true)
        put("servers", JsonArray(servers.map { JsonPrimitive(it) }))
    }

    /** The panel's servers for this key, before anything is saved. */
    suspend fun checkPanel(address: String, key: String): PanelCheck =
        call(post("/api/rented/check", panelBody(address, key)), PanelCheck.serializer(), slow = true)

    suspend fun connectPanel(address: String, key: String, servers: List<String>): RentedAdded =
        call(post("/api/rented/panels", panelBody(address, key, servers)), RentedAdded.serializer(), slow = true)

    /** Remove key: the key is deleted and the panel's servers leave the list. */
    suspend fun removePanelKey(panelId: String): JsonObject =
        call(request("/api/rented/panels/${path(panelId)}").delete().build(), JsonObject.serializer())

    suspend fun rentedStatus(id: String): RentedServer = get("/api/rented/${path(id)}/status", RentedServer.serializer())

    /** start, stop, restart, or kill with [confirm] (it can damage the world). */
    suspend fun rentedPower(id: String, signal: String, confirm: Boolean = false): RentedDone = call(
        post("/api/rented/${path(id)}/power", buildJsonObject { put("signal", signal); put("confirm", confirm) }),
        RentedDone.serializer(),
    )

    suspend fun rentedConsole(id: String, after: Int): RentedConsole =
        get("/api/rented/${path(id)}/console?after=$after", RentedConsole.serializer())

    suspend fun rentedCommand(id: String, command: String, confirm: Boolean = false): RentedDone = call(
        post("/api/rented/${path(id)}/command", buildJsonObject { put("command", command.trim()); put("confirm", confirm) }),
        RentedDone.serializer(),
    )

    suspend fun rentedBackups(id: String): RentedBackups = get("/api/rented/${path(id)}/backups", RentedBackups.serializer())

    suspend fun makeRentedBackup(id: String): RentedDone =
        call(post("/api/rented/${path(id)}/backups", JsonObject(emptyMap())), RentedDone.serializer())

    /** off, status or control: what the Discord bot may do with it. */
    suspend fun rentedDiscord(id: String, choice: String): RentedServer = call(
        request("/api/rented/${path(id)}/discord").put(buildJsonObject { put("choice", choice) }.toBody()).build(),
        RentedServer.serializer(),
    )

    // ---------------------------------------------------------------- store
    suspend fun store(serverId: String): StoreView = get("${server(serverId)}/store", StoreView.serializer())

    /** Checks the key with Tebex, then installs the plugin and LuckPerms (backup first, one Undo). */
    suspend fun connectStore(serverId: String, key: String): StoreView = call(
        post("${server(serverId)}/store/connect", buildJsonObject { put("key", key.trim()) }),
        StoreView.serializer(),
        slow = true,
    )

    suspend fun checkStore(serverId: String): StoreView =
        call(post("${server(serverId)}/store/check", JsonObject(emptyMap())), StoreView.serializer(), slow = true)

    private fun server(id: String) = "/api/servers/${path(id)}"

    private fun path(id: String) = java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20")

    private fun request(path: String): Request.Builder =
        Request.Builder().url(pairing.origin + path).header("Accept", "application/json")

    private fun JsonObject.toBody(): RequestBody = toString().toRequestBody(jsonType)

    private fun post(path: String, body: JsonObject): Request = request(path).post(body.toBody()).build()

    private fun fileBody(filename: String, how: String? = null) = buildJsonObject {
        put("filename", filename)
        if (how != null) put("how", how)
    }

    /** A file picked on the phone, sent as a form upload. */
    private fun upload(path: String, file: PickedFile, progress: ((Long, Long?) -> Unit)? = null): Request {
        val form = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("file", file.name, file.body(progress))
            .build()
        return request(path).post(form).build()
    }

    private suspend fun <T> get(path: String, serializer: KSerializer<T>, signedIn: Boolean = true, slow: Boolean = false): T =
        call(request(path).get().build(), serializer, signedIn, slow)

    private suspend fun <T> call(request: Request, serializer: KSerializer<T>, signedIn: Boolean = true, slow: Boolean = false): T =
        withContext(Dispatchers.IO) {
            val withToken = if (signedIn) {
                val current = token() ?: throw AgentException.SignedOut()
                request.newBuilder().header("Authorization", "Bearer $current").build()
            } else {
                request
            }
            val started = System.nanoTime()
            val response = try {
                (if (slow) slowHttp else http).newCall(withToken).execute()
            } catch (e: IOException) {
                log.line("${request.method} ${request.url.encodedPath} -> no answer")
                // Only the wait for the answer runs this long; a PC that is
                // off fails to connect within seconds.
                val waited = System.nanoTime() - started
                if (slow && e is java.net.SocketTimeoutException && waited >= TimeUnit.SECONDS.toNanos(slowSeconds) * 9 / 10) {
                    throw AgentException.StillWorking()
                }
                val failed = translate(e)
                // The PC got the work and then the connection dropped (the
                // phone slept, Wi-Fi changed): the job goes on there.
                if (slow && failed is AgentException.Unreachable && !couldNotConnect(e)) throw AgentException.StillWorking()
                throw failed
            }
            response.use { read(it, request, serializer, signedIn) }
        }

    private fun <T> read(response: Response, request: Request, serializer: KSerializer<T>, signedIn: Boolean): T {
        log.line("${request.method} ${request.url.encodedPath} -> ${response.code}")
        val text = response.body?.string().orEmpty()
        val isJson = response.header("Content-Type").orEmpty().contains("application/json")
        if (response.code == 401 && signedIn) {
            onSignedOut()
            throw AgentException.SignedOut()
        }
        if (!response.isSuccessful) {
            val reason = if (isJson) detail(text) else null
            when {
                response.code == 401 || response.code == 429 ->
                    throw AgentException.SignInRefused(reason ?: "")
                response.code == 403 -> throw AgentException.NotAllowed(reason ?: "")
                else -> throw AgentException.Failed(
                    response.code,
                    reason,
                    response.header("X-Request-ID"),
                    if (isJson) problems(text) else emptyMap(),
                )
            }
        }
        if (!isJson) throw AgentException.NotAnAgent()
        return try {
            AgentJson.decodeFromString(serializer, text)
        } catch (e: IllegalArgumentException) {
            throw AgentException.NotAnAgent()
        }
    }

    private fun detail(text: String): String? = runCatching {
        AgentJson.parseToJsonElement(text).let { it as? JsonObject }?.get("detail")?.jsonPrimitive?.contentOrNull
    }.getOrNull()

    private fun problems(text: String): Map<String, String> = runCatching {
        val found = (AgentJson.parseToJsonElement(text) as JsonObject)["problems"] as? JsonObject
        found?.mapNotNull { (key, value) -> (value as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull?.let { key to it } }?.toMap()
    }.getOrNull().orEmpty()

    internal fun translateFailure(e: IOException): AgentException = translate(e)

    /** The PC never got the request: off, asleep, or no route to it. */
    private fun couldNotConnect(e: IOException): Boolean =
        e is NoWayException || e is java.net.ConnectException || e is java.net.UnknownHostException ||
            e is java.net.NoRouteToHostException || e is java.net.SocketTimeoutException

    private fun translate(e: IOException): AgentException {
        if (e is NoWayException) return e.problem
        var cause: Throwable? = e
        while (cause != null) {
            when (cause) {
                is CertificateMismatchException -> return AgentException.CertificateChanged(cause.presented)
                is PinnedCertificateExpiredException -> return AgentException.CertificateExpired(cause.presented)
                is CertificateNotTrustedException -> return AgentException.CertificateNotTrusted(cause.presented)
            }
            cause = cause.cause
        }
        if (e is SSLException) return AgentException.NotAnAgent()
        return AgentException.Unreachable()
    }

    companion object {
        val QUICK_ACTIONS = listOf("start", "stop", "restart", "force_stop")

        const val SLOW_SECONDS = 30L * 60
        const val SEARCH_PAGE = 20
        val REC_ACTIONS = listOf("snooze", "dismiss", "restore")
    }
}
