import Core
import SwiftUI
import UIKit

/// A server's Store tab, like the desktop app (desktop/store.py): connected
/// or not, the store's link, its packages with prices, Open Tebex, the
/// copy-paste checklist and the Store ranks. The key is typed once and
/// never shown again: the agent keeps it. Mirrors Store.kt.
struct StoreScreen: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.openURL) private var openURL
    @State private var key = ""
    @State private var askingGameplay = false
    @State private var neverSold: String? = nil
    @State private var remind: [String] = []
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical

    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let pages = model.pages(serverId)
        let strings = model.strings
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("desktop.store.title")) { palette in
            if compact {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        PageTitle(title: model.t("desktop.store.title"), palette: palette)
                        if let problem = pages.store.problem {
                            ProblemCard(problem: problem, palette: palette) { await pages.loadStore() }
                        } else if let view = pages.store.value {
                            page(pages, view, strings, palette)
                        } else {
                            ProgressView().frame(maxWidth: .infinity)
                        }
                    }
                    .padding(16)
                    .frame(maxWidth: 640)
                    .frame(maxWidth: .infinity)
                }
                .refreshable { await pages.loadStore() }
            } else {
            List {
                Text(model.t("desktop.store.hint")).foregroundStyle(.secondary)
                if let problem = pages.store.problem {
                    ProblemCard(problem: problem, palette: palette) { await pages.loadStore() }
                } else if let view = pages.store.value {
                    content(pages, view, strings, palette)
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                }
            }
            .refreshable { await pages.loadStore() }
            }
        }
        .task(id: serverId) { await pages.loadStore() }
        .alert(model.t("desktop.store.own_package"), isPresented: $askingGameplay) {
            Button(model.t("desktop.store.gameplay_yes")) { neverSold = (pages.store.value?.gameplayWarning ?? "") + "\n\n" }
            Button(model.t("desktop.store.gameplay_no"), role: .cancel) { neverSold = "" }
        } message: {
            Text(model.t("desktop.store.gameplay_question"))
        }
        .alert(model.t("desktop.store.own_package"), isPresented: Binding(get: { neverSold != nil }, set: { if !$0 { neverSold = nil } })) {
            Button(model.t("desktop.store.got_it")) { neverSold = nil }
        } message: {
            Text((neverSold ?? "") + model.t("desktop.store.never_sold") + "\n" + list(pages.store.value?.neverSold ?? []))
        }
        .alert(model.t("desktop.store.remind_title"), isPresented: Binding(get: { !remind.isEmpty }, set: { if !$0 { remind = [] } })) {
            Button(model.t("desktop.store.got_it")) { remind = [] }
        } message: {
            Text(model.t("desktop.store.remind", ["names": remind.joined(separator: ", ")]) + "\n\n" + list(pages.store.value?.neverSold ?? []))
        }
    }

    /// The Store on a phone held upright: the store and its ranks in one
    /// row, the packages with their prices, Add your own package, then the
    /// Tebex key with Check my store and Open Tebex, and the steps to copy.
    @ViewBuilder
    private func page(_ pages: ServerPages, _ view: StoreView, _ strings: Strings, _ palette: Palette) -> some View {
        let usable = Store.usable(view)
        if !view.offered {
            CardBox(palette: palette) { storeRow(view.reason ?? "", nil, palette) }
        } else if view.needsType {
            CardBox(palette: palette) {
                storeRow(model.t("desktop.store.needs_type"), nil, palette)
                NavigationLink(model.t("perf.open_settings"), value: ServerRoute.settings(serverId))
                    .font(CbType.button)
                    .foregroundStyle(palette.accentInk)
            }
        } else {
            let ranks = view.ranks.filter(\.made).map(\.name).joined(separator: ", ")
            let lines: [String?] = [
                view.store.link.map { _ in model.t(view.connected ? "desktop.store.connected" : "desktop.store.not_connected") },
                ranks.isEmpty ? nil : model.t("desktop.store.ranks", ["ranks": ranks]),
                model.t("desktop.store.buy", ["command": view.buyCommand]),
            ]
            CardBox(palette: palette) {
                storeRow(
                    view.store.link.map { model.t("desktop.store.link", ["link": $0]) }
                        ?? model.t(view.connected ? "desktop.store.connected" : "desktop.store.not_connected"),
                    lines.compactMap { $0 }.joined(separator: "\n"),
                    palette
                )
            }
            if let warning = view.offlineWarning {
                Text(hiding: warning).font(CbType.small).foregroundStyle(palette.danger)
            }
            if view.ranksByHand {
                Hint(text: model.t("desktop.store.ranks_by_hand"), palette: palette)
            }
        }
        SaidRow(said: pages.storeSaid, palette: palette)
        if let packages = view.packages {
            SectionHeading(text: model.t("desktop.store.packages"), palette: palette)
            CardBox(palette: palette) {
                if packages.isEmpty {
                    Text(model.t("desktop.store.no_packages")).foregroundStyle(palette.textSecondary)
                }
                ForEach(packages.indices, id: \.self) { i in
                    let p = packages[i]
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(hiding: p.name).foregroundStyle(palette.textPrimary)
                            if let rank = p.rank {
                                Text(hiding: "✓ " + (view.ranks.first(where: { $0.id == rank })?.name ?? rank))
                                    .font(CbType.small)
                                    .foregroundStyle(palette.textSecondary)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        if let price = Store.price(view, p) {
                            Text(hiding: price).foregroundStyle(palette.textPrimary)
                        }
                    }
                    .frame(minHeight: 44)
                    .accessibilityElement(children: .combine)
                }
            }
        }
        if usable {
            Button { askingGameplay = true } label: {
                Label(model.t("desktop.store.own_package"), systemImage: CbIcon.plus)
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            SecureField(model.t("desktop.store.key"), text: Binding(get: { key }, set: { key = String($0.prefix(200)) }))
                .padding(.horizontal, 12)
                .frame(minHeight: 48)
                .background(palette.surface, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(palette.border, lineWidth: 1))
            Button(model.t("desktop.store.connect")) {
                let typed = key
                Task { if await pages.connectStore(typed, strings) { key = "" } }
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            .disabled(pages.storeBusy || key.trimmingCharacters(in: .whitespaces).isEmpty)
            Button(model.t("desktop.store.check")) {
                Task { remind = await pages.checkStore(strings) }
            }
            .buttonStyle(CbButtonStyle(kind: .tonal, palette: palette, big: true))
            .disabled(pages.storeBusy || !view.keySaved)
        }
        if let url = URL(string: view.openTebex) {
            Button { openURL(url) } label: {
                Label(model.t("desktop.store.open_tebex"), systemImage: CbIcon.link)
            }
            .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
        }
        if usable {
            HStack {
                SectionHeading(text: model.t("desktop.store.checklist"), palette: palette)
                Button(model.t("desktop.copy")) { UIPasteboard.general.string = view.checklist }
                    .font(CbType.button)
                    .foregroundStyle(palette.accentInk)
            }
            CardBox(palette: palette) {
                Text(hiding: view.checklist)
                    .font(CbType.small.monospaced())
                    .foregroundStyle(palette.textPrimary)
                    .textSelection(.enabled)
            }
        }
    }

    /// The store's row: the bag picture, then its words.
    private func storeRow(_ title: String, _ sub: String?, _ palette: Palette) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: CbIcon.store)
                .font(.title3)
                .foregroundStyle(palette.accentInk)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(hiding: title).foregroundStyle(palette.textPrimary)
                if let sub = sub, !sub.isEmpty {
                    Text(hiding: sub).font(CbType.small).foregroundStyle(palette.textSecondary)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .accessibilityElement(children: .combine)
    }

    private func list(_ items: [String]) -> String { items.map { "- " + $0 }.joined(separator: "\n") }

    @ViewBuilder
    private func content(_ pages: ServerPages, _ view: StoreView, _ strings: Strings, _ palette: Palette) -> some View {
        let usable = Store.usable(view)
        Section {
            if !view.offered {
                Text(view.reason ?? "").foregroundStyle(.secondary)
            } else if view.needsType {
                Text(model.t("desktop.store.needs_type"))
                NavigationLink(model.t("perf.open_settings"), value: ServerRoute.settings(serverId))
            } else {
                Text(model.t(view.connected ? "desktop.store.connected" : "desktop.store.not_connected"))
                if let link = view.store.link { Hint(text: model.t("desktop.store.link", ["link": link]), palette: palette) }
                Hint(text: model.t("desktop.store.buy", ["command": view.buyCommand]), palette: palette)
                if let warning = view.offlineWarning { Text(warning).foregroundStyle(palette.danger) }
                if view.ranksByHand { Hint(text: model.t("desktop.store.ranks_by_hand"), palette: palette) }
                let ranks = view.ranks.filter(\.made).map(\.name).joined(separator: ", ")
                if !ranks.isEmpty { Hint(text: model.t("desktop.store.ranks", ["ranks": ranks]), palette: palette) }
                Hint(text: model.t("desktop.store.chat_note"), palette: palette)
                Hint(text: view.fees, palette: palette)
            }
            if usable {
                SecureField(model.t("desktop.store.key"), text: $key)
                Hint(text: model.t("desktop.store.key_hint"), palette: palette)
                Button(model.t("desktop.store.connect")) {
                    let typed = key
                    Task { if await pages.connectStore(typed, strings) { key = "" } }
                }
                .disabled(pages.storeBusy || key.trimmingCharacters(in: .whitespaces).isEmpty)
                Button(model.t("desktop.store.check")) {
                    Task { remind = await pages.checkStore(strings) }
                }
                .disabled(pages.storeBusy || !view.keySaved)
                Button(model.t("desktop.store.own_package")) { askingGameplay = true }
            }
            if let url = URL(string: view.openTebex) {
                Button(model.t("desktop.store.open_tebex")) { openURL(url) }
            }
            SaidRow(said: pages.storeSaid, palette: palette)
        }
        if let packages = view.packages {
            Section(model.t("desktop.store.packages")) {
                if packages.isEmpty { Text(model.t("desktop.store.no_packages")).foregroundStyle(.secondary) }
                ForEach(packages.indices, id: \.self) { i in Text(hiding: Store.packageLine(view, packages[i])) }
            }
        }
        if usable {
            Section(model.t("desktop.store.checklist")) {
                Hint(text: model.t("desktop.store.checklist_hint"), palette: palette)
                Text(view.checklist).font(.footnote.monospaced()).textSelection(.enabled)
                Button(model.t("desktop.copy")) { UIPasteboard.general.string = view.checklist }
            }
        }
    }
}
