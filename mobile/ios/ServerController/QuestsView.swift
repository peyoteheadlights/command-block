import Core
import ImageIO
import SwiftUI
import UIKit

/// A button waiting for "yes": end a quest or call off an event.
private struct Ending: Identifiable {
    let kind: String
    let id: Int64
    let title: String
}

/// Roleplay and Quests for the owner and people with "Manage quests"
/// (mirrors Quests.kt): the quests going on (joined in Discord), claims to
/// approve with their screenshot, ideas from /quest suggest, a new quest,
/// then the Community events with who came, the polls, and a new Community
/// event and poll, then the Roleplay features.
struct QuestsView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var ending: Ending?
    @State private var asking: RoleplayAsk?

    private var quests: QuestPages { model.pages(serverId).quests }
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let quests = self.quests
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("page.quests")) { palette in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if compact {
                        PageTitle(title: model.t("page.quests"), palette: palette)
                    }
                    if let problem = quests.problem {
                        ProblemRow(text: problem, palette: palette)
                    }
                    if let note = quests.note {
                        Text(hiding: note).foregroundStyle(palette.accentInk)
                    }
                    if let problem = quests.page.problem {
                        ProblemCard(problem: problem, palette: palette) { await quests.load() }
                    } else if let page = quests.page.value {
                        if compact {
                            // The board's order: what waits for the owner first.
                            claimsPart(quests, page, palette)
                            questListPart(quests, page, palette)
                            newLink("quests.new", "quest", palette)
                            ideasPart(quests, page, palette)
                        } else {
                            GuideBox(page: page, palette: palette)
                            QuestHeading(text: model.t("quests.part.quests"), palette: palette)
                            questListPart(quests, page, palette)
                            claimsPart(quests, page, palette)
                            ideasPart(quests, page, palette)
                            playerGuide(quests, page.playerGuide, palette)
                            NewQuestCard(quests: quests, page: page, form: formBinding(quests), palette: palette)
                            waitingRewards(page, palette)
                        }
                    } else {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                    if !compact {
                        QuestHeading(text: model.t("quests.part.events"), palette: palette)
                    }
                    if let problem = quests.events.problem {
                        ProblemCard(problem: problem, palette: palette) { await quests.load() }
                    } else if let events = quests.events.value {
                        eventsPart(quests, events, roles: quests.page.value?.roleNames ?? [:], palette)
                        if compact {
                            newLink("game_events.new", "event", palette)
                            pollsPart(quests, events, palette)
                            newLink("game_events.new_poll", "poll", palette)
                        } else {
                            pollsPart(quests, events, palette)
                            NewEventCard(quests: quests, events: events, page: quests.page.value, palette: palette)
                            NewPollCard(quests: quests, palette: palette)
                        }
                    }
                    if let page = quests.page.value {
                        if compact {
                            waitingRewards(page, palette)
                            playerGuide(quests, page.playerGuide, palette)
                        }
                        RoleplayPart(quests: quests, page: page, palette: palette) { asking = $0 }
                    }
                }
                .padding(16)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .refreshable { await quests.load() }
            .alert(
                ending.map { model.t("\($0.kind)_title", ["title": $0.title]) } ?? "",
                isPresented: Binding(get: { ending != nil }, set: { if !$0 { ending = nil } }),
                presenting: ending,
                actions: { e in
                    Button(model.t(e.kind), role: .destructive) {
                        let strings = model.strings
                        Task {
                            if e.kind == "quests.end" { await quests.end(e.id, strings) } else { await quests.callOff(e.id, strings) }
                        }
                    }
                    Button(model.t("mobile.common.cancel"), role: .cancel) {}
                },
                message: { e in Text(model.t("\(e.kind)_body")) }
            )
            .alert(
                askTitle(asking),
                isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                presenting: asking,
                actions: { ask in
                    Button(model.t(askButton(ask)), role: .destructive) {
                        switch ask {
                        case .turnOff(let key, _): run { await $0.turnFeature(key, on: false, $1) }
                        case .moveMoney(let key, let name): run { await $0.moveMoney(key, name: name, $1) }
                        case .endSeason: run { await $0.endSeason($1) }
                        }
                    }
                    Button(model.t("mobile.common.cancel"), role: .cancel) {}
                },
                message: { ask in
                    switch ask {
                    case .turnOff: Text(model.t("quests.feature.off_body"))
                    case .moveMoney(_, let name): Text(model.t("quests.money.move_body", ["name": name]))
                    case .endSeason: Text(model.t("quests.boards.end_body"))
                    }
                }
            )
            .sheet(isPresented: Binding(
                get: { quests.page.value?.card != nil || quests.page.value?.preview != nil },
                set: { if !$0 { quests.forget() } }
            )) {
                if let page = quests.page.value {
                    RoleplayDialog(quests: quests, page: page, palette: palette)
                }
            }
        }
        .task(id: serverId) { await quests.load() }
    }

    private func askTitle(_ ask: RoleplayAsk?) -> String {
        switch ask {
        case .turnOff(_, let name): return model.t("quests.feature.off_title", ["name": name])
        case .moveMoney(_, let name): return model.t("quests.money.move_title", ["name": name])
        case .endSeason: return model.t("quests.boards.end_title")
        case nil: return ""
        }
    }

    private func askButton(_ ask: RoleplayAsk) -> String {
        switch ask {
        case .turnOff: return "quests.feature.turn_off"
        case .moveMoney: return "quests.money.move"
        case .endSeason: return "quests.boards.end"
        }
    }

    // MARK: - Quests

    /// A big "New ..." button that opens its form as its own page.
    private func newLink(_ key: String, _ which: String, _ palette: Palette) -> some View {
        NavigationLink(value: ServerRoute.newQuest(serverId, which)) {
            Label(model.t(key), systemImage: CbIcon.plus)
        }
        .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
    }

    /// Copies an idea into the new quest; on upright phones its page opens too.
    private func fill(_ quests: QuestPages, _ change: (inout QuestForm) -> Void) {
        change(&quests.form)
        if compact { model.serversPath.append(.newQuest(serverId, "quest")) }
    }

    @ViewBuilder
    private func waitingRewards(_ page: QuestsPage, _ palette: Palette) -> some View {
        if model.technical && !page.rewards.isEmpty {
            QuestHeading(text: model.t("quests.rewards_waiting"), palette: palette)
            CardBox(palette: palette) {
                ForEach(page.rewards) { reward in
                    Hint(text: Community.waitingLine(model.strings, reward, roles: page.roleNames, money: page.money.name), palette: palette)
                }
            }
        }
    }

    /// The quests going on, then the chains they make.
    @ViewBuilder
    private func questListPart(_ quests: QuestPages, _ page: QuestsPage, _ palette: Palette) -> some View {
        let roles = page.roleNames
        let busy = quests.busy != nil
        if !page.bot {
            Hint(text: model.t("quests.no_bot"), palette: palette)
        }
        QuestHeading(text: model.t("quests.list"), palette: palette)
        if page.quests.isEmpty {
            EmptyCard(title: model.t("quests.none"), palette: palette)
        }
        ForEach(page.quests) { quest in
            CardBox(palette: palette) {
                Text(hiding: "\(quest.id). \(quest.title)")
                    .font(.headline)
                    .foregroundStyle(palette.textPrimary)
                Hint(text: Community.questLine(model.strings, quest, roles: roles, money: page.money.name), palette: palette)
                if !quest.details.trimmingCharacters(in: .whitespaces).isEmpty {
                    Hint(text: quest.details, palette: palette)
                }
                if !quest.story.isEmpty {
                    Hint(text: model.t("quests.story_told", ["story": quest.story]), palette: palette)
                }
                if let goal = Community.goalLine(model.strings, quest) {
                    ProgressView(value: Double(min(quest.total ?? 0, quest.count)), total: Double(max(quest.count, 1)))
                    Hint(text: goal, palette: palette)
                }
                Hint(text: Community.membersLine(model.strings, quest), palette: palette)
                if let paused = quest.paused {
                    Text(hiding: paused).font(.footnote).foregroundStyle(palette.tone(.warning))
                }
                Presses(presses: [
                    Press(title: model.t("quests.end"), danger: true, enabled: !busy) {
                        ending = Ending(kind: "quests.end", id: quest.id, title: quest.title)
                    },
                ], palette: palette)
            }
        }
        if !page.chains.isEmpty {
            QuestHeading(text: model.t("quests.chains"), palette: palette)
            CardBox(palette: palette) {
                ForEach(page.chains) { step in
                    Text(hiding: Community.chainLine(model.strings, step)).foregroundStyle(palette.textPrimary)
                }
            }
        }
    }

    @ViewBuilder
    private func claimsPart(_ quests: QuestPages, _ page: QuestsPage, _ palette: Palette) -> some View {
        if !page.claims.isEmpty {
            QuestHeading(text: model.t("quests.claims"), palette: palette)
        }
        ForEach(page.claims) { claim in
            CardBox(palette: palette) {
                Text(model.t("quests.claim", ["name": claim.discordName, "title": claim.title]))
                    .foregroundStyle(palette.textPrimary)
                if let note = claim.note, !note.isEmpty {
                    Hint(text: note, palette: palette)
                }
                if let shot = quests.screenshot, shot.claimId == claim.id {
                    Screenshot(data: shot.data, palette: palette)
                }
                Presses(presses: claimPresses(quests, claim), palette: palette)
            }
        }
    }

    /// Ideas from players and suggested quests; Make it and Add copy one into the new quest.
    @ViewBuilder
    private func ideasPart(_ quests: QuestPages, _ page: QuestsPage, _ palette: Palette) -> some View {
        let busy = quests.busy != nil
        CardBox(palette: palette) {
            Toggle(model.t("quests.player_ideas"), isOn: Binding(
                get: { page.playerIdeas },
                set: { on in Task { await quests.letPlayersSuggest(on, model.strings) } }
            ))
            .disabled(quests.busy != nil)
        }
        if !page.suggestions.isEmpty {
            QuestHeading(text: model.t("quests.ideas"), palette: palette)
        }
        ForEach(page.suggestions) { idea in
            CardBox(palette: palette) {
                Text(hiding: idea.title).foregroundStyle(palette.textPrimary)
                Hint(text: model.t("quests.idea_from", ["name": idea.discordName, "details": idea.details]), palette: palette)
                Presses(presses: [
                    Press(title: model.t("quests.make_it"), enabled: !busy) {
                        fill(quests) { form in
                            form.title = idea.title
                            form.details = idea.details
                            form.suggestionId = idea.id
                        }
                    },
                    Press(title: model.t("quests.turn_down"), enabled: !busy) { run { await $0.turnDown(idea.id, $1) } },
                ], palette: palette)
            }
        }
        if !page.suggested.isEmpty {
            QuestHeading(text: model.t("quests.suggested"), palette: palette)
            if !compact {
                Hint(text: model.t("quests.suggested_intro"), palette: palette)
            }
        }
        ForEach(page.suggested) { s in
            CardBox(palette: palette) {
                Text(hiding: s.title).foregroundStyle(palette.textPrimary)
                Hint(text: model.t("quests.suggested_from", ["name": s.from, "details": s.details]), palette: palette)
                Presses(presses: [
                    Press(title: model.t("quests.add"), enabled: !busy) {
                        fill(quests) { form in
                            form.title = s.title
                            form.details = s.details
                            form.kind = s.kind
                            form.goal = s.goal
                            form.count = s.count
                            form.repeatEvery = s.repeatEvery
                            form.suggestionId = nil
                        }
                    },
                    Press(title: model.t("quests.dismiss"), enabled: !busy) { run { await $0.dismissSuggested(s.key, $1) } },
                ], palette: palette)
            }
        }
    }

    @ViewBuilder
    private func playerGuide(_ quests: QuestPages, _ guide: PlayerGuide, _ palette: Palette) -> some View {
        QuestHeading(text: model.t("quests.book.title"), palette: palette)
        CardBox(palette: palette) {
            if !compact {
                Hint(text: model.t("quests.book.intro"), palette: palette)
            }
            Toggle(model.t("quests.book.on"), isOn: Binding(
                get: { guide.on },
                set: { on in Task { await quests.giveGuide(on, model.strings) } }
            ))
            .disabled(quests.busy != nil || (guide.whyNot != nil && !guide.on))
            if let why = guide.whyNot {
                Hint(text: why, palette: palette)
            }
        }
        if guide.on {
            ForEach(guide.sections) { section in
                GuideSectionCard(section: section, busy: quests.busy != nil, palette: palette) { text in
                    run { await $0.editGuide(section.key, text, $1) }
                }
            }
        }
    }

    private func claimPresses(_ quests: QuestPages, _ claim: QuestClaim) -> [Press] {
        let busy = quests.busy != nil
        var presses = [
            Press(title: model.t("quests.approve"), enabled: !busy) { run { await $0.answerClaim(claim.id, approve: true, $1) } },
            Press(title: model.t("quests.refuse"), enabled: !busy) { run { await $0.answerClaim(claim.id, approve: false, $1) } },
        ]
        if claim.screenshot != nil && quests.screenshot?.claimId != claim.id {
            presses.append(Press(title: model.t("quests.see_screenshot"), enabled: !busy) { run { await $0.showScreenshot(claim.id, $1) } })
        }
        return presses
    }

    // MARK: - Events and polls

    @ViewBuilder
    private func eventsPart(_ quests: QuestPages, _ events: EventsPage, roles: [String: String], _ palette: Palette) -> some View {
        let busy = quests.busy != nil
        QuestHeading(text: model.t("game_events.list"), palette: palette)
        if events.events.isEmpty {
            EmptyCard(title: model.t("game_events.none"), palette: palette)
        }
        ForEach(events.events) { event in
            CardBox(palette: palette) {
                Text(hiding: event.title)
                    .font(.headline)
                    .foregroundStyle(palette.textPrimary)
                Hint(text: Community.eventLine(model.strings, event, roles: roles), palette: palette)
                if !event.details.trimmingCharacters(in: .whitespaces).isEmpty {
                    Hint(text: event.details, palette: palette)
                }
                Hint(text: Community.answersLine(model.strings, event), palette: palette)
                if Community.canCallOff(event) {
                    Presses(presses: [
                        Press(title: model.t("game_events.call_off"), danger: true, enabled: !busy) {
                            ending = Ending(kind: "game_events.call_off", id: event.id, title: event.title)
                        },
                    ], palette: palette)
                }
                if Community.ATTENDANCE_STATES.contains(event.state) {
                    whoCame(quests, event, palette)
                }
            }
        }
    }

    @ViewBuilder
    private func pollsPart(_ quests: QuestPages, _ events: EventsPage, _ palette: Palette) -> some View {
        let busy = quests.busy != nil
        QuestHeading(text: model.t("game_events.polls"), palette: palette)
        if events.polls.isEmpty {
            EmptyCard(title: model.t("game_events.no_polls"), palette: palette)
        }
        ForEach(events.polls) { poll in
            CardBox(palette: palette) {
                Text(hiding: poll.question).foregroundStyle(palette.textPrimary)
                Hint(text: Community.pollCounts(poll), palette: palette)
                Hint(text: Community.pollState(model.strings, poll), palette: palette)
                if poll.open {
                    Presses(presses: [
                        Press(title: model.t("game_events.close_poll"), enabled: !busy) { run { await $0.closePoll(poll.id, $1) } },
                    ], palette: palette)
                }
            }
        }
    }

    /// Who came: ticks, changeable for 7 days after the end; Approve for a list to OK.
    @ViewBuilder
    private func whoCame(_ quests: QuestPages, _ event: GameEvent, _ palette: Palette) -> some View {
        let hint = event.state == "approving" ? "game_events.approve_hint" : "game_events.fix_hint"
        if event.attendance.isEmpty {
            Hint(text: model.t("game_events.nobody"), palette: palette)
        } else if !compact {
            Hint(text: model.t(hint), palette: palette)
        }
        ForEach(event.attendance) { person in
            Toggle(Community.personLine(model.strings, person), isOn: Binding(
                get: { person.attended },
                set: { on in run { await $0.fix(event.id, person.discordId, attended: on, $1) } }
            ))
            .disabled(!event.fixable || quests.busy != nil)
        }
        if event.state == "approving" {
            Presses(presses: [
                Press(title: model.t("game_events.approve"), enabled: quests.busy == nil) { run { await $0.approve(event.id, $1) } },
            ], palette: palette)
        }
    }

    private func formBinding(_ quests: QuestPages) -> Binding<QuestForm> {
        Binding(get: { quests.form }, set: { quests.form = $0 })
    }

    private func run(_ call: @escaping (QuestPages, Strings) async -> Void) {
        let quests = self.quests
        let strings = model.strings
        Task { await call(quests, strings) }
    }
}

