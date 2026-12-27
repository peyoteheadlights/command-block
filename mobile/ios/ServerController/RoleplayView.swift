import Core
import SwiftUI

/// A Roleplay button that asks "are you sure?" first.
enum RoleplayAsk: Identifiable {
    case turnOff(key: String, name: String)
    case moveMoney(key: String, name: String)
    case endSeason

    var id: String {
        switch self {
        case .turnOff(let key, _): return "off:\(key)"
        case .moveMoney(let key, _): return "move:\(key)"
        case .endSeason: return "season"
        }
    }
}

/// The Roleplay features (mirrors Roleplay.kt): starter sets, each feature with
/// Turn on or off and the mods it can use, then Money, Boss events, titles,
/// the leaderboards, Races and character cards for the features that are on.
struct RoleplayPart: View {
    let quests: QuestPages
    let page: QuestsPage
    let palette: Palette
    let ask: (RoleplayAsk) -> Void

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical

    var body: some View {
        let busy = quests.busy != nil
        let on = page.on
        let compact = CompactPhone(horizontal: horizontal, vertical: vertical).on
        let cards = page.cards.filter { !$0.name.isBlank || !$0.role.isBlank || !$0.story.isBlank }
        QuestHeading(text: model.t("quests.part.roleplay"), palette: palette)
        if !compact {
            Hint(text: model.t("quests.features"), palette: palette)
        }
        if !page.sets.isEmpty {
            let locked = page.features.contains { $0.locked != nil }
            CardBox(palette: palette) {
                if !compact {
                    Hint(text: model.t("quests.sets.intro"), palette: palette)
                }
                ForEach(page.sets) { set in
                    Text(hiding: set.name).foregroundStyle(palette.textPrimary)
                    if !set.sentence.isBlank {
                        Hint(text: set.sentence, palette: palette)
                    }
                    Presses(presses: [
                        Press(title: model.t("quests.sets.apply", ["name": set.name]), enabled: !busy && !locked) { run { await $0.applySet(set.key, $1) } },
                    ], palette: palette)
                }
                ForEach(Array((page.skipped ?? []).enumerated()), id: \.offset) { _, s in
                    Hint(text: model.t("quests.sets.skipped", ["name": s.name, "reason": s.reason]), palette: palette)
                }
            }
        }
        ForEach(page.features) { f in
            FeatureCard(quests: quests, feature: f, palette: palette, ask: ask)
        }
        if on.contains("money") {
            MoneyCard(quests: quests, page: page, palette: palette, ask: ask)
        }
        if on.contains("boss_events") && !page.bosses.isEmpty {
            BossCard(quests: quests, page: page, palette: palette)
        }
        if !page.titles.isEmpty {
            QuestHeading(text: model.t("quests.titles_held"), palette: palette)
            CardBox(palette: palette) {
                ForEach(Array(page.titles.enumerated()), id: \.offset) { _, held in
                    Text(hiding: model.t("quests.title_held", ["player": held.player, "title": held.title]))
                        .foregroundStyle(palette.textPrimary)
                }
            }
        }
        if page.boards.season > 0 {
            BoardsCard(quests: quests, boards: page.boards, palette: palette, ask: ask)
        }
        if on.contains("races") {
            RacesCard(quests: quests, races: page.races, palette: palette)
        }
        if on.contains("character_cards") && !cards.isEmpty {
            QuestHeading(text: model.t("quests.cards.title"), palette: palette)
            CardBox(palette: palette) {
                ForEach(Array(cards.enumerated()), id: \.offset) { _, c in
                    Text(hiding: model.t("quests.cards.row", [
                        "player": c.player, "name": c.name.isBlank ? "-" : c.name, "role": c.role.isBlank ? "-" : c.role, "story": c.story,
                    ]))
                    .foregroundStyle(palette.textPrimary)
                }
            }
        }
    }

    private func run(_ call: @escaping (QuestPages, Strings) async -> Void) {
        let quests = self.quests
        let strings = model.strings
        Task { await call(quests, strings) }
    }
}

private struct FeatureCard: View {
    let quests: QuestPages
    let feature: RoleplayFeature
    let palette: Palette
    let ask: (RoleplayAsk) -> Void

    @Environment(AppModel.self) private var model

