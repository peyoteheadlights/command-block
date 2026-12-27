package io.github.peyoteheadlights.mcsc.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put

// The Discord bot's community features on the phone (Phase 11): start
// requests, the bot's state, Linked accounts, whitelist requests, quests,
// events and polls. The agent's routes: agent/api/routes/server.py
// (start-request), discord.py, discord_links.py, whitelist.py, quests.py,
// events.py. Mirrors the desktop app's desktop/discord.py, players.py,
// quests.py and events.py, which say the same things.

// ------------------------------------------------------------ start requests
@Serializable
data class StartRequestAnswered(val answer: String)

// ------------------------------------------------------------ the bot (owner)
/** A channel the bot uses: its kind, the Minecraft server ("" when shared) and its name. */
@Serializable
data class TiedChannel(
    val kind: String,
    @SerialName("server_id") val serverId: String = "",
    @SerialName("channel_id") val channelId: String,
)

@Serializable
data class GuildReport(
    /** Null until the bot has checked this Discord server. */
    val problems: List<JsonObject>? = null,
    @SerialName("checked_at") val checkedAt: Double? = null,
    /** Its Discord roles (highest first) and text channels, as read by the check. */
    val roles: List<RoleName> = emptyList(),
    val channels: List<RoleName> = emptyList(),
    val tied: List<TiedChannel> = emptyList(),
)

@Serializable
data class LevelRole(
    val level: Int,
    @SerialName("role_id") val roleId: String,
    val name: String? = null,
)

@Serializable
data class DiscordLevels(
    val announce: Boolean = true,
    /** 0 (Monday) to 6, or null for no weekly leaderboard. */
    @SerialName("leaderboard_day") val leaderboardDay: Int? = null,
    val roles: List<LevelRole> = emptyList(),
)

@Serializable
data class DiscordGuild(
    val id: String,
    val name: String,
    val servers: List<String> = emptyList(),
    val options: JsonObject = JsonObject(emptyMap()),
    val levels: DiscordLevels = DiscordLevels(),
    val report: GuildReport? = null,
) {
    val removeOnLeave: Boolean get() = (options["remove_on_leave"] as? JsonPrimitive)?.contentOrNull == "true"

    /** How Community event reminders are sent: "ping" in #events or "private" messages. */
    val reminders: String get() = (options["reminders"] as? JsonPrimitive)?.contentOrNull ?: "ping"
}

@Serializable
data class DiscordSetupDone(val made: List<String> = emptyList(), val status: DiscordStatus)

@Serializable
data class DiscordStatus(
    @SerialName("token_set") val tokenSet: Boolean = false,
    /** off, connecting, connected, token_rejected, intents_refused, refused or stopped. */
    val state: String = "off",
    val detail: String = "",
    @SerialName("connected_at") val connectedAt: Double? = null,
    val name: String? = null,
    @SerialName("invite_url") val inviteUrl: String? = null,
    /** message_content and members: on, off, or null until read from Discord. */
    val switches: Map<String, Boolean?> = emptyMap(),
    @SerialName("features_off") val featuresOff: List<String> = emptyList(),
    @SerialName("webhook_with_bot") val webhookWithBot: Boolean = false,
    val guilds: List<DiscordGuild> = emptyList(),
)

// ------------------------------------------------------------ Linked accounts
@Serializable
data class LinkedAccount(
    val uuid: String,
    val name: String,
    @SerialName("discord_id") val discordId: String,
    @SerialName("discord_name") val discordName: String,
    /** The member's Level across all their linked accounts, once the agent says. */
    val level: Int? = null,
    val xp: Int? = null,
)

@Serializable
data class LinkRequest(
    val id: Long,
    val name: String,
    @SerialName("discord_name") val discordName: String,
)

@Serializable
data class RecentPlayer(val name: String, val uuid: String)

@Serializable
data class DiscordLinks(
    val links: List<LinkedAccount> = emptyList(),
    /** Bedrock players waiting for approval. */
    val requests: List<LinkRequest> = emptyList(),
    /** Recent players to pick from. */
    val players: List<RecentPlayer> = emptyList(),
    @SerialName("reads_chat") val readsChat: Boolean = true,
)

// ------------------------------------------------------------ whitelist help
@Serializable
data class WhitelistForm(
    val id: Long,
    val name: String,
    val why: String = "",
    @SerialName("discord_name") val discordName: String,
)

@Serializable
data class SeenAddress(
    val id: Long,
    val name: String,
    /** Partly hidden: the agent never sends the whole address. */
    val masked: String,
    /** new, allowed or ignored. */
    val state: String,
    @SerialName("seen_at") val seenAt: Double,
)

@Serializable
data class WhitelistHelp(
    /** Null when server.properties isn't there. */
    @SerialName("online_mode") val onlineMode: Boolean? = null,
    val addon: String? = null,
    val suggested: List<String> = emptyList(),
    @SerialName("ip_addon") val ipAddon: String? = null,
    val forms: List<WhitelistForm> = emptyList(),
    val addresses: List<SeenAddress> = emptyList(),
    /** The whitelist command an answer sent ("Sent" until the console says so). */
    val action: PlayerAction? = null,
)

// ------------------------------------------------------------ quests
@Serializable
data class QuestMember(
    @SerialName("discord_id") val discordId: String,
    val name: String? = null,
    val progress: Int = 0,
    @SerialName("finished_at") val finishedAt: Double? = null,
)