/// One section of the player guide, with its words to edit.
private struct GuideSectionCard: View {
    let section: GuideSection
    let busy: Bool
    let palette: Palette
    /// New words; nil marks it looked at, "" goes back to Command Block's words.
    let send: (String?) -> Void

    @Environment(AppModel.self) private var model
    @State private var words = ""

    var body: some View {
        CardBox(palette: palette) {
            Text(hiding: section.title).foregroundStyle(palette.textPrimary)
            if section.review {
                Hint(text: model.t("quests.book.review"), palette: palette)
            }
            TextEditor(text: Binding(get: { words }, set: { words = String($0.prefix(1000)) }))
                .frame(minHeight: 90)
                .accessibilityLabel(model.t("quests.book.words", ["title": section.title]))
            Presses(presses: presses, palette: palette)
        }
        .task(id: section.text) { words = section.text }
    }

    private var presses: [Press] {
        var list = [Press(title: model.t("quests.book.save"), enabled: !busy) { send(words) }]
        if section.review {
            list.append(Press(title: model.t("quests.book.fine"), enabled: !busy) { send(nil) })
        }
        if section.edited {
            list.append(Press(title: model.t("quests.book.reset"), enabled: !busy) { send("") })
        }
        return list
    }
}

/// "How quests work on this server", with Learn more for the longer words.
private struct GuideBox: View {
    let page: QuestsPage
    let palette: Palette

