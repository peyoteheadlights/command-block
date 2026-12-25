package io.github.peyoteheadlights.mcsc.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * What the agent answers, as agent/api/responses.py describes it. Only the
 * fields the app uses are listed; anything else the agent adds is ignored.
 * A value the agent hasn't measured is null here and shown as Unknown,
 * never as 0 or a guess (house rule 1).
 */
val AgentJson = Json {
    ignoreUnknownKeys = true
    explicitNulls = false
    coerceInputValues = true
}

@Serializable
data class Health(
    val ok: Boolean = false,
    @SerialName("agent_uptime") val agentUptime: Double? = null,
    @SerialName("auth_configured") val authConfigured: Boolean? = null,
    @SerialName("api_version") val apiVersion: Int? = null,
)

@Serializable
data class LoginResult(
    val token: String,
    val user: String? = null,
    @SerialName("expires_at") val expiresAt: Double? = null,
)

@Serializable
data class Me(
    val user: String,
    val role: String = "owner",
    val servers: List<String>? = null,
    /** Everything held on at least one server, plus the account's own. */
    val permissions: List<String> = emptyList(),
    /** What doesn't belong to one server. Null from an older agent. */
    @SerialName("account_permissions") val accountPermissions: List<String>? = null,
    /** What this account may do on each server it can see, by server id. */
    @SerialName("server_permissions") val serverPermissions: Map<String, List<String>>? = null,
    val preferences: Map<String, String> = emptyMap(),
    /** Warnings and tips hidden with "Don't show again", by their words' key. */
    val hidden: List<String> = emptyList(),
) {
    val isOwner: Boolean get() = role == "owner"

    fun can(permission: String): Boolean =
        permission in permissions ||
            // An older agent has one settings permission for all three.
            (serverPermissions == null && permission in Permissions.SPLIT_SETTINGS && Permissions.SETTINGS_EDIT in permissions)

    /**
     * This account on one server: what it may do there and nothing it may
     * only do on others. Unchanged for no server, or an agent that doesn't
     * say per server.
     */
    fun forServer(serverId: String?): Me {
        val perServer = serverPermissions ?: return this
        if (serverId == null) return this
        return copy(permissions = (accountPermissions.orEmpty() + perServer[serverId].orEmpty()).distinct())
    }

    /**
     * Whether the Console, Chat, Activity and Crashes show on this server
     * ("See the Console and Activity"). An older agent doesn't
     * say, so they show, as before.
     */
    val readsConsole: Boolean
        get() = isOwner || serverPermissions == null || Permissions.CONSOLE_READ in permissions

    /** Whether this account can see that server now (a moderator's servers change). */
    fun sees(serverId: String?): Boolean =
        serverId == null || serverPermissions?.containsKey(serverId) ?: (servers == null || serverId in servers)
}

@Serializable
data class Capabilities(
    val addons: Boolean? = null,
    val mods: Boolean? = null,
    val bans: Boolean? = null,
    val crossplay: Boolean? = null,
    /** False for a server type that reports no game speed (Bedrock). */
    val speed: Boolean? = null,
)

@Serializable
data class ServerRow(
    val id: String,
    val name: String,
    val color: String? = null,
    val state: String = "UNKNOWN",
    /** What every app shows (a state.* word), worked out by the agent. */
    val label: String = "unknown",
    /** The buttons the agent takes now: start, stop, force_stop, restart, change. */
    val can: List<String> = emptyList(),
    @SerialName("state_verified") val stateVerified: Boolean? = null,
    val uptime: Double? = null,
    @SerialName("players_online") val playersOnline: Int? = null,
    @SerialName("players_verified") val playersVerified: Boolean? = null,
    @SerialName("max_players") val maxPlayers: Int? = null,
    @SerialName("minecraft_version") val minecraftVersion: String? = null,
    @SerialName("type_name") val typeName: String? = null,
    /** "mods" or "plugins"; null for a type that takes neither. */
    val content: String? = null,
    val edition: String? = null,
    val capabilities: Capabilities? = null,
    val answering: Answering? = null,
    /** Where the owner put it on All servers; null: never moved. */
    val position: Int? = null,
    /** The heading it's under on All servers; empty: none. */
    val group: String? = null,
    /** A Test server: never gets a store. */
    val test: Boolean = false,
    /** Who it's for (first run's question): "community" servers may get the Store. */
    @SerialName("played_by") val playedBy: String? = null,
    @SerialName("game_port") val gamePort: GamePort? = null,
    /** Game speed (ticks per second); null until the server has reported it. */
    val tps: Double? = null,
)

