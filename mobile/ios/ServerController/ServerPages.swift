import Core
import Foundation
import Observation

/// A reading that can fail: what was read and what went wrong the last
/// time. Screens hide `value` while `problem` is set when it is a current
/// state (players, the cards), so nothing old is shown as current.
struct PageRead<T> {
    var value: T?
    var problem: AgentError?
    var loading = false
}

/// How many events the Activity screen keeps.
private let EVENTS_KEPT = 200

/// Where the Servers tab can go: a server, one of its screens, a crash.
enum ServerRoute: Hashable {
    case server(String)
    case page(String, ServerPage)
    case crash(String, Int64)
    /// Mods, Plugins or Packs, named for the server type.
    case content(String)
    case game(String)
    case settings(String)
    /// Roleplay and Quests (the Discord bot's).
    case quests(String)
    /// Diagnose server.
    case diagnose(String)
    /// The Store tab (owner only, community servers).
    case store(String)
    /// A rented server on a host's panel.
    case rented(String)
    /// Connect a rented server (owner only).
    case connectRented
    /// The "+" on All servers.
    case add
    /// One page of adding a server on upright phones: a way (AddServer.NEW
    /// and so on) or "details" for New server's second page.
    case addPage(String)
    /// Add schedule, from Schedules on upright phones.
    case addSchedule(String)
    /// New quest, New Community event or New poll ("quest", "event", "poll"),
    /// from Roleplay and Quests on upright phones.
    case newQuest(String, String)
}

/// A server's own screens, with their titles.
enum ServerPage: String, Hashable, CaseIterable {
    case console, chat, players, performance, backups, world, schedules, events, crashes

    /// What "See the Console and Activity" lets a moderator open.
    var readsConsole: Bool { [.console, .chat, .events, .crashes].contains(self) }

    var titleKey: String { "page.\(rawValue)" }
}

/// Everything the Console, Chat, Players, Activity, Crashes and Overview
/// cards show for one server. Reads go through the person's own sign-in, so
/// the agent decides what they may see and do.
@MainActor
@Observable
final class ServerPages {
    let serverId: String
    @ObservationIgnored private let client: () -> AgentClient?
    @ObservationIgnored private let noted: (AgentError) -> Void
    /// Backups, Restore world, Schedules and Performance.
    let world: WorldPages
    /// Mods / Plugins / Packs and Game settings.
    let content: ContentPages
    /// Server settings.
    let setup: SetupPages
    /// Roleplay and Quests.
    let quests: QuestPages
    /// Diagnose server.
    let diagnose: DiagnosePage

    init(serverId: String, client: @escaping () -> AgentClient?, noted: @escaping (AgentError) -> Void,
         listChanged: @escaping () async -> Void = {}) {
        self.serverId = serverId
        self.client = client
        self.noted = noted
        world = WorldPages(serverId: serverId, client: client, noted: noted)
        content = ContentPages(serverId: serverId, client: client, noted: noted)
        setup = SetupPages(serverId: serverId, client: client, noted: noted, listChanged: listChanged)
        quests = QuestPages(serverId: serverId, client: client, noted: noted)
        diagnose = DiagnosePage(serverId: serverId, client: client, noted: noted)
    }

    // MARK: - Console

    var console = PageRead<[ConsoleLine]>()
    /// The commands sent this time, for the history menu: memory only.
    var history: [String] = []
    var asking: (command: String, reason: String)? = nil
    var commandProblem: String? = nil
    var sending = false

    func loadConsole() async {
        await load(\.console) { client, id in ConsoleBuffer.replace(try await client.consoleLog(serverId: id).lines) }
    }

    /// The running server's own command names, for the chips above the box.
    var commands: [String] = []

    func loadCommands() async {
        guard let client = client() else { return }
        // Nothing to complete is fine: the box works the same without.
        commands = (try? await client.consoleCommands(serverId: serverId).commands.map(\.name)) ?? []
    }

    /// The owner's named command buttons above the box; nil until they loaded,
    /// so the editor never starts from an empty list by mistake.
    var buttons: [CommandButton]? = nil
    var buttonsProblem: String? = nil
    var savingButtons = false

