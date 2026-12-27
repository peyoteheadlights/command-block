import Foundation

// The Discord bot's community features on the phone (Phase 11): start
// requests, the bot's state, Linked accounts, whitelist requests, quests,
// events and polls. Mirrors mobile/android/core's Community.kt, and says
// the same things as the desktop app's discord.py, players.py, quests.py
// and events.py.

public struct StartRequestAnswered: Decodable, Equatable, Sendable {
    /// "started" or "no".
    public var answer: String
}

public struct AlertsRead: Decodable, Equatable, Sendable {
    public var readUpTo: Int64

    enum CodingKeys: String, CodingKey { case readUpTo = "read_up_to" }
}

// MARK: - The bot (owner)

/// A channel the bot uses: its kind, the Minecraft server ("" when shared) and the channel.
public struct TiedChannel: Decodable, Equatable, Sendable {
    public var kind: String
    public var serverId: String
    public var channelId: String

    enum CodingKeys: String, CodingKey {
        case kind
        case serverId = "server_id"
        case channelId = "channel_id"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = try c.decode(String.self, forKey: .kind)
        serverId = c.value(.serverId, "")
        channelId = try c.decode(String.self, forKey: .channelId)
    }
}

public struct LevelRole: Decodable, Equatable, Sendable {
    public var level: Int
    public var roleId: String
    public var name: String?

    enum CodingKeys: String, CodingKey {
        case level, name
        case roleId = "role_id"
    }
}

public struct DiscordLevels: Decodable, Equatable, Sendable {
    public var announce = true
    /// 0 (Monday) to 6, or nil for no weekly leaderboard.
    public var leaderboardDay: Int? = nil
    public var roles: [LevelRole] = []

    enum CodingKeys: String, CodingKey {
        case announce, roles
        case leaderboardDay = "leaderboard_day"
    }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        announce = c.value(.announce, true)
        leaderboardDay = c.maybe(.leaderboardDay)
        roles = c.each(.roles)
    }
}

public struct DiscordGuild: Decodable, Equatable, Sendable, Identifiable {
    public var id: String
    public var name: String
    public var servers: [String]
    public var options: [String: JSONValue]
    public var levels: DiscordLevels
    /// What the check found, one entry per problem; nil until checked.
    public var problems: [[String: JSONValue]]?
    /// Its Discord roles (highest first) and text channels, as read by the check.
    public var roles: [RoleName]
    public var channels: [RoleName]
    public var tied: [TiedChannel]

    enum CodingKeys: String, CodingKey { case id, name, servers, options, levels, report }
    enum ReportKeys: String, CodingKey { case problems, roles, channels, tied }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.value(.name, id)
        servers = c.value(.servers, [])
        options = c.value(.options, [:])
        levels = c.value(.levels, DiscordLevels())
        let report = try? c.nestedContainer(keyedBy: ReportKeys.self, forKey: .report)
        problems = report?.maybe(.problems)
        roles = report?.each(.roles) ?? []
        channels = report?.each(.channels) ?? []
        tied = report?.each(.tied) ?? []
    }

    public var removeOnLeave: Bool { options["remove_on_leave"] == .bool(true) }

    /// How Community event reminders are sent: "ping" in #events or "private" messages.
    public var reminders: String { options["reminders"]?.text ?? "ping" }
}

public struct DiscordSetupDone: Decodable, Equatable, Sendable {
    public var made: [String]
    public var status: DiscordStatus

    enum CodingKeys: String, CodingKey { case made, status }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        made = c.value(.made, [])
        status = try c.decode(DiscordStatus.self, forKey: .status)
    }
}

public struct DiscordStatus: Decodable, Equatable, Sendable {
    public var tokenSet: Bool
    /// off, connecting, connected, token_rejected, intents_refused, refused or stopped.
    public var state: String
    public var detail: String
    public var connectedAt: Double?
    public var name: String?
    public var inviteUrl: String?
    /// message_content and members: on, off, or nil until read from Discord.
    public var switches: [String: Bool?]
    public var featuresOff: [String]
    public var webhookWithBot: Bool
    public var guilds: [DiscordGuild]

    enum CodingKeys: String, CodingKey {
        case state, detail, name, switches, guilds
        case tokenSet = "token_set"
        case connectedAt = "connected_at"
        case inviteUrl = "invite_url"
        case featuresOff = "features_off"
        case webhookWithBot = "webhook_with_bot"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tokenSet = c.value(.tokenSet, false)
        state = c.value(.state, "off")
        detail = c.value(.detail, "")
        connectedAt = c.maybe(.connectedAt)
        name = c.maybe(.name)
        inviteUrl = c.maybe(.inviteUrl)
        switches = c.value(.switches, [:])
        featuresOff = c.value(.featuresOff, [])
        webhookWithBot = c.value(.webhookWithBot, false)
        guilds = c.each(.guilds)
    }
}

// MARK: - Linked accounts

public struct LinkedAccount: Decodable, Equatable, Sendable, Identifiable {
    public var uuid: String
    public var name: String
    public var discordId: String
    public var discordName: String
    /// The member's Level across all their linked accounts, once the agent says.
    public var level: Int?
    public var xp: Int?

    public var id: String { uuid }

    enum CodingKeys: String, CodingKey {
        case uuid, name, level, xp
        case discordId = "discord_id"
        case discordName = "discord_name"
    }
}

public struct LinkRequest: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var name: String
    public var discordName: String

    enum CodingKeys: String, CodingKey {
        case id, name
        case discordName = "discord_name"
    }

    public init(id: Int64, name: String, discordName: String) {
        self.id = id
        self.name = name
        self.discordName = discordName
    }
}

public struct RecentPlayer: Decodable, Equatable, Sendable, Hashable {
    public var name: String
    public var uuid: String

    public init(name: String, uuid: String) {
        self.name = name
        self.uuid = uuid
    }
}

public struct DiscordLinks: Decodable, Equatable, Sendable {
    public var links: [LinkedAccount]
    /// Bedrock players waiting for approval.
    public var requests: [LinkRequest]
    /// Recent players to pick from.
    public var players: [RecentPlayer]

    enum CodingKeys: String, CodingKey { case links, requests, players }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        links = c.each(.links)
        requests = c.each(.requests)
        players = c.each(.players)
    }
}

// MARK: - Whitelist help

public struct WhitelistForm: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var name: String
    public var why: String
    public var discordName: String

    enum CodingKeys: String, CodingKey {
        case id, name, why
        case discordName = "discord_name"
    }
}

public struct SeenAddress: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var name: String
    /// Partly hidden: the agent never sends the whole address.
    public var masked: String
    /// new, allowed or ignored.
    public var state: String
    public var seenAt: Double

    enum CodingKeys: String, CodingKey {
        case id, name, masked, state
        case seenAt = "seen_at"
    }
}

public struct WhitelistHelp: Decodable, Equatable, Sendable {
    /// nil when server.properties isn't there.
    public var onlineMode: Bool?
    public var addon: String?
    public var suggested: [String]
    public var ipAddon: String?
    public var forms: [WhitelistForm]
    public var addresses: [SeenAddress]
    /// The whitelist command an answer sent ("Sent" until the console says so).
    public var action: PlayerAction?

    enum CodingKeys: String, CodingKey {
        case addon, suggested, forms, addresses, action
        case onlineMode = "online_mode"
        case ipAddon = "ip_addon"
    }

    public init(onlineMode: Bool? = nil, addon: String? = nil, suggested: [String] = []) {
        self.onlineMode = onlineMode
        self.addon = addon
        self.suggested = suggested
        ipAddon = nil
        forms = []
        addresses = []
        action = nil
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        onlineMode = c.maybe(.onlineMode)
        addon = c.maybe(.addon)
        suggested = c.value(.suggested, [])
        ipAddon = c.maybe(.ipAddon)
        forms = c.each(.forms)
        addresses = c.each(.addresses)
        action = c.maybe(.action)
    }
}

// MARK: - Quests

public struct QuestMember: Decodable, Equatable, Sendable {
    public var discordId: String
    public var name: String?
    public var progress: Int
    public var finishedAt: Double?