/** The port players join on; null until the agent knows it. */
@Serializable
data class GamePort(val port: Int? = null)

/** Does the server answer on its game port? ok is null until checked. */
@Serializable
data class Answering(val ok: Boolean? = null)

@Serializable
data class AllServersResult(
    val id: String,
    val name: String,
    /** started, already, stopped, stopping or failed. */
    val result: String,
    val detail: String? = null,
)

@Serializable
data class AllServersAction(val servers: List<AllServersResult> = emptyList())

/** A command the running server's own help lists, for completing the console box. */
@Serializable
data class CommandUsage(val name: String, val usage: String)

@Serializable
data class CommandList(val commands: List<CommandUsage> = emptyList())

/** A named button on the Console page; a press sends [command] like a typed one. */
@Serializable
data class CommandButton(
    val name: String,
    val command: String,
    /** Set: ask before sending it. */
    @SerialName("danger_reason") val dangerReason: String? = null,
)

@Serializable
data class CommandButtons(val buttons: List<CommandButton> = emptyList(), val max: Int = 12)

/** One of Minecraft's own log files in the server's logs folder. */
@Serializable
data class LogFile(val name: String, val size: Long = 0, val changed: Double = 0.0)

@Serializable
data class LogFiles(val files: List<LogFile> = emptyList())

/** One entry of a folder in the server's folder (Server files). */
@Serializable
data class ServerFileEntry(val name: String, val folder: Boolean = false, val size: Long? = null, val changed: Double = 0.0)

/** A folder in the server's folder; [path] is relative with "/", "" for the server folder itself. */
@Serializable
data class ServerFiles(
    val path: String = "",
    val parent: String? = null,
    val entries: List<ServerFileEntry> = emptyList(),
    val truncated: Boolean = false,
) {
    /** The path of [name] inside this folder. */
    fun inside(name: String): String = if (path.isEmpty()) name else "$path/$name"
}

@Serializable
data class ServerFileUploaded(val ok: Boolean = true, val path: String = "", val name: String = "", val size: Long = 0)

/** The graphs' points as a CSV file's text. */
@Serializable
data class PerformanceCsv(val filename: String, val text: String)

@Serializable
data class LogFileText(val name: String, val lines: List<String> = emptyList(), val cut: Boolean = false)

@Serializable
data class ServerList(
    val servers: List<ServerRow> = emptyList(),
    val default: String? = null,
)

@Serializable
data class OnlinePlayer(
    val username: String,
    val uuid: String? = null,
    val edition: String? = null,
    @SerialName("session_seconds") val sessionSeconds: Double? = null,
    /** Null when the join wasn't seen: then [sessionSeconds] is 0, not measured. */
    @SerialName("session_started") val sessionStarted: Double? = null,
)

@Serializable
data class ServerStatus(
    @SerialName("server_id") val serverId: String? = null,
    val name: String? = null,
    val state: String = "UNKNOWN",
    /** What every app shows (a state.* word), worked out by the agent. */
    val label: String = "unknown",
    /** The buttons the agent takes now: start, stop, force_stop, restart, change. */
    val can: List<String> = emptyList(),
    @SerialName("state_verified") val stateVerified: Boolean? = null,
    val uptime: Double? = null,
    @SerialName("minecraft_version") val minecraftVersion: String? = null,
    @SerialName("server_type_name") val serverTypeName: String? = null,
    @SerialName("players_online") val playersOnline: Int? = null,
    @SerialName("players_verified") val playersVerified: Boolean? = null,
    val players: List<OnlinePlayer> = emptyList(),
    @SerialName("max_players") val maxPlayers: Int? = null,
    val answering: Answering? = null,
    /** What changed since it started that it only reads at start ("mods", "settings"...). */
    @SerialName("restart_waiting") val restartWaiting: List<String> = emptyList(),
    @SerialName("restart_when_empty") val restartWhenEmpty: Boolean = false,
    // The jar checks before start are running; the start waits for them.
    @SerialName("checking_jars") val checkingJars: Boolean = false,
)