@Serializable
data class Quest(
    val id: Long,
    val title: String,
    val details: String = "",
    val kind: String,
    val goal: String? = null,
    val count: Int = 1,
    val repeat: String = "once",
    @SerialName("ends_at") val endsAt: Double? = null,
    val rewards: List<JsonObject> = emptyList(),
    val joined: Int = 0,
    /** When the stats files were saved; null unless the progress comes from them. */
    @SerialName("saved_at") val savedAt: Double? = null,
    val members: List<QuestMember> = emptyList(),
    /** Why its reward is paused (a Mod used swap), or null. */
    val paused: String? = null,
    /** The quest it starts after (a chain), or null. */
    @SerialName("after_id") val afterId: Long? = null,
    /** Told to a player when it opens for them. */
    val story: String = "",
    /** A player takes only one of the choices that start after the same quest. */
    val choice: Boolean = false,
    /** A server goal: everyone online adds to one total. */
    val shared: Boolean = false,
    /** A server goal's total this period, or null for a quest of its own. */
    val total: Long? = null,
    /** Players who added to it this period. */
    val helpers: Int = 0,
)

/** One step of a quest chain; depth 0 is the first step. */
@Serializable
data class ChainStep(
    val id: Long,
    val title: String,
    val depth: Int = 0,
    val choice: Boolean = false,
)

@Serializable
data class QuestClaim(
    val id: Long,
    val title: String,
    @SerialName("discord_name") val discordName: String,
    val note: String? = null,
    /** Null for none; the picture itself is asked for separately. */
    val screenshot: String? = null,
)

@Serializable
data class QuestIdea(
    val id: Long,
    @SerialName("discord_name") val discordName: String,
    val title: String,
    val details: String = "",
)

/** A ready-made quest from an installed mod or a Roleplay feature that is on. */
@Serializable
data class SuggestedQuest(
    /** "kind|goal"; sent back to dismiss it. */
    val key: String,
    val title: String,
    val details: String = "",
    val kind: String,
    val goal: String = "",
    val count: Int = 1,
    val repeat: String = "once",
    /** The mod or feature it comes from. */
    val from: String = "",
)

/** One part of the player guide book: the words players read, and whether they wait for review. */
@Serializable
data class GuideSection(
    val key: String,
    val title: String,
    val text: String = "",
    /** Command Block's own words for it, which a reset goes back to. */
    val generated: String = "",
    /** The owner or a moderator changed the words. */
    val edited: Boolean = false,
    /** New since the guide was turned on; left out of the book until someone looks at it. */
    val review: Boolean = false,
)

/** The written book players get on first join and with !guide or /quests guide. */
@Serializable
data class PlayerGuide(
    val on: Boolean = false,
    /** Why this server can't give the book, or null when it can. */
    @SerialName("why_not") val whyNot: String? = null,
    val sections: List<GuideSection> = emptyList(),
)

@Serializable
data class RoleName(val id: String, val name: String)

@Serializable
data class QuestGuild(val id: String, val name: String, val roles: List<RoleName> = emptyList())

/** A reward not given yet, or sent without the server confirming it. */
@Serializable
data class WaitingReward(
    val id: Long,
    val title: String = "",
    val kind: String = "",
    /** The reward itself, as JSON text. */
    val value: String = "{}",
    /** waiting, sending, sent or failed. */
    val state: String = "waiting",
    val answer: String? = null,
)

/** Another mod a Roleplay feature can use on a mods server. */
@Serializable
data class FeatureOption(
    val key: String,
    val name: String,
    val sentence: String = "",
    val reason: String? = null,
    /** offered, greyed, unknown or in_use. */
    val state: String = "offered",
)

/** One mod a feature can move to: key null for the feature's own. */
@Serializable
data class SwapTarget(val key: String? = null, val name: String)

/** The Mod used picker: what the feature uses now and what it can move to with players' data. */
@Serializable
data class FeatureSwap(
    val uses: String? = null,
    val to: List<SwapTarget> = emptyList(),
    /** Players whose data moves when they next join. */
    @SerialName("not_moved") val notMoved: List<String> = emptyList(),
)

@Serializable
data class RoleplayFeature(
    val key: String,
    val name: String,
    val sentence: String = "",
    @SerialName("built_in") val builtIn: Boolean = false,
    val mods: List<String> = emptyList(),
    val on: Boolean = false,
    /** off, on or greyed. */
    val state: String = "off",
    /** Why it's greyed, or null. */
    val reason: String? = null,
    /** Why this account can't turn it on or off, or null. */
    val locked: String? = null,
    val options: List<FeatureOption> = emptyList(),
    val swap: FeatureSwap? = null,
)

/** A starter set: ticks its features, each can be unticked afterwards. */
@Serializable
data class StarterSet(val key: String, val name: String, val sentence: String = "", val features: List<String> = emptyList())

@Serializable
data class SkippedFeature(val name: String, val reason: String = "")

/** One plugin or mod on the download card. */
@Serializable
data class CardMod(
    val name: String,
    val sentence: String = "",
    val license: String = "",
    val loaders: String = "",
    val source: String = "",
    val page: String = "",
    @SerialName("players_need") val playersNeed: Boolean = false,
    /** Bedrock players through Geyser can't join with it. */
    @SerialName("java_only") val javaOnly: Boolean = false,
    val size: String = "",
    /** download, or turn_on when it's here already. */
    val state: String = "download",
)

/** What turning a feature or a starter set on downloads first; nothing turns on until Install. */
@Serializable
data class DownloadCard(
    val id: String,
    val feature: String = "",
    val name: String = "",
    /** Why it can't be installed, or null. */
    val problem: String? = null,
    @SerialName("already_here") val alreadyHere: List<String> = emptyList(),
    val mods: List<CardMod> = emptyList(),
    /** The starter set's key, for a whole set's card. */
    val set: String? = null,
    @SerialName("turns_on") val turnsOn: List<String> = emptyList(),
    val skipped: List<SkippedFeature> = emptyList(),
)

@Serializable
data class ShopItem(val item: String, val count: Int = 1, val price: Int = 0)

@Serializable
data class Money(
    val name: String = "Coins",
    @SerialName("daily_cap") val dailyCap: Int = 0,
    val shop: Boolean = false,
    @SerialName("shop_items") val shopItems: List<ShopItem> = emptyList(),
    @SerialName("max_reward") val maxReward: Int = 0,
    @SerialName("max_cap") val maxCap: Int = 0,
    @SerialName("rename_locked") val renameLocked: String? = null,
    @SerialName("shop_reason") val shopReason: String? = null,
)

