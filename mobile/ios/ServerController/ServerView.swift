import Core
import SwiftUI

/// One server, tinted with its color: what
/// it's doing, for how long, who's playing, and Start, Stop or Restart.
struct ServerView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var helpShown = false
    @State private var status: ServerStatus?
    @State private var problem: AgentError?
    @State private var loaded = false
    @State private var working = false
    @State private var result: String?
    @State private var pending: QuickAction?
    /// A confirmed Restart waits here, so it can still be cancelled.
    @State private var restarting: QuickAction?
    @State private var restartIn = 0

    private var row: ServerRow? {
        model.servers.first(where: { $0.id == serverId })
    }

    var body: some View {
        let palette = model.serverPalette(row?.color, colorScheme)
        let pages = model.pages(serverId)
        // An upright phone gets the Overview; iPads and phones on their side keep the old page.
        let compact = CompactPhone(horizontal: horizontal, vertical: vertical).on
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header(palette)
                if let problem = problem {
                    card(palette) {
                        Label(problem.message(model.strings), systemImage: "exclamationmark.triangle")
                            .foregroundStyle(palette.tone(.warning))
                    }
                }
                actions(palette)
                if compact {
                    stats(palette, pages.world)
                    SectionHeading(text: model.t("mobile.server.pages"), palette: palette)
                    pageList(palette, pages.world)
                    JoinCard(pages: pages, palette: palette)
                    lastBackup(palette, pages.world)
                    players(palette)
                    nextSchedule(palette, pages.world)
                    if model.me?.readsConsole != false {
                        activity(palette, pages)
                    }
                } else {
                    players(palette)
                    screens(palette)
                    JoinCard(pages: pages, palette: palette)
                }
                SuggestionsCard(pages: pages, palette: palette)
                ChecklistCard(pages: pages, palette: palette)
            }
            .padding(16)
            .frame(maxWidth: 640)
            .frame(maxWidth: .infinity)
        }
        .background(palette.sheet.ignoresSafeArea())
        .navigationTitle(row?.name ?? status?.name ?? serverId)
        .navigationBarTitleDisplayMode(.inline)
        .binder(current: serverId)
        .refreshable {
            await load()
            await pages.loadCards()
        }
        .task(id: model.liveTick) {
            await load()
        }
        .task(id: serverId) {
            await pages.loadCards()
        }
        .task(id: "\(serverId) \(compact) \(model.technical)") {
            guard compact else { return }
            await pages.world.loadBackups()
            await pages.world.loadSchedules()
            await pages.world.loadNumbers()
            if model.me?.readsConsole != false { await pages.loadEvents() }
        }
        .toolbar {
            if compact {
                ToolbarItemGroup(placement: .topBarTrailing) {
                    if model.can(Permissions.SERVER_DIAGNOSE) {
                        NavigationLink(value: ServerRoute.diagnose(serverId)) {
                            Image(systemName: "stethoscope")
                        }
                        .accessibilityLabel(model.t("action.diagnose"))
                    }
                    Menu {
                        Picker(selection: Binding(get: { model.technical }, set: { model.setTechnical($0) })) {
                            Text(model.t("mode.simple")).tag(false)
                            Text(model.t("mode.technical")).tag(true)
                        } label: {
                            EmptyView()
                        }
                        Button(model.t("mobile.about.help")) { helpShown = true }
                    } label: {
                        Image(systemName: "ellipsis")
                    }
                    .accessibilityLabel(model.t("desktop.more"))
                }
            }
        }
        .sheet(isPresented: $helpShown) {
            NavigationStack {
                HelpAboutView()
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button(model.t("mobile.common.close")) { helpShown = false }
                        }
                    }
            }
        }
        .task(id: status?.checkingJars == true) {
            // The start waits for the jar checks; read again until they finish.
            while status?.checkingJars == true {
                try? await Task.sleep(for: .seconds(2))
                if Task.isCancelled { return }
                await load()
            }
        }
        .onAppear { model.watch(serverId) }
        .onDisappear { model.unwatch(serverId) }
        .alert(confirmTitle, isPresented: confirming, presenting: pending) { action in
            Button(model.t(action.labelKey), role: action.danger ? .destructive : nil) {
                if action.action == "restart" {
                    pending = nil
                    restartIn = 5
                    restarting = action
                } else {
                    run(action)
                }
            }
            Button(model.t("mobile.common.cancel"), role: .cancel) {}
        } message: { action in
            Text(confirmBody(action))
        }
        .task(id: restartIn) {
            guard let action = restarting else { return }
            if restartIn == 0 {
                run(action)
                restarting = nil
                return
            }
            try? await Task.sleep(for: .seconds(1))
            if !Task.isCancelled && restarting != nil { restartIn -= 1 }
        }
        .alert(
            model.t("confirm.restart_countdown", ["seconds": restartIn]),
            isPresented: Binding(
                get: { restarting != nil },
                set: { shown in
                    if !shown {
                        restarting = nil
                        restartIn = 0
                    }
                }
            ),
            presenting: restarting
        ) { action in
            Button(model.t("confirm.restart_now")) { run(action) }
            Button(model.t("mobile.common.cancel"), role: .cancel) {}
        } message: { _ in
            Text(model.t("confirm.restart_countdown_body"))
        }
    }

    // MARK: - Parts

    private func header(_ palette: Palette) -> some View {
        // Nothing old is shown as current: without a fresh read, Unknown.
        let state = status?.state ?? States.UNKNOWN
        let words = Display.state(status?.label)
        return card(palette) {
            HStack(alignment: .center, spacing: 12) {
                ColorBadge(hex: row?.color, size: 18)
                Text(row?.name ?? status?.name ?? serverId)
                    .font(.heading(.title2))
                    .foregroundStyle(palette.textPrimary)
            }
            HStack(spacing: 8) {
                Circle()
                    .fill(palette.tone(words.tone))
                    .frame(width: 10, height: 10)
                    .accessibilityHidden(true)
                Text(model.t(words.key))
                    .font(.headline)
                    .foregroundStyle(palette.tone(words.tone))
                if words.busy {
                    ProgressView()
                        .controlSize(.small)
                }
            }
            .accessibilityElement(children: .combine)
            if let uptime = Display.uptime(model.strings, state, status?.uptime) {
                Text(uptime)
                    .foregroundStyle(palette.textSecondary)
            }
            if state == States.RESTART_PENDING {
                Text(model.t("mobile.server.restart_pending"))
                    .foregroundStyle(palette.textSecondary)
            }
            // Changes that wait for a restart, and "Restart when nobody's on".
            if let waiting = Display.restartWaiting(model.strings, status, canControl: model.canControl) {
                Text(waiting.words)
                    .foregroundStyle(palette.textSecondary)
                if let action = waiting.action {
                    Button(model.t(action.labelKey)) { run(action) }
                        .frame(minHeight: 44)
                        .disabled(working)
                }
            }
            if status?.checkingJars == true {
                Text(model.t("head.checking_jars"))
                    .foregroundStyle(palette.tone(.warning))
                if model.me?.isOwner == true {
                    Button(model.t("action.skip_check")) { skipCheck() }
                        .disabled(working)
                }
            }
            if !loaded {
                ProgressView()
            }
        }
    }

    @ViewBuilder
    private func actions(_ palette: Palette) -> some View {
        let available = Display.actions(status?.can ?? [], canControl: model.canControl)
        if model.me != nil && !model.canControl {
            card(palette) {
                Text(model.t("mobile.server.not_allowed"))
                    .foregroundStyle(palette.textSecondary)
            }
        } else if !available.isEmpty || result != nil {
            card(palette) {
                ForEach(available, id: \.action) { action in
                    Button {
                        if action.confirm {
                            pending = action
                        } else {
                            run(action)
                        }
                    } label: {
                        Text(model.t(action.labelKey))
                            .font(.headline)
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .foregroundStyle(action.danger ? palette.danger : palette.accentText)
                            .background(
                                action.danger ? palette.sunken : palette.accent,
                                in: RoundedRectangle(cornerRadius: 10)
                            )
                    }
                    .buttonStyle(.plain)
                    .disabled(working)
                }
                if working {
                    ProgressView()
                        .frame(maxWidth: .infinity)
                }
                if let result = result {
                    Text(result)
                        .foregroundStyle(palette.textPrimary)
                        .accessibilityAddTraits(.updatesFrequently)
                }
            }
        }
    }

    private func players(_ palette: Palette) -> some View {
        let online = status?.playersOnline
        let list = status?.players ?? []
        return card(palette) {
            HStack {
                Text(model.t("mobile.server.players_now"))
                    .font(.heading())
                    .foregroundStyle(palette.textPrimary)
                Spacer()
                Text(Display.players(model.strings, online, status?.maxPlayers))
                    .foregroundStyle(palette.textSecondary)
            }
            .accessibilityElement(children: .combine)
            if online == nil {
                Text(model.t("overview.players_unknown"))
                    .foregroundStyle(palette.textSecondary)
            } else if list.isEmpty {
                Text(model.t("mobile.server.nobody"))
                    .foregroundStyle(palette.textSecondary)
            } else {
                ForEach(list, id: \.username) { player in
                    HStack {
                        Face(palette: palette)
                        Text(player.username)
                            .foregroundStyle(palette.textPrimary)
                        Spacer()
                        // The agent says 0 when it didn't see the join: not measured.
                        if player.sessionStarted != nil, let seconds = player.sessionSeconds {
                            Text(model.t("mobile.server.player_since", ["duration": Display.duration(model.strings, seconds)]))
                                .font(.footnote)
                                .foregroundStyle(palette.textSecondary)
                        }
                    }
                    .frame(minHeight: 44)
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    /// Players, speed, memory and CPU, each only once it was read.
    private func statTiles(_ world: WorldPages) -> [StatTile] {
        let online = status?.state == States.ONLINE
        let perf = world.performance.problem == nil ? world.performance.value : nil
        let last = perf?.series.points.last(where: { $0.tps != nil })
        var tiles: [StatTile] = []
        if online, let n = status?.playersOnline {
            tiles.append(StatTile(title: model.t("overview.players"), value: Display.players(model.strings, n, status?.maxPlayers), note: nil))
        }
        if online, let tps = last?.tps {
            let ms = model.technical ? last?.mspt : nil
            tiles.append(StatTile(title: model.t("overview.speed"), value: "\(Display.fixed(tps, 1)) \(model.t("overview.speed_unit"))",
                                  note: ms.map { model.t("overview.mspt_now", ["ms": Display.fixed($0, 0)]) }))
        }
        if online, let used = Display.memory(perf?.current.procRamMb) {
            tiles.append(StatTile(title: model.t("overview.memory"), value: used,
                                  note: Display.memory(perf?.memoryLimitMb).map { model.t("overview.of_limit", ["limit": $0]) }))
        }
        if let cpu = perf?.current.cpuPercent {
            tiles.append(StatTile(title: model.t("overview.cpu"), value: Display.pct(model.strings, cpu), note: model.t("overview.cpu_note")))
        }
        return tiles
    }

    @ViewBuilder
    private func stats(_ palette: Palette, _ world: WorldPages) -> some View {
        let tiles = statTiles(world)
        if !tiles.isEmpty {
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
                ForEach(tiles, id: \.title) { tile in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(tile.title)
                            .font(CbType.small)
                            .foregroundStyle(palette.textSecondary)
                        Text(tile.value)
                            .font(.heading(.title3))
                            .foregroundStyle(palette.textPrimary)
                        if let note = tile.note {
                            Text(note)
                                .font(CbType.small)
                                .foregroundStyle(palette.textSecondary)
                        }
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(palette.surface, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(palette.edge, lineWidth: 1))
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    /// The desktop's pages in its order, each with one line of what's there.
    private func pageList(_ palette: Palette, _ world: WorldPages) -> some View {
        let technical = model.technical
        let online = status?.state == States.ONLINE
        let last = world.backups.value?.backups.max(by: { ($0.createdAt ?? 0) < ($1.createdAt ?? 0) })
        let next = world.schedules.value?.schedules
            .filter { $0.enabled && $0.nextRun != nil }
            .min(by: { ($0.nextRun ?? 0) < ($1.nextRun ?? 0) })
        let tps = world.performance.problem == nil ? world.performance.value?.series.points.last(where: { $0.tps != nil })?.tps : nil
        return card(palette) {
            pageRow("person.2", model.t("desktop.page.players_chat"),
                    online ? status?.playersOnline.map { model.strings.tn("head.players", count: $0) } : nil,
                    .page(serverId, .players), palette)
            if technical && model.me?.readsConsole != false {
                pageRow("terminal", model.t("page.console"), nil, .page(serverId, .console), palette)
            }
            pageRow("archivebox", model.t("page.backups"), last?.createdAt.map { Display.dateTime(model.strings, $0) }, .page(serverId, .backups), palette)
            if let kind = Content.kind(row), Content.shown(row) {
                pageRow("puzzlepiece.extension", model.t(kind.titleKey), nil, .content(serverId), palette)
            }
            pageRow("clock", model.t("page.schedules"), next?.name, .page(serverId, .schedules), palette)
            if model.can(Permissions.QUESTS_MANAGE) {
                pageRow("flag", model.t("page.quests"), nil, .quests(serverId), palette)
            }
            if technical {
                pageRow("speedometer", model.t("page.performance"), tps.map { model.t("mobile.servers.tps", ["tps": Display.fixed($0, 1)]) }, .page(serverId, .performance), palette)
            }
            // Only the owner, in Technical, on a community server (agent/store.py).
            if Store.shown(row, me: model.me, technical: technical) {
                pageRow("bag", model.t("desktop.page.store"), nil, .store(serverId), palette)
            }
            // Server settings for those who may see them, else the game's own.
            pageRow("gearshape", model.t("desktop.page.settings"), nil,
                    ServerForm.visible(model.me) ? .settings(serverId) : .game(serverId), palette)
        }
    }

    private func pageRow(_ icon: String, _ title: String, _ line: String?, _ route: ServerRoute, _ palette: Palette) -> some View {
        NavigationLink(value: route) {
            HStack(spacing: 12) {
                Image(systemName: icon)
                    .foregroundStyle(palette.accentInk)
                    .frame(width: 24)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .foregroundStyle(palette.textPrimary)
                    if let line = line {
                        Text(line)
                            .font(.footnote)
                            .foregroundStyle(palette.textSecondary)
                    }
                }
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(palette.textSecondary)
                    .accessibilityHidden(true)
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
            .accessibilityElement(children: .combine)
        }
        .buttonStyle(.plain)
    }

    /// When the world was last saved, with a button to save it now.
    @ViewBuilder
    private func lastBackup(_ palette: Palette, _ world: WorldPages) -> some View {
        if world.backups.problem == nil, let list = world.backups.value {
            let last = list.backups.max(by: { ($0.createdAt ?? 0) < ($1.createdAt ?? 0) })
            SectionHeading(text: model.t("overview.last_backup"), palette: palette)
            card(palette) {
                Text(Display.dateTime(model.strings, last?.createdAt))
                    .font(.heading(.title3))
                    .foregroundStyle(palette.textPrimary)
                if let size = last?.sizeBytes {
                    Text(Display.bytes(model.strings, size))
                        .font(CbType.small)
                        .foregroundStyle(palette.textSecondary)
                }
                if model.can(Permissions.BACKUPS_CREATE) {
                    let strings = model.strings
                    Button(model.t(world.busy == "backup" ? "backup.working" : "action.back_up_now")) {
                        Task { await world.backUp(strings) }
                    }
                    .buttonStyle(.bordered)
                    .disabled(world.busy != nil)
                }
                SaidRow(said: world.said, palette: palette)
            }
        }
    }

    /// The next schedule that will run.
    @ViewBuilder
    private func nextSchedule(_ palette: Palette, _ world: WorldPages) -> some View {
        if let next = world.schedules.value?.schedules
            .filter({ $0.enabled && $0.nextRun != nil })
            .min(by: { ($0.nextRun ?? 0) < ($1.nextRun ?? 0) }) {
            SectionHeading(text: model.t("overview.next_task"), palette: palette)
            card(palette) {
                pageRow("clock", next.name, Display.dateTime(model.strings, next.nextRun), .page(serverId, .schedules), palette)
            }
        }
    }

    /// The last few things that happened, with a way to all of them.
    private func activity(_ palette: Palette, _ pages: ServerPages) -> some View {
        let latest = Array((pages.events.value ?? []).filter { Display.worthShowing($0.type, technical: model.technical) }.prefix(3))
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                SectionHeading(text: model.t("overview.activity"), palette: palette)
                NavigationLink(model.t("overview.open_events"), value: ServerRoute.page(serverId, .events))
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(palette.accentInk)
                    .fixedSize()
            }
            card(palette) {
                if let problem = pages.events.problem {
                    ProblemRow(text: problem.message(model.strings), palette: palette)
                } else if pages.events.value == nil {
                    Text(model.t("mobile.common.loading"))
                        .foregroundStyle(palette.textSecondary)
                } else if latest.isEmpty {
                    Text(model.t("overview.activity_none"))
                        .foregroundStyle(palette.textSecondary)
                }
                ForEach(Array(latest.enumerated()), id: \.offset) { _, event in
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Circle()
                            .fill(palette.tone(Display.eventTone(event.level)))
                            .frame(width: 8, height: 8)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(hiding: event.message.isEmpty ? event.type : event.message)
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(2)
                            Text(Display.ago(model.strings, event.ts, now: Date().timeIntervalSince1970))
                                .font(.footnote)
                                .foregroundStyle(palette.textSecondary)
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    /// Console, Chat, Players, Performance, Backups, Restore world,
    /// Schedules, Activity and Crashes, then Mods / Plugins / Packs (named
    /// for the server type; vanilla's only makes a modpack) and Game settings.
    private func screens(_ palette: Palette) -> some View {
        card(palette) {
            ForEach(ServerPage.allCases.filter { model.me?.readsConsole != false || !$0.readsConsole }, id: \.self) { page in
                screenLink(model.t(page.titleKey), ServerRoute.page(serverId, page), palette)
            }
            let row = model.servers.first(where: { $0.id == serverId })
            if let kind = Content.kind(row), Content.shown(row) {
                screenLink(model.t(kind.titleKey), ServerRoute.content(serverId), palette)
            }
            screenLink(model.t("page.game_settings"), ServerRoute.game(serverId), palette)
            if model.can(Permissions.SERVER_DIAGNOSE) {
                screenLink(model.t("action.diagnose"), ServerRoute.diagnose(serverId), palette)
            }
            if model.can(Permissions.QUESTS_MANAGE) {
                screenLink(model.t("page.quests"), ServerRoute.quests(serverId), palette)
            }
            if ServerForm.visible(model.me) {
                screenLink(model.t("page.server_settings"), ServerRoute.settings(serverId), palette)
            }
            // Only the owner, in Technical, on a community server (agent/store.py).
            if Store.shown(model.servers.first(where: { $0.id == serverId }), me: model.me, technical: model.technical) {
                screenLink(model.t("desktop.page.store"), ServerRoute.store(serverId), palette)
            }
        }
    }

    private func screenLink(_ title: String, _ route: ServerRoute, _ palette: Palette) -> some View {
        NavigationLink(value: route) {
            HStack {
                Text(title)
                    .foregroundStyle(palette.textPrimary)
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(palette.textSecondary)
                    .accessibilityHidden(true)
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func card<Content: View>(_ palette: Palette, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            content()
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(palette.surface, in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(palette.edge, lineWidth: 1.5)
        )
        .shadow(color: .black.opacity(0.08), radius: 3, y: 2)
    }

    // MARK: - Confirming

    private var confirming: Binding<Bool> {
        Binding(
            get: { pending != nil },
            set: { shown in
                if !shown { pending = nil }
            }
        )
    }

    private var confirmTitle: String {
        switch pending?.action ?? "" {
        case "stop": return model.t("confirm.stop_title")
        case "restart": return model.t("confirm.restart_title")
        case "force_stop": return model.t("confirm.force_stop_title")
        default: return ""
        }
    }

    private func confirmBody(_ action: QuickAction) -> String {
        switch action.action {
        case "stop": return model.t("confirm.stop_body")
        case "restart": return model.t("confirm.restart_body")
        case "force_stop": return model.t("confirm.force_stop_body")
        default: return ""
        }
    }

    // MARK: - Reading and acting

    private func load() async {
        guard let client = model.client else { return }
        do {
            status = try await client.status(serverId: serverId)
            problem = nil
        } catch let error as AgentError {
            // Never keep showing an earlier reading as current.
            status = nil
            problem = error
        } catch {
            return
        }
        loaded = true
    }

    /// Owner only: start now without waiting for the jar checks.
    private func skipCheck() {
        guard let client = model.client else { return }
        working = true
        Task {
            do {
                _ = try await client.skipCheck(serverId: serverId)
            } catch let error as AgentError {
                result = error.message(model.strings)
            } catch {}
            working = false
            await load()
        }
    }

    private func run(_ action: QuickAction) {
        pending = nil
        working = true
        result = nil
        Task {
            result = await model.perform(action.action, serverId: serverId)
            working = false
            await load()
        }
    }
}

/// One number on the Overview, with its name and a short note.
private struct StatTile {
    let title: String
    let value: String
    let note: String?
}
