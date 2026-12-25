import Core
import SwiftUI

/// Every server this account may see: its color, what it's doing and who's
/// playing, with when the PC was last read. If the last read failed, the
/// names stay but what they were doing reads Unknown.
struct ServersListView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var search = ""
    @State private var stopOne: String? = nil
    @State private var said: String? = nil
    /// Servers with a Start or Stop on its way.
    @State private var busy: [String: String] = [:]
    @State private var stopping: [String]? = nil
    @State private var grouping: ServerRow? = nil
    @State private var groupName = ""

    var body: some View {
        @Bindable var model = model
        // Simple mode hides Test servers, so counts and notes go by what it shows.
        let inMode = model.technical ? model.servers : model.servers.filter { !$0.test }
        let grouped = ServerListing.grouped(model.servers, search: inMode.count >= 2 ? search : "", technical: model.technical)
        let shownIds = grouped.flatMap { $0.rows.map(\.id) }
        // An upright phone gets the paper look; iPads and phones on their side keep the old one.
        let compact = CompactPhone(horizontal: horizontal, vertical: vertical).on
        let palette = model.basePalette(colorScheme)
        NavigationStack(path: $model.serversPath) {
            List {
                Section {
                    statusLine
                }
                if model.serversLoaded && model.servers.isEmpty {
                    Section {
                        Text(model.me?.isOwner == false ? model.t("mobile.servers.helper_none") : model.t("mobile.servers.none"))
                            .foregroundStyle(.secondary)
                    }
                } else if model.serversLoaded && inMode.isEmpty {
                    Section {
                        Text(model.t("mobile.servers.tests_hidden")).foregroundStyle(.secondary)
                    }
                } else if !model.serversLoaded {
                    Section {
                        HStack(spacing: 12) {
                            ProgressView()
                            Text(model.t("mobile.common.loading"))
                        }
                        .frame(minHeight: 44)
                    }
                }
                if inMode.count >= 2 {
                    Section {
                        HStack {
                            Button(model.t("servers.start_all")) {
                                Task { await model.allServers("start", ids: shownIds) }
                            }
                            .buttonStyle(.bordered)
                            Button(model.t("servers.stop_all")) { stopping = shownIds }
                                .buttonStyle(.bordered)
                        }
                        .disabled(shownIds.isEmpty)
                        ForEach(model.serversSaid, id: \.self) { said in
                            Text(said).font(.footnote).foregroundStyle(.secondary)
                        }
                        if !search.isEmpty && shownIds.isEmpty {
                            Text(model.t("servers.no_match", ["search": search])).foregroundStyle(.secondary)
                        }
                    }
                }
                if let said = said {
                    Section { Text(said).font(.footnote).foregroundStyle(.secondary) }
                }
                if compact && !grouped.isEmpty {
                    Section { } header: { SectionHeading(text: model.elsewhere.hereName(model.strings), palette: palette) }
                } else if !model.elsewhere.others.isEmpty || (!(model.rented.list.value?.servers ?? []).isEmpty && !model.servers.isEmpty) {
                    Section(model.elsewhere.hereName(model.strings)) {}
                }
                ForEach(grouped.indices, id: \.self) { index in
                    let group = grouped[index]
                    Section {
                        ForEach(group.rows) { row in
                            if compact {
                                ServerSheetRow(row: row, fresh: model.serversFresh, busy: busy[row.id], act: { action in
                                    if action == "start" {
                                        run("start", row.id)
                                    } else {
                                        stopOne = row.id
                                    }
                                })
                                .listRowBackground(Color.clear)
                                .listRowInsets(EdgeInsets(top: 6, leading: 0, bottom: 6, trailing: 0))
                                .contextMenu { arrangeMenu(row, shown: group.rows.map(\.id)) }
                            } else {
                                NavigationLink(value: ServerRoute.server(row.id)) {
                                    ServerRowView(row: row, fresh: model.serversFresh)
                                }
                                .contextMenu { arrangeMenu(row, shown: group.rows.map(\.id)) }
                            }
                        }
                    } header: {
                        if grouped.count > 1 || !group.name.isEmpty {
                            let name = group.name.isEmpty ? model.t("servers.no_group") : group.name
                            if compact { SectionHeading(text: name, palette: palette) } else { Text(name) }
                        }
                    } footer: {
                        if !compact && index == grouped.count - 1 {
                            Text(model.t("mobile.servers.more_on_pc"))
                        }
                    }
                }
                RentedSection(compact: compact)
                ElsewhereSection(search: search)
                if compact && (AddServer.allowed(model.me) || Rented.mayConnect(model.me)) {
                    Section {
                        HStack(spacing: 12) {
                            if AddServer.allowed(model.me) {
                                NavigationLink(value: ServerRoute.add) {
                                    Label(model.t("add.way_new"), systemImage: CbIcon.plus)
                                }
                                .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
                            }
                            if Rented.mayConnect(model.me) {
                                NavigationLink(value: ServerRoute.connectRented) {
                                    Label(model.t("mobile.servers.connect_rented"), systemImage: CbIcon.cloud)
                                }
                                .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
                            }
                        }
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets())
                    }
                }
            }
            .refreshable {
                await model.refreshServers()
                await model.rented.load()
            }
            // Rented servers: an agent without them answers 404 and none show.
            .task(id: model.me?.user) { await model.rented.load() }
            .scrollContentBackground(.hidden)
            .background(model.basePalette(colorScheme).sheet)
            .binder(current: nil)
            .navigationTitle(model.t("mobile.servers.title"))
            .searchable(text: $search, prompt: model.t("servers.search"))
            .confirmationDialog(
                model.t("servers.stop_all_title", [
                    "n": model.servers.filter { (stopping ?? []).contains($0.id) && $0.state != States.OFFLINE }.count,
                ]),
                isPresented: Binding(get: { stopping != nil }, set: { if !$0 { stopping = nil } }),
                titleVisibility: .visible
            ) {
                Button(model.t("servers.stop_all"), role: .destructive) {
                    let ids = stopping ?? []
                    stopping = nil
                    Task { await model.allServers("stop", ids: ids) }
                }
            } message: {
                Text(model.t("servers.stop_all_body"))
            }
            .alert(
                model.t("confirm.stop_title"),
                isPresented: Binding(get: { stopOne != nil }, set: { if !$0 { stopOne = nil } })
            ) {
                Button(model.t("action.stop"), role: .destructive) {
                    if let id = stopOne {
                        run("stop", id)
                    }
                    stopOne = nil
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) { stopOne = nil }
            } message: {
                Text(model.t("confirm.stop_body"))
            }
            .alert(
                model.t("servers.group_title"),
                isPresented: Binding(get: { grouping != nil }, set: { if !$0 { grouping = nil } })
            ) {
                TextField(model.t("servers.group_title"), text: $groupName)
                Button(model.t("action.save")) {
                    if let row = grouping {
                        let name = String(groupName.prefix(40))
                        Task { await model.groupServer(row.id, group: name) }
                    }
                    grouping = nil
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) { grouping = nil }
            } message: {
                Text(model.t("servers.group_ask"))
            }
            .toolbar {
                if !compact && AddServer.allowed(model.me) {
                    ToolbarItem(placement: .primaryAction) {
                        NavigationLink(value: ServerRoute.add) {
                            Image(systemName: "plus")
                        }
                        .accessibilityLabel(model.t("mobile.add.title"))
                    }
                }
            }
            .navigationDestination(for: ServerRoute.self) { route in
                switch route {
                case .server(let id):
                    ServerView(serverId: id)
                case .page(let id, .console):
                    ConsoleView(serverId: id)
                case .page(let id, .chat):
                    if compact { PlayersView(serverId: id) } else { ChatView(serverId: id) }
                case .page(let id, .players):
                    PlayersView(serverId: id)
                case .page(let id, .performance):
                    PerformanceView(serverId: id)
                case .page(let id, .backups):
                    BackupsView(serverId: id)
                case .page(let id, .world):
                    if compact { BackupsView(serverId: id, toWorld: true) } else { WorldRestoreView(serverId: id) }
                case .page(let id, .schedules):
                    SchedulesView(serverId: id)
                case .page(let id, .events):
                    if compact { ActivityView(serverId: id, crashes: false) } else { EventsView(serverId: id) }
                case .page(let id, .crashes):
                    if compact { ActivityView(serverId: id, crashes: true) } else { CrashesView(serverId: id) }
                case .crash(let id, let crashId):
                    CrashView(serverId: id, crashId: crashId)
                case .content(let id):
                    ContentView(serverId: id)
                case .game(let id):
                    if compact { SettingsPageView(serverId: id, toGame: true) } else { GameSettingsView(serverId: id) }
                case .settings(let id):
                    if compact { SettingsPageView(serverId: id, toGame: false) } else { ServerSettingsView(serverId: id) }
                case .quests(let id):
                    QuestsView(serverId: id)
                case .diagnose(let id):
                    DiagnoseView(serverId: id)
                case .store(let id):
                    StoreScreen(serverId: id)
                case .rented(let id):
                    RentedView(id: id)
                case .connectRented:
                    ConnectPanelView()
                case .add:
                    AddServerView()
                case .addPage(let page):
                    AddServerView(page: page)
                case .addSchedule(let id):
                    AddScheduleView(serverId: id)
                case .newQuest(let id, let which):
                    NewQuestView(serverId: id, which: which)
                }
            }
        }
    }

    /// The owner's Move up, Move down and Put in a group (long press).
    @ViewBuilder
    private func arrangeMenu(_ row: ServerRow, shown: [String]) -> some View {
        if model.me?.isOwner != false {
            Button(model.t("servers.move_up")) {
                Task { await model.moveServer(row.id, shown: shown, up: true) }
            }
            Button(model.t("servers.move_down")) {
                Task { await model.moveServer(row.id, shown: shown, up: false) }
            }
            Button(model.t("servers.group")) {
                groupName = row.group ?? ""
                grouping = row
            }
        }
    }

    private var statusLine: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let problem = model.serversProblem {
                Label(problem.message(model.strings), systemImage: "exclamationmark.triangle")
                    .foregroundStyle(model.basePalette(colorScheme).tone(.warning))
            }
            if model.serversProblem == .unreachable || model.waking || model.wakeFailed {
                wake
            }
            TimelineView(.periodic(from: .now, by: 30)) { context in
                HStack(spacing: 8) {
                    if model.live {
                        Image(systemName: "dot.radiowaves.left.and.right")
                            .foregroundStyle(model.basePalette(colorScheme).tone(.success))
                            .accessibilityHidden(true)
                        Text(model.t("mobile.servers.live"))
                        Text(hiding: "·")
                            .accessibilityHidden(true)
                    }
                    Text(model.t("mobile.servers.checked", [
                        "when": Display.ago(model.strings, model.serversCheckedAt, now: context.date.timeIntervalSince1970),
                    ]))
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
                .accessibilityElement(children: .combine)
            }
        }
    }

    /// "Wake <PC>" when the PC doesn't answer, for an iPhone allowed to wake
    /// it: asks the helping PC, or opens the router's wake page.
    @ViewBuilder
    private var wake: some View {
        if let kept = model.keptWake, kept.offered {
            let pc = kept.info.pc.isEmpty ? (model.pairing?.host ?? "") : kept.info.pc
            if model.waking {
                Label(model.t("desktop.wake.waking", ["pc": pc]), systemImage: "power")
                    .font(.footnote)
            } else {
                if model.wakeFailed {
                    Text(model.t("desktop.wake.failed", ["pc": pc]))
                        .font(.footnote)
                        .foregroundStyle(model.basePalette(colorScheme).tone(.danger))
                }
                Button(model.t("desktop.wake.button", ["pc": pc])) {
                    model.wakePC()
                }
                .buttonStyle(.borderedProminent)
                .frame(minHeight: 44)
            }
        }
    }

    /// One Start or Stop at a time per server; the PC's answer shows on top.
    private func run(_ action: String, _ id: String) {
        guard busy[id] == nil else { return }
        busy[id] = action
        Task {
            said = await model.perform(action, serverId: id)
            busy[id] = nil
        }
    }
}