@Serializable
data class MoneySource(val key: String, val name: String, val sentence: String = "", val reason: String? = null)

/** Where the money is kept: Command Block's own coins or an economy plugin. */
@Serializable
data class Economy(
    val source: String = "coins",
    val sources: List<MoneySource> = emptyList(),
    val left: List<String> = emptyList(),
    val check: List<String> = emptyList(),
)

@Serializable
data class BoardRow(val place: Int, val player: String, val value: Long = 0)

/** One leaderboard; [reason] says why it is empty on this server. */
@Serializable
data class Board(
    val key: String,
    val name: String,
    val title: String = "",
    val reason: String? = null,
    val top: List<BoardRow> = emptyList(),
)

@Serializable
data class SeasonWinner(val board: String = "", val title: String = "", val player: String = "", val value: Long = 0)

@Serializable
data class PastSeason(
    val number: Int,
    @SerialName("started_at") val startedAt: Double = 0.0,
    @SerialName("ended_at") val endedAt: Double? = null,
    val winners: List<SeasonWinner> = emptyList(),
)

/** The leaderboards and the season they count. */
@Serializable
data class Boards(
    val names: Boolean = true,
    /** The board on the players' sidebar, "" for none. */
    val sidebar: String = "",
    /** "manual" or "monthly". */
    val seasons: String = "manual",
    val season: Int = 0,
    @SerialName("started_at") val startedAt: Double = 0.0,
    val boards: List<Board> = emptyList(),
    @SerialName("sidebar_reason") val sidebarReason: String? = null,
    val past: List<PastSeason> = emptyList(),
)

@Serializable
data class CoinsMoved(
    val moved: Int = 0,
    val left: List<String> = emptyList(),
    val check: List<String> = emptyList(),
    val backup: String? = null,
)

@Serializable
data class SwapPlayer(
    val uuid: String = "",
    val player: String,
    val before: String = "",
    val after: String = "",
    /** Why it isn't carried one-to-one, or null. */
    val note: String? = null,
)

/** What a Mod used swap would do, shown before it's confirmed. */
@Serializable
data class SwapPreview(
    val feature: String = "",
    val from: String = "",
    val to: String = "",
    val players: List<SwapPlayer> = emptyList(),
    val notes: List<String> = emptyList(),
    /** Quests whose reward pauses after the swap. */
    val paused: List<String> = emptyList(),
    val backup: String? = null,
)

@Serializable
data class Swapped(
    val to: String = "",
    val moved: Int = 0,
    val again: Int = 0,
    val left: List<String> = emptyList(),
    val backup: String? = null,
)

@Serializable
data class TitleHeld(val title: String, val player: String, @SerialName("given_at") val givenAt: Double = 0.0)

@Serializable
data class Boss(val key: String, val name: String, val trophy: String = "")

@Serializable
data class EntryEvent(val id: Long, val title: String, @SerialName("starts_at") val startsAt: Double = 0.0)

@Serializable
data class Race(val key: String = "", val name: String, val stats: Map<String, Int> = emptyMap())

@Serializable
data class RaceStat(val key: String, val name: String)

@Serializable
data class RacePick(val uuid: String, val player: String, val race: String = "", @SerialName("picked_at") val pickedAt: Double = 0.0)

@Serializable
data class Races(
    val races: List<Race> = emptyList(),
    @SerialName("name_tag_only") val nameTagOnly: Boolean = false,
    /** Why stats can't change here, or null. */
    val note: String? = null,
    /** The Origins mod gives the races, so these aren't used. */
    val origins: Boolean = false,
    /** The biggest percent a stat can move. */
    val most: Int = 0,
    val stats: List<RaceStat> = emptyList(),
    val picks: List<RacePick> = emptyList(),
)

@Serializable
data class CharacterCard(
    val uuid: String = "",
    val player: String,
    val name: String = "",
    @SerialName("class") val role: String = "",
    val story: String = "",
)

@Serializable
data class QuestsPage(
    val quests: List<Quest> = emptyList(),
    /** The quests in a chain, in chain order. */
    val chains: List<ChainStep> = emptyList(),
    val claims: List<QuestClaim> = emptyList(),
    val suggestions: List<QuestIdea> = emptyList(),
    /** The quest kinds this server can check. */
    val kinds: List<String> = emptyList(),
    /** The Discord bot is connected (needed for Discord roles). */
    val bot: Boolean = false,
    val guilds: List<QuestGuild> = emptyList(),
    /** "Let players suggest quests" is on. */
    @SerialName("player_ideas") val playerIdeas: Boolean = false,
    val suggested: List<SuggestedQuest> = emptyList(),
    @SerialName("player_guide") val playerGuide: PlayerGuide = PlayerGuide(),
    val rewards: List<WaitingReward> = emptyList(),
    val features: List<RoleplayFeature> = emptyList(),
    val sets: List<StarterSet> = emptyList(),
    /** After applying a starter set without a card: its features that stay off here. */
    val skipped: List<SkippedFeature>? = null,
    val money: Money = Money(),
    val economy: Economy = Economy(),
    /** After moving where the money is kept. */
    val moved: CoinsMoved? = null,
    /** After asking for a Mod used swap, before it's confirmed. */
    val preview: SwapPreview? = null,
    /** After a Mod used swap. */
    val swapped: Swapped? = null,
    val titles: List<TitleHeld> = emptyList(),
    /** Empty (season 0) from an agent without leaderboards. */
    val boards: Boards = Boards(),
    val bosses: List<Boss> = emptyList(),
    @SerialName("entry_events") val entryEvents: List<EntryEvent> = emptyList(),
    val races: Races = Races(),
    val cards: List<CharacterCard> = emptyList(),
    /** After summoning a boss: what happened. */
    val said: String? = null,
    val jobs: List<String> = emptyList(),
    val skills: List<String> = emptyList(),
    val spells: List<String> = emptyList(),
    /** After turning something on that needs a download first. */
    val card: DownloadCard? = null,
    /** What the "How quests work on this server" box explains: vanilla, plugins, mods or bedrock. */
    val guide: String = "vanilla",
    /** Bedrock players join this Java server through Geyser. */
    val crossplay: Boolean = false,
) {
    /** The features that are on. */
    val on: Set<String> get() = features.filter { it.state == "on" }.map { it.key }.toSet()

    /** Every Discord role's name, by id, from every Discord server set up for this server. */
    val roleNames: Map<String, String> get() = guilds.flatMap { it.roles }.associate { it.id to it.name }
}

