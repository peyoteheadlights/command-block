import Core
import Foundation
import Observation

/// One server's Roleplay and Quests (mirrors QuestPages.kt): the quests and
/// their board, "done" claims to approve, ideas from /quest suggest, a new
/// quest, the Community events with their attendance, new ones, the polls, and the
/// Roleplay features with their Money, Boss events and Races. The agent checks every
/// value and the "Manage quests" (and for turning features on or off, "Manage mods") permission again.
@MainActor
@Observable
final class QuestPages {
    let serverId: String
    @ObservationIgnored private let client: () -> AgentClient?
    @ObservationIgnored private let noted: (AgentError) -> Void

    init(serverId: String, client: @escaping () -> AgentClient?, noted: @escaping (AgentError) -> Void) {
        self.serverId = serverId
        self.client = client
        self.noted = noted
    }

    private(set) var page = PageRead<QuestsPage>()
    private(set) var events = PageRead<EventsPage>()
    /// "end:3", "claim:4", "make" while that button works.
    private(set) var busy: String? = nil
    var problem: String? = nil
    /// What the agent said was wrong with the new quest, kept by the form.
    var formProblem: String? = nil
    /// The new quest's form, kept here so an idea's Make it can fill it from the page.
    var form = QuestForm()
    /// The one claim screenshot shown (claim id and the picture's bytes);
    /// showing another lets this one go, so a long session keeps one picture.
    var screenshot: (claimId: Int64, data: Data)? = nil
    /// What a Save, Move or Summon did, shown until the next button.
    private(set) var note: String? = nil
    /// The feature key and mod of the Mod used preview that's open.
    @ObservationIgnored private var swapping: (key: String, mod: String?)? = nil

    func load() async {
        guard let client = client() else { return }
        page.loading = true
        events.loading = true
        do {
            page = PageRead(value: try await client.quests(serverId: serverId))
        } catch let problem as AgentError {
            noted(problem)
            page.problem = problem
            page.loading = false
        } catch {
            page.loading = false
        }
        do {
            events = PageRead(value: try await client.questEvents(serverId: serverId))
        } catch let problem as AgentError {
            noted(problem)
            events.problem = problem
            events.loading = false
        } catch {
            events.loading = false
        }
    }

    /// True once the agent made it, to empty the form.
    func make(_ form: QuestForm, _ strings: Strings) async -> Bool {
        var made = false
        formProblem = nil
        await work("make", strings) { [weak self] client, id in
            do {
                self?.page = PageRead(value: try await client.makeQuest(serverId: id, form: form, page: self?.page.value))
                made = true
            } catch let refused as AgentError {
                guard case .failed = refused else { throw refused }
                self?.formProblem = refused.message(strings)
            }
        }
        return made
    }