/// One server in the list.
struct ServerRowView: View {
    let row: ServerRow
    /// The last read worked; otherwise state and players read Unknown.
    let fresh: Bool

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let players: Int? = fresh ? row.playersOnline : nil
        let words = Display.state(fresh ? row.label : "unknown")
        HStack(spacing: 12) {
            ColorBadge(hex: row.color, size: 16)
            VStack(alignment: .leading, spacing: 4) {
                Text(row.test ? row.name + " · " + model.t("test.badge") : row.name)
                    .font(.headline)
                HStack(spacing: 6) {
                    Text(model.t(words.key))
                        .foregroundStyle(model.basePalette(colorScheme).tone(words.tone))
                    Text(hiding: "·")
                        .foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    Image(systemName: "person.2")
                        .foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    Text(Display.players(model.strings, players, row.maxPlayers))
                        .foregroundStyle(.secondary)
                }
                .font(.subheadline)
            }
        }
        .frame(minHeight: 44)
        .accessibilityElement(children: .combine)
    }
}

/// A server on an upright phone: its colour down the side, name, status,
/// players, version (and in Technical its port and game speed), and Start
/// or Stop.
struct ServerSheetRow: View {
    let row: ServerRow
    /// The last read worked; otherwise state and players read Unknown.
    let fresh: Bool
    /// The action on its way, if any.
    let busy: String?
    let act: (String) -> Void

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let palette = model.serverPalette(row.color, colorScheme)
        let label = fresh ? row.label : "unknown"
        let details = [
            [row.test ? model.t("test.badge") : nil, row.typeName, row.minecraftVersion].compactMap { $0 }.joined(separator: " "),
            model.technical ? row.gamePort?.port.map { model.t("mobile.servers.port", ["port": $0]) } : nil,
            model.technical && fresh ? row.tps.map { model.t("mobile.servers.tps", ["tps": Display.fixed($0, 1)]) } : nil,
        ].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        let control = model.me?.forServer(row.id).can(Permissions.SERVER_CONTROL) == true
        // The one button: Start when it can start, else Stop when it can stop.
        let action = fresh ? Display.actions(row.can, canControl: control).map(\.action).first { $0 == "start" || $0 == "stop" } : nil
        HStack(spacing: 0) {
            Rectangle()
                .fill(Color.fromHex(ServerColors.badge(row.color)?.fill) ?? palette.neutral)
                .frame(width: 6)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 10) {
                NavigationLink(value: ServerRoute.server(row.id)) {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(row.name).font(CbType.h2).foregroundStyle(palette.textPrimary)
                            HStack(spacing: 12) {
                                StatusMark(label: label, strings: model.strings, palette: palette)
                                if fresh && row.state == States.ONLINE {
                                    Label(Display.players(model.strings, row.playersOnline, row.maxPlayers), systemImage: CbIcon.players)
                                        .font(.subheadline)
                                        .foregroundStyle(palette.textSecondary)
                                }
                            }
                            if !details.isEmpty {
                                Text(details).font(CbType.small).foregroundStyle(palette.textSecondary)
                            }
                        }
                        Spacer()
                        Image(systemName: CbIcon.chev)
                            .foregroundStyle(palette.textTertiary)
                            .accessibilityHidden(true)
                    }
                    .contentShape(Rectangle())
                    .accessibilityElement(children: .combine)
                }
                .buttonStyle(.plain)
                if let action = action {
                    Button(model.t(busy == nil ? "action.\(action)" : busy == "start" ? "action.starting" : "action.stopping")) { act(action) }
                        .buttonStyle(CbButtonStyle(kind: action == "start" ? .primary : .plain, palette: palette))
                        .disabled(busy != nil)
                }
            }
            .padding(16)
        }
        .background(palette.surface, in: RoundedRectangle(cornerRadius: 16))
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(palette.edge, lineWidth: 1.5))
    }
}