@Serializable
data class QuestScreenshot(val type: String, val image: String)

// ------------------------------------------------------------ events and polls
@Serializable
data class EventAnswers(val going: Int = 0, val maybe: Int = 0, val no: Int = 0)

@Serializable
data class Attendance(
    @SerialName("discord_id") val discordId: String,
    @SerialName("discord_name") val discordName: String,
    val minutes: Int = 0,
    val attended: Boolean = false,
    /** measured, suggested or fixed. */
    val how: String = "measured",
    @SerialName("fixed_by") val fixedBy: String? = null,
)

@Serializable
data class GameEvent(
    val id: Long,
    val title: String,
    val details: String = "",
    /** advancement, online or approval. */
    val kind: String,
    val goal: String? = null,
    @SerialName("starts_at") val startsAt: Double,
    @SerialName("ends_at") val endsAt: Double,
    @SerialName("start_server") val startServer: Boolean = false,
    val rewards: List<JsonObject> = emptyList(),
    /** coming, on, counting, approving, ended or cancelled. */
    val state: String,
    val answers: EventAnswers = EventAnswers(),
    val attendance: List<Attendance> = emptyList(),
    /** Attendance can still be fixed (7 days after the end). */
    val fixable: Boolean = false,
)

@Serializable
data class Poll(
    val id: Long,
    val question: String,
    val answers: List<String> = emptyList(),
    val votes: List<Int> = emptyList(),
    val total: Int = 0,
    @SerialName("closes_at") val closesAt: Double,
    val open: Boolean = false,
)

@Serializable
data class EventsPage(
    val events: List<GameEvent> = emptyList(),
    val polls: List<Poll> = emptyList(),
    val kinds: List<String> = emptyList(),
    val bot: Boolean = false,
)

/** The new quest form, as typed. The agent checks every value again. */
data class QuestForm(
    val title: String = "",
    val details: String = "",
    val kind: String = "playtime",
    val goal: String = "",
    val count: Int = 1,
    val repeat: String = "once",
    val roleId: String? = null,
    val item: String = "",
    val itemCount: Int = 1,
    val xpLevels: Int = 0,
    val levelXp: Int = 0,
    /** The last day, like 2026-12-31 (on the PC's clock); empty for none. */
    val lastDay: String = "",
    /** The /quest suggest idea it was made from, answered once made. */
    val suggestionId: Long? = null,
    /** The quest it starts after (a chain); story and choice only go with one. */
    val after: Long? = null,
    val story: String = "",
    val choice: Boolean = false,
    /** A server goal; it can't start after another quest. */
    val shared: Boolean = false,
    // Roleplay rewards: each is sent only while its feature is on.
    val money: Int = 0,
    val rewardTitle: String = "",
    val trophy: String? = null,
    val entryEvent: Long? = null,
    val doubleHour: Boolean = false,
    val job: String? = null,
    val jobXp: Int = 0,
    val jobBoost: Int = 0,
    val jobMinutes: Int = 30,
    val claimBlocks: Int = 0,
    val skill: String? = null,
    val skillXp: Int = 0,
    val spell: String? = null,
)

/** Which Roleplay rewards the new quest form offers here: each only while its feature is on. */
data class RoleplayRewards(
    val money: Boolean = false,
    val title: Boolean = false,
    val trophy: Boolean = false,
    /** Event entry and the double-reward hour. */
    val events: Boolean = false,
    val jobs: Boolean = false,
    /** Jobs Reborn (plugins) has a pay boost; JobsAddon (mods) has none. */
    val boost: Boolean = false,
    /** Only GriefPrevention (plugins) takes bonus claim blocks. */
    val claimBlocks: Boolean = false,
    val skills: Boolean = false,
    val spell: Boolean = false,
)

/** The new Community event form, as typed: times like "2026-10-30 20:00". */
data class EventForm(
    val title: String = "",
    val details: String = "",
    val kind: String = "online",
    val goal: String = "",
    val starts: String = "",
    val ends: String = "",
    val startServer: Boolean = false,
    val roleId: String? = null,
    val item: String = "",
    val itemCount: Int = 1,
    val xpLevels: Int = 0,
    val levelXp: Int = 0,
)

/** The new poll form: 2 to 5 answers, closing at a time like "2026-10-31 20:00". */
data class PollForm(
    val question: String = "",
    val answers: List<String> = List(Community.POLL_ANSWERS) { "" },
    val closes: String = "",
)

/** One line of the Level roles: the Level and the Discord role it gives (null: none picked yet). */
data class LevelRow(val level: Int, val roleId: String?)

/** A channel picker: which kind, for which server ("" shared), and the words beside it. */
data class ChannelRow(val kind: String, val serverId: String, val label: String, val channelId: String?)

/** What the community screens say and send, the same as the desktop app. */
object Community {
    /** Seconds a start request waits for an answer (agent/startrequests.py LIFE). */
    const val START_REQUEST_LIFE = 900.0
    const val START_REQUEST = "start_request"
    /** Discord's own page for making a bot: the only web page the Discord screens open. */
    const val DEVELOPER_PORTAL = "https://discord.com/developers/applications"