    @Environment(AppModel.self) private var model
    @State private var more = false

    var body: some View {
        CardBox(palette: palette) {
            Text(model.t("quests.guide.title")).font(.headline).foregroundStyle(palette.textPrimary)
            Hint(text: model.t("quests.guide.\(page.guide)") + (page.crossplay ? " " + model.t("quests.guide.crossplay") : ""), palette: palette)
            if more {
                Hint(text: model.t("quests.guide.more"), palette: palette)
            } else {
                Button(model.t("help.learn_more")) { more = true }
            }
        }
    }
}

/// A claim's screenshot, made smaller than the phone's screen before it is drawn.
private struct Screenshot: View {
    let data: Data
    let palette: Palette

    @Environment(AppModel.self) private var model
    @State private var image: UIImage?
    @State private var unreadable = false

    /// Wide enough for any phone screen; the full picture stays on the PC.
    private static let SHOT_SIZE = 1080

    var body: some View {
        Group {
            if let image = image {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFit()
                    .accessibilityLabel(model.t("quests.see_screenshot"))
            } else if unreadable {
                Text(model.t("quests.screenshot_unreadable")).foregroundStyle(palette.danger)
            }
        }
        .task(id: data) {
            image = Screenshot.small(data)
            unreadable = image == nil
        }
    }