    func loadButtons() async {
        guard let client = client() else { return }
        // No buttons shown is fine: typing works the same without.
        buttons = try? await client.commandButtons(serverId: serverId).buttons
    }

    /// Saves the edit box; true once the agent took every line.
    func saveButtons(_ text: String, _ strings: Strings) async -> Bool {
        guard let client = client(), !savingButtons else { return false }
        buttonsProblem = nil
        savingButtons = true
        defer { savingButtons = false }
        do {
            buttons = try await client.saveCommandButtons(serverId: serverId, buttons: ServerListing.buttonsFrom(text)).buttons
            return true
        } catch let problem as AgentError {
            buttonsProblem = problem.message(strings)
        } catch {
            buttonsProblem = error.localizedDescription
        }
        return false
    }

    // MARK: Older logs

    var logFiles = PageRead<[LogFile]>()
    var logText = PageRead<LogFileText>()

    func loadLogFiles() async {
        await load(\.logFiles) { client, id in try await client.logFiles(serverId: id).files }
    }

    func openLog(_ name: String) async {
        logText = PageRead()
        await load(\.logText) { client, id in try await client.logFile(serverId: id, name: name) }
    }

    // MARK: Store

    /// The Store tab (owner only, agent/store.py).
    var store = PageRead<StoreView>()
    var storeSaid: Said? = nil
    var storeBusy = false

    func loadStore() async {
        await load(\.store) { client, id in try await client.store(serverId: id) }
    }

    /// True once the PC has the key, to empty the box.
    func connectStore(_ key: String, _ strings: Strings) async -> Bool {
        var saved = false
        await storeWork(strings) { client, id in
            self.store = PageRead(value: try await client.connectStore(serverId: id, key: key))
            saved = true
            return Said(text: strings.t("desktop.store.connected_note"), good: true)
        }
        return saved
    }

    /// Reads the packages back; gives the ones the app didn't make, seen for the first time.
    func checkStore(_ strings: Strings) async -> [String] {
        var remind: [String] = []
        await storeWork(strings) { client, id in
            let checked = try await client.checkStore(serverId: id)
            self.store = PageRead(value: checked)
            remind = checked.remind
            return nil
        }
        return remind
    }

    private func storeWork(_ strings: Strings, _ work: (AgentClient, String) async throws -> Said?) async {
        guard let client = client(), !storeBusy else { return }
        storeBusy = true
        storeSaid = nil
        defer { storeBusy = false }
        do {
            storeSaid = try await work(client, serverId)
        } catch let problem as AgentError {
            noted(problem)
            storeSaid = Said(text: problem.message(strings), good: false)
        } catch {}
    }

    // MARK: Server files

    /// The open folder of the server's folder (owner only).
    var files = PageRead<ServerFiles>()
    var filesSaid: Said? = nil
    var filesBusy = false
    /// A downloaded file waiting in the share sheet.
    var sharingFile: Downloaded? = nil

    func loadFiles(_ folder: String? = nil) async {
        let path = folder ?? files.value?.path ?? ""
        await load(\.files) { client, id in try await client.serverFiles(serverId: id, folder: path) }
    }

    /// Downloads one file into the app's own folder, then the share sheet
    /// (save to Files, or send it); the copy goes when the sheet closes.
    func downloadFile(_ file: String, _ strings: Strings) async {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let name = (file as NSString).lastPathComponent
        let target = folder.appendingPathComponent(name)
        await fileWork(strings) { client, id in
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            _ = try await client.downloadServerFile(serverId: id, file: file, to: target)
            self.sharingFile = Downloaded(name: name, file: target)
            return nil
        }
    }

    /// Puts `file` into the open folder; never over a file that's there.
    func uploadFile(_ file: PickedFile, _ strings: Strings) async {
        let folder = files.value?.path ?? ""
        await fileWork(strings) { client, id in
            let saved = try await client.uploadServerFile(serverId: id, folder: folder, file: file)
            await self.loadFiles()
            return Said(text: strings.t("files.uploaded", ["name": saved.name]), good: true)
        }
    }

