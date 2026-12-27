import XCTest
@testable import Core

/// The Discord bot's screens: start requests, the bot, Linked accounts,
/// whitelist requests, quests, events and polls (mirrors CommunityTest.kt).
final class CommunityTests: XCTestCase {
    private let token = "secret-session-token-1234567890"
    private let s = Strings(Shared.strings)

    override func setUp() {
        super.setUp()
        StubAgent.reset()
    }

    private func client() -> AgentClient {
        let value = token
        return AgentClient(
            pairing: Pairing(host: "localhost", port: 8765, fingerprint: String(repeating: "ab", count: 32), apiVersion: 1),
            token: { value },
            configuration: StubAgent.configuration()
        )
    }

    private func body(_ index: Int) -> String {
        String(data: StubAgent.requests[index].body, encoding: .utf8) ?? ""
    }

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(type, from: Data(json.utf8))
    }

    private func alert(_ event: String, _ ts: Double, server: String? = "survival") -> AppAlert {
        AppAlert(id: 1, ts: ts, serverId: server, event: event, title: "Survival: start request",
                 body: "Sam asks to start Survival.", page: "overview", url: "/#survival/overview")
    }

    // What GET /quests sends (agent/quests.py), with a role from the bot.
    private func quests() throws -> QuestsPage {
        try decode(QuestsPage.self, """
        {"quests": [{"id": 3, "title": "Diamonds", "details": "", "kind": "stat", "goal": "mined diamond_ore",
          "count": 20, "repeat": "weekly", "ends_at": null, "period": "2026-W43", "joined": 2, "saved_at": 1761300000,
          "rewards": [{"kind": "role", "role_id": "123456789"}, {"kind": "item", "item": "minecraft:golden_apple", "count": 2}],
          "members": [{"discord_id": "11", "name": "Sam", "progress": 20, "finished_at": 1761300000},
                      {"discord_id": "12", "name": null, "progress": 4, "finished_at": null}]}],
        "claims": [], "suggestions": [], "rewards": [], "kinds": ["playtime", "joins", "approval"], "bot": true,
        "guilds": [{"id": "999", "name": "Friends", "roles": [{"id": "123456789", "name": "Miner"}], "levels": {}}]}
        """)
    }

    func testStartAndSayNoShowOnAStartRequestThatCanStillBeOpenForSomeoneWhoMayStart() {
        let now = 10_000.0
        XCTAssertTrue(Community.answersStartRequest(alert("start_request", now - 60), now: now, mayStart: true))
        XCTAssertFalse(Community.answersStartRequest(alert("start_request", now - 60), now: now, mayStart: false))
        // Past 15 minutes the agent has closed it: no dead buttons.
        XCTAssertFalse(Community.answersStartRequest(alert("start_request", now - 901), now: now, mayStart: true))
        XCTAssertFalse(Community.answersStartRequest(alert("server_crashed", now - 60), now: now, mayStart: true))
        XCTAssertFalse(Community.answersStartRequest(alert("start_request", now - 60, server: nil), now: now, mayStart: true))
    }

    func testAQuestSaysWhatToDoHowOftenAndWhatItGivesWithRealRoleNames() throws {
        let page = try quests()
        let quest = try XCTUnwrap(page.quests.first)
        let line = Community.questLine(s, quest, roles: page.roleNames)
        XCTAssertTrue(line.contains("diamond ore"), line)
        XCTAssertTrue(line.contains("Miner"), line)
        XCTAssertTrue(line.contains("golden apple"), line)
        XCTAssertTrue(line.contains(s.t("quests.repeat.weekly")), line)
        // A role the bot hasn't read yet is Unknown, never a guess.
        let unknown = Community.rewardWords(s, quest.rewards[0], roles: [:])
        XCTAssertTrue(unknown.contains(s.t("value.unknown")), unknown)
        // Coins use the owner's name for them.
        let coins: [String: JSONValue] = ["kind": .string("money"), "amount": .number(50)]
        XCTAssertEqual(Community.rewardWords(s, coins, roles: [:], money: "Gold"), "50 Gold")
    }

    func testTheMembersLineNamesWhoFinishedAndTechnicalSaysHowFarTheRestAre() throws {
        let quest = try XCTUnwrap(try quests().quests.first)
        let simple = Community.membersLine(s, quest)
        XCTAssertTrue(simple.contains("Sam"), simple)
        XCTAssertFalse(simple.contains("4/20"), simple)
        let technical = Strings(Shared.strings)
        technical.technical = true
        XCTAssertTrue(Community.membersLine(technical, quest).contains("12 4/20"))
        // Progress from the stats files says when they were saved.
        XCTAssertTrue(simple.contains(s.t("quests.saved", ["time": Display.dateTime(s, 1761300000)])))
    }

    func testANewQuestSendsOnlyWhatItsKindUsesAndOnlyTheRewardsPicked() {
        var form = QuestForm()
        form.title = " Sleep well "
        form.kind = "approval"
        form.goal = "ignored"
        form.count = 9
        form.roleId = "123456789"
        form.xpLevels = 99
        let body = Community.questBody(form)
        XCTAssertEqual(body["title"], .string("Sleep well"))
        XCTAssertEqual(body["goal"], .string(""))
        XCTAssertEqual(body["count"], .number(1))
        guard case .array(let rewards)? = body["rewards"] else { return XCTFail("no rewards") }
        XCTAssertEqual(rewards.count, 2)
        XCTAssertEqual(rewards.first, .object(["kind": .string("role"), "role_id": .string("123456789")]))
        // Kept inside the template's limits; the agent checks again.
        XCTAssertEqual(rewards.last, .object(["kind": .string("xp"), "levels": .number(30)]))

        var stat = QuestForm()
        stat.title = "Dig"
        stat.kind = "stat"
        stat.goal = "mined stone"
        stat.count = 500
        stat.suggestionId = 7
        let dig = Community.questBody(stat)
        XCTAssertEqual(dig["goal"], .string("mined stone"))
        XCTAssertEqual(dig["count"], .number(500))
        XCTAssertEqual(dig["suggestion_id"], .number(7))
        XCTAssertEqual(dig["rewards"], .array([]))
    }

    func testStoryAndChoiceGoOnlyWithAQuestThatStartsAfterAnother() {
        var form = QuestForm()
        form.title = "Home"
        form.story = " Build it. "
        form.choice = true
        XCTAssertEqual(Community.questBody(form)["after"], .null)
        XCTAssertEqual(Community.questBody(form)["story"], .string(""))
        XCTAssertEqual(Community.questBody(form)["choice"], .bool(false))
        form.after = 3
        XCTAssertEqual(Community.questBody(form)["after"], .number(3))
        XCTAssertEqual(Community.questBody(form)["story"], .string("Build it."))
        XCTAssertEqual(Community.questBody(form)["choice"], .bool(true))
    }

    func testAServerGoalIsSentOnlyForAQuestThatStartsAtOnce() {
        var form = QuestForm()
        form.title = "Iron"
        XCTAssertEqual(Community.questBody(form)["shared"], .bool(false))
        form.shared = true
        XCTAssertEqual(Community.questBody(form)["shared"], .bool(true))
        form.after = 3
        XCTAssertEqual(Community.questBody(form)["shared"], .bool(false))
    }

    func testAServerGoalShowsEveryonesTotalAndHowManyHelped() throws {
        let page = try decode(QuestsPage.self, #"""
        {"quests": [{"id": 1, "title": "Iron", "kind": "joins", "count": 20, "shared": true, "total": 7, "helpers": 2}]}
        """#)
        let goal = try XCTUnwrap(page.quests.first)
        XCTAssertEqual(Community.goalLine(s, goal), "Together: 7 of 20 (2 helping)")
        XCTAssertTrue(Community.questLine(s, goal, roles: [:]).hasPrefix("server goal"))
    }

    func testAQuestCanHaveALastDayTypedLikeTheDesktops() {
        var form = QuestForm()
        form.title = "x"
        XCTAssertEqual(Community.questBody(form)["ends"], .null)
        form.lastDay = " 2026-12-31 "
        XCTAssertEqual(Community.questBody(form)["ends"], .string("2026-12-31"))
        XCTAssertTrue(Community.lastDayOk("") && Community.lastDayOk("2026-01-05"))
        XCTAssertFalse(Community.lastDayOk("31/12/2026") || Community.lastDayOk("2026-1-5"))
    }

    func testACommunityEventAndAPollAreSentWithTheirTimesOnThePhonesClock() throws {
        let cairo = try XCTUnwrap(TimeZone(identifier: "Africa/Cairo"))
        let now = 1_761_840_000.0
        var form = Community.eventForm(now: now, zone: cairo)
        XCTAssertEqual(form.starts, Community.showWhen(now + 86_400, zone: cairo))
        form.title = " Dragon night "
        form.goal = "ignored"
        form.startServer = true
        form.xpLevels = 5
        let body = try XCTUnwrap(Community.eventBody(form, zone: cairo))
        XCTAssertEqual(body["title"], .string("Dragon night"))
        XCTAssertEqual(body["goal"], .string(""))
        XCTAssertEqual(body["starts_at"], .number(now + 86_400))
        XCTAssertEqual(body["ends_at"], .number(now + 93_600))
        XCTAssertEqual(body["start_server"], .bool(true))
        XCTAssertEqual(body["rewards"], .array([.object(["kind": .string("xp"), "levels": .number(5)])]))
        var dragon = form
        dragon.kind = "advancement"
        dragon.goal = "end/kill_dragon"
        XCTAssertEqual(Community.eventBody(dragon, zone: cairo)?["goal"], .string("end/kill_dragon"))
        // A time that can't be read sends nothing.
        form.starts = "tomorrow"
        XCTAssertNil(Community.eventBody(form, zone: cairo))

        var poll = Community.pollForm(now: now, zone: cairo)
        poll.question = "Map?"
        poll.answers = [" Desert ", "", "Ocean", "", ""]
        let sent = try XCTUnwrap(Community.pollBody(poll, zone: cairo))
        XCTAssertEqual(sent["answers"], .array([.string("Desert"), .string("Ocean")]))
        XCTAssertEqual(sent["closes_at"], .number(now + 86_400))
        poll.closes = "soon"
        XCTAssertNil(Community.pollBody(poll, zone: cairo))
    }

    // A Discord server as GET /discord sends it (agent/discord/bot.py status).
    private func guild(servers: String = "[\"survival\"]") throws -> DiscordGuild {
        try decode(DiscordGuild.self, """
        {"id": "999", "name": "Friends", "servers": \(servers), "options": {"remove_on_leave": false, "reminders": "private"},
         "levels": {"announce": true, "leaderboard_day": null, "roles": [{"level": 5, "role_id": "50", "name": "Regular"}]},
         "report": {"problems": [], "roles": [{"id": "50", "name": "Regular"}, {"id": "999", "name": "@everyone"}],
                    "channels": [{"id": "70", "name": "general"}],
                    "tied": [{"kind": "levels", "server_id": "", "channel_id": "70", "name": "general"}]}}
        """)
    }

    func testTheChannelPickersListTheSharedChannelsThenEachServersOwn() throws {
        let guild = try self.guild()
        let rows = Community.channelRows(s, guild, servers: [("survival", "Survival"), ("creative", "Creative")])
        XCTAssertEqual(rows.map(\.kind), ["alerts", "quests", "levels", "events", "status", "chat", "alerts", "console"])
        XCTAssertEqual(rows.first { $0.kind == "levels" }?.channelId, "70")
        XCTAssertEqual(rows.first { $0.kind == "chat" }?.label, s.t("discord.kind.chat") + ": Survival")
        XCTAssertFalse(rows.contains { $0.serverId == "creative" }) // not set up for this Discord server
        XCTAssertEqual(Community.noChannel(try XCTUnwrap(rows.last { $0.kind == "alerts" })), "discord.same_alerts")
        let chat = try XCTUnwrap(rows.first { $0.kind == "chat" })
        XCTAssertEqual(Community.channelBody(chat, channelId: nil),
                       ["kind": .string("chat"), "server_id": .string("survival"), "channel_id": .null])
        XCTAssertEqual(guild.reminders, "private")
    }

    func testLevelSettingsSendTheLevelRolesOnlyWhenTheyChanged() throws {
        let guild = try self.guild()
        let same = Community.levelsBody(guild, announce: false, day: 4, rows: [LevelRow(level: 5, roleId: "50")])
        XCTAssertEqual(same, ["announce": .bool(false), "leaderboard_day": .number(4)])
        let changed = Community.levelsBody(guild, announce: true, day: nil, rows: [LevelRow(level: 20, roleId: "50"), LevelRow(level: 30, roleId: nil)])
        XCTAssertEqual(changed["roles"], .array([.object(["level": .number(20), "role_id": .string("50")])]))
        XCTAssertEqual(Community.levelRoleChoices(guild).map(\.id), ["50"]) // never @everyone
        XCTAssertEqual(Community.setupServers(guild, servers: ["survival", "creative"]), ["survival"])
        XCTAssertEqual(Community.setupServers(try self.guild(servers: "[]"), servers: ["solo"]), ["solo"])
    }

    func testSuggestedQuestsReadWithTheirKeyAndFormValues() throws {
        XCTAssertTrue(try quests().suggested.isEmpty)
        let page = try decode(QuestsPage.self, #"""
            {"suggested": [{"key": "advancement|gems:king", "title": "Earn Gem King", "details": "Do it",
             "kind": "advancement", "goal": "gems:king", "count": 1, "repeat": "once", "from": "Gems"}]}
            """#)
        let s = try XCTUnwrap(page.suggested.first)
        XCTAssertEqual(s.key, "advancement|gems:king")
        XCTAssertEqual([s.kind, s.goal, s.from, s.repeatEvery], ["advancement", "gems:king", "Gems", "once"])
    }

    func testThePlayerGuideReadsWithItsSectionsAndWhyItCantBeGiven() throws {
        XCTAssertFalse(try quests().playerGuide.on)
        let page = try decode(QuestsPage.self, #"""
            {"player_guide": {"on": true, "why_not": null, "sections": [
             {"key": "quests", "title": "Quests", "text": "Be kind", "generated": "Welcome", "edited": true, "review": false},
             {"key": "money", "title": "Money", "text": "Coins", "generated": "Coins", "edited": false, "review": true}]}}
            """#)
        let guide = page.playerGuide
        XCTAssertTrue(guide.on)
        XCTAssertNil(guide.whyNot)
        XCTAssertEqual(guide.sections.map(\.key), ["quests", "money"])
        XCTAssertTrue(guide.sections[0].edited && guide.sections[1].review)
        let bedrock = try decode(QuestsPage.self, #"{"player_guide": {"on": false, "why_not": "No book"}}"#)
        XCTAssertEqual(bedrock.playerGuide.whyNot, "No book")
    }

    func testPlayerQuestIdeasReadAsOffUnlessTheAgentSaysOn() throws {
        XCTAssertFalse(try quests().playerIdeas)
        XCTAssertTrue(try decode(QuestsPage.self, #"{"player_ideas": true}"#).playerIdeas)
    }

    func testAServerThatCantCheckEveryKindSaysSo() throws {
        let hint = Community.goalHint(s, kind: "playtime", kinds: try quests().kinds)
        XCTAssertTrue(hint.hasSuffix(s.t("quests.limited_kinds")))
        XCTAssertFalse(Community.goalHint(s, kind: "playtime", kinds: Community.KINDS).contains(s.t("quests.limited_kinds")))
    }

    func testEventsShowAttendanceOnceItIsCountedAndOnlyComingOnesCanBeCalledOff() throws {
        let page = try decode(EventsPage.self, """
        {"events": [{"id": 1, "title": "Dragon night", "details": "", "kind": "approval", "goal": "",
          "starts_at": 1761300000, "ends_at": 1761307200, "start_server": true, "rewards": [],
          "state": "approving", "answers": {"going": 3, "maybe": 1, "no": 0},
          "going": [], "attendance": [{"discord_id": "11", "discord_name": "Sam", "minutes": 40,
          "attended": true, "how": "suggested", "fixed_by": null}], "fixable": true}],
        "polls": [{"id": 2, "question": "Next map?", "answers": ["Desert", "Snow"], "votes": [2, 5],
          "total": 7, "closes_at": 1761400000, "closed_at": null, "open": true}],
        "kinds": ["online", "approval"], "bot": true}
        """)
        let event = try XCTUnwrap(page.events.first)
        XCTAssertTrue(Community.ATTENDANCE_STATES.contains(event.state))
        XCTAssertFalse(Community.canCallOff(event))
        XCTAssertTrue(Community.answersLine(s, event).contains("3"))
        XCTAssertTrue(Community.eventLine(s, event, roles: [:]).contains(s.t("game_events.starts_server")))
        XCTAssertEqual(Community.pollCounts(try XCTUnwrap(page.polls.first)), "Desert: 2 · Snow: 5")
        let person = try XCTUnwrap(event.attendance.first)
        XCTAssertFalse(Community.personLine(s, person).contains(s.t("game_events.how.suggested", ["by": ""])))
    }

    func testADiscordServersCheckReadsAsPlainProblemsAndAnUncheckedOneSaysNothingYet() throws {
        let status = try decode(DiscordStatus.self, """
        {"token_set": true, "state": "connected", "name": "Command Block", "switches": {"message_content": true, "members": null},
         "guilds": [{"id": "999", "name": "Friends", "servers": ["survival"], "options": {"remove_on_leave": true},
           "report": {"problems": [{"id": "role_too_low", "role": "Legend"}], "checked_at": 1}},
           {"id": "998", "name": "New", "servers": [], "options": {}, "report": null}]}
        """)
        XCTAssertEqual(status.guilds.count, 2)
        let checked = status.guilds[0], unchecked = status.guilds[1]
        XCTAssertTrue(checked.removeOnLeave)
        XCTAssertFalse(unchecked.removeOnLeave)
        let lines = try XCTUnwrap(Community.problems(s, checked))
        XCTAssertEqual(lines.count, 1)
        XCTAssertTrue(lines[0].contains("Legend") && lines[0].contains("Friends"), lines[0])
        XCTAssertNil(Community.problems(s, unchecked))
        XCTAssertEqual(status.switches["message_content"], .some(true))
        XCTAssertEqual(status.switches["members"], .some(nil))
        XCTAssertTrue(Community.botState(s, status).contains("Command Block"))
    }

    func testAnOfflineModeServerNamesTheWhitelistAddOnItUsesOrSuggestsSome() {
        var help = WhitelistHelp(onlineMode: false, suggested: ["EasyWhitelist", "TextWhitelist"])
        XCTAssertTrue(Community.whitelistNote(s, help)?.contains("EasyWhitelist") == true)
        help.addon = "EasyWhitelist"
        XCTAssertTrue(Community.whitelistNote(s, help)?.contains("EasyWhitelist") == true)
        help.onlineMode = true
        XCTAssertNil(Community.whitelistNote(s, help))
        help.onlineMode = nil
        XCTAssertNil(Community.whitelistNote(s, help))
    }

    func testABedrockLinkRequestPicksThePlayerOfTheSameNameFirst() {
        let request = LinkRequest(id: 1, name: "Steve", discordName: "sam")
        let players = [RecentPlayer(name: "Alex", uuid: "a"), RecentPlayer(name: "Steve", uuid: "s")]
        XCTAssertEqual(Community.likelyPlayer(request, players)?.uuid, "s")
        XCTAssertEqual(Community.likelyPlayer(LinkRequest(id: 2, name: "Nobody", discordName: "x"), players)?.uuid, "a")
        XCTAssertNil(Community.likelyPlayer(request, []))
    }

    func testTheScreensCallTheAgentsOwnRoutes() async throws {
        let c = client()
        StubAgent.json("{\"answer\": \"started\"}")
        let started = try await c.answerStartRequest(serverId: "my server", start: true)
        XCTAssertEqual(started.answer, "started")
        XCTAssertEqual(StubAgent.requests[0].request.url?.absoluteString.hasSuffix("/api/servers/my%20server/start-request"), true)
        XCTAssertEqual(body(0), "{\"answer\":\"start\"}")

        StubAgent.json("{\"read_up_to\": 41}")
        let read = try await c.markAlertsRead(upTo: 41)
        XCTAssertEqual(read.readUpTo, 41)
        XCTAssertEqual(body(1), "{\"up_to\":41}")

        StubAgent.json("{\"links\": [], \"requests\": [], \"players\": [], \"reads_chat\": false}")
        _ = try await c.answerLinkRequest(serverId: "survival", requestId: 5, approve: true, uuid: "abc")
        XCTAssertEqual(StubAgent.requests[2].request.url?.path, "/api/servers/survival/discord-links/requests/5")
        XCTAssertEqual(body(2), "{\"answer\":\"approve\",\"uuid\":\"abc\"}")

        StubAgent.json("{\"events\": [], \"polls\": [], \"kinds\": [], \"bot\": false}")
        _ = try await c.fixAttendance(serverId: "survival", eventId: 1, discordId: "11", attended: false)
        XCTAssertEqual(StubAgent.requests[3].request.httpMethod, "PUT")
        XCTAssertEqual(StubAgent.requests[3].request.url?.path, "/api/servers/survival/quests/events/1/attendance/11")

        StubAgent.json("{\"made\": [\"levels\"], \"status\": {\"token_set\": true, \"state\": \"connected\"}}")
        let setup = try await c.setUpDiscord(guildId: "999", servers: ["survival"])
        XCTAssertEqual(setup.made, ["levels"])
        XCTAssertEqual(StubAgent.requests[4].request.url?.path, "/api/discord/guilds/999/setup")
        XCTAssertEqual(body(4), "{\"servers\":[\"survival\"]}")

        StubAgent.json("{\"token_set\": true, \"state\": \"connected\"}")
        _ = try await c.setReminders(guildId: "999", how: "private")
        XCTAssertEqual(StubAgent.requests[5].request.httpMethod, "PUT")
        XCTAssertEqual(body(5), "{\"reminders\":\"private\"}")

        StubAgent.json("{\"token_set\": true, \"state\": \"connecting\"}")
        _ = try await c.setDiscordToken(" a.b.c ")
        XCTAssertEqual(StubAgent.requests[6].request.url?.path, "/api/discord/token")
        XCTAssertEqual(body(6), "{\"token\":\"a.b.c\"}")

        var poll = PollForm()
        poll.question = "Map?"
        poll.answers = ["A", "B"]
        poll.closes = "2026-10-31 20:00"
        StubAgent.json("{\"events\": [], \"polls\": [], \"kinds\": [], \"bot\": true}")
        _ = try await c.makePoll(serverId: "survival", body: try XCTUnwrap(Community.pollBody(poll, zone: try XCTUnwrap(TimeZone(identifier: "UTC")))))
        XCTAssertEqual(StubAgent.requests[7].request.url?.path, "/api/servers/survival/quests/polls")

        // A request that ended (answered elsewhere, or expired) comes back as the agent's words.
        StubAgent.json("{\"detail\": \"There's no start request open for Survival.\"}", status: 404)
        do {
            _ = try await c.answerStartRequest(serverId: "survival", start: false)
            XCTFail("a closed start request was answered")
        } catch AgentError.failed(let status, let reason, _, _) {
            XCTAssertEqual(status, 404)
            XCTAssertEqual(reason, "There's no start request open for Survival.")
        }
    }

    // The Roleplay part of GET /quests (agent/quests.py) on a plugins server.
    private func roleplay() throws -> QuestsPage {
        try decode(QuestsPage.self, #"""
        {"quests": [], "kinds": ["stat", "job"], "guide": "plugins", "crossplay": true,
         "features": [
           {"key": "money", "name": "Coins", "state": "on", "built_in": true},
           {"key": "jobs", "name": "Jobs", "state": "on", "mods": ["Jobs Reborn"],
            "options": [{"key": "jobs_reborn", "name": "Jobs Reborn", "state": "in_use"}],
            "swap": {"uses": "jobs_reborn", "to": [{"key": null, "name": "Built in"}], "not_moved": ["Alex"]}},
           {"key": "magic", "name": "Magic", "state": "greyed", "reason": "Needs plugins.", "locked": "Only the owner can."},
           {"key": "titles", "name": "Titles", "state": "off"}],
         "sets": [{"key": "rpg", "name": "RPG", "features": ["jobs", "magic"]}],
         "money": {"name": "Gold", "daily_cap": 500, "max_reward": 1000, "max_cap": 5000, "rename_locked": null},
         "economy": {"source": "coins", "sources": [{"key": "essentials", "name": "EssentialsX", "reason": null}]},
         "races": {"races": [{"key": "elf", "name": "Elf", "stats": {"speed": 10}}], "most": 20,
                   "stats": [{"key": "speed", "name": "Speed"}], "picks": [{"uuid": "u1", "player": "Sam", "race": "elf"}]},
         "cards": [{"player": "Sam", "name": "Aria", "class": "Ranger"}],
         "jobs": ["miner", "farmer"], "skills": [], "spells": [],
         "rewards": [{"id": 7, "title": "Diamonds", "value": "{\"kind\": \"money\", \"amount\": 50}", "state": "failed", "answer": "Sam was offline."}],
         "card": {"id": "c1", "name": "Jobs", "mods": [{"name": "Jobs Reborn", "size": "2 MB", "license": "GPL-3.0",
                  "source": "SpigotMC", "loaders": "Paper", "java_only": true}], "already_here": ["Vault"]},
         "preview": {"feature": "jobs", "players": [{"player": "Sam", "before": "Miner 5", "after": "Miner 4", "note": "rounded down"}],
                     "paused": ["Dig deep"], "backup": "before-swap.zip"}}
        """#)
    }

    func testTheRoleplayPartIsReadWithAFeatureOnOnlyWhenItsStateSaysSo() throws {
        let page = try roleplay()
        XCTAssertEqual(page.on, ["money", "jobs"])
        let jobs = page.features[1]
        XCTAssertEqual(jobs.swap?.notMoved, ["Alex"])
        XCTAssertNil(jobs.swap?.to.first?.key)
        XCTAssertEqual(page.features[2].locked, "Only the owner can.")
        XCTAssertEqual(page.money.name, "Gold")
        XCTAssertEqual(page.money.maxCap, 5000)
        XCTAssertEqual(page.cards.first?.role, "Ranger")
        XCTAssertEqual(page.races.races.first?.stats["speed"], 10)
        XCTAssertEqual(page.card?.mods.first?.javaOnly, true)
        XCTAssertTrue(page.crossplay)
    }

    func testAQuestOnlyGivesTheRoleplayRewardsWhoseFeatureIsOnInTheirLimits() throws {
        let page = try roleplay()
        var form = QuestForm()
        form.title = "Dig"
        form.kind = "stat"
        form.goal = "mined stone"
        form.money = 5000
        form.rewardTitle = "  Digger  "
        form.job = "miner"
        form.jobXp = 20
        form.jobBoost = 50
        form.jobMinutes = 500
        form.spell = "fireball"
        guard case .array(let rewards)? = Community.questBody(form, page: page)["rewards"] else { return XCTFail("no rewards") }
        // Titles and magic are off here, so neither is sent.
        XCTAssertEqual(rewards.map { r -> String in
            if case .object(let o) = r, case .string(let kind)? = o["kind"] { return kind }
            return ""
        }, ["money", "job_xp", "job_pay_boost"])
        XCTAssertEqual(rewards[0], .object(["kind": .string("money"), "amount": .number(1000)]))
        guard case .object(let boost) = rewards[2] else { return XCTFail("no boost") }
        XCTAssertEqual(boost["minutes"], .number(120))
        // The agent takes a pay boost from 10% up.
        form.jobBoost = 5
        guard case .array(let low)? = Community.questBody(form, page: page)["rewards"], case .object(let small) = low[2] else { return XCTFail("no boost") }
        XCTAssertEqual(small["percent"], .number(10))
        // With nothing on, no Roleplay reward leaves the phone.
        XCTAssertEqual(Community.questBody(form)["rewards"], .array([]))
    }

    func testAJobQuestsHintNamesTheJobsThisServerHas() throws {
        let page = try roleplay()
        let hint = Community.goalHint(s, kind: "job", kinds: page.kinds, names: page.jobs)
        XCTAssertTrue(hint.contains("miner, farmer"), hint)
        // No jobs read yet: the hint ends cleanly, with no empty list.
        let none = Community.goalHint(s, kind: "job", kinds: page.kinds, names: [])
        XCTAssertFalse(none.contains(s.t("quests.goal_hint.job_names", ["names": ""])), none)
    }

    func testAWaitingRewardSaysWhatItIsItsStateAndWhatTheServerAnswered() throws {
        let line = Community.waitingLine(s, try XCTUnwrap(try roleplay().rewards.first), roles: [:])
        XCTAssertTrue(line.hasPrefix("Diamonds: "), line)
        XCTAssertTrue(line.contains(s.t("quests.reward_state.failed")), line)
        XCTAssertTrue(line.hasSuffix("Sam was offline."), line)
        // A reward the phone can't read still shows its quest and state.
        let broken = Community.waitingLine(s, try decode(WaitingReward.self, #"{"id": 1, "title": "X", "value": "not json"}"#), roles: [:])
        XCTAssertTrue(broken.hasPrefix("X: "), broken)
    }

    func testTheDownloadCardAndTheSwapPreviewSayWhatWillHappenBeforeAnythingIsDone() throws {
        let page = try roleplay()
        let card = Community.cardWords(s, try XCTUnwrap(page.card))
        for words in ["Jobs Reborn", "GPL-3.0", s.t("quests.card.java_only"), "Vault"] { XCTAssertTrue(card.contains(words), words) }
        let swap = Community.swapWords(s, try XCTUnwrap(page.preview), card: page.card)
        for words in ["before-swap.zip", "Sam", "(rounded down)", "Dig deep", "Jobs Reborn"] { XCTAssertTrue(swap.contains(words), words) }
    }

    func testRacesSendOnlyRowsWithANameOrKeyAndOnlyStatsThatMove() {
        let body = Community.racesBody(
            [Race(key: "elf", name: " Elf ", stats: ["speed": 10, "health": 0]), Race(name: "  "), Race(key: "dwarf")],
            nameTagOnly: true
        )
        guard case .array(let races)? = body["races"] else { return XCTFail("no races") }
        XCTAssertEqual(races, [
            .object(["key": .string("elf"), "name": .string("Elf"), "stats": .object(["speed": .number(10)])]),
            .object(["key": .string("dwarf"), "name": .string(""), "stats": .object([:])]),
        ])
        XCTAssertEqual(body["name_tag_only"], .bool(true))
    }

    func testTheRoleplayActionsCallTheAgentsQuestRoutes() async throws {
        let c = client()
        let page = "{\"quests\": []}"
        func check(_ i: Int, _ method: String, _ path: String, _ sent: String? = nil) {
            XCTAssertEqual(StubAgent.requests[i].request.httpMethod, method, path)
            XCTAssertEqual(StubAgent.requests[i].request.url?.path, path)
            if let sent { XCTAssertEqual(body(i), sent, path) }
        }
        StubAgent.json(page)
        _ = try await c.turnFeature(serverId: "survival", key: "money", on: true)
        check(0, "PUT", "/api/servers/survival/quests/features/money", "{\"mod\":null,\"on\":true}")
        StubAgent.json(page)
        _ = try await c.installFeature(serverId: "survival", key: "jobs", card: "c1")
        check(1, "POST", "/api/servers/survival/quests/features/jobs/install", "{\"card\":\"c1\"}")
        StubAgent.json(page)
        _ = try await c.swapFeature(serverId: "survival", key: "jobs", mod: nil, card: nil, confirm: false)
        check(2, "POST", "/api/servers/survival/quests/features/jobs/swap", "{\"card\":null,\"confirm\":false,\"mod\":null}")
        StubAgent.json(page)
        _ = try await c.applySet(serverId: "survival", key: "rpg")
        check(3, "POST", "/api/servers/survival/quests/sets/rpg")
        StubAgent.json(page)
        _ = try await c.installSet(serverId: "survival", key: "rpg", card: "c2")
        check(4, "POST", "/api/servers/survival/quests/sets/rpg/install", "{\"card\":\"c2\"}")
        StubAgent.json(page)
        _ = try await c.saveMoney(serverId: "survival", name: " Gold ", dailyCap: 500, shop: true)
        check(5, "PUT", "/api/servers/survival/quests/money", "{\"daily_cap\":500,\"name\":\"Gold\",\"shop\":true}")
        StubAgent.json(page)
        _ = try await c.moveMoney(serverId: "survival", source: "essentials")
        check(6, "POST", "/api/servers/survival/quests/money/source", "{\"confirm\":true,\"source\":\"essentials\"}")
        StubAgent.json(page)
        _ = try await c.summonBoss(serverId: "survival", boss: "dragon", player: " Sam ")
        check(7, "POST", "/api/servers/survival/quests/bosses", "{\"boss\":\"dragon\",\"player\":\"Sam\"}")
        StubAgent.json(page)
        _ = try await c.saveRaces(serverId: "survival", body: Community.racesBody([], nameTagOnly: false))
        check(8, "PUT", "/api/servers/survival/quests/races")
        StubAgent.json(page)
        _ = try await c.resetRace(serverId: "survival", uuid: "u1")
        check(9, "DELETE", "/api/servers/survival/quests/races/picks/u1")
        StubAgent.json(page)
        _ = try await c.saveBoards(serverId: "survival", names: false, sidebar: "coins", seasons: "monthly")
        check(10, "PUT", "/api/servers/survival/quests/boards", "{\"names\":false,\"seasons\":\"monthly\",\"sidebar\":\"coins\"}")
        StubAgent.json(page)
        _ = try await c.endSeason(serverId: "survival")
        check(11, "POST", "/api/servers/survival/quests/boards/season", "{\"confirm\":true}")
    }

    func testTheLeaderboardsReadWithTheirTopPlacesWhyOneIsEmptyAndPastWinners() throws {
        let page = try decode(QuestsPage.self, #"""
        {"boards": {"names": false, "sidebar": "", "seasons": "monthly", "season": 2, "started_at": 1700000000,
          "boards": [
            {"key": "quests", "name": "Quests done", "title": "Quest Champion", "reason": null,
             "top": [{"place": 1, "player": "Sam", "value": 4}, {"place": 2, "player": "Ana", "value": 1}]},
            {"key": "coins", "name": "Coins", "title": "Richest", "reason": "Turn on Money in Roleplay features to fill this board.", "top": []},
            {"key": "bounties", "name": "Bounties", "title": "Hunter", "reason": null, "top": []}],
          "sidebar_reason": null,
          "past": [{"number": 1, "started_at": 1690000000, "ended_at": 1700000000,
                    "winners": [{"board": "Quests done", "title": "Quest Champion", "player": "Sam", "value": 3}]}]}}
        """#)
        let boards = page.boards
        XCTAssertEqual(boards.season, 2)
        XCTAssertFalse(boards.names)
        XCTAssertEqual(Community.boardLine(s, boards.boards[0]), "Quests done: 1. Sam (4), 2. Ana (1)")
        XCTAssertEqual(Community.boardLine(s, boards.boards[1]), "Coins: Turn on Money in Roleplay features to fill this board.")
        XCTAssertEqual(Community.boardLine(s, boards.boards[2]), "Bounties: Nobody yet this season.")
        XCTAssertEqual(Community.pastLine(s, try XCTUnwrap(boards.past.first)), "Season 1: Sam (Quest Champion)")
        XCTAssertEqual(Community.pastLine(s, PastSeason(number: 3)), "Season 3: no winners")
        XCTAssertEqual(try decode(QuestsPage.self, "{}").boards.season, 0)
    }

    func testEveryWordTheCommunityScreensUseIsInTheTable() {
        var keys: [String] = ["mobile.start_request.started", "mobile.start_request.said_no", "page.quests", "mobile.quests.last_day_hint",
                              "mobile.quests.when_hint", "mobile.discord.hint", "mobile.discord.token_hint"]
        keys += Community.KINDS.map { "quests.kind.\($0)" }
        keys += Community.REPEATS.map { "quests.repeat_pick.\($0)" }
        keys += Community.EVENT_KINDS.map { "game_events.kind.\($0)" }
        keys += Community.REMINDERS.map { "discord.reminders.\($0)" }
        keys += (Community.SHARED_CHANNELS + Community.SERVER_CHANNELS).map { "discord.kind.\($0)" }
        keys += ["off", "on", "greyed"].map { "quests.feature.\($0)" }
        keys += ["offered", "greyed", "unknown", "in_use"].map { "quests.option.\($0)" }
        keys += ["waiting", "sending", "sent", "failed"].map { "quests.reward_state.\($0)" }
        keys += ["vanilla", "plugins", "mods", "bedrock"].map { "quests.guide.\($0)" }
        keys += ["title", "uses", "move", "not_moved", "preview_title", "preview_body", "player", "paused", "confirm", "done"].map { "quests.swap.\($0)" }
        keys += ["roleplay", "quests", "events"].map { "quests.part.\($0)" }
        keys += ["title", "season", "names", "sidebar", "sidebar_off", "seasons", "manual", "monthly", "save", "saved", "end", "end_title", "end_body", "ended"]
            .map { "quests.boards.\($0)" }
        for key in keys { XCTAssertTrue(s.has(key), key) }
    }
}