    var body: some View {
        let f = feature
        let busy = quests.busy != nil
        CardBox(palette: palette) {
            Text(hiding: "\(f.name) · \(model.t("quests.feature.\(f.state)"))")
                .font(.headline)
                .foregroundStyle(palette.textPrimary)
            if !f.sentence.isBlank {
                Hint(text: f.sentence, palette: palette)
            }
            if model.technical {
                Hint(text: f.builtIn ? model.t("quests.feature.built_in") : f.mods.joined(separator: ", "), palette: palette)
            }
            if let reason = f.reason {
                Hint(text: reason, palette: palette)
            }
            if let locked = f.locked {
                Text(hiding: locked).font(.footnote).foregroundStyle(palette.tone(.warning))
            }
            ForEach(f.options) { option in
                Text(hiding: optionLine(option)).font(.footnote).foregroundStyle(palette.textPrimary)
                if option.state != "in_use" {
                    Presses(presses: [
                        Press(title: model.t("quests.option.use"), enabled: !busy && f.locked == nil && !f.on && option.state == "offered") {
                            run { await $0.turnFeature(f.key, on: true, mod: option.key, $1) }
                        },
                    ], palette: palette)
                }
            }
            if f.on, let swap = f.swap, !swap.to.isEmpty || !swap.notMoved.isEmpty {
                Text(model.t("quests.swap.title")).foregroundStyle(palette.textPrimary)
                if let uses = swap.uses {
                    Hint(text: model.t("quests.swap.uses", ["name": uses]), palette: palette)
                }
                if !swap.notMoved.isEmpty {
                    Hint(text: model.t("quests.swap.not_moved", ["players": swap.notMoved.joined(separator: ", ")]), palette: palette)
                }
                Presses(presses: swap.to.map { to in
                    Press(title: model.t("quests.swap.move", ["name": to.name]), enabled: !busy && f.locked == nil) {
                        run { await $0.previewSwap(f.key, mod: to.key, $1) }
                    }
                }, palette: palette)
            }
            Presses(presses: [
                f.on
                    ? Press(title: model.t("quests.feature.turn_off"), danger: true, enabled: !busy && f.locked == nil) {
                        ask(.turnOff(key: f.key, name: f.name))
                    }
                    : Press(title: model.t("quests.feature.turn_on"), enabled: !busy && f.locked == nil && f.state != "greyed") {
                        run { await $0.turnFeature(f.key, on: true, $1) }
                    },
            ], palette: palette)
        }
    }

    private func optionLine(_ option: FeatureOption) -> String {
        var line = "\(option.name) · \(model.t("quests.option.\(option.state)"))"
        if !option.sentence.isBlank { line += ": \(option.sentence)" }
        if let reason = option.reason { line += " (\(reason))" }
        return line
    }

    private func run(_ call: @escaping (QuestPages, Strings) async -> Void) {
        let quests = self.quests
        let strings = model.strings
        Task { await call(quests, strings) }
    }
}

private struct BoardsCard: View {
    let quests: QuestPages
    let boards: Boards
    let palette: Palette
    let ask: (RoleplayAsk) -> Void

    @Environment(AppModel.self) private var model
    @State private var names = true
    @State private var sidebar = ""
    @State private var seasons = "manual"

    var body: some View {
        let strings = model.strings
        let busy = quests.busy != nil
        QuestHeading(text: model.t("quests.boards.title"), palette: palette)
        CardBox(palette: palette) {
            Text(hiding: model.t("quests.boards.season", ["number": boards.season, "since": Display.dateTime(strings, boards.startedAt)]))
                .foregroundStyle(palette.textPrimary)
            ForEach(boards.boards) { b in
                if b.reason != nil {
                    Hint(text: Community.boardLine(strings, b), palette: palette)
                } else {
                    Text(hiding: Community.boardLine(strings, b)).font(.footnote).foregroundStyle(palette.textPrimary)
                }
            }
            Toggle(model.t("quests.boards.names"), isOn: $names)
            if let why = boards.sidebarReason {
                Hint(text: why, palette: palette)
            } else {
                Picker(model.t("quests.boards.sidebar"), selection: $sidebar) {
                    Text(model.t("quests.boards.sidebar_off")).tag("")
                    ForEach(boards.boards.filter { $0.reason == nil }) { Text(hiding: $0.name).tag($0.key) }
                }
            }
            Picker(model.t("quests.boards.seasons"), selection: $seasons) {
                Text(model.t("quests.boards.manual")).tag("manual")
                Text(model.t("quests.boards.monthly")).tag("monthly")
            }
            ForEach(boards.past) { p in
                Hint(text: Community.pastLine(strings, p), palette: palette)
            }
            Presses(presses: [
                Press(title: model.t("quests.boards.save"), enabled: !busy) {
                    let (names, sidebar, seasons) = (names, sidebar, seasons)
                    let quests = self.quests
                    Task { await quests.saveBoards(names: names, sidebar: sidebar, seasons: seasons, strings) }
                },
                Press(title: model.t("quests.boards.end"), danger: true, enabled: !busy) { ask(.endSeason) },
            ], palette: palette)
        }
        .task(id: boards) {
            names = boards.names
            sidebar = boards.sidebar
            seasons = boards.seasons
        }
    }
}