    val KINDS = listOf("stat", "advancement", "playtime", "joins", "items", "approval")
    val EVENT_KINDS = listOf("online", "advancement", "approval")
    const val POLL_ANSWERS = 5
    // The channels, as the desktop app lists them (desktop/discord.py).
    val SHARED_CHANNELS = listOf("alerts", "quests", "levels", "events")
    /** Each server's own; alerts may be its own too, console only when picked. */
    val SERVER_CHANNELS = listOf("status", "chat", "alerts", "console")
    val REMINDERS = listOf("ping", "private")
    private val DAY_RE = Regex("""^\d{4}-\d{2}-\d{2}$""")
    private val WHEN = java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
    val REPEATS = listOf("once", "daily", "weekly", "monthly", "yearly")
    private val NEEDS_GOAL = setOf("stat", "advancement", "items", "bounty", "boss", "job", "skill", "npc")
    private val NO_COUNT = setOf("advancement", "approval", "town", "npc")
    /** The event states attendance is shown in. */
    val ATTENDANCE_STATES = setOf("counting", "approving", "ended")

    /** Start / Say no on an alert: a start request young enough to be
     * open still, for someone who may start that server. */
    fun answersStartRequest(alert: AppAlert, now: Double, mayStart: Boolean): Boolean =
        mayStart && alert.event == START_REQUEST && alert.serverId != null && now - alert.ts < START_REQUEST_LIFE

    fun answered(strings: Strings, answer: String): String =
        strings.t(if (answer == "started") "mobile.start_request.started" else "mobile.start_request.said_no")

    /** "minecraft:diamond_ore" as "diamond ore". */
    fun short(name: String): String = name.removePrefix("minecraft:").replace('_', ' ')

    fun taskWords(strings: Strings, quest: Quest): String {
        var goal = quest.goal.orEmpty()
        if (quest.kind == "stat") {
            val section = goal.substringBefore(' ')
            val name = goal.substringAfter(' ', "")
            goal = "${short(section)}: ${short(name)}"
        }
        return strings.t("quests.task.${quest.kind}", "count" to quest.count, "goal" to short(goal))
    }

    /** A reward in words; [money] is the owner's name for the coins. */
    fun rewardWords(strings: Strings, reward: JsonObject, roles: Map<String, String>, money: String = "Coins"): String {
        fun value(key: String) = (reward[key] as? JsonPrimitive)?.contentOrNull.orEmpty()
        return strings.t(
            "quests.reward.${value("kind")}",
            "role" to (roles[value("role_id")] ?: strings.t("value.unknown")),
            "item" to short(value("item")),
            "count" to value("count"),
            "levels" to value("levels"),
            "amount" to value("amount"),
            "title" to value("title"),
            "job" to value("job"),
            "skill" to value("skill"),
            "percent" to value("percent"),
            "minutes" to value("minutes"),
            "money" to money,
        )
    }

    /** A reward not given yet: its quest, the reward, its state and what the server answered. */
    fun waitingLine(strings: Strings, reward: WaitingReward, roles: Map<String, String>, money: String = "Coins"): String {
        val value = runCatching { AgentJson.parseToJsonElement(reward.value) as? JsonObject }.getOrNull() ?: JsonObject(emptyMap())
        var line = "${reward.title}: ${rewardWords(strings, value, roles, money)}  ·  ${strings.t("quests.reward_state.${reward.state}")}"
        reward.answer?.takeIf { it.isNotBlank() }?.let { line += "  ·  $it" }
        return line
    }

    /** The quest's line under its title: what to do, how often, until when, its rewards. */
    fun questLine(strings: Strings, quest: Quest, roles: Map<String, String>, money: String = "Coins"): String {
        val parts = mutableListOf(taskWords(strings, quest))
        if (quest.shared) parts.add(0, strings.t("quests.server_goal"))
        if (quest.repeat != "once") parts += strings.t("quests.repeat.${quest.repeat}")
        quest.endsAt?.let { parts += strings.t("quests.until", "time" to Display.dateTime(strings, it - 60)) }
        quest.afterId?.let { parts += strings.t("quests.starts_after_n", "id" to it) }
        if (quest.afterId != null && quest.choice) parts += strings.t("quests.one_path")
        val given = quest.rewards.map { rewardWords(strings, it, roles, money) }
        parts += strings.t("quests.rewards", "rewards" to (given.joinToString(", ").ifEmpty { strings.t("quests.no_reward") }))
        return parts.joinToString(" · ")
    }

    /** A server goal's shared total, or null for a quest of its own. */
    fun goalLine(strings: Strings, quest: Quest): String? =
        if (!quest.shared) null
        else strings.t("quests.together", "total" to (quest.total ?: 0), "count" to quest.count, "n" to quest.helpers)

    /** One leaderboard: its top places, why it is empty, or that nobody is on it yet. */
    fun boardLine(strings: Strings, board: Board): String {
        val top = board.top.joinToString(", ") {
            strings.t("quests.boards.place", "place" to it.place, "player" to it.player, "value" to it.value)
        }
        return "${board.name}: ${board.reason ?: top.ifEmpty { strings.t("quests.boards.empty") }}"
    }

    /** An ended season and who got its titles. */
    fun pastLine(strings: Strings, season: PastSeason): String = strings.t(
        "quests.boards.past",
        "number" to season.number,
        "winners" to season.winners.joinToString(", ") { "${it.player} (${it.title})" }.ifEmpty { strings.t("quests.boards.no_winners") },
    )

    /** One step of a chain, set in by how deep it is. */
    fun chainLine(strings: Strings, step: ChainStep): String {
        var line = "    ".repeat(step.depth) + (if (step.depth > 0) "↳ " else "") + "${step.id}. ${step.title}"
        if (step.choice) line += " · " + strings.t("quests.one_path")
        return line
    }