    func finishSharingFile() {
        guard let done = sharingFile else { return }
        sharingFile = nil
        try? FileManager.default.removeItem(at: done.file.deletingLastPathComponent())
    }

    private func fileWork(_ strings: Strings, _ work: (AgentClient, String) async throws -> Said?) async {
        guard let client = client(), !filesBusy else { return }
        filesBusy = true
        filesSaid = nil
        defer { filesBusy = false }
        do {
            filesSaid = try await work(client, serverId)
        } catch let problem as AgentError {
            noted(problem)
            filesSaid = Said(text: problem.message(strings), good: false)
        } catch {
            filesSaid = Said(text: strings.t("mobile.backups.save_failed", ["reason": error.localizedDescription]), good: false)
        }
    }

    func onConsoleLine(_ line: ConsoleLine) {
        console.value = ConsoleBuffer.add(console.value ?? [], line)
    }

    func onConsoleTail(_ lines: [ConsoleLine]) {
        console = PageRead(value: ConsoleBuffer.replace(lines))
    }

    func clearConsole(_ strings: Strings) async {
        guard let client = client() else { return }
        do {
            try await client.clearConsole(serverId: serverId)
            console = PageRead(value: [])
        } catch let problem as AgentError {
            noted(problem)
            commandProblem = problem.message(strings)
        } catch {}
    }

    /// Sends `text`; true once it went, to empty the
    /// box. A risky command waits in `asking`.
    func submitCommand(_ text: String, _ strings: Strings) async -> Bool {
        guard let client = client() else { return false }
        commandProblem = nil
        sending = true
        defer { sending = false }
        do {
            switch try await ConsoleCommands(client: client, serverId: serverId).submit(text) {
            case .empty:
                return false
            case .invalid(let reason):
                if let reason = reason, !reason.isEmpty {
                    commandProblem = strings.t("mobile.error.failed", ["reason": reason])
                } else {
                    commandProblem = strings.t("mobile.console.invalid")
                }
                return false
            case .askFirst(let command, let reason):
                asking = (command: command, reason: reason)
                return false
            case .sent(let command):
                history = ConsoleCommands.remember(history, command)
                return true
            }
        } catch let problem as AgentError {
            noted(problem)
            commandProblem = problem.message(strings)
            return false
        } catch {
            return false
        }
    }

    /// After the person said yes to the agent's reason for `command`.
    func confirmCommand(_ command: String, _ strings: Strings) async -> Bool {
        asking = nil
        guard let client = client() else { return false }
        sending = true
        defer { sending = false }
        do {
            _ = try await ConsoleCommands(client: client, serverId: serverId).confirmed(command)
            history = ConsoleCommands.remember(history, command)
            return true
        } catch let problem as AgentError {
            noted(problem)
            commandProblem = problem.message(strings)
            return false
        } catch {
            return false
        }
    }

    // MARK: - Chat

    var chat = PageRead<[ChatMessage]>()
    var chatRunning: Bool? = nil
    var chatProblem: String? = nil
    var chatSending = false

    func loadChat() async {
        await load(\.chat) { [weak self] client, id in
            let log = try await client.chat(serverId: id)
            self?.chatRunning = log.running
            return ChatBuffer.replace(log.messages)
        }
    }

    func onChat(_ message: ChatMessage) {
        chat.value = ChatBuffer.add(chat.value ?? [], message)
    }

    func sendChat(_ text: String, _ strings: Strings) async -> Bool {
        let message = String(text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(ChatBuffer.MAX_LENGTH))
        guard !message.isEmpty, let client = client() else { return false }
        chatProblem = nil
        chatSending = true
        defer { chatSending = false }
        do {
            try await client.sendChat(serverId: serverId, message: message)
            return true
        } catch let problem as AgentError {
            noted(problem)
            chatProblem = problem.message(strings)
            return false
        } catch {
            return false
        }
    }

    // MARK: - Players