    enum CodingKeys: String, CodingKey {
        case name, progress
        case discordId = "discord_id"
        case finishedAt = "finished_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        discordId = try c.decode(String.self, forKey: .discordId)
        name = c.maybe(.name)
        progress = c.value(.progress, 0)
        finishedAt = c.maybe(.finishedAt)
    }
}

public struct Quest: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var title: String
    public var details: String
    public var kind: String
    public var goal: String
    public var count: Int
    public var repeatEvery: String
    public var endsAt: Double?
    public var rewards: [[String: JSONValue]]
    public var joined: Int
    /// When the stats files were saved; nil unless the progress comes from them.
    public var savedAt: Double?
    public var members: [QuestMember]
    /// Why its reward is paused (a Mod used swap), or nil.
    public var paused: String?
    /// The quest it starts after (a chain), or nil.
    public var afterId: Int64?
    /// Told to a player when it opens for them.
    public var story: String
    /// A player takes only one of the choices that start after the same quest.
    public var choice: Bool
    /// A server goal: everyone online adds to one total.
    public var shared: Bool
    /// A server goal's total this period, or nil for a quest of its own.
    public var total: Int?
    /// Players who added to it this period.
    public var helpers: Int

    enum CodingKeys: String, CodingKey {
        case id, title, details, kind, goal, count, rewards, joined, members, paused, story, choice, shared, total, helpers
        case repeatEvery = "repeat"
        case endsAt = "ends_at"
        case savedAt = "saved_at"
        case afterId = "after_id"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        title = c.value(.title, "")
        details = c.value(.details, "")
        kind = c.value(.kind, "")
        goal = c.value(.goal, "")
        count = c.value(.count, 1)
        repeatEvery = c.value(.repeatEvery, "once")
        endsAt = c.maybe(.endsAt)
        rewards = c.value(.rewards, [])
        joined = c.value(.joined, 0)
        savedAt = c.maybe(.savedAt)
        members = c.each(.members)
        paused = c.maybe(.paused)
        afterId = c.maybe(.afterId)
        story = c.value(.story, "")
        choice = c.value(.choice, false)
        shared = c.value(.shared, false)
        total = c.maybe(.total)
        helpers = c.value(.helpers, 0)
    }
}

/// One step of a quest chain; depth 0 is the first step.
public struct ChainStep: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var title: String
    public var depth: Int
    public var choice: Bool

    enum CodingKeys: String, CodingKey { case id, title, depth, choice }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        title = c.value(.title, "")
        depth = c.value(.depth, 0)
        choice = c.value(.choice, false)
    }
}

public struct QuestClaim: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var title: String
    public var discordName: String
    public var note: String?
    /// nil for none; the picture itself is asked for separately.
    public var screenshot: String?

    enum CodingKeys: String, CodingKey {
        case id, title, note, screenshot
        case discordName = "discord_name"
    }
}

public struct QuestIdea: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var discordName: String
    public var title: String
    public var details: String

    enum CodingKeys: String, CodingKey {
        case id, title, details
        case discordName = "discord_name"
    }
}

/// A ready-made quest from an installed mod or a Roleplay feature that is on.
public struct SuggestedQuest: Decodable, Equatable, Sendable, Identifiable {
    /// "kind|goal"; sent back to dismiss it.
    public var key: String
    public var title: String
    public var details: String
    public var kind: String
    public var goal: String
    public var count: Int
    public var repeatEvery: String
    /// The mod or feature it comes from.
    public var from: String
    public var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, title, details, kind, goal, count, from
        case repeatEvery = "repeat"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        title = try c.decode(String.self, forKey: .title)
        kind = try c.decode(String.self, forKey: .kind)
        details = c.value(.details, "")
        goal = c.value(.goal, "")
        count = c.value(.count, 1)
        repeatEvery = c.value(.repeatEvery, "once")
        from = c.value(.from, "")
    }
}

/// One part of the player guide book: the words players read, and whether they wait for review.
public struct GuideSection: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var title: String
    public var text: String
    /// Command Block's own words for it, which a reset goes back to.
    public var generated: String
    /// The owner or a moderator changed the words.
    public var edited: Bool
    /// New since the guide was turned on; left out of the book until someone looks at it.
    public var review: Bool
    public var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, title, text, generated, edited, review
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        title = try c.decode(String.self, forKey: .title)
        text = c.value(.text, "")
        generated = c.value(.generated, "")
        edited = c.value(.edited, false)
        review = c.value(.review, false)
    }
}

/// The written book players get on first join and with !guide or /quests guide.
public struct PlayerGuide: Decodable, Equatable, Sendable {
    public var on: Bool
    /// Why this server can't give the book, or nil when it can.
    public var whyNot: String?
    public var sections: [GuideSection]

    enum CodingKeys: String, CodingKey {
        case on, sections
        case whyNot = "why_not"
    }

    public init() {
        on = false
        whyNot = nil
        sections = []
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        on = c.value(.on, false)
        whyNot = try c.decodeIfPresent(String.self, forKey: .whyNot)
        sections = c.each(.sections)
    }
}

public struct RoleName: Decodable, Equatable, Sendable {
    public var id: String
    public var name: String
}

public struct QuestGuild: Decodable, Equatable, Sendable {
    public var id: String
    public var name: String
    public var roles: [RoleName]

    enum CodingKeys: String, CodingKey { case id, name, roles }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.value(.name, id)
        roles = c.each(.roles)
    }
}

// MARK: - Roleplay features

/// A reward not given yet, or sent without the server confirming it.
public struct WaitingReward: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var title: String
    public var kind: String
    /// The reward itself, as JSON text.
    public var value: String
    /// waiting, sending, sent or failed.
    public var state: String
    public var answer: String?

    enum CodingKeys: String, CodingKey { case id, title, kind, value, state, answer }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        title = c.value(.title, "")
        kind = c.value(.kind, "")
        value = c.value(.value, "{}")
        state = c.value(.state, "waiting")
        answer = c.maybe(.answer)
    }
}

/// Another mod a Roleplay feature can use on a mods server.
public struct FeatureOption: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var sentence: String
    public var reason: String?
    /// offered, greyed, unknown or in_use.
    public var state: String
    public var id: String { key }

    enum CodingKeys: String, CodingKey { case key, name, sentence, reason, state }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        sentence = c.value(.sentence, "")
        reason = c.maybe(.reason)
        state = c.value(.state, "offered")
    }
}

/// One mod a feature can move to: key nil for the feature's own.
public struct SwapTarget: Decodable, Equatable, Sendable {
    public var key: String?
    public var name: String
}

/// The Mod used picker: what the feature uses now and what it can move to with players' data.
public struct FeatureSwap: Decodable, Equatable, Sendable {
    public var uses: String?
    public var to: [SwapTarget]
    /// Players whose data moves when they next join.
    public var notMoved: [String]

    enum CodingKeys: String, CodingKey {
        case uses, to
        case notMoved = "not_moved"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        uses = c.maybe(.uses)
        to = c.each(.to)
        notMoved = c.value(.notMoved, [])
    }
}

public struct RoleplayFeature: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var sentence: String
    public var builtIn: Bool
    public var mods: [String]
    public var on: Bool
    /// off, on or greyed.
    public var state: String
    /// Why it's greyed, or nil.
    public var reason: String?
    /// Why this account can't turn it on or off, or nil.
    public var locked: String?
    public var options: [FeatureOption]
    public var swap: FeatureSwap?
    public var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, name, sentence, mods, on, state, reason, locked, options, swap
        case builtIn = "built_in"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        sentence = c.value(.sentence, "")
        builtIn = c.value(.builtIn, false)
        mods = c.value(.mods, [])
        on = c.value(.on, false)
        state = c.value(.state, "off")
        reason = c.maybe(.reason)
        locked = c.maybe(.locked)
        options = c.each(.options)
        swap = c.maybe(.swap)
    }
}

/// A starter set: ticks its features, each can be unticked afterwards.
public struct StarterSet: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var sentence: String
    public var features: [String]
    public var id: String { key }

    enum CodingKeys: String, CodingKey { case key, name, sentence, features }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        sentence = c.value(.sentence, "")
        features = c.value(.features, [])
    }
}

public struct SkippedFeature: Decodable, Equatable, Sendable {
    public var name: String
    public var reason: String

    enum CodingKeys: String, CodingKey { case name, reason }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        reason = c.value(.reason, "")
    }
}