    /** Who joined and who finished; Technical also says how far each is. */
    fun membersLine(strings: Strings, quest: Quest): String {
        val done = quest.members.filter { it.finishedAt != null }.map { it.name ?: it.discordId }
        var line = strings.t("quests.joined", "n" to quest.joined)
        if (done.isNotEmpty()) line += " · " + strings.t("quests.done_by", "names" to done.joinToString(", "))
        if (strings.technical) {
            val going = quest.members.filter { it.finishedAt == null }.map { "${it.name ?: it.discordId} ${it.progress}/${quest.count}" }
            if (going.isNotEmpty()) line += " · " + going.joinToString(", ")
        }
        quest.savedAt?.let { line += " · " + strings.t("quests.saved", "time" to Display.dateTime(strings, it)) }
        return line
    }

    fun needsGoal(kind: String): Boolean = kind in NEEDS_GOAL

    fun needsCount(kind: String): Boolean = kind !in NO_COUNT

    /** The hint under the kind; a server that can't check every kind says why.
     * [names] are the jobs or skills a job or skill quest can name here. */
    fun goalHint(strings: Strings, kind: String, kinds: List<String>, names: List<String> = emptyList()): String {
        var hint = strings.t("quests.goal_hint.$kind")
        if ((kind == "job" || kind == "skill") && names.isNotEmpty()) {
            hint += " " + strings.t("quests.goal_hint.${kind}_names", "names" to names.joinToString(", "))
        }
        if (kinds.isNotEmpty() && "stat" !in kinds) hint += " " + strings.t("quests.limited_kinds")
        return hint
    }

    fun roleplayRewards(page: QuestsPage): RoleplayRewards {
        val on = page.on
        val jobs = "jobs" in on && page.jobs.isNotEmpty()
        return RoleplayRewards(
            money = "money" in on,
            title = "titles" in on,
            trophy = "boss_events" in on,
            events = "events" in on,
            jobs = jobs,
            boost = jobs && page.guide == "plugins",
            claimBlocks = "land_claims" in on && page.guide == "plugins",
            skills = "skills" in on && page.skills.isNotEmpty(),
            spell = "magic" in on && page.spells.isNotEmpty(),
        )
    }

    /** The Roleplay rewards picked, only those [can] offers, in their limits (the agent checks again). */
    private fun roleplayPicked(form: QuestForm, can: RoleplayRewards, maxMoney: Int) = buildList<JsonElement> {
        if (can.money && form.money > 0) add(buildJsonObject { put("kind", "money"); put("amount", form.money.coerceAtMost(maxMoney)) })
        form.rewardTitle.trim().takeIf { can.title && it.isNotEmpty() }?.let { add(buildJsonObject { put("kind", "title"); put("title", it.take(24)) }) }
        form.trophy?.takeIf { can.trophy }?.let { add(buildJsonObject { put("kind", "trophy"); put("boss", it) }) }
        form.entryEvent?.takeIf { can.events }?.let { add(buildJsonObject { put("kind", "event_entry"); put("event_id", it) }) }
        if (can.events && form.doubleHour) add(buildJsonObject { put("kind", "double_hour") })
        val job = form.job
        if (can.jobs && job != null && form.jobXp > 0) {
            add(buildJsonObject { put("kind", "job_xp"); put("job", job); put("amount", form.jobXp.coerceAtMost(100_000)) })
        }
        if (can.boost && job != null && form.jobBoost > 0) {
            add(buildJsonObject {
                put("kind", "job_pay_boost"); put("job", job)
                put("percent", form.jobBoost.coerceIn(10, 100)); put("minutes", form.jobMinutes.coerceIn(5, 120))
            })
        }
        if (can.claimBlocks && form.claimBlocks > 0) add(buildJsonObject { put("kind", "claim_blocks"); put("amount", form.claimBlocks.coerceAtMost(10_000)) })
        val skill = form.skill
        if (can.skills && skill != null && form.skillXp > 0) {
            add(buildJsonObject { put("kind", "skill_xp"); put("skill", skill); put("amount", form.skillXp.coerceAtMost(10_000)) })
        }
        form.spell?.takeIf { can.spell }?.let { add(buildJsonObject { put("kind", "spell"); put("item", it) }) }
    }

    /** The rewards picked, each in its template's limits (the agent checks again). */
    private fun rewards(roleId: String?, item: String, itemCount: Int, xpLevels: Int, levelXp: Int) = JsonArray(
        buildList<JsonElement> {
            roleId?.let { add(buildJsonObject { put("kind", "role"); put("role_id", it) }) }
            item.trim().takeIf { it.isNotEmpty() }?.let { add(buildJsonObject { put("kind", "item"); put("item", it); put("count", itemCount.coerceIn(1, 64)) }) }
            if (xpLevels > 0) add(buildJsonObject { put("kind", "xp"); put("levels", xpLevels.coerceIn(1, 30)) })
            if (levelXp > 0) add(buildJsonObject { put("kind", "level_xp"); put("amount", levelXp.coerceIn(1, 500)) })
        },
    )

    /** A last day as typed: empty (none) or like 2026-12-31. */
    fun lastDayOk(text: String): Boolean = text.isBlank() || DAY_RE.matches(text.trim())

    /** POST /quests: only the fields the kind uses, and only the rewards picked
     * ([page] says which Roleplay rewards can be given here). */
    fun questBody(form: QuestForm, page: QuestsPage = QuestsPage()): JsonObject = buildJsonObject {
        put("title", form.title.trim())
        put("details", form.details.trim())
        put("kind", form.kind)
        put("goal", if (needsGoal(form.kind)) form.goal.trim() else "")
        put("count", if (needsCount(form.kind)) form.count.coerceIn(1, 100_000) else 1)
        put("repeat", form.repeat)
        put("ends", form.lastDay.trim().takeIf { it.isNotEmpty() }?.let(::JsonPrimitive) ?: JsonNull)
        put("rewards", JsonArray(rewards(form.roleId, form.item, form.itemCount, form.xpLevels, form.levelXp) + roleplayPicked(form, roleplayRewards(page), page.money.maxReward)))
        put("suggestion_id", form.suggestionId?.let(::JsonPrimitive) ?: JsonNull)
        put("after", form.after?.let(::JsonPrimitive) ?: JsonNull)
        put("story", if (form.after != null) form.story.trim() else "")
        put("choice", form.after != null && form.choice)
        put("shared", form.after == null && form.shared)
    }

