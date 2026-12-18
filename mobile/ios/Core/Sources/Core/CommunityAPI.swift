import Foundation

/// The Discord bot's routes the phone uses (Phase 11). Mirrors the Android
/// core's AgentClient; the agent checks each route's permission.
extension AgentClient {
    /// Every alert up to `upTo` read, on every device of this account.
    public func markAlertsRead(upTo: Int64) async throws -> AlertsRead {
        try await call("POST", "/api/alerts/read", body: try AgentClient.encode(["up_to": upTo]), as: AlertsRead.self)
    }

    /// Start (the Start button's own start) or Say no to the server's open start request.
    public func answerStartRequest(serverId: String, start: Bool) async throws -> StartRequestAnswered {
        try await call("POST", room(serverId) + "/start-request", body: try AgentClient.encode(["answer": start ? "start" : "no"]), as: StartRequestAnswered.self)
    }

    /// The bot's state and each Discord server's check (owner only).
    public func discord() async throws -> DiscordStatus {
        try await call("GET", "/api/discord", as: DiscordStatus.self)
    }

    public func checkDiscord() async throws -> DiscordStatus {
        try await call("POST", "/api/discord/check", body: Data("{}".utf8), slow: true, as: DiscordStatus.self)
    }

    public func setRemoveOnLeave(guildId: String, on: Bool) async throws -> DiscordStatus {
        try await call("PUT", guild(guildId) + "/options", body: try AgentClient.encode(["remove_on_leave": on]), as: DiscordStatus.self)
    }

    /// The bot's token, from Discord's developer portal (owner only; never sent back).
    public func setDiscordToken(_ token: String) async throws -> DiscordStatus {
        try await call("PUT", "/api/discord/token", body: try AgentClient.encode(["token": token.trimmingCharacters(in: .whitespacesAndNewlines)]),
                       slow: true, as: DiscordStatus.self)
    }

    public func removeDiscordToken() async throws -> DiscordStatus {
        try await call("DELETE", "/api/discord/token", slow: true, as: DiscordStatus.self)
    }

    /// "Set up this Discord server" for these Minecraft servers: only what's missing is made.
    public func setUpDiscord(guildId: String, servers: [String]) async throws -> DiscordSetupDone {
        try await call("POST", guild(guildId) + "/setup", body: try AgentClient.encode(["servers": servers]), slow: true, as: DiscordSetupDone.self)
    }

    /// Which channel does what; the body from `Community.channelBody`.
    public func tieChannel(guildId: String, body: [String: JSONValue]) async throws -> DiscordStatus {
        try await call("PUT", guild(guildId) + "/channels", body: try AgentClient.encode(body), slow: true, as: DiscordStatus.self)
    }

    /// "ping" or "private".
    public func setReminders(guildId: String, how: String) async throws -> DiscordStatus {
        try await call("PUT", guild(guildId) + "/options", body: try AgentClient.encode(["reminders": how]), as: DiscordStatus.self)
    }

    /// Level settings; the body from `Community.levelsBody`.
    public func setLevels(guildId: String, body: [String: JSONValue]) async throws -> DiscordLevels {
        try await call("PUT", guild(guildId) + "/levels", body: try AgentClient.encode(body), slow: true, as: DiscordLevels.self)
    }

    public func discordLinks(serverId: String) async throws -> DiscordLinks {
        try await call("GET", room(serverId) + "/discord-links", as: DiscordLinks.self)
    }

    public func unlink(serverId: String, uuid: String) async throws -> DiscordLinks {
        try await call("DELETE", room(serverId) + "/discord-links/" + AgentClient.pathSegment(uuid), as: DiscordLinks.self)
    }

    /// A Bedrock player's link request: approve as `uuid` (one of the recent players), or refuse.
    public func answerLinkRequest(serverId: String, requestId: Int64, approve: Bool, uuid: String?) async throws -> DiscordLinks {
        let body: [String: JSONValue] = ["answer": .string(approve ? "approve" : "refuse"), "uuid": uuid.map(JSONValue.string) ?? .null]
        return try await call("POST", room(serverId) + "/discord-links/requests/\(requestId)", body: try AgentClient.encode(body), as: DiscordLinks.self)
    }

    public func whitelistHelp(serverId: String) async throws -> WhitelistHelp {
        try await call("GET", room(serverId) + "/whitelist", as: WhitelistHelp.self)
    }

    /// Approve sends the whitelist command: "Sent" until the console says so.
    public func answerWhitelistForm(serverId: String, formId: Int64, approve: Bool) async throws -> WhitelistHelp {
        try await call("POST", room(serverId) + "/whitelist/forms/\(formId)",
                       body: try AgentClient.encode(["answer": approve ? "approve" : "refuse"]), as: WhitelistHelp.self)
    }