    static func small(_ data: Data) -> UIImage? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: SHOT_SIZE,
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary).map { UIImage(cgImage: $0) }
    }
}

/// A new quest. The agent checks every value again and says what's wrong.
private struct NewQuestCard: View {
    let quests: QuestPages
    let page: QuestsPage
    @Binding var form: QuestForm
    let palette: Palette
    var compact = false
    var onMade: () -> Void = {}

    @Environment(AppModel.self) private var model

    var body: some View {
        let kinds = page.kinds.isEmpty ? ["playtime"] : page.kinds
        let kind = kinds.contains(form.kind) ? form.kind : kinds[0]
        let roles = page.roleNames.sorted { $0.value.lowercased() < $1.value.lowercased() }
        VStack(alignment: .leading, spacing: 12) {
            if !compact {
                QuestHeading(text: model.t("quests.new"), palette: palette)
            }
            CardBox(palette: palette) {
                field("quests.title", $form.title, 80)
                field("quests.details", $form.details, 300)
                Picker(model.t("quests.kind"), selection: Binding(get: { kind }, set: { form.kind = $0 })) {
                    ForEach(kinds, id: \.self) { Text(model.t("quests.kind.\($0)")).tag($0) }
                }
                let names = kind == "job" ? page.jobs : kind == "skill" ? page.skills : []
                if !compact {
                    Hint(text: Community.goalHint(model.strings, kind: kind, kinds: page.kinds, names: names), palette: palette)
                } else if !names.isEmpty {
                    Hint(text: model.t("quests.goal_hint.\(kind)_names", ["names": names.joined(separator: ", ")]), palette: palette)
                }
                if Community.needsGoal(kind) {
                    field("quests.goal", $form.goal, 100)
                }
                if Community.needsCount(kind) {
                    count("quests.count", $form.count, 1...100_000)
                }
                Picker(model.t("quests.repeat"), selection: $form.repeatEvery) {
                    ForEach(Community.REPEATS, id: \.self) { Text(model.t("quests.repeat_pick.\($0)")).tag($0) }
                }
                if !form.shared {
                    Picker(model.t("quests.starts_after"), selection: $form.after) {
                        Text(model.t("quests.starts_after_none")).tag(Int64?.none)
                        ForEach(page.quests) { quest in Text(hiding: "\(quest.id). \(quest.title)").tag(Optional(quest.id)) }
                    }
                }
                if form.after != nil {
                    field("quests.story", $form.story, 300)
                    Toggle(model.t("quests.choice"), isOn: $form.choice)
                }
                if !compact { Hint(text: model.t("quests.chain_hint"), palette: palette) }
                if form.after == nil {
                    Toggle(model.t("quests.shared"), isOn: $form.shared)
                    if !compact { Hint(text: model.t("quests.shared_hint"), palette: palette) }
                }
                Text(model.t("quests.rewards_title")).foregroundStyle(palette.textPrimary)
                if !compact { Hint(text: model.t("quests.rewards_hint"), palette: palette) }
                if page.bot && !roles.isEmpty {
                    Picker(model.t("quests.reward_role"), selection: $form.roleId) {
                        Text(model.t("quests.reward_none")).tag(String?.none)
                        ForEach(roles, id: \.key) { role in Text(hiding: role.value).tag(Optional(role.key)) }
                    }
                }
                field("quests.reward_item", $form.item, 100)
                if !form.item.trimmingCharacters(in: .whitespaces).isEmpty {
                    count("quests.reward_item_count", $form.itemCount, 1...64)
                }
                count("quests.reward_xp", $form.xpLevels, 0...30)
                count("quests.reward_level_xp", $form.levelXp, 0...500)
                RoleplayRewardFields(page: page, form: $form, palette: palette)
                field("quests.last_day", $form.lastDay, 10)
                if !compact || !Community.lastDayOk(form.lastDay) {
                    Text(model.t("mobile.quests.last_day_hint"))
                        .font(.footnote)
                        .foregroundStyle(Community.lastDayOk(form.lastDay) ? palette.textSecondary : palette.danger)
                }
                if let problem = quests.formProblem {
                    Text(problem).foregroundStyle(palette.danger)
                }
                Button(model.t("quests.create")) {
                    var sent = form
                    sent.kind = kind
                    // The job and skill pickers have no "none": the first is picked until another is.
                    sent.job = form.job.flatMap { page.jobs.contains($0) ? $0 : nil } ?? page.jobs.first
                    sent.skill = form.skill.flatMap { page.skills.contains($0) ? $0 : nil } ?? page.skills.first
                    // A pick that left the page since (an event that started) isn't sent.
                    sent.trophy = form.trophy.flatMap { t in page.bosses.contains { $0.key == t } ? t : nil }
                    sent.entryEvent = form.entryEvent.flatMap { e in page.entryEvents.contains { $0.id == e } ? e : nil }
                    sent.spell = form.spell.flatMap { page.spells.contains($0) ? $0 : nil }
                    let strings = model.strings
                    Task {
                        if await quests.make(sent, strings) { form = QuestForm(); onMade() }
                    }
                }
                .makeButton(compact, palette)
                .disabled(quests.busy != nil || form.title.trimmingCharacters(in: .whitespaces).isEmpty || !Community.lastDayOk(form.lastDay))
            }
        }
    }