    /** The download card's words: each mod with its facts, then what Install turns on. */
    fun cardWords(strings: Strings, card: DownloadCard): String = buildList {
        add(strings.t("quests.card.body", "name" to card.name))
        for (mod in card.mods) {
            add("")
            add(mod.name)
            if (mod.sentence.isNotBlank()) add(mod.sentence)
            add(
                if (mod.state == "turn_on") strings.t("quests.card.turn_on")
                else strings.t("quests.card.facts", "size" to mod.size, "license" to mod.license, "source" to mod.source, "loaders" to mod.loaders),
            )
            if (mod.page.isNotBlank()) add(mod.page)
            if (mod.playersNeed) add(strings.t("quests.card.players_need"))
            if (mod.javaOnly) add(strings.t("quests.card.java_only"))
        }
        if (card.turnsOn.isNotEmpty()) add("\n" + strings.t("quests.sets.turns_on", "names" to card.turnsOn.joinToString(", ")))
        for (s in card.skipped) add(strings.t("quests.sets.skipped", "name" to s.name, "reason" to s.reason))
        if (card.alreadyHere.isNotEmpty()) add(strings.t("quests.card.already_here", "names" to card.alreadyHere.joinToString(", ")))
    }.joinToString("\n")

    /** What the Mod used swap does to each player, then what pauses; the new mod's download card follows when it isn't here. */
    fun swapWords(strings: Strings, preview: SwapPreview, card: DownloadCard?): String = buildList {
        add(strings.t("quests.swap.preview_body", "backup" to (preview.backup ?: "")))
        for (p in preview.players) {
            add(strings.t("quests.swap.player", "player" to p.player, "before" to p.before, "after" to p.after) + (p.note?.let { " ($it)" } ?: ""))
        }
        addAll(preview.notes)
        if (preview.paused.isNotEmpty()) add(strings.t("quests.swap.paused", "titles" to preview.paused.joinToString(", ")))
        if (card != null) add("\n" + cardWords(strings, card))
    }.joinToString("\n")

    /** PUT /quests/races: a new row left empty is left out, and only the stats that move are sent. */
    fun racesBody(races: List<Race>, nameTagOnly: Boolean): JsonObject = buildJsonObject {
        put("races", JsonArray(races.filter { it.key.isNotEmpty() || it.name.isNotBlank() }.take(12).map { race ->
            buildJsonObject {
                race.key.takeIf { it.isNotEmpty() }?.let { put("key", it) }
                put("name", race.name.trim())
                put("stats", JsonObject(race.stats.filterValues { it != 0 }.mapValues { JsonPrimitive(it.value) }))
            }
        }))
        put("name_tag_only", nameTagOnly)
    }

    /** "2026-10-30 20:00" on this phone's clock as seconds, or null when it can't be read. */
    fun parseWhen(text: String, zone: java.time.ZoneId): Double? = try {
        java.time.LocalDateTime.parse(text.trim(), WHEN).atZone(zone).toEpochSecond().toDouble()
    } catch (e: java.time.format.DateTimeParseException) {
        null
    }

    /** A time as the forms show it. */
    fun showWhen(seconds: Double, zone: java.time.ZoneId): String =
        java.time.Instant.ofEpochSecond(seconds.toLong()).atZone(zone).format(WHEN)

    /** A new form's times: an event tomorrow at this hour for 2 hours; a poll open for a day. */
    fun eventForm(now: Double, zone: java.time.ZoneId) = EventForm(starts = showWhen(now + 86_400, zone), ends = showWhen(now + 93_600, zone))

    fun pollForm(now: Double, zone: java.time.ZoneId) = PollForm(closes = showWhen(now + 86_400, zone))

    /** POST /quests/events, or null while a time can't be read. */
    fun eventBody(form: EventForm, zone: java.time.ZoneId): JsonObject? {
        val starts = parseWhen(form.starts, zone) ?: return null
        val ends = parseWhen(form.ends, zone) ?: return null
        return buildJsonObject {
            put("title", form.title.trim())
            put("details", form.details.trim())
            put("kind", form.kind)
            put("goal", if (form.kind == "advancement") form.goal.trim() else "")
            put("starts_at", starts)
            put("ends_at", ends)
            put("start_server", form.startServer)
            put("rewards", rewards(form.roleId, form.item, form.itemCount, form.xpLevels, form.levelXp))
        }
    }

    /** POST /quests/polls, or null while the closing time can't be read. Empty answers are left out. */
    fun pollBody(form: PollForm, zone: java.time.ZoneId): JsonObject? {
        val closes = parseWhen(form.closes, zone) ?: return null
        return buildJsonObject {
            put("question", form.question.trim())
            put("answers", JsonArray(form.answers.map { it.trim() }.filter { it.isNotEmpty() }.map(::JsonPrimitive)))
            put("closes_at", closes)
        }
    }

    fun eventGoalHint(strings: Strings, kind: String, kinds: List<String>): String {
        var hint = strings.t("game_events.kind_hint.$kind")
        if ("advancement" !in kinds.ifEmpty { listOf("advancement") }) hint += " " + strings.t("game_events.limited_kinds")
        return hint
    }

    /** Which channel does what: the shared ones, then each of its servers' own. */
    fun channelRows(strings: Strings, guild: DiscordGuild, servers: List<Pair<String, String>>): List<ChannelRow> {
        val current = guild.report?.tied.orEmpty().associate { (it.kind to it.serverId) to it.channelId }
        val shared = SHARED_CHANNELS.map { ChannelRow(it, "", strings.t("discord.kind.$it"), current[it to ""]) }
        val own = servers.filter { it.first in guild.servers }.flatMap { (id, name) ->
            SERVER_CHANNELS.map { ChannelRow(it, id, "${strings.t("discord.kind.$it")}: $name", current[it to id]) }
        }
        return shared + own
    }