/// One plugin or mod on the download card.
public struct CardMod: Decodable, Equatable, Sendable {
    public var name: String
    public var sentence: String
    public var license: String
    public var loaders: String
    public var source: String
    public var page: String
    public var playersNeed: Bool
    /// Bedrock players through Geyser can't join with it.
    public var javaOnly: Bool
    public var size: String
    /// download, or turn_on when it's here already.
    public var state: String

    enum CodingKeys: String, CodingKey {
        case name, sentence, license, loaders, source, page, size, state
        case playersNeed = "players_need"
        case javaOnly = "java_only"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        sentence = c.value(.sentence, "")
        license = c.value(.license, "")
        loaders = c.value(.loaders, "")
        source = c.value(.source, "")
        page = c.value(.page, "")
        playersNeed = c.value(.playersNeed, false)
        javaOnly = c.value(.javaOnly, false)
        size = c.value(.size, "")
        state = c.value(.state, "download")
    }
}

/// What turning a feature or a starter set on downloads first; nothing turns on until Install.
public struct DownloadCard: Decodable, Equatable, Sendable, Identifiable {
    public var id: String
    public var feature: String
    public var name: String
    /// Why it can't be installed, or nil.
    public var problem: String?
    public var alreadyHere: [String]
    public var mods: [CardMod]
    /// The starter set's key, for a whole set's card.
    public var set: String?
    public var turnsOn: [String]
    public var skipped: [SkippedFeature]

    enum CodingKeys: String, CodingKey {
        case id, feature, name, problem, mods, set, skipped
        case alreadyHere = "already_here"
        case turnsOn = "turns_on"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        feature = c.value(.feature, "")
        name = c.value(.name, "")
        problem = c.maybe(.problem)
        alreadyHere = c.value(.alreadyHere, [])
        mods = c.each(.mods)
        set = c.maybe(.set)
        turnsOn = c.value(.turnsOn, [])
        skipped = c.each(.skipped)
    }
}

public struct ShopItem: Decodable, Equatable, Sendable {
    public var item: String
    public var count: Int
    public var price: Int

    enum CodingKeys: String, CodingKey { case item, count, price }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        item = try c.decode(String.self, forKey: .item)
        count = c.value(.count, 1)
        price = c.value(.price, 0)
    }
}

public struct Money: Decodable, Equatable, Sendable {
    public var name = "Coins"
    public var dailyCap = 0
    public var shop = false
    public var shopItems: [ShopItem] = []
    public var maxReward = 0
    public var maxCap = 0
    public var renameLocked: String? = nil
    public var shopReason: String? = nil

    enum CodingKeys: String, CodingKey {
        case name, shop
        case dailyCap = "daily_cap"
        case shopItems = "shop_items"
        case maxReward = "max_reward"
        case maxCap = "max_cap"
        case renameLocked = "rename_locked"
        case shopReason = "shop_reason"
    }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.value(.name, "Coins")
        dailyCap = c.value(.dailyCap, 0)
        shop = c.value(.shop, false)
        shopItems = c.each(.shopItems)
        maxReward = c.value(.maxReward, 0)
        maxCap = c.value(.maxCap, 0)
        renameLocked = c.maybe(.renameLocked)
        shopReason = c.maybe(.shopReason)
    }
}

public struct MoneySource: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var sentence: String
    public var reason: String?
    public var id: String { key }

    enum CodingKeys: String, CodingKey { case key, name, sentence, reason }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        sentence = c.value(.sentence, "")
        reason = c.maybe(.reason)
    }
}

/// Where the money is kept: Command Block's own coins or an economy plugin.
public struct Economy: Decodable, Equatable, Sendable {
    public var source = "coins"
    public var sources: [MoneySource] = []
    public var left: [String] = []
    public var check: [String] = []

    enum CodingKeys: String, CodingKey { case source, sources, left, check }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = c.value(.source, "coins")
        sources = c.each(.sources)
        left = c.value(.left, [])
        check = c.value(.check, [])
    }
}

public struct BoardRow: Decodable, Equatable, Sendable {
    public var place: Int
    public var player: String
    public var value: Int

    enum CodingKeys: String, CodingKey { case place, player, value }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        place = try c.decode(Int.self, forKey: .place)
        player = try c.decode(String.self, forKey: .player)
        value = c.value(.value, 0)
    }
}

/// One leaderboard; `reason` says why it is empty on this server.
public struct Board: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var title: String
    public var reason: String?
    public var top: [BoardRow]
    public var id: String { key }

    enum CodingKeys: String, CodingKey { case key, name, title, reason, top }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        title = c.value(.title, "")
        reason = c.maybe(.reason)
        top = c.each(.top)
    }
}

public struct SeasonWinner: Decodable, Equatable, Sendable {
    public var board: String
    public var title: String
    public var player: String
    public var value: Int

    enum CodingKeys: String, CodingKey { case board, title, player, value }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        board = c.value(.board, "")
        title = c.value(.title, "")
        player = c.value(.player, "")
        value = c.value(.value, 0)
    }
}

public struct PastSeason: Decodable, Equatable, Sendable, Identifiable {
    public var number: Int
    public var startedAt: Double = 0
    public var endedAt: Double? = nil
    public var winners: [SeasonWinner] = []
    public var id: Int { number }

    enum CodingKeys: String, CodingKey {
        case number, winners
        case startedAt = "started_at"
        case endedAt = "ended_at"
    }

    public init(number: Int) { self.number = number }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        number = try c.decode(Int.self, forKey: .number)
        startedAt = c.value(.startedAt, 0)
        endedAt = c.maybe(.endedAt)
        winners = c.each(.winners)
    }
}

/// The leaderboards and the season they count.
public struct Boards: Decodable, Equatable, Sendable {
    public var names = true
    /// The board on the players' sidebar, "" for none.
    public var sidebar = ""
    /// "manual" or "monthly".
    public var seasons = "manual"
    /// 0 from an agent without leaderboards.
    public var season = 0
    public var startedAt: Double = 0
    public var boards: [Board] = []
    public var sidebarReason: String? = nil
    public var past: [PastSeason] = []

    enum CodingKeys: String, CodingKey {
        case names, sidebar, seasons, season, boards, past
        case startedAt = "started_at"
        case sidebarReason = "sidebar_reason"
    }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        names = c.value(.names, true)
        sidebar = c.value(.sidebar, "")
        seasons = c.value(.seasons, "manual")
        season = c.value(.season, 0)
        startedAt = c.value(.startedAt, 0)
        boards = c.each(.boards)
        sidebarReason = c.maybe(.sidebarReason)
        past = c.each(.past)
    }
}

public struct CoinsMoved: Decodable, Equatable, Sendable {
    public var moved: Int
    public var left: [String]
    public var check: [String]
    public var backup: String?

    enum CodingKeys: String, CodingKey { case moved, left, check, backup }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        moved = c.value(.moved, 0)
        left = c.value(.left, [])
        check = c.value(.check, [])
        backup = c.maybe(.backup)
    }
}

public struct SwapPlayer: Decodable, Equatable, Sendable {
    public var uuid: String
    public var player: String
    public var before: String
    public var after: String
    /// Why it isn't carried one-to-one, or nil.
    public var note: String?

    enum CodingKeys: String, CodingKey { case uuid, player, before, after, note }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        uuid = c.value(.uuid, "")
        player = try c.decode(String.self, forKey: .player)
        before = c.value(.before, "")
        after = c.value(.after, "")
        note = c.maybe(.note)
    }
}

/// What a Mod used swap would do, shown before it's confirmed.
public struct SwapPreview: Decodable, Equatable, Sendable {
    public var feature: String
    public var from: String
    public var to: String
    public var players: [SwapPlayer]
    public var notes: [String]
    /// Quests whose reward pauses after the swap.
    public var paused: [String]
    public var backup: String?

    enum CodingKeys: String, CodingKey { case feature, from, to, players, notes, paused, backup }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        feature = c.value(.feature, "")
        from = c.value(.from, "")
        to = c.value(.to, "")
        players = c.each(.players)
        notes = c.value(.notes, [])
        paused = c.value(.paused, [])
        backup = c.maybe(.backup)
    }
}