    private func field(_ key: String, _ text: Binding<String>, _ max: Int) -> some View { FormField(label: model.t(key), text: text, max: max) }

    private func count(_ key: String, _ value: Binding<Int>, _ range: ClosedRange<Int>) -> some View {
        FormCount(label: model.t(key), value: value, range: range, palette: palette)
    }
}

/// A new Community event, its times typed like "2026-10-30 20:00" on this phone's clock.
private struct NewEventCard: View {
    let quests: QuestPages
    let events: EventsPage
    let page: QuestsPage?
    let palette: Palette
    var compact = false
    var onMade: () -> Void = {}

    @Environment(AppModel.self) private var model
    @State private var form = Community.eventForm(now: Date().timeIntervalSince1970)

    var body: some View {
        let kinds = Community.EVENT_KINDS.filter { (events.kinds.isEmpty ? Community.EVENT_KINDS : events.kinds).contains($0) }
        let roles = (page?.roleNames ?? [:]).sorted { $0.value.lowercased() < $1.value.lowercased() }
        VStack(alignment: .leading, spacing: 12) {
            if !compact {
                QuestHeading(text: model.t("game_events.new"), palette: palette)
            }
            CardBox(palette: palette) {
                field("quests.title", $form.title, 80)
                field("quests.details", $form.details, 300)
                Picker(model.t("game_events.kind"), selection: $form.kind) {
                    ForEach(kinds, id: \.self) { Text(model.t("game_events.kind.\($0)")).tag($0) }
                }
                if !compact { Hint(text: Community.eventGoalHint(model.strings, kind: form.kind, kinds: events.kinds), palette: palette) }
                if form.kind == "advancement" {
                    field("game_events.goal", $form.goal, 100)
                }
                field("game_events.starts", $form.starts, 16)
                field("game_events.ends", $form.ends, 16)
                if !compact { Hint(text: model.t("mobile.quests.when_hint"), palette: palette) }
                Toggle(model.t("game_events.start_server"), isOn: $form.startServer)
                Text(model.t("quests.rewards_title")).foregroundStyle(palette.textPrimary)
                if !compact { Hint(text: model.t("game_events.rewards_hint"), palette: palette) }
                if page?.bot == true && !roles.isEmpty {
                    Picker(model.t("quests.reward_role"), selection: $form.roleId) {
                        Text(model.t("quests.reward_none")).tag(String?.none)
                        ForEach(roles, id: \.key) { role in Text(hiding: role.value).tag(Optional(role.key)) }
                    }
                }
                field("quests.reward_item", $form.item, 100)
                if !form.item.trimmingCharacters(in: .whitespaces).isEmpty {
                    count("quests.reward_item_count", $form.itemCount, 1...64)
                }
                count("quests.reward_xp", $form.xpLevels, 0...30)
                count("quests.reward_level_xp", $form.levelXp, 0...500)
                if let problem = quests.eventProblem, problem.which == "event" {
                    Text(problem.text).foregroundStyle(palette.danger)
                }
                Button(model.t("game_events.create")) {
                    let sent = form
                    let strings = model.strings
                    Task {
                        if await quests.makeEvent(sent, strings) { form = Community.eventForm(now: Date().timeIntervalSince1970); onMade() }
                    }
                }
                .makeButton(compact, palette)
                .disabled(quests.busy != nil || form.title.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private func field(_ key: String, _ text: Binding<String>, _ max: Int) -> some View { FormField(label: model.t(key), text: text, max: max) }

    private func count(_ key: String, _ value: Binding<Int>, _ range: ClosedRange<Int>) -> some View {
        FormCount(label: model.t(key), value: value, range: range, palette: palette)
    }
}

/// A new poll: a question and 2 to 5 answers.
private struct NewPollCard: View {
    let quests: QuestPages
    let palette: Palette
    var compact = false
    var onMade: () -> Void = {}

    @Environment(AppModel.self) private var model
    @State private var form = Community.pollForm(now: Date().timeIntervalSince1970)

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if !compact {
                QuestHeading(text: model.t("game_events.new_poll"), palette: palette)
            }
            CardBox(palette: palette) {
                FormField(label: model.t("game_events.question"), text: $form.question, max: 150)
                ForEach(form.answers.indices, id: \.self) { i in
                    FormField(label: model.t("game_events.answer", ["n": i + 1]), text: $form.answers[i], max: 55)
                }
                if !compact { Hint(text: model.t("game_events.answers_hint"), palette: palette) }
                FormField(label: model.t("game_events.closes"), text: $form.closes, max: 16)
                if !compact { Hint(text: model.t("mobile.quests.when_hint"), palette: palette) }
                if let problem = quests.eventProblem, problem.which == "poll" {
                    Text(problem.text).foregroundStyle(palette.danger)
                }
                Button(model.t("game_events.create_poll")) {
                    let sent = form
                    let strings = model.strings
                    Task {
                        if await quests.makePoll(sent, strings) { form = Community.pollForm(now: Date().timeIntervalSince1970); onMade() }
                    }
                }
                .makeButton(compact, palette)
                .disabled(quests.busy != nil || form.question.trimmingCharacters(in: .whitespaces).isEmpty
                    || form.answers.filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }.count < 2)
            }
        }
    }
}

/// New quest, New Community event or New poll (`which` is quest, event or
/// poll) on its own page, opened from Roleplay and Quests on upright
/// phones. It goes back once the agent made it.
struct NewQuestView: View {
    let serverId: String
    let which: String

    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss

    private var quests: QuestPages { model.pages(serverId).quests }

    var body: some View {
        let quests = self.quests
        let title = which == "event" ? "game_events.new" : which == "poll" ? "game_events.new_poll" : "quests.new"
        ServerFrame(serverId: serverId, title: "") { palette in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    PageTitle(title: model.t(title), palette: palette)
                    if let problem = quests.problem {
                        ProblemRow(text: problem, palette: palette)
                    }
                    if which == "quest" {
                        if let problem = quests.page.problem {
                            ProblemCard(problem: problem, palette: palette) { await quests.load() }
                        } else if let page = quests.page.value {
                            NewQuestCard(
                                quests: quests, page: page,
                                form: Binding(get: { quests.form }, set: { quests.form = $0 }),
                                palette: palette, compact: true
                            ) { dismiss() }
                        } else {
                            ProgressView().frame(maxWidth: .infinity)
                        }
                    } else if let problem = quests.events.problem {
                        ProblemCard(problem: problem, palette: palette) { await quests.load() }
                    } else if let events = quests.events.value {
                        if which == "event" {
                            NewEventCard(quests: quests, events: events, page: quests.page.value, palette: palette, compact: true) { dismiss() }
                        } else {
                            NewPollCard(quests: quests, palette: palette, compact: true) { dismiss() }
                        }
                    } else {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                }
                .padding(16)
            }
        }
        .toolbar(.hidden, for: .tabBar)
        .task(id: serverId) {
            if quests.page.value == nil || quests.events.value == nil { await quests.load() }
        }
    }
}