private struct MoneyCard: View {
    let quests: QuestPages
    let page: QuestsPage
    let palette: Palette
    let ask: (RoleplayAsk) -> Void

    @Environment(AppModel.self) private var model
    @State private var name = ""
    @State private var cap = 0
    @State private var shop = false
    @State private var source: String?

    var body: some View {
        let money = page.money
        let economy = page.economy
        let kept = economy.sources.first { $0.key == economy.source }
        let ready = economy.sources.filter { $0.reason == nil }
        let busy = quests.busy != nil
        QuestHeading(text: model.t("quests.money.title"), palette: palette)
        CardBox(palette: palette) {
            if !economy.sources.isEmpty {
                Text(hiding: kept.map { model.t("quests.money.kept_in", ["name": $0.name]) } ?? model.t("quests.money.kept_coins"))
                    .foregroundStyle(palette.textPrimary)
            }
            if let kept {
                if !kept.sentence.isBlank {
                    Hint(text: kept.sentence, palette: palette)
                }
                if !economy.left.isEmpty {
                    Hint(text: model.t("quests.money.left", ["players": economy.left.joined(separator: ", ")]), palette: palette)
                }
                if !economy.check.isEmpty {
                    Text(hiding: model.t("quests.money.check", ["players": economy.check.joined(separator: ", "), "name": kept.name]))
                        .font(.footnote)
                        .foregroundStyle(palette.tone(.warning))
                }
            } else {
                ForEach(economy.sources.filter { $0.reason != nil }) { s in
                    Hint(text: "\(s.name): \(s.reason ?? "")", palette: palette)
                }
            }
            if kept == nil, let first = ready.first {
                let picked = ready.first { $0.key == source } ?? first
                Picker(model.t("quests.money.source"), selection: Binding(get: { picked.key }, set: { source = $0 })) {
                    ForEach(ready) { Text(hiding: $0.name).tag($0.key) }
                }
                Presses(presses: [
                    Press(title: model.t("quests.money.move"), enabled: !busy) { ask(.moveMoney(key: picked.key, name: picked.name)) },
                ], palette: palette)
            }
            // The name and shop belong to Command Block's own coins.
            if kept == nil {
                FormField(label: model.t("quests.money.name"), text: $name, max: 16)
                    .disabled(money.renameLocked != nil)
                if let why = money.renameLocked {
                    Hint(text: why, palette: palette)
                }
                Toggle(model.t("quests.money.shop"), isOn: $shop)
                    .disabled(money.shopReason != nil)
                if let why = money.shopReason {
                    Hint(text: why, palette: palette)
                }
                if !money.shopItems.isEmpty {
                    let items = money.shopItems.map {
                        model.t("quests.money.item", [
                            "count": $0.count,
                            "item": $0.item.replacingOccurrences(of: "minecraft:", with: "").replacingOccurrences(of: "_", with: " "),
                            "price": $0.price,
                        ])
                    }.joined(separator: ", ")
                    Hint(text: model.t("quests.money.items", ["items": items, "name": name]), palette: palette)
                }
            }
            FormCount(label: model.t("quests.money.daily_cap"), value: $cap, range: 1...(money.maxCap > 0 ? money.maxCap : 100_000), palette: palette)
            Presses(presses: [
                Press(title: model.t("quests.money.save"), enabled: !busy && !name.isBlank) {
                    let (name, cap, shop) = (name.trimmingCharacters(in: .whitespaces), cap, shop)
                    let quests = self.quests
                    let strings = model.strings
                    Task { await quests.saveMoney(name: name, dailyCap: cap, shop: shop, strings) }
                },
            ], palette: palette)
        }
        .task(id: money) {
            name = money.name
            cap = money.dailyCap
            shop = money.shop
        }
    }
}