    func end(_ questId: Int64, _ strings: Strings) async {
        await work("end:\(questId)", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.endQuest(serverId: id, questId: questId))
        }
    }

    func answerClaim(_ claimId: Int64, approve: Bool, _ strings: Strings) async {
        await work("claim:\(claimId)", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.answerClaim(serverId: id, claimId: claimId, approve: approve))
        }
    }

    func turnDown(_ ideaId: Int64, _ strings: Strings) async {
        await work("idea:\(ideaId)", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.turnDownIdea(serverId: id, ideaId: ideaId))
        }
    }

    func dismissSuggested(_ key: String, _ strings: Strings) async {
        await work("suggested:\(key)", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.dismissSuggested(serverId: id, key: key))
        }
    }

    func giveGuide(_ on: Bool, _ strings: Strings) async {
        await work("guide", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.giveGuide(serverId: id, on: on))
        }
    }

    /// `text` nil marks the section looked at; "" goes back to Command Block's words.
    func editGuide(_ key: String, _ text: String?, _ strings: Strings) async {
        await work("guide:\(key)", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.editGuide(serverId: id, key: key, text: text))
        }
    }

    func letPlayersSuggest(_ on: Bool, _ strings: Strings) async {
        await work("ideas", strings) { [weak self] client, id in
            self?.page = PageRead(value: try await client.letPlayersSuggest(serverId: id, on: on))
        }
    }

    func showScreenshot(_ claimId: Int64, _ strings: Strings) async {
        await work("shot:\(claimId)", strings) { [weak self] client, id in
            let shot = try await client.claimScreenshot(serverId: id, claimId: claimId)
            if let data = Data(base64Encoded: shot.image) {
                self?.screenshot = (claimId: claimId, data: data)
            } else {
                self?.problem = strings.t("quests.screenshot_unreadable")
            }
        }
    }

    /// Turning on may bring back a download card instead; `mod` picks one of the feature's options.
    func turnFeature(_ key: String, on: Bool, mod: String? = nil, _ strings: Strings) async {
        await quests("feature:\(key)", strings) { client, id in try await client.turnFeature(serverId: id, key: key, on: on, mod: mod) }
    }

    func applySet(_ key: String, _ strings: Strings) async {
        await quests("set:\(key)", strings) { client, id in try await client.applySet(serverId: id, key: key) }
    }

    /// Install on the download card: a whole starter set's, or one feature's.
    func install(_ card: DownloadCard, _ strings: Strings) async {
        closeDialog()
        await quests("install", strings) { client, id in
            if let set = card.set { return try await client.installSet(serverId: id, key: set, card: card.id) }
            return try await client.installFeature(serverId: id, key: card.feature, card: card.id)
        }
    }

    /// Asks for the Mod used preview; nothing moves until `swap`.
    func previewSwap(_ key: String, mod: String?, _ strings: Strings) async {
        await quests("swap:\(key)", strings) { [weak self] client, id in
            let read = try await client.swapFeature(serverId: id, key: key, mod: mod, card: nil, confirm: false)
            self?.swapping = (key, mod)
            return read
        }
    }

    func swap(_ strings: Strings) async {
        guard let swapping else { return }
        let (key, mod) = swapping
        let card = page.value?.card?.id
        closeDialog()
        await quests("swap:\(key)", strings) { [weak self] client, id in
            let done = try await client.swapFeature(serverId: id, key: key, mod: mod, card: card, confirm: true)
            self?.swapping = nil
            if let swapped = done.swapped {
                self?.note = strings.t("quests.swap.done", ["to": swapped.to, "moved": swapped.moved, "again": swapped.again])
            }
            return done
        }
    }

    /// Cancel on the download card or the Mod used preview: nothing was downloaded or moved.
    func forget() {
        swapping = nil
        closeDialog()
    }

    /// Closes the card or preview, so a problem from the agent shows on the page behind it.
    private func closeDialog() {
        page.value?.card = nil
        page.value?.preview = nil
        page.value?.skipped = nil
    }

    func saveMoney(name: String, dailyCap: Int, shop: Bool, _ strings: Strings) async {
        await quests("money", strings) { [weak self] client, id in
            let read = try await client.saveMoney(serverId: id, name: name, dailyCap: dailyCap, shop: shop)
            self?.note = strings.t("quests.money.saved")
            return read
        }
    }

    /// Only after the owner confirmed: the coins leave the scoreboard.
    func moveMoney(_ source: String, name: String, _ strings: Strings) async {
        await quests("money:move", strings) { [weak self] client, id in
            let read = try await client.moveMoney(serverId: id, source: source)
            self?.note = strings.t("quests.money.moved", ["count": read.moved?.moved ?? 0, "name": name])
            return read
        }
    }

    func saveBoards(names: Bool, sidebar: String, seasons: String, _ strings: Strings) async {
        await quests("boards", strings) { [weak self] client, id in
            let read = try await client.saveBoards(serverId: id, names: names, sidebar: sidebar, seasons: seasons)
            self?.note = strings.t("quests.boards.saved")
            return read
        }
    }

    /// Only after the owner confirmed: place 1 on each board gets its title, then the boards restart.
    func endSeason(_ strings: Strings) async {
        await quests("boards:end", strings) { [weak self] client, id in
            let read = try await client.endSeason(serverId: id)
            self?.note = strings.t("quests.boards.ended")
            return read
        }
    }

    func summonBoss(_ boss: String, player: String, _ strings: Strings) async {
        await quests("boss", strings) { client, id in try await client.summonBoss(serverId: id, boss: boss, player: player) }
    }

    func saveRaces(_ races: [Race], nameTagOnly: Bool, _ strings: Strings) async {
        await quests("races", strings) { [weak self] client, id in
            let read = try await client.saveRaces(serverId: id, body: Community.racesBody(races, nameTagOnly: nameTagOnly))
            self?.note = strings.t("quests.races.saved")
            return read
        }
    }

    func resetRace(_ uuid: String, _ strings: Strings) async {
        await quests("race:\(uuid)", strings) { client, id in try await client.resetRace(serverId: id, uuid: uuid) }
    }

    /// A button whose answer is the whole Roleplay and Quests page.
    private func quests(_ name: String, _ strings: Strings, _ call: @escaping (AgentClient, String) async throws -> QuestsPage) async {
        await work(name, strings) { [weak self] client, id in
            self?.page = PageRead(value: try await call(client, id))
        }
    }

    /// What the agent said was wrong with the new Community event or poll ("event" or "poll").
    var eventProblem: (which: String, text: String)? = nil

    /// True once the agent made it, to empty the form. A time that can't be read says so here.
    func makeEvent(_ form: EventForm, _ strings: Strings) async -> Bool {
        await made("event", Community.eventBody(form), strings) { client, id, body in
            try await client.makeEvent(serverId: id, body: body)
        }
    }

    func makePoll(_ form: PollForm, _ strings: Strings) async -> Bool {
        await made("poll", Community.pollBody(form), strings) { client, id, body in
            try await client.makePoll(serverId: id, body: body)
        }
    }

    private func made(_ which: String, _ body: [String: JSONValue]?, _ strings: Strings,
                      _ call: @escaping (AgentClient, String, [String: JSONValue]) async throws -> EventsPage) async -> Bool {
        guard let body else {
            eventProblem = (which, strings.t("mobile.quests.when_hint"))
            return false
        }
        var made = false
        eventProblem = nil
        await work("make:\(which)", strings) { [weak self] client, id in
            do {
                self?.events = PageRead(value: try await call(client, id, body))
                made = true
            } catch let refused as AgentError {
                guard case .failed = refused else { throw refused }
                self?.eventProblem = (which, refused.message(strings))
            }
        }
        return made
    }

    func callOff(_ eventId: Int64, _ strings: Strings) async {
        await work("event:\(eventId)", strings) { [weak self] client, id in
            self?.events = PageRead(value: try await client.callOffEvent(serverId: id, eventId: eventId))
        }
    }

    func approve(_ eventId: Int64, _ strings: Strings) async {
        await work("event:\(eventId)", strings) { [weak self] client, id in
            self?.events = PageRead(value: try await client.approveAttendance(serverId: id, eventId: eventId))
        }
    }

    func fix(_ eventId: Int64, _ discordId: String, attended: Bool, _ strings: Strings) async {
        await work("fix:\(eventId):\(discordId)", strings) { [weak self] client, id in
            self?.events = PageRead(value: try await client.fixAttendance(serverId: id, eventId: eventId, discordId: discordId, attended: attended))
        }
    }

    func closePoll(_ pollId: Int64, _ strings: Strings) async {
        await work("poll:\(pollId)", strings) { [weak self] client, id in
            self?.events = PageRead(value: try await client.closePoll(serverId: id, pollId: pollId))
        }
    }

    /// One button at a time; what went wrong stays in `problem`.
    private func work(_ name: String, _ strings: Strings, _ call: (AgentClient, String) async throws -> Void) async {
        guard let client = client(), busy == nil else { return }
        busy = name
        problem = nil
        note = nil
        do {
            try await call(client, serverId)
        } catch let refused as AgentError {
            noted(refused)
            problem = refused.message(strings)
        } catch {}
        busy = nil
    }
}