/// A heading: the paper look's on upright phones, the older one elsewhere.
struct QuestHeading: View {
    let text: String
    let palette: Palette

    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical

    var body: some View {
        if CompactPhone(horizontal: horizontal, vertical: vertical).on {
            SectionHeading(text: text, palette: palette)
        } else {
            SectionTitle(text: text, palette: palette)
        }
    }
}

private extension View {
    /// The big paper button on upright phones, the older filled one elsewhere.
    @ViewBuilder
    func makeButton(_ compact: Bool, _ palette: Palette) -> some View {
        if compact {
            buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
        } else {
            buttonStyle(.borderedProminent).tint(palette.accentInk)
        }
    }
}

/// A text box that keeps at most `max` characters.
struct FormField: View {
    let label: String
    @Binding var text: String
    let max: Int

    var body: some View {
        TextField(label, text: Binding(get: { text }, set: { text = String($0.prefix(max)) }))
            .textFieldStyle(.roundedBorder)
    }
}

/// A whole number kept inside `range`.
struct FormCount: View {
    let label: String
    @Binding var value: Int
    let range: ClosedRange<Int>
    let palette: Palette

    var body: some View {
        Stepper(value: $value, in: range) {
            HStack {
                Text(label).foregroundStyle(palette.textPrimary)
                Spacer()
                TextField(
                    label,
                    value: Binding(get: { value }, set: { value = Swift.min(Swift.max($0, range.lowerBound), range.upperBound) }),
                    format: .number
                )
                .keyboardType(.numberPad)
                .multilineTextAlignment(.trailing)
                .frame(maxWidth: 90)
            }
        }
    }
}