private struct BossCard: View {
    let quests: QuestPages
    let page: QuestsPage
    let palette: Palette

    @Environment(AppModel.self) private var model
    @State private var boss: String?
    @State private var player = ""

    var body: some View {
        let picked = page.bosses.first { $0.key == boss } ?? page.bosses[0]
        QuestHeading(text: model.t("quests.boss.title"), palette: palette)
        CardBox(palette: palette) {
            Picker(model.t("quests.boss.pick"), selection: Binding(get: { picked.key }, set: { boss = $0 })) {
                ForEach(page.bosses) { Text(hiding: $0.name).tag($0.key) }
            }
            FormField(label: model.t("quests.boss.player"), text: $player, max: 16)
            if let said = page.said {
                Hint(text: said, palette: palette)
            }
            Presses(presses: [
                Press(title: model.t("quests.boss.summon"), enabled: quests.busy == nil && !player.isBlank) {
                    let (key, who) = (picked.key, player.trimmingCharacters(in: .whitespaces))
                    let quests = self.quests
                    let strings = model.strings
                    Task { await quests.summonBoss(key, player: who, strings) }
                },
            ], palette: palette)
        }
        .task(id: page.said) { player = "" }
    }
}

private struct RacesCard: View {
    let quests: QuestPages
    let races: Races
    let palette: Palette

    @Environment(AppModel.self) private var model
    // Each row keeps its own id, so a row taken out on Save doesn't leave a field pointing past the end.
    private struct Row: Identifiable {
        let id = UUID()
        var race: Race
    }

    @State private var rows: [Row] = []
    @State private var nameTagOnly = false

    var body: some View {
        let r = races
        let busy = quests.busy != nil
        QuestHeading(text: model.t("quests.races.title"), palette: palette)
        CardBox(palette: palette) {
            if let note = r.note {
                Hint(text: note, palette: palette)
            }
            ForEach($rows) { $row in
                FormField(label: model.t("quests.races.name"), text: $row.race.name, max: 20)
                ForEach(r.stats, id: \.key) { stat in
                    FormCount(
                        label: "\(row.race.name.isBlank ? model.t("quests.races.new_name") : row.race.name): \(stat.name) %",
                        value: Binding(get: { row.race.stats[stat.key] ?? 0 }, set: { row.race.stats[stat.key] = $0 }),
                        range: -r.most...r.most,
                        palette: palette
                    )
                }
            }
            Toggle(model.t("quests.races.name_tag_only"), isOn: $nameTagOnly)
            Presses(presses: [
                Press(title: model.t("quests.races.add"), enabled: !busy && rows.count < 12) { rows.append(Row(race: Race())) },
                Press(title: model.t("quests.races.save"), enabled: !busy) {
                    // An added row left empty isn't sent, so it goes from the form too.
                    rows = rows.filter { !$0.race.key.isEmpty || !$0.race.name.isBlank }
                    let (sent, tagOnly) = (rows.map(\.race), nameTagOnly)
                    let quests = self.quests
                    let strings = model.strings
                    Task { await quests.saveRaces(sent, nameTagOnly: tagOnly, strings) }
                },
            ], palette: palette)
            Text(model.t("quests.races.picks")).foregroundStyle(palette.textPrimary)
            if r.picks.isEmpty {
                Hint(text: model.t("quests.races.no_picks"), palette: palette)
            }
            ForEach(r.picks) { pick in
                let race = r.races.first { $0.key == pick.race }?.name ?? pick.race
                Text(hiding: model.t("quests.races.pick", ["player": pick.player, "race": race])).foregroundStyle(palette.textPrimary)
                Presses(presses: [
                    Press(title: model.t("quests.races.reset"), enabled: !busy) {
                        let quests = self.quests
                        let strings = model.strings
                        Task { await quests.resetRace(pick.uuid, strings) }
                    },
                ], palette: palette)
            }
        }
        .task(id: r) {
            rows = r.races.map { Row(race: $0) }
            nameTagOnly = r.nameTagOnly
        }
    }
}

/// The new quest form's Roleplay rewards: each only while its feature is on.
struct RoleplayRewardFields: View {
    let page: QuestsPage
    @Binding var form: QuestForm
    let palette: Palette