public struct Swapped: Decodable, Equatable, Sendable {
    public var to: String
    public var moved: Int
    public var again: Int
    public var left: [String]
    public var backup: String?

    enum CodingKeys: String, CodingKey { case to, moved, again, left, backup }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        to = c.value(.to, "")
        moved = c.value(.moved, 0)
        again = c.value(.again, 0)
        left = c.value(.left, [])
        backup = c.maybe(.backup)
    }
}

public struct TitleHeld: Decodable, Equatable, Sendable {
    public var title: String
    public var player: String
    public var givenAt: Double

    enum CodingKeys: String, CodingKey {
        case title, player
        case givenAt = "given_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = try c.decode(String.self, forKey: .title)
        player = try c.decode(String.self, forKey: .player)
        givenAt = c.value(.givenAt, 0)
    }
}

public struct Boss: Decodable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var trophy: String
    public var id: String { key }

    enum CodingKeys: String, CodingKey { case key, name, trophy }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        trophy = c.value(.trophy, "")
    }
}

public struct EntryEvent: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var title: String
    public var startsAt: Double

    enum CodingKeys: String, CodingKey {
        case id, title
        case startsAt = "starts_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        title = try c.decode(String.self, forKey: .title)
        startsAt = c.value(.startsAt, 0)
    }
}

/// A race: its key is "" for a new row; each stat moves by a percent (0 is left out).
public struct Race: Decodable, Equatable, Sendable {
    public var key = ""
    public var name = ""
    public var stats: [String: Int] = [:]

    enum CodingKeys: String, CodingKey { case key, name, stats }

    public init(key: String = "", name: String = "", stats: [String: Int] = [:]) {
        self.key = key
        self.name = name
        self.stats = stats
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = c.value(.key, "")
        name = try c.decode(String.self, forKey: .name)
        stats = c.value(.stats, [:])
    }
}

public struct RaceStat: Decodable, Equatable, Sendable {
    public var key: String
    public var name: String
}

public struct RacePick: Decodable, Equatable, Sendable, Identifiable {
    public var uuid: String
    public var player: String
    public var race: String
    public var pickedAt: Double
    public var id: String { uuid }

    enum CodingKeys: String, CodingKey {
        case uuid, player, race
        case pickedAt = "picked_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        uuid = try c.decode(String.self, forKey: .uuid)
        player = try c.decode(String.self, forKey: .player)
        race = c.value(.race, "")
        pickedAt = c.value(.pickedAt, 0)
    }
}

public struct Races: Decodable, Equatable, Sendable {
    public var races: [Race] = []
    public var nameTagOnly = false
    /// Why stats can't change here, or nil.
    public var note: String? = nil
    /// The Origins mod gives the races, so these aren't used.
    public var origins = false
    /// The biggest percent a stat can move.
    public var most = 0
    public var stats: [RaceStat] = []
    public var picks: [RacePick] = []

    enum CodingKeys: String, CodingKey {
        case races, note, origins, most, stats, picks
        case nameTagOnly = "name_tag_only"
    }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        races = c.each(.races)
        nameTagOnly = c.value(.nameTagOnly, false)
        note = c.maybe(.note)
        origins = c.value(.origins, false)
        most = c.value(.most, 0)
        stats = c.each(.stats)
        picks = c.each(.picks)
    }
}

public struct CharacterCard: Decodable, Equatable, Sendable {
    public var uuid: String
    public var player: String
    public var name: String
    /// The card's "class".
    public var role: String
    public var story: String

    enum CodingKeys: String, CodingKey {
        case uuid, player, name, story
        case role = "class"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        uuid = c.value(.uuid, "")
        player = try c.decode(String.self, forKey: .player)
        name = c.value(.name, "")
        role = c.value(.role, "")
        story = c.value(.story, "")
    }
}

/// Which Roleplay rewards the new quest form offers here: each only while its feature is on.
public struct RoleplayRewards: Equatable, Sendable {
    public var money = false
    public var title = false
    public var trophy = false
    /// Event entry and the double-reward hour.
    public var events = false
    public var jobs = false
    /// Jobs Reborn (plugins) has a pay boost; JobsAddon (mods) has none.
    public var boost = false
    /// Only GriefPrevention (plugins) takes bonus claim blocks.
    public var claimBlocks = false
    public var skills = false
    public var spell = false

    public init() {}
}

public struct QuestsPage: Decodable, Equatable, Sendable {
    public var quests: [Quest]
    /// The quests in a chain, in chain order.
    public var chains: [ChainStep]
    public var claims: [QuestClaim]
    public var suggestions: [QuestIdea]
    /// The quest kinds this server can check.
    public var kinds: [String]
    /// The Discord bot is connected (needed for Discord roles).
    public var bot: Bool
    public var guilds: [QuestGuild]
    /// "Let players suggest quests" is on.
    public var playerIdeas: Bool
    public var suggested: [SuggestedQuest]
    public var playerGuide: PlayerGuide
    public var rewards: [WaitingReward]
    public var features: [RoleplayFeature]
    public var sets: [StarterSet]
    /// After applying a starter set without a card: its features that stay off here.
    public var skipped: [SkippedFeature]?
    public var money: Money
    public var economy: Economy
    /// After moving where the money is kept.
    public var moved: CoinsMoved?
    /// After asking for a Mod used swap, before it's confirmed.
    public var preview: SwapPreview?
    /// After a Mod used swap.
    public var swapped: Swapped?
    public var titles: [TitleHeld]
    public var boards: Boards
    public var bosses: [Boss]
    public var entryEvents: [EntryEvent]
    public var races: Races
    public var cards: [CharacterCard]
    /// After summoning a boss: what happened.
    public var said: String?
    public var jobs: [String]
    public var skills: [String]
    public var spells: [String]
    /// After turning something on that needs a download first.
    public var card: DownloadCard?
    /// What the "How quests work on this server" box explains: vanilla, plugins, mods or bedrock.
    public var guide: String
    /// Bedrock players join this Java server through Geyser.
    public var crossplay: Bool

    enum CodingKeys: String, CodingKey {
        case quests, chains, claims, suggestions, kinds, bot, guilds, suggested
        case rewards, features, sets, skipped, money, economy, moved, preview, swapped, titles, boards, bosses
        case races, cards, said, jobs, skills, spells, card, guide, crossplay
        case playerIdeas = "player_ideas"
        case playerGuide = "player_guide"
        case entryEvents = "entry_events"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        quests = c.each(.quests)
        chains = c.each(.chains)
        claims = c.each(.claims)
        suggestions = c.each(.suggestions)
        kinds = c.value(.kinds, [])
        bot = c.value(.bot, false)
        guilds = c.each(.guilds)
        playerIdeas = c.value(.playerIdeas, false)
        suggested = c.each(.suggested)
        playerGuide = try c.decodeIfPresent(PlayerGuide.self, forKey: .playerGuide) ?? PlayerGuide()
        rewards = c.each(.rewards)
        features = c.each(.features)
        sets = c.each(.sets)
        skipped = c.maybe(.skipped)
        money = c.value(.money, Money())
        economy = c.value(.economy, Economy())
        moved = c.maybe(.moved)
        preview = c.maybe(.preview)
        swapped = c.maybe(.swapped)
        titles = c.each(.titles)
        boards = c.value(.boards, Boards())
        bosses = c.each(.bosses)
        entryEvents = c.each(.entryEvents)
        races = c.value(.races, Races())
        cards = c.each(.cards)
        said = c.maybe(.said)
        jobs = c.value(.jobs, [])
        skills = c.value(.skills, [])
        spells = c.value(.spells, [])
        card = c.maybe(.card)
        guide = c.value(.guide, "vanilla")
        crossplay = c.value(.crossplay, false)
    }

    /// The features that are on.
    public var on: Set<String> { Set(features.filter { $0.state == "on" }.map(\.key)) }

    /// Every Discord role's name, by id, from every Discord server set up for this server.
    public var roleNames: [String: String] {
        var names: [String: String] = [:]
        for role in guilds.flatMap(\.roles) { names[role.id] = role.name }
        return names
    }
}

public struct QuestScreenshot: Decodable, Equatable, Sendable {
    public var type: String
    public var image: String
}

// MARK: - Events and polls

public struct EventAnswers: Decodable, Equatable, Sendable {
    public var going: Int
    public var maybe: Int
    public var no: Int