@Serializable
data class ServerAction(
    val result: String,
    val detail: String? = null,
    val state: String? = null,
)

@Serializable
data class AppAlert(
    val id: Long,
    val ts: Double,
    @SerialName("server_id") val serverId: String? = null,
    val event: String,
    val title: String,
    val body: String,
    val page: String,
    val url: String,
    val level: String? = null,
)

@Serializable
data class AppAlerts(
    val alerts: List<AppAlert> = emptyList(),
    val latest: Long = 0,
    val more: Boolean = false,
    val enabled: Boolean = false,
)

@Serializable
data class AlertsRead(@SerialName("read_up_to") val readUpTo: Long = 0)

@Serializable
data class AppPhone(
    val configured: Boolean = false,
    val registered: Boolean = false,
)

/** The alerts this device gets (GET /api/account/alerts): [own] false means
 * it follows the shared list; [events] is every alert, on or off for it. */
@Serializable
data class DeviceAlerts(
    val own: Boolean = false,
    val events: Map<String, Boolean> = emptyMap(),
)

/** One line of the agent's live feed (/ws): {"type": "event", "event": {...}}. */
@Serializable
data class LiveEvent(
    val type: String,
    val ts: Double? = null,
    @SerialName("server_id") val serverId: String? = null,
)

@Serializable
data class VersionInfo(
    val version: String? = null,
    @SerialName("api_version") val apiVersion: Int? = null,
)

/** The states the agent reports (agent/minecraft/process.py). */
object States {
    const val ONLINE = "ONLINE"
    const val OFFLINE = "OFFLINE"
    const val STARTING = "STARTING"
    const val STOPPING = "STOPPING"
    const val RESTARTING = "RESTARTING"
    const val RESTART_PENDING = "RESTART_PENDING"
    const val CRASHED = "CRASHED"
    const val UNKNOWN = "UNKNOWN"
}

/** Permission names (agent/security/permissions.py). */
object Permissions {
    const val SERVER_VIEW = "server.view"
    const val SERVER_CONTROL = "server.control"
    /** Diagnose server; risky changes stay the owner's (the agent checks). */
    const val SERVER_DIAGNOSE = "server.diagnose"
    const val CONSOLE_SEND = "console.send"
    const val PLAYERS_MANAGE = "players.manage"
    const val PLAYERS_OP = "players.op"
    const val CHAT_SEND = "chat.send"
    const val SETTINGS_VIEW = "settings.view"
    /** The one settings permission of older agents. */
    const val SETTINGS_EDIT = "settings.edit"
    const val SETTINGS_GAME = "settings.game"
    const val SETTINGS_SERVER = "settings.server"
    const val PC_SETTINGS = "pc.settings"
    /** PC-wide: may wake the PC (Wake-on-LAN). */
    const val AGENT_START = "agent.start"
    const val CONSOLE_READ = "console.read"
    const val USERS_MANAGE = "users.manage"
    val SPLIT_SETTINGS = setOf(SETTINGS_GAME, SETTINGS_SERVER, PC_SETTINGS)
    const val BACKUPS_CREATE = "backups.create"
    const val BACKUPS_DOWNLOAD = "backups.download"
    const val BACKUPS_RESTORE = "backups.restore"
    const val BACKUPS_DELETE = "backups.delete"
    const val SCHEDULES_MANAGE = "schedules.manage"
    const val MODS_MANAGE = "mods.manage"
    const val DEEP_SCAN = "deepscan.run"
    const val SERVERS_MANAGE = "servers.manage"
    const val FILES_BROWSE = "files.browse"
    const val WORLD_REPLACE = "world.replace"
    /** "Manage quests": quests, events, polls and Level roles on a server. */
    const val QUESTS_MANAGE = "quests.manage"
}