    public func answerAddress(serverId: String, addressId: Int64, allow: Bool) async throws -> WhitelistHelp {
        try await call("POST", room(serverId) + "/whitelist/addresses/\(addressId)",
                       body: try AgentClient.encode(["answer": allow ? "allow" : "ignore"]), as: WhitelistHelp.self)
    }

    public func removeAddress(serverId: String, addressId: Int64) async throws -> WhitelistHelp {
        try await call("DELETE", room(serverId) + "/whitelist/addresses/\(addressId)", as: WhitelistHelp.self)
    }

    public func quests(serverId: String) async throws -> QuestsPage {
        try await call("GET", room(serverId) + "/quests", as: QuestsPage.self)
    }

    /// A new quest, its body from `Community.questBody`.
    public func makeQuest(serverId: String, form: QuestForm, page: QuestsPage? = nil) async throws -> QuestsPage {
        try await call("POST", room(serverId) + "/quests", body: try AgentClient.encode(Community.questBody(form, page: page)), as: QuestsPage.self)
    }

    public func endQuest(serverId: String, questId: Int64) async throws -> QuestsPage {
        try await call("DELETE", room(serverId) + "/quests/\(questId)", as: QuestsPage.self)
    }

    public func answerClaim(serverId: String, claimId: Int64, approve: Bool) async throws -> QuestsPage {
        try await call("POST", room(serverId) + "/quests/claims/\(claimId)",
                       body: try AgentClient.encode(["answer": approve ? "approve" : "refuse"]), as: QuestsPage.self)
    }

    public func claimScreenshot(serverId: String, claimId: Int64) async throws -> QuestScreenshot {
        try await call("GET", room(serverId) + "/quests/claims/\(claimId)/screenshot", as: QuestScreenshot.self)
    }

    public func turnDownIdea(serverId: String, ideaId: Int64) async throws -> QuestsPage {
        try await call("DELETE", room(serverId) + "/quests/suggestions/\(ideaId)", as: QuestsPage.self)
    }

    public func dismissSuggested(serverId: String, key: String) async throws -> QuestsPage {
        try await call("POST", room(serverId) + "/quests/suggested/dismiss", body: try AgentClient.encode(["key": key]), as: QuestsPage.self)
    }

    public func giveGuide(serverId: String, on: Bool) async throws -> QuestsPage {
        try await call("PUT", room(serverId) + "/quests/guide", body: try AgentClient.encode(["on": on]), as: QuestsPage.self)
    }

    /// New words for a guide section; nil only marks it looked at, "" goes back to Command Block's words.
    public func editGuide(serverId: String, key: String, text: String?) async throws -> QuestsPage {
        let path = room(serverId) + "/quests/guide/sections/" + AgentClient.pathSegment(key)
        return try await call("PUT", path, body: try AgentClient.encode(["text": text]), as: QuestsPage.self)
    }

    public func letPlayersSuggest(serverId: String, on: Bool) async throws -> QuestsPage {
        try await call("PUT", room(serverId) + "/quests/ideas", body: try AgentClient.encode(["on": on]), as: QuestsPage.self)
    }

    /// Turns a Roleplay feature on (with `mod`, one of its options) or off. Turning on may
    /// only bring back a download card; turning off can take a while when files are removed.
    public func turnFeature(serverId: String, key: String, on: Bool, mod: String? = nil) async throws -> QuestsPage {
        let body: [String: JSONValue] = ["on": .bool(on), "mod": mod.map(JSONValue.string) ?? .null]
        return try await call("PUT", feature(serverId, key), body: try AgentClient.encode(body), slow: true, as: QuestsPage.self)
    }

    /// Downloads what a feature's card lists, then turns it on.
    public func installFeature(serverId: String, key: String, card: String) async throws -> QuestsPage {
        try await call("POST", feature(serverId, key) + "/install", body: try AgentClient.encode(["card": card]), slow: true, as: QuestsPage.self)
    }

    /// Mod used: without `confirm` only the preview (and a card) comes back; `mod` nil is the feature's own.
    public func swapFeature(serverId: String, key: String, mod: String?, card: String?, confirm: Bool) async throws -> QuestsPage {
        let body: [String: JSONValue] = ["mod": mod.map(JSONValue.string) ?? .null, "card": card.map(JSONValue.string) ?? .null, "confirm": .bool(confirm)]
        return try await call("POST", feature(serverId, key) + "/swap", body: try AgentClient.encode(body), slow: true, as: QuestsPage.self)
    }

    /// Ticks a starter set's features; may bring back a card for the whole set.
    public func applySet(serverId: String, key: String) async throws -> QuestsPage {
        try await call("POST", room(serverId) + "/quests/sets/" + AgentClient.pathSegment(key), body: Data("{}".utf8), as: QuestsPage.self)
    }