    var players = PageRead<PlayersPage>()
    /// "kick:Steve" while that button is being sent.
    var playerBusy: String? = nil
    var playerProblem: String? = nil
    /// The buttons pressed here, newest first, as the agent last described them.
    var pressed: [PlayerAction] = []

    func loadPlayers() async {
        await load(\.players) { client, id in try await client.players(serverId: id) }
    }

    /// Players by hour of the day. Nil until read, and the card stays hidden if it can't be.
    private(set) var hours: PlayerHours? = nil

    func loadHours() async {
        guard let client = client() else { return }
        hours = try? await client.playerHours(serverId: serverId)
    }

    /// What was sent to the server: this phone's own presses first, then
    /// the agent's list, each once.
    var recentActions: [PlayerAction] {
        let mine = Set(pressed.map(\.id))
        return Array((pressed + (players.value?.actions ?? []).filter { !mine.contains($0.id) }).prefix(10))
    }

    func playerAction(_ action: String, name: String, reason: String?, _ strings: Strings) async {
        // One press at a time, so the same kick or ban can't go twice.
        guard let client = client(), playerBusy == nil else { return }
        let mine = "\(action):\(name)"
        playerBusy = mine
        playerProblem = nil
        let confirm = PlayerActions.CONFIRM.contains(action)
        do {
            let result = try await client.playerAction(
                serverId: serverId, action: action, name: name,
                reason: confirm ? reason : nil, confirm: confirm
            )
            track(result.action)
            playerBusy = nil
            let id = serverId
            let watch = PlayerActionWatch { actionId in
                try await client.playerActionStatus(serverId: id, actionId: actionId).action
            }
            let last = await watch.follow(result.action)
            track(last)
        } catch let problem as AgentError {
            noted(problem)
            playerProblem = problem.message(strings)
        } catch {}
        // Another action may have started while this one was followed.
        if playerBusy == mine { playerBusy = nil }
        await loadPlayers()
    }

    private func track(_ action: PlayerAction) {
        pressed = Array(([action] + pressed.filter { $0.id != action.id }).prefix(10))
    }

    // MARK: - Linked accounts and whitelist help

    /// Nil until read, and while it can't be (no Players permission, an older agent).
    private(set) var links: DiscordLinks? = nil
    private(set) var whitelist: WhitelistHelp? = nil

    /// Read beside the players for someone with Players; they are personal data.
    func loadCommunity() async {
        guard let client = client() else { return }
        links = try? await client.discordLinks(serverId: serverId)
        whitelist = try? await client.whitelistHelp(serverId: serverId)
    }

    func unlink(_ uuid: String, _ strings: Strings) async {
        await answer("unlink:\(uuid)", strings) { [weak self] client, id in
            self?.links = try await client.unlink(serverId: id, uuid: uuid)
        }
    }

    func answerLink(_ requestId: Int64, approve: Bool, uuid: String?, _ strings: Strings) async {
        await answer("link:\(requestId)", strings) { [weak self] client, id in
            self?.links = try await client.answerLinkRequest(serverId: id, requestId: requestId, approve: approve, uuid: uuid)
        }
    }

    /// Approve sends the whitelist command, followed like a player button until the console says so.
    func answerForm(_ formId: Int64, approve: Bool, _ strings: Strings) async {
        var sent: WhitelistHelp? = nil
        await answer("form:\(formId)", strings) { [weak self] client, id in
            sent = try await client.answerWhitelistForm(serverId: id, formId: formId, approve: approve)
            self?.whitelist = sent
        }
        await follow(sent)
    }

    /// Allow sends the IP whitelist add-on's command, followed the same way.
    func answerAddress(_ addressId: Int64, allow: Bool, _ strings: Strings) async {
        var sent: WhitelistHelp? = nil
        await answer("address:\(addressId)", strings) { [weak self] client, id in
            sent = try await client.answerAddress(serverId: id, addressId: addressId, allow: allow)
            self?.whitelist = sent
        }
        await follow(sent)
    }