    /** What "no channel" says for a row: a server's own alerts fall back to the shared ones. */
    fun noChannel(row: ChannelRow): String = if (row.serverId.isNotEmpty() && row.kind == "alerts") "discord.same_alerts" else "discord.no_channel"

    /** PUT /discord/guilds/{id}/channels. */
    fun channelBody(row: ChannelRow, channelId: String?): JsonObject = buildJsonObject {
        put("kind", row.kind)
        put("server_id", row.serverId)
        put("channel_id", channelId)
    }

    /** The roles a Level may give: not @everyone (its id is the Discord server's). */
    fun levelRoleChoices(guild: DiscordGuild): List<RoleName> = guild.report?.roles.orEmpty().filter { it.id != guild.id }

    /** PUT /discord/guilds/{id}/levels. The Level roles go only when changed:
     * once changed, setup leaves them alone (like the desktop app). */
    fun levelsBody(guild: DiscordGuild, announce: Boolean, day: Int?, rows: List<LevelRow>): JsonObject {
        val wanted = rows.mapNotNull { r -> r.roleId?.let { r.level.coerceIn(1, 1000) to it } }.sortedWith(compareBy({ it.first }, { it.second }))
        val saved = guild.levels.roles.map { it.level to it.roleId }.sortedWith(compareBy({ it.first }, { it.second }))
        return buildJsonObject {
            put("announce", announce)
            put("leaderboard_day", day)
            if (wanted != saved) {
                put("roles", JsonArray(wanted.map { (at, id) -> buildJsonObject { put("level", at); put("role_id", id) } }))
            }
        }
    }

    /** Set up this Discord server for these Minecraft servers: the ticked ones, or with
     * none yet the one there is when there's only one (the desktop app's default). */
    fun setupServers(guild: DiscordGuild, servers: List<String>): List<String> =
        guild.servers.filter { it in servers }.ifEmpty { if (servers.size == 1) servers else emptyList() }

    fun eventLine(strings: Strings, event: GameEvent, roles: Map<String, String>): String {
        val parts = mutableListOf(
            strings.t("game_events.time", "start" to Display.dateTime(strings, event.startsAt), "end" to Display.dateTime(strings, event.endsAt)),
            strings.t("game_events.counts.${event.kind}", "goal" to short(event.goal.orEmpty())),
        )
        val given = listOf(strings.t("game_events.attend_xp")) + event.rewards.map { rewardWords(strings, it, roles) }
        parts += strings.t("quests.rewards", "rewards" to given.joinToString(", "))
        if (event.startServer) parts += strings.t("game_events.starts_server")
        return parts.joinToString(" · ")
    }

    fun answersLine(strings: Strings, event: GameEvent): String =
        strings.t("game_events.answers", "going" to event.answers.going, "maybe" to event.answers.maybe, "no" to event.answers.no) +
            " · " + strings.t("game_events.state.${event.state}")

    fun personLine(strings: Strings, person: Attendance): String {
        var words = strings.t("game_events.person", "name" to person.discordName, "minutes" to person.minutes)
        if (strings.technical) words += " · " + strings.t("game_events.how.${person.how}", "by" to (person.fixedBy ?: ""))
        return words
    }

    fun canCallOff(event: GameEvent): Boolean = event.state == "coming" || event.state == "on"

    fun pollCounts(poll: Poll): String =
        poll.answers.zip(poll.votes).joinToString(" · ") { (answer, n) -> "$answer: $n" }

    fun pollState(strings: Strings, poll: Poll): String =
        if (poll.open) strings.t("game_events.poll_open", "n" to poll.total, "time" to Display.dateTime(strings, poll.closesAt))
        else strings.t("game_events.poll_closed", "n" to poll.total)

    /** The bot's state line. */
    fun botState(strings: Strings, status: DiscordStatus): String =
        strings.t("discord.state.${status.state}", "name" to (status.name ?: ""))

    /** What a Discord server's check found, one line each; empty when all is well. */
    fun problems(strings: Strings, guild: DiscordGuild): List<String>? = guild.report?.problems?.map { p ->
        val values = p.mapValues { (_, v) -> (v as? JsonPrimitive)?.contentOrNull.orEmpty() }
        val kind = strings.t("discord.kind.${values["kind"] ?: "alerts"}")
        val pairs = (values + mapOf("guild" to guild.name, "kind" to kind)).map { it.key to it.value }
        strings.t("discord.problem.${values["id"].orEmpty()}", *pairs.toTypedArray())
    }

    /** What an offline-mode server uses for its whitelist, or null to say nothing. */
    fun whitelistNote(strings: Strings, help: WhitelistHelp): String? = when {
        help.onlineMode != false || help.suggested.isEmpty() -> null
        help.addon != null -> strings.t("whitelist.addon_used", "addon" to help.addon)
        else -> strings.t("whitelist.no_addon", "addons" to help.suggested.joinToString(", "))
    }

    fun addressLine(strings: Strings, address: SeenAddress): String = strings.t(
        "whitelist.address_${address.state}",
        "name" to address.name,
        "masked" to address.masked,
        "time" to Display.dateTime(strings, address.seenAt),
    )

    fun linkLine(strings: Strings, link: LinkedAccount): String {
        var words = strings.t("discord.links.row", "name" to link.name, "member" to link.discordName)
        if (link.level != null) words += " · " + strings.t("discord.links.level", "level" to link.level, "xp" to (link.xp ?: 0))
        if (strings.technical) words += " (${link.uuid})"
        return words
    }

    /** The recent player a Bedrock link request most likely means: the same name, else the first. */
    fun likelyPlayer(request: LinkRequest, players: List<RecentPlayer>): RecentPlayer? =
        players.firstOrNull { it.name == request.name } ?: players.firstOrNull()
}