    enum CodingKeys: String, CodingKey { case going, maybe, no }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        going = c.value(.going, 0)
        maybe = c.value(.maybe, 0)
        no = c.value(.no, 0)
    }
}

public struct Attendance: Decodable, Equatable, Sendable, Identifiable {
    public var discordId: String
    public var discordName: String
    public var minutes: Int
    public var attended: Bool
    /// measured, suggested or fixed.
    public var how: String
    public var fixedBy: String?

    public var id: String { discordId }

    enum CodingKeys: String, CodingKey {
        case minutes, attended, how
        case discordId = "discord_id"
        case discordName = "discord_name"
        case fixedBy = "fixed_by"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        discordId = try c.decode(String.self, forKey: .discordId)
        discordName = c.value(.discordName, discordId)
        minutes = c.value(.minutes, 0)
        attended = c.value(.attended, false)
        how = c.value(.how, "measured")
        fixedBy = c.maybe(.fixedBy)
    }
}

public struct GameEvent: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var title: String
    public var details: String
    /// advancement, online or approval.
    public var kind: String
    public var goal: String
    public var startsAt: Double
    public var endsAt: Double
    public var startServer: Bool
    public var rewards: [[String: JSONValue]]
    /// coming, on, counting, approving, ended or cancelled.
    public var state: String
    public var answers: EventAnswers?
    public var attendance: [Attendance]
    /// Attendance can still be fixed (7 days after the end).
    public var fixable: Bool

    enum CodingKeys: String, CodingKey {
        case id, title, details, kind, goal, rewards, state, answers, attendance, fixable
        case startsAt = "starts_at"
        case endsAt = "ends_at"
        case startServer = "start_server"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        title = c.value(.title, "")
        details = c.value(.details, "")
        kind = c.value(.kind, "online")
        goal = c.value(.goal, "")
        startsAt = try c.decode(Double.self, forKey: .startsAt)
        endsAt = try c.decode(Double.self, forKey: .endsAt)
        startServer = c.value(.startServer, false)
        rewards = c.value(.rewards, [])
        state = c.value(.state, "coming")
        answers = c.maybe(.answers)
        attendance = c.each(.attendance)
        fixable = c.value(.fixable, false)
    }
}

public struct Poll: Decodable, Equatable, Sendable, Identifiable {
    public var id: Int64
    public var question: String
    public var answers: [String]
    public var votes: [Int]
    public var total: Int
    public var closesAt: Double
    public var open: Bool

    enum CodingKeys: String, CodingKey {
        case id, question, answers, votes, total, open
        case closesAt = "closes_at"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        question = c.value(.question, "")
        answers = c.value(.answers, [])
        votes = c.value(.votes, [])
        total = c.value(.total, 0)
        closesAt = c.value(.closesAt, 0)
        open = c.value(.open, false)
    }
}

public struct EventsPage: Decodable, Equatable, Sendable {
    public var events: [GameEvent]
    public var polls: [Poll]
    public var kinds: [String]
    public var bot: Bool

    enum CodingKeys: String, CodingKey { case events, polls, kinds, bot }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        events = c.each(.events)
        polls = c.each(.polls)
        kinds = c.value(.kinds, [])
        bot = c.value(.bot, false)
    }
}

/// The new quest form, as typed. The agent checks every value again.
public struct QuestForm: Equatable, Sendable {
    public var title = ""
    public var details = ""
    public var kind = "playtime"
    public var goal = ""
    public var count = 1
    public var repeatEvery = "once"
    public var roleId: String? = nil
    public var item = ""
    public var itemCount = 1
    public var xpLevels = 0
    public var levelXp = 0
    /// The last day, like 2026-12-31 (on the PC's clock); empty for none.
    public var lastDay = ""
    /// The /quest suggest idea it was made from, answered once made.
    public var suggestionId: Int64? = nil
    /// The quest it starts after (a chain); story and choice only go with one.
    public var after: Int64? = nil
    public var story = ""
    public var choice = false
    /// A server goal; it can't start after another quest.
    public var shared = false
    // Roleplay rewards: each is sent only while its feature is on.
    public var money = 0
    public var rewardTitle = ""
    public var trophy: String? = nil
    public var entryEvent: Int64? = nil
    public var doubleHour = false
    public var job: String? = nil
    public var jobXp = 0
    public var jobBoost = 0
    public var jobMinutes = 30
    public var claimBlocks = 0
    public var skill: String? = nil
    public var skillXp = 0
    public var spell: String? = nil

    public init() {}
}

/// The new Community event form, as typed: times like "2026-10-30 20:00".
public struct EventForm: Equatable, Sendable {
    public var title = ""
    public var details = ""
    public var kind = "online"
    public var goal = ""
    public var starts = ""
    public var ends = ""
    public var startServer = false
    public var roleId: String? = nil
    public var item = ""
    public var itemCount = 1
    public var xpLevels = 0
    public var levelXp = 0

    public init() {}
}

/// The new poll form: 2 to 5 answers, closing at a time like "2026-10-31 20:00".
public struct PollForm: Equatable, Sendable {
    public var question = ""
    public var answers = Array(repeating: "", count: Community.POLL_ANSWERS)
    public var closes = ""

    public init() {}
}

/// One line of the Level roles: the Level and the Discord role it gives (nil: none picked yet).
public struct LevelRow: Equatable, Sendable {
    public var level: Int
    public var roleId: String?

    public init(level: Int, roleId: String?) {
        self.level = level
        self.roleId = roleId
    }
}

/// A channel picker: which kind, for which server ("" shared), and the words beside it.
public struct ChannelRow: Equatable, Sendable, Identifiable {
    public var kind: String
    public var serverId: String
    public var label: String
    public var channelId: String?

    public var id: String { kind + "/" + serverId }
}

/// What the community screens say and send, the same as the desktop app.
public enum Community {
    /// Seconds a start request waits for an answer (agent/startrequests.py LIFE).
    public static let START_REQUEST_LIFE = 900.0
    public static let START_REQUEST = "start_request"
    /// The category of a start request's lock-screen alert, with Start and Say no.
    public static let START_REQUEST_CATEGORY = "start-request"
    /// Discord's own page for making a bot: the only web page the Discord screens open.
    public static let DEVELOPER_PORTAL = "https://discord.com/developers/applications"
    public static let EVENT_KINDS = ["online", "advancement", "approval"]
    public static let POLL_ANSWERS = 5
    // The channels, as the desktop app lists them (desktop/discord.py).
    public static let SHARED_CHANNELS = ["alerts", "quests", "levels", "events"]
    /// Each server's own; alerts may be its own too, console only when picked.
    public static let SERVER_CHANNELS = ["status", "chat", "alerts", "console"]
    public static let REMINDERS = ["ping", "private"]

    public static let KINDS = ["stat", "advancement", "playtime", "joins", "items", "approval"]
    public static let REPEATS = ["once", "daily", "weekly", "monthly", "yearly"]
    static let NEEDS_GOAL: Set<String> = ["stat", "advancement", "items", "bounty", "boss", "job", "skill", "npc"]
    static let NO_COUNT: Set<String> = ["advancement", "approval", "town", "npc"]
    /// The event states attendance is shown in.
    public static let ATTENDANCE_STATES: Set<String> = ["counting", "approving", "ended"]

    /// Start / Say no on an alert: a start request young enough to be
    /// open still, for someone who may start that server.
    public static func answersStartRequest(_ alert: AppAlert, now: Double, mayStart: Bool) -> Bool {
        mayStart && alert.event == START_REQUEST && alert.serverId != nil && now - alert.ts < START_REQUEST_LIFE
    }

    public static func answered(_ strings: Strings, _ answer: String) -> String {
        strings.t(answer == "started" ? "mobile.start_request.started" : "mobile.start_request.said_no")
    }

    /// "minecraft:diamond_ore" as "diamond ore".
    public static func short(_ name: String) -> String {
        (name.hasPrefix("minecraft:") ? String(name.dropFirst("minecraft:".count)) : name).replacingOccurrences(of: "_", with: " ")
    }