    public func installSet(serverId: String, key: String, card: String) async throws -> QuestsPage {
        try await call("POST", room(serverId) + "/quests/sets/" + AgentClient.pathSegment(key) + "/install",
                       body: try AgentClient.encode(["card": card]), slow: true, as: QuestsPage.self)
    }

    public func saveMoney(serverId: String, name: String, dailyCap: Int, shop: Bool) async throws -> QuestsPage {
        let body: [String: JSONValue] = [
            "name": .string(name.trimmingCharacters(in: .whitespaces)), "daily_cap": .number(Double(dailyCap)), "shop": .bool(shop),
        ]
        return try await call("PUT", room(serverId) + "/quests/money", body: try AgentClient.encode(body), as: QuestsPage.self)
    }

    /// Moves every player's coins to `source`; only asked after the owner confirmed.
    public func moveMoney(serverId: String, source: String) async throws -> QuestsPage {
        let body: [String: JSONValue] = ["source": .string(source), "confirm": .bool(true)]
        return try await call("POST", room(serverId) + "/quests/money/source", body: try AgentClient.encode(body), slow: true, as: QuestsPage.self)
    }

    /// Leaderboard settings: names on boards, the sidebar board and when a season ends.
    public func saveBoards(serverId: String, names: Bool, sidebar: String, seasons: String) async throws -> QuestsPage {
        let body: [String: JSONValue] = ["names": .bool(names), "sidebar": .string(sidebar), "seasons": .string(seasons)]
        return try await call("PUT", room(serverId) + "/quests/boards", body: try AgentClient.encode(body), as: QuestsPage.self)
    }

    /// Ends the season; only asked after the owner confirmed.
    public func endSeason(serverId: String) async throws -> QuestsPage {
        let body: [String: JSONValue] = ["confirm": .bool(true)]
        return try await call("POST", room(serverId) + "/quests/boards/season", body: try AgentClient.encode(body), as: QuestsPage.self)
    }

    public func summonBoss(serverId: String, boss: String, player: String) async throws -> QuestsPage {
        let body = ["boss": boss, "player": player.trimmingCharacters(in: .whitespaces)]
        return try await call("POST", room(serverId) + "/quests/bosses", body: try AgentClient.encode(body), as: QuestsPage.self)
    }

    /// The races, their body from `Community.racesBody`.
    public func saveRaces(serverId: String, body: [String: JSONValue]) async throws -> QuestsPage {
        try await call("PUT", room(serverId) + "/quests/races", body: try AgentClient.encode(body), as: QuestsPage.self)
    }

    /// Lets a player pick their race again.
    public func resetRace(serverId: String, uuid: String) async throws -> QuestsPage {
        try await call("DELETE", room(serverId) + "/quests/races/picks/" + AgentClient.pathSegment(uuid), as: QuestsPage.self)
    }

    public func questEvents(serverId: String) async throws -> EventsPage {
        try await call("GET", room(serverId) + "/quests/events", as: EventsPage.self)
    }

    /// A new Community event or poll; the body from `Community.eventBody` or `Community.pollBody`.
    public func makeEvent(serverId: String, body: [String: JSONValue]) async throws -> EventsPage {
        try await call("POST", room(serverId) + "/quests/events", body: try AgentClient.encode(body), as: EventsPage.self)
    }

    public func makePoll(serverId: String, body: [String: JSONValue]) async throws -> EventsPage {
        try await call("POST", room(serverId) + "/quests/polls", body: try AgentClient.encode(body), as: EventsPage.self)
    }

    public func callOffEvent(serverId: String, eventId: Int64) async throws -> EventsPage {
        try await call("DELETE", room(serverId) + "/quests/events/\(eventId)", as: EventsPage.self)
    }

    /// The suggested attendance list is right: the rewards go out.
    public func approveAttendance(serverId: String, eventId: Int64) async throws -> EventsPage {
        try await call("POST", room(serverId) + "/quests/events/\(eventId)/approve", body: Data("{}".utf8), as: EventsPage.self)
    }

    public func fixAttendance(serverId: String, eventId: Int64, discordId: String, attended: Bool) async throws -> EventsPage {
        try await call("PUT", room(serverId) + "/quests/events/\(eventId)/attendance/" + AgentClient.pathSegment(discordId),
                       body: try AgentClient.encode(["attended": attended]), as: EventsPage.self)
    }

    public func closePoll(serverId: String, pollId: Int64) async throws -> EventsPage {
        try await call("DELETE", room(serverId) + "/quests/polls/\(pollId)", as: EventsPage.self)
    }

    /// PageAPI.swift's `server(_:)` is private to that file.
    private func room(_ id: String) -> String { "/api/servers/" + AgentClient.pathSegment(id) }

    private func feature(_ serverId: String, _ key: String) -> String {
        room(serverId) + "/quests/features/" + AgentClient.pathSegment(key)
    }

    private func guild(_ id: String) -> String { "/api/discord/guilds/" + AgentClient.pathSegment(id) }
}