    @Environment(AppModel.self) private var model

    var body: some View {
        let can = Community.roleplayRewards(page)
        let none = model.t("quests.reward_none")
        if can.money {
            count("quests.reward_money", $form.money, 0...page.money.maxReward)
        }
        if can.title {
            FormField(label: model.t("quests.reward_title"), text: $form.rewardTitle, max: 24)
        }
        if can.trophy {
            Picker(model.t("quests.reward_trophy"), selection: $form.trophy) {
                Text(none).tag(String?.none)
                ForEach(page.bosses) { Text(hiding: $0.name).tag(Optional($0.key)) }
            }
        }
        if can.events {
            Picker(model.t("quests.reward_entry"), selection: $form.entryEvent) {
                Text(none).tag(Int64?.none)
                ForEach(page.entryEvents) { Text(hiding: $0.title).tag(Optional($0.id)) }
            }
            Toggle(model.t("quests.reward_double"), isOn: $form.doubleHour)
        }
        if can.jobs {
            // The job and skill pickers have no "none": the first is picked until another is.
            Picker(model.t("quests.reward_job"), selection: Binding(
                get: { form.job.flatMap { page.jobs.contains($0) ? $0 : nil } ?? page.jobs[0] },
                set: { form.job = $0 }
            )) {
                ForEach(page.jobs, id: \.self) { Text(hiding: $0).tag($0) }
            }
            count("quests.reward_job_xp", $form.jobXp, 0...100_000)
        }
        if can.boost {
            count("quests.reward_job_boost", $form.jobBoost, 0...100)
            count("quests.reward_job_minutes", $form.jobMinutes, 5...120)
        }
        if can.claimBlocks {
            count("quests.reward_claim_blocks", $form.claimBlocks, 0...10_000)
        }
        if can.skills {
            Picker(model.t("quests.reward_skill"), selection: Binding(
                get: { form.skill.flatMap { page.skills.contains($0) ? $0 : nil } ?? page.skills[0] },
                set: { form.skill = $0 }
            )) {
                ForEach(page.skills, id: \.self) { Text(hiding: $0).tag($0) }
            }
            count("quests.reward_skill_xp", $form.skillXp, 0...10_000)
        }
        if can.spell {
            Picker(model.t("quests.reward_spell"), selection: $form.spell) {
                Text(none).tag(String?.none)
                ForEach(page.spells, id: \.self) { Text(hiding: $0).tag(Optional($0)) }
            }
        }
    }

    private func count(_ key: String, _ value: Binding<Int>, _ range: ClosedRange<Int>) -> some View {
        FormCount(label: model.t(key), value: value, range: range, palette: palette)
    }
}

/// The download card or the Mod used preview, in a sheet so long words scroll:
/// nothing is downloaded or moved until the owner says yes.
struct RoleplayDialog: View {
    let quests: QuestPages
    let page: QuestsPage
    let palette: Palette

    @Environment(AppModel.self) private var model

    var body: some View {
        let strings = model.strings
        NavigationStack {
            ScrollView {
                Text(hiding: words(strings))
                    .foregroundStyle(palette.textPrimary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(16)
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.t("mobile.common.cancel")) { quests.forget() }
                }
                ToolbarItem(placement: .confirmationAction) { confirm(strings) }
            }
        }
    }

    private var title: String {
        if let preview = page.preview {
            return model.t("quests.swap.preview_title", ["feature": preview.feature, "from": preview.from, "to": preview.to])
        }
        return model.t("quests.card.title", ["name": page.card?.name ?? ""])
    }

    private func words(_ strings: Strings) -> String {
        if let preview = page.preview { return Community.swapWords(strings, preview, card: page.card) }
        guard let card = page.card else { return "" }
        return card.problem ?? Community.cardWords(strings, card)
    }

    @ViewBuilder
    private func confirm(_ strings: Strings) -> some View {
        if page.preview != nil {
            Button(model.t("quests.swap.confirm"), role: .destructive) { Task { await quests.swap(strings) } }
                .disabled(quests.busy != nil)
        } else if let card = page.card, card.problem == nil {
            Button(model.t("quests.card.install")) { Task { await quests.install(card, strings) } }
                .disabled(quests.busy != nil)
        }
    }
}

extension String {
    /// Empty or only spaces.
    var isBlank: Bool { trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
}