    public static func taskWords(_ strings: Strings, _ quest: Quest) -> String {
        var goal = quest.goal
        if quest.kind == "stat" {
            let parts = goal.split(separator: " ", maxSplits: 1).map(String.init)
            goal = "\(short(parts.first ?? "")): \(short(parts.count > 1 ? parts[1] : ""))"
        }
        return strings.t("quests.task.\(quest.kind)", ["count": quest.count, "goal": short(goal)])
    }

    /// A reward in words; `money` is the owner's name for the coins.
    public static func rewardWords(_ strings: Strings, _ reward: [String: JSONValue], roles: [String: String], money: String = "Coins") -> String {
        func value(_ key: String) -> String { reward[key]?.text ?? "" }
        return strings.t("quests.reward.\(value("kind"))", [
            "role": roles[value("role_id")] ?? strings.t("value.unknown"),
            "item": short(value("item")),
            "count": value("count"),
            "levels": value("levels"),
            "amount": value("amount"),
            "title": value("title"),
            "job": value("job"),
            "skill": value("skill"),
            "percent": value("percent"),
            "minutes": value("minutes"),
            "money": money,
        ])
    }

    /// A reward not given yet: its quest, the reward, its state and what the server answered.
    public static func waitingLine(_ strings: Strings, _ reward: WaitingReward, roles: [String: String], money: String = "Coins") -> String {
        let value = (try? JSONDecoder().decode([String: JSONValue].self, from: Data(reward.value.utf8))) ?? [:]
        var line = "\(reward.title): \(rewardWords(strings, value, roles: roles, money: money))  ·  \(strings.t("quests.reward_state.\(reward.state)"))"
        if let answer = reward.answer, !answer.trimmingCharacters(in: .whitespaces).isEmpty { line += "  ·  " + answer }
        return line
    }

    /// The quest's line under its title: what to do, how often, until when, its rewards.
    public static func questLine(_ strings: Strings, _ quest: Quest, roles: [String: String], money: String = "Coins") -> String {
        var parts = [taskWords(strings, quest)]
        if quest.shared { parts.insert(strings.t("quests.server_goal"), at: 0) }
        if quest.repeatEvery != "once" { parts.append(strings.t("quests.repeat.\(quest.repeatEvery)")) }
        if let ends = quest.endsAt { parts.append(strings.t("quests.until", ["time": Display.dateTime(strings, ends - 60)])) }
        if let after = quest.afterId {
            parts.append(strings.t("quests.starts_after_n", ["id": after]))
            if quest.choice { parts.append(strings.t("quests.one_path")) }
        }
        let given = quest.rewards.map { rewardWords(strings, $0, roles: roles, money: money) }
        parts.append(strings.t("quests.rewards", ["rewards": given.isEmpty ? strings.t("quests.no_reward") : given.joined(separator: ", ")]))
        return parts.joined(separator: " · ")
    }

    /// A server goal's shared total, or nil for a quest of its own.
    public static func goalLine(_ strings: Strings, _ quest: Quest) -> String? {
        guard quest.shared else { return nil }
        return strings.t("quests.together", ["total": quest.total ?? 0, "count": quest.count, "n": quest.helpers])
    }

    /// One leaderboard: its top places, why it is empty, or that nobody is on it yet.
    public static func boardLine(_ strings: Strings, _ board: Board) -> String {
        let top = board.top.map {
            strings.t("quests.boards.place", ["place": $0.place, "player": $0.player, "value": $0.value])
        }.joined(separator: ", ")
        return "\(board.name): \(board.reason ?? (top.isEmpty ? strings.t("quests.boards.empty") : top))"
    }

    /// An ended season and who got its titles.
    public static func pastLine(_ strings: Strings, _ season: PastSeason) -> String {
        let winners = season.winners.map { "\($0.player) (\($0.title))" }.joined(separator: ", ")
        return strings.t("quests.boards.past", ["number": season.number, "winners": winners.isEmpty ? strings.t("quests.boards.no_winners") : winners])
    }

    /// One step of a chain, set in by how deep it is.
    public static func chainLine(_ strings: Strings, _ step: ChainStep) -> String {
        var line = String(repeating: "    ", count: step.depth) + (step.depth > 0 ? "↳ " : "") + "\(step.id). \(step.title)"
        if step.choice { line += " · " + strings.t("quests.one_path") }
        return line
    }

    /// Who joined and who finished; Technical also says how far the rest are.
    public static func membersLine(_ strings: Strings, _ quest: Quest) -> String {
        let done = quest.members.filter { $0.finishedAt != nil }.map { $0.name ?? $0.discordId }
        var line = strings.t("quests.joined", ["n": quest.joined])
        if !done.isEmpty { line += " · " + strings.t("quests.done_by", ["names": done.joined(separator: ", ")]) }
        if strings.technical {
            let going = quest.members.filter { $0.finishedAt == nil }.map { "\($0.name ?? $0.discordId) \($0.progress)/\(quest.count)" }
            if !going.isEmpty { line += " · " + going.joined(separator: ", ") }
        }
        if let saved = quest.savedAt { line += " · " + strings.t("quests.saved", ["time": Display.dateTime(strings, saved)]) }
        return line
    }

    public static func needsGoal(_ kind: String) -> Bool { NEEDS_GOAL.contains(kind) }

    public static func needsCount(_ kind: String) -> Bool { !NO_COUNT.contains(kind) }

    /// The hint under the kind; a server that can't check every kind says why.
    /// `names` are the jobs or skills a job or skill quest can name here.
    public static func goalHint(_ strings: Strings, kind: String, kinds: [String], names: [String] = []) -> String {
        var hint = strings.t("quests.goal_hint.\(kind)")
        if (kind == "job" || kind == "skill") && !names.isEmpty {
            hint += " " + strings.t("quests.goal_hint.\(kind)_names", ["names": names.joined(separator: ", ")])
        }
        if !kinds.isEmpty && !kinds.contains("stat") { hint += " " + strings.t("quests.limited_kinds") }
        return hint
    }

    public static func roleplayRewards(_ page: QuestsPage) -> RoleplayRewards {
        let on = page.on
        var can = RoleplayRewards()
        can.money = on.contains("money")
        can.title = on.contains("titles")
        can.trophy = on.contains("boss_events")
        can.events = on.contains("events")
        can.jobs = on.contains("jobs") && !page.jobs.isEmpty
        can.boost = can.jobs && page.guide == "plugins"
        can.claimBlocks = on.contains("land_claims") && page.guide == "plugins"
        can.skills = on.contains("skills") && !page.skills.isEmpty
        can.spell = on.contains("magic") && !page.spells.isEmpty
        return can
    }

    /// The Roleplay rewards picked, only those `can` offers, in their limits (the agent checks again).
    static func roleplayPicked(_ form: QuestForm, _ can: RoleplayRewards, maxMoney: Int) -> [JSONValue] {
        func reward(_ kind: String, _ fields: [String: JSONValue] = [:]) -> JSONValue {
            .object(fields.merging(["kind": .string(kind)]) { $1 })
        }
        func n(_ value: Int) -> JSONValue { .number(Double(value)) }
        var picked: [JSONValue] = []
        if can.money && form.money > 0 { picked.append(reward("money", ["amount": n(Swift.min(form.money, maxMoney))])) }
        let title = form.rewardTitle.trimmingCharacters(in: .whitespaces)
        if can.title && !title.isEmpty { picked.append(reward("title", ["title": .string(String(title.prefix(24)))])) }
        if can.trophy, let boss = form.trophy { picked.append(reward("trophy", ["boss": .string(boss)])) }
        if can.events, let event = form.entryEvent { picked.append(reward("event_entry", ["event_id": .number(Double(event))])) }
        if can.events && form.doubleHour { picked.append(reward("double_hour")) }
        if can.jobs, let job = form.job, form.jobXp > 0 {
            picked.append(reward("job_xp", ["job": .string(job), "amount": n(Swift.min(form.jobXp, 100_000))]))
        }
        if can.boost, let job = form.job, form.jobBoost > 0 {
            picked.append(reward("job_pay_boost", [
                "job": .string(job), "percent": n(clamp(form.jobBoost, 10, 100)), "minutes": n(clamp(form.jobMinutes, 5, 120)),
            ]))
        }
        if can.claimBlocks && form.claimBlocks > 0 { picked.append(reward("claim_blocks", ["amount": n(Swift.min(form.claimBlocks, 10_000))])) }
        if can.skills, let skill = form.skill, form.skillXp > 0 {
            picked.append(reward("skill_xp", ["skill": .string(skill), "amount": n(Swift.min(form.skillXp, 10_000))]))
        }
        if can.spell, let spell = form.spell { picked.append(reward("spell", ["item": .string(spell)])) }
        return picked
    }