    func removeAddress(_ addressId: Int64, _ strings: Strings) async {
        await answer("address:\(addressId)", strings) { [weak self] client, id in
            self?.whitelist = try await client.removeAddress(serverId: id, addressId: addressId)
        }
    }

    /// Follows the command an answer sent, once the buttons are free again.
    private func follow(_ help: WhitelistHelp?) async {
        guard let sent = help?.action, let client = client() else { return }
        track(sent)
        let id = serverId
        let watch = PlayerActionWatch { actionId in
            try await client.playerActionStatus(serverId: id, actionId: actionId).action
        }
        track(await watch.follow(sent))
    }

    /// One answer at a time, in `playerBusy`; what went wrong in `playerProblem`.
    private func answer(_ busy: String, _ strings: Strings, _ call: (AgentClient, String) async throws -> Void) async {
        guard let client = client(), playerBusy == nil else { return }
        playerBusy = busy
        playerProblem = nil
        do {
            try await call(client, serverId)
        } catch let problem as AgentError {
            noted(problem)
            playerProblem = problem.message(strings)
        } catch {}
        playerBusy = nil
    }

    // MARK: - Activity

    var events = PageRead<[EventRow]>()

    func loadEvents() async {
        await load(\.events) { client, id in try await client.events(serverId: id, limit: EVENTS_KEPT).events }
    }

    /// A live event for this server (or the PC itself), newest first.
    func onEvent(_ row: EventRow) {
        guard let list = events.value else { return }
        if let server = row.serverId, server != serverId { return }
        events.value = Array(([row] + list).prefix(EVENTS_KEPT))
    }

    // MARK: - Crashes

    var crashes = PageRead<[Crash]>()
    var crash = PageRead<Crash>()

    func loadCrashes() async {
        await load(\.crashes) { client, id in try await client.crashes(serverId: id).crashes }
    }

    func openCrash(_ crashId: Int64) async {
        if crash.value?.id != crashId { crash = PageRead() }
        await load(\.crash) { client, id in try await client.crash(serverId: id, crashId: crashId) }
    }

    // MARK: - Overview cards

    var join = PageRead<JoinInfo>()
    var suggestions = PageRead<Recommendations>()
    var checklist = PageRead<Checklist>()
    var cardProblem: String? = nil

    func loadCards() async {
        await load(\.suggestions) { client, id in try await client.recommendations(serverId: id) }
        await load(\.checklist) { client, id in try await client.gettingStarted(serverId: id) }
        // Last: it can take a few seconds while the PC asks Tailscale.
        await load(\.join) { client, id in try await client.join(serverId: id) }
    }

    func suggestion(_ recId: String, _ action: String, _ strings: Strings) async {
        guard let client = client() else { return }
        cardProblem = nil
        do {
            suggestions = PageRead(value: try await client.recommendationAction(serverId: serverId, recId: recId, action: action))
        } catch let problem as AgentError {
            noted(problem)
            cardProblem = problem.message(strings)
        } catch {}
    }

    func hideChecklist(_ strings: Strings) async {
        guard let client = client() else { return }
        cardProblem = nil
        do {
            checklist = PageRead(value: try await client.hideGettingStarted(serverId: serverId))
        } catch let problem as AgentError {
            noted(problem)
            cardProblem = problem.message(strings)
        } catch {}
    }

    // MARK: - Reading

    /// Reads with `call` into the `PageRead` at `path`: loading, then the
    /// value, or the problem (keeping what was there, so each screen
    /// decides whether it may still show it).
    private func load<T>(
        _ path: ReferenceWritableKeyPath<ServerPages, PageRead<T>>,
        _ call: (AgentClient, String) async throws -> T
    ) async {
        guard let client = client() else { return }
        self[keyPath: path].loading = true
        do {
            let value = try await call(client, serverId)
            self[keyPath: path] = PageRead(value: value)
        } catch let problem as AgentError {
            noted(problem)
            self[keyPath: path].problem = problem
            self[keyPath: path].loading = false
        } catch {
            self[keyPath: path].loading = false
        }
    }
}