    /// The rewards picked, each in its template's limits (the agent checks again).
    static func rewards(roleId: String?, item: String, itemCount: Int, xpLevels: Int, levelXp: Int) -> JSONValue {
        var rewards: [JSONValue] = []
        if let role = roleId {
            rewards.append(.object(["kind": .string("role"), "role_id": .string(role)]))
        }
        let item = item.trimmingCharacters(in: .whitespaces)
        if !item.isEmpty {
            rewards.append(.object(["kind": .string("item"), "item": .string(item), "count": .number(Double(clamp(itemCount, 1, 64)))]))
        }
        if xpLevels > 0 {
            rewards.append(.object(["kind": .string("xp"), "levels": .number(Double(clamp(xpLevels, 1, 30)))]))
        }
        if levelXp > 0 {
            rewards.append(.object(["kind": .string("level_xp"), "amount": .number(Double(clamp(levelXp, 1, 500)))]))
        }
        return .array(rewards)
    }

    /// A last day as typed: empty (none) or like 2026-12-31.
    public static func lastDayOk(_ text: String) -> Bool {
        let day = text.trimmingCharacters(in: .whitespaces)
        return day.isEmpty || day.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) != nil
    }

    /// POST /quests: only the fields the kind uses, and only the rewards picked
    /// (`page` says which Roleplay rewards can be given here; none without it).
    public static func questBody(_ form: QuestForm, page: QuestsPage? = nil) -> [String: JSONValue] {
        let lastDay = form.lastDay.trimmingCharacters(in: .whitespaces)
        var given: [JSONValue] = []
        if case .array(let list) = rewards(roleId: form.roleId, item: form.item, itemCount: form.itemCount, xpLevels: form.xpLevels, levelXp: form.levelXp) {
            given = list
        }
        if let page { given += roleplayPicked(form, roleplayRewards(page), maxMoney: page.money.maxReward) }
        return [
            "title": .string(form.title.trimmingCharacters(in: .whitespaces)),
            "details": .string(form.details.trimmingCharacters(in: .whitespaces)),
            "kind": .string(form.kind),
            "goal": .string(needsGoal(form.kind) ? form.goal.trimmingCharacters(in: .whitespaces) : ""),
            "count": .number(Double(needsCount(form.kind) ? clamp(form.count, 1, 100_000) : 1)),
            "repeat": .string(form.repeatEvery),
            "ends": lastDay.isEmpty ? .null : .string(lastDay),
            "rewards": .array(given),
            "suggestion_id": form.suggestionId.map { .number(Double($0)) } ?? .null,
            "after": form.after.map { .number(Double($0)) } ?? .null,
            "story": .string(form.after == nil ? "" : form.story.trimmingCharacters(in: .whitespaces)),
            "choice": .bool(form.after != nil && form.choice),
            "shared": .bool(form.after == nil && form.shared),
        ]
    }

    /// The download card's words: each mod with its facts, then what Install turns on.
    public static func cardWords(_ strings: Strings, _ card: DownloadCard) -> String {
        var lines = [strings.t("quests.card.body", ["name": card.name])]
        for mod in card.mods {
            lines += ["", mod.name]
            if !mod.sentence.trimmingCharacters(in: .whitespaces).isEmpty { lines.append(mod.sentence) }
            lines.append(mod.state == "turn_on"
                ? strings.t("quests.card.turn_on")
                : strings.t("quests.card.facts", ["size": mod.size, "license": mod.license, "source": mod.source, "loaders": mod.loaders]))
            if !mod.page.trimmingCharacters(in: .whitespaces).isEmpty { lines.append(mod.page) }
            if mod.playersNeed { lines.append(strings.t("quests.card.players_need")) }
            if mod.javaOnly { lines.append(strings.t("quests.card.java_only")) }
        }
        if !card.turnsOn.isEmpty { lines.append("\n" + strings.t("quests.sets.turns_on", ["names": card.turnsOn.joined(separator: ", ")])) }
        for s in card.skipped { lines.append(strings.t("quests.sets.skipped", ["name": s.name, "reason": s.reason])) }
        if !card.alreadyHere.isEmpty { lines.append(strings.t("quests.card.already_here", ["names": card.alreadyHere.joined(separator: ", ")])) }
        return lines.joined(separator: "\n")
    }

    /// What the Mod used swap does to each player, then what pauses; the new mod's download card follows when it isn't here.
    public static func swapWords(_ strings: Strings, _ preview: SwapPreview, card: DownloadCard?) -> String {
        var lines = [strings.t("quests.swap.preview_body", ["backup": preview.backup ?? ""])]
        for p in preview.players {
            lines.append(strings.t("quests.swap.player", ["player": p.player, "before": p.before, "after": p.after]) + (p.note.map { " (\($0))" } ?? ""))
        }
        lines += preview.notes
        if !preview.paused.isEmpty { lines.append(strings.t("quests.swap.paused", ["titles": preview.paused.joined(separator: ", ")])) }
        if let card { lines.append("\n" + cardWords(strings, card)) }
        return lines.joined(separator: "\n")
    }

    /// PUT /quests/races: a new row left empty is left out, and only the stats that move are sent.
    public static func racesBody(_ races: [Race], nameTagOnly: Bool) -> [String: JSONValue] {
        let rows = races.filter { !$0.key.isEmpty || !$0.name.trimmingCharacters(in: .whitespaces).isEmpty }.prefix(12)
        return [
            "races": .array(rows.map { race in
                var row: [String: JSONValue] = [
                    "name": .string(race.name.trimmingCharacters(in: .whitespaces)),
                    "stats": .object(race.stats.filter { $0.value != 0 }.mapValues { .number(Double($0)) }),
                ]
                if !race.key.isEmpty { row["key"] = .string(race.key) }
                return .object(row)
            }),
            "name_tag_only": .bool(nameTagOnly),
        ]
    }

    static func whenFormatter(_ zone: TimeZone) -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = zone
        formatter.dateFormat = "yyyy-MM-dd HH:mm"
        formatter.isLenient = false
        return formatter
    }

    /// "2026-10-30 20:00" on this phone's clock as seconds, or nil when it can't be read.
    public static func parseWhen(_ text: String, zone: TimeZone = .current) -> Double? {
        whenFormatter(zone).date(from: text.trimmingCharacters(in: .whitespaces))?.timeIntervalSince1970
    }

    /// A time as the forms show it.
    public static func showWhen(_ seconds: Double, zone: TimeZone = .current) -> String {
        whenFormatter(zone).string(from: Date(timeIntervalSince1970: seconds))
    }

    /// A new event form: tomorrow at this hour for 2 hours.
    public static func eventForm(now: Double, zone: TimeZone = .current) -> EventForm {
        var form = EventForm()
        form.starts = showWhen(now + 86_400, zone: zone)
        form.ends = showWhen(now + 93_600, zone: zone)
        return form
    }

    /// A new poll form: open for a day.
    public static func pollForm(now: Double, zone: TimeZone = .current) -> PollForm {
        var form = PollForm()
        form.closes = showWhen(now + 86_400, zone: zone)
        return form
    }

    /// POST /quests/events, or nil while a time can't be read.
    public static func eventBody(_ form: EventForm, zone: TimeZone = .current) -> [String: JSONValue]? {
        guard let starts = parseWhen(form.starts, zone: zone), let ends = parseWhen(form.ends, zone: zone) else { return nil }
        return [
            "title": .string(form.title.trimmingCharacters(in: .whitespaces)),
            "details": .string(form.details.trimmingCharacters(in: .whitespaces)),
            "kind": .string(form.kind),
            "goal": .string(form.kind == "advancement" ? form.goal.trimmingCharacters(in: .whitespaces) : ""),
            "starts_at": .number(starts),
            "ends_at": .number(ends),
            "start_server": .bool(form.startServer),
            "rewards": rewards(roleId: form.roleId, item: form.item, itemCount: form.itemCount, xpLevels: form.xpLevels, levelXp: form.levelXp),
        ]
    }

    /// POST /quests/polls, or nil while the closing time can't be read. Empty answers are left out.
    public static func pollBody(_ form: PollForm, zone: TimeZone = .current) -> [String: JSONValue]? {
        guard let closes = parseWhen(form.closes, zone: zone) else { return nil }
        let answers = form.answers.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        return [
            "question": .string(form.question.trimmingCharacters(in: .whitespaces)),
            "answers": .array(answers.map(JSONValue.string)),
            "closes_at": .number(closes),
        ]
    }

    public static func eventGoalHint(_ strings: Strings, kind: String, kinds: [String]) -> String {
        var hint = strings.t("game_events.kind_hint.\(kind)")
        if !(kinds.isEmpty ? ["advancement"] : kinds).contains("advancement") { hint += " " + strings.t("game_events.limited_kinds") }
        return hint
    }

    /// Which channel does what: the shared ones, then each of its servers' own.
    /// `servers` is (id, name) for every Minecraft server.
    public static func channelRows(_ strings: Strings, _ guild: DiscordGuild, servers: [(String, String)]) -> [ChannelRow] {
        var current: [String: String] = [:]
        for tie in guild.tied { current[tie.kind + "/" + tie.serverId] = tie.channelId }
        let shared = SHARED_CHANNELS.map { ChannelRow(kind: $0, serverId: "", label: strings.t("discord.kind.\($0)"), channelId: current[$0 + "/"]) }
        let own = servers.filter { guild.servers.contains($0.0) }.flatMap { server in
            SERVER_CHANNELS.map { ChannelRow(kind: $0, serverId: server.0, label: "\(strings.t("discord.kind.\($0)")): \(server.1)", channelId: current[$0 + "/" + server.0]) }
        }
        return shared + own
    }

    /// What "no channel" says for a row: a server's own alerts fall back to the shared ones.
    public static func noChannel(_ row: ChannelRow) -> String {
        !row.serverId.isEmpty && row.kind == "alerts" ? "discord.same_alerts" : "discord.no_channel"
    }

    /// PUT /discord/guilds/{id}/channels.
    public static func channelBody(_ row: ChannelRow, channelId: String?) -> [String: JSONValue] {
        ["kind": .string(row.kind), "server_id": .string(row.serverId), "channel_id": channelId.map(JSONValue.string) ?? .null]
    }

    /// The roles a Level may give: not @everyone (its id is the Discord server's).
    public static func levelRoleChoices(_ guild: DiscordGuild) -> [RoleName] { guild.roles.filter { $0.id != guild.id } }

    /// PUT /discord/guilds/{id}/levels. The Level roles go only when changed:
    /// once changed, setup leaves them alone (like the desktop app).
    public static func levelsBody(_ guild: DiscordGuild, announce: Bool, day: Int?, rows: [LevelRow]) -> [String: JSONValue] {
        func sorted(_ pairs: [(Int, String)]) -> [(Int, String)] { pairs.sorted { $0.0 != $1.0 ? $0.0 < $1.0 : $0.1 < $1.1 } }
        let wanted = sorted(rows.compactMap { row in row.roleId.map { (clamp(row.level, 1, 1000), $0) } })
        let saved = sorted(guild.levels.roles.map { ($0.level, $0.roleId) })
        var body: [String: JSONValue] = ["announce": .bool(announce), "leaderboard_day": day.map { .number(Double($0)) } ?? .null]
        if !wanted.elementsEqual(saved, by: { $0.0 == $1.0 && $0.1 == $1.1 }) {
            body["roles"] = .array(wanted.map { .object(["level": .number(Double($0.0)), "role_id": .string($0.1)]) })
        }
        return body
    }

    /// Set up this Discord server for these Minecraft servers: the ticked ones, or with
    /// none yet the one there is when there's only one (the desktop app's default).
    public static func setupServers(_ guild: DiscordGuild, servers: [String]) -> [String] {
        let ticked = guild.servers.filter { servers.contains($0) }
        return !ticked.isEmpty ? ticked : servers.count == 1 ? servers : []
    }

    static func clamp(_ value: Int, _ low: Int, _ high: Int) -> Int { Swift.min(Swift.max(value, low), high) }

    public static func eventLine(_ strings: Strings, _ event: GameEvent, roles: [String: String]) -> String {
        var parts = [
            strings.t("game_events.time", ["start": Display.dateTime(strings, event.startsAt), "end": Display.dateTime(strings, event.endsAt)]),
            strings.t("game_events.counts.\(event.kind)", ["goal": short(event.goal)]),
        ]
        let given = [strings.t("game_events.attend_xp")] + event.rewards.map { rewardWords(strings, $0, roles: roles) }
        parts.append(strings.t("quests.rewards", ["rewards": given.joined(separator: ", ")]))
        if event.startServer { parts.append(strings.t("game_events.starts_server")) }
        return parts.joined(separator: " · ")
    }

    public static func answersLine(_ strings: Strings, _ event: GameEvent) -> String {
        let a = event.answers
        return strings.t("game_events.answers", ["going": a?.going ?? 0, "maybe": a?.maybe ?? 0, "no": a?.no ?? 0])
            + " · " + strings.t("game_events.state.\(event.state)")
    }

    public static func personLine(_ strings: Strings, _ person: Attendance) -> String {
        var words = strings.t("game_events.person", ["name": person.discordName, "minutes": person.minutes])
        if strings.technical { words += " · " + strings.t("game_events.how.\(person.how)", ["by": person.fixedBy ?? ""]) }
        return words
    }

    public static func canCallOff(_ event: GameEvent) -> Bool { event.state == "coming" || event.state == "on" }

    public static func pollCounts(_ poll: Poll) -> String {
        zip(poll.answers, poll.votes).map { "\($0.0): \($0.1)" }.joined(separator: " · ")
    }

    public static func pollState(_ strings: Strings, _ poll: Poll) -> String {
        poll.open
            ? strings.t("game_events.poll_open", ["n": poll.total, "time": Display.dateTime(strings, poll.closesAt)])
            : strings.t("game_events.poll_closed", ["n": poll.total])
    }

    /// The bot's state line.
    public static func botState(_ strings: Strings, _ status: DiscordStatus) -> String {
        strings.t("discord.state.\(status.state)", ["name": status.name ?? ""])
    }

    /// What a Discord server's check found, one line each; nil until checked.
    public static func problems(_ strings: Strings, _ guild: DiscordGuild) -> [String]? {
        guild.problems?.map { problem in
            var values: [String: CustomStringConvertible] = [:]
            for (key, value) in problem { values[key] = value.text ?? "" }
            values["guild"] = guild.name
            values["kind"] = strings.t("discord.kind.\(problem["kind"]?.text ?? "alerts")")
            return strings.t("discord.problem.\(problem["id"]?.text ?? "")", values)
        }
    }

    /// What an offline-mode server uses for its whitelist, or nil to say nothing.
    public static func whitelistNote(_ strings: Strings, _ help: WhitelistHelp) -> String? {
        guard help.onlineMode == false, !help.suggested.isEmpty else { return nil }
        if let addon = help.addon { return strings.t("whitelist.addon_used", ["addon": addon]) }
        return strings.t("whitelist.no_addon", ["addons": help.suggested.joined(separator: ", ")])
    }

    public static func addressLine(_ strings: Strings, _ address: SeenAddress) -> String {
        strings.t("whitelist.address_\(address.state)", [
            "name": address.name, "masked": address.masked, "time": Display.dateTime(strings, address.seenAt),
        ])
    }

    public static func linkLine(_ strings: Strings, _ link: LinkedAccount) -> String {
        var words = strings.t("discord.links.row", ["name": link.name, "member": link.discordName])
        if let level = link.level { words += " · " + strings.t("discord.links.level", ["level": level, "xp": link.xp ?? 0]) }
        if strings.technical { words += " (\(link.uuid))" }
        return words
    }

    /// The recent player a Bedrock link request most likely means: the same name, else the first.
    public static func likelyPlayer(_ request: LinkRequest, _ players: [RecentPlayer]) -> RecentPlayer? {
        players.first { $0.name == request.name } ?? players.first
    }
}
