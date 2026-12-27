import Core
import SwiftUI

/// A kick or ban waiting for "yes", with its optional reason.
private struct Asking {
    let action: String
    let name: String
}

/// Who is online, everyone seen, and Minecraft's whitelist, operators and
/// bans, with their buttons. On an upright phone the chat is on this page too,
/// and a player's buttons are in a sheet. Each button is a console command;
/// the app says what the console answered, never that it worked when the
/// console didn't confirm it.
struct PlayersView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @State private var asking: Asking?
    @State private var reason = ""
    @State private var typedName = ""
    @State private var open: String?
    @State private var waiting: Asking?
    @State private var chatText = ""
    @State private var listKind = "whitelist"
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical

    private var pages: ServerPages { model.pages(serverId) }
    private var canManage: Bool { model.can(Permissions.PLAYERS_MANAGE) }
    private var canOp: Bool { model.can(Permissions.PLAYERS_OP) }
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }
    private var readsChat: Bool { model.me?.readsConsole != false }

    var body: some View {
        let pages = self.pages
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("page.players")) { palette in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if compact {
                        PageTitle(title: model.t("desktop.page.players_chat"), palette: palette)
                    } else if readsChat {
                        PageLinkCard(title: model.t("page.chat"), route: .page(serverId, .chat), palette: palette)
                    }
                    if let problem = pages.playerProblem {
                        ProblemRow(text: problem, palette: palette)
                    }
                    if let problem = pages.players.problem {
                        // What's online now is a current state: not shown after a failed read.
                        ProblemCard(problem: problem, palette: palette) { await pages.loadPlayers() }
                    } else if let page = pages.players.value {
                        if compact { compactContent(page, palette) } else { content(page, palette) }
                    } else {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                    if compact && readsChat && (pages.players.problem != nil || pages.players.value == nil) {
                        chatPart(palette)
                    }
                }
                .padding(16)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .refreshable { await load(pages) }
            .sheet(
                isPresented: Binding(get: { open != nil }, set: { if !$0 { open = nil } }),
                onDismiss: {
                    // Kick or ban asks once the sheet is gone.
                    if let waiting = waiting {
                        asking = waiting
                        self.waiting = nil
                    }
                }
            ) {
                if let name = open, let page = pages.players.value {
                    playerSheet(name, page, palette)
                }
            }
            .alert(
                askTitle,
                isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                presenting: asking,
                actions: { ask in askButtons(ask) },
                message: { ask in Text(model.t("players.\(ask.action)_body", ["name": ask.name])) }
            )
        }
        .task(id: serverId) { await load(pages) }
        .onChange(of: compact) {
            if compact && readsChat && pages.chat.value == nil { Task { await pages.loadChat() } }
        }
    }

    private func load(_ pages: ServerPages) async {
        await pages.loadPlayers()
        await pages.loadHours()
        if canManage { await pages.loadCommunity() }
        if compact && readsChat { await pages.loadChat() }
    }

    // MARK: - The page

    @ViewBuilder
    private func content(_ page: PlayersPage, _ palette: Palette) -> some View {
        online(page, palette)
        recent(palette)
        if canManage {
            addByName(page, palette)
        }
        if let hours = pages.hours {
            hoursCard(hours, palette)
        }
        if let lists = page.lists {
            listCard("players.whitelist", "players.whitelist_empty", lists.whitelist, "whitelist", canRemove: canManage, palette)
            listCard("players.ops", "players.ops_empty", lists.ops, "ops", canRemove: canManage && canOp, palette)
            listCard("players.banned", "players.banned_empty", lists.banned, "banned", canRemove: canManage, palette)
            hint(model.t("players.whitelist_note"), palette)
        }
        if canManage {
            linkedAccounts(palette)
            whitelistHelp(palette)
        }
        everyone(page, palette)
        hint(model.t("players.no_ip"), palette)
    }

    @ViewBuilder
    private func online(_ page: PlayersPage, _ palette: Palette) -> some View {
        section(Display.onlineNow(model.strings, page.onlineCount, page.maxPlayers), palette)
        if canManage && page.running == false {
            hint(model.t("players.start_first"), palette)
        }
        if page.onlineCount == nil {
            hint(model.t("overview.players_unknown_hint"), palette)
        } else if page.online.isEmpty {
            EmptyCard(title: model.t("players.nobody"), palette: palette)
        } else {
            ForEach(page.online, id: \.username) { player in
                CardBox(palette: palette) {
                    HStack(spacing: 10) {
                        Face(palette: palette)
                        Text(hiding: player.username)
                            .font(.headline)
                            .foregroundStyle(palette.textPrimary)
                    }
                    Text(
                        model.t("players.col_session") + ": " + Display.playingFor(model.strings, player)
                            + (player.edition == "bedrock" ? " · " + model.t("players.bedrock") : "")
                    )
                    .font(.footnote)
                    .foregroundStyle(palette.textSecondary)
                    buttons(
                        PlayerButtons.forPlayer(player.username, online: true, page: page, canManage: canManage, canOp: canOp),
                        player.username, palette
                    )
                }
            }
        }
    }

    @ViewBuilder
    private func recent(_ palette: Palette) -> some View {
        let actions = pages.recentActions
        if !actions.isEmpty {
            section(model.t("players.recent_actions"), palette)
            CardBox(palette: palette) {
                ForEach(actions, id: \.id) { action in
                    let state = Display.actionState(action.state)
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(model.t("players.do_\(action.kind)") + " · " + action.name)
                                .foregroundStyle(palette.textPrimary)
                            if let message = action.message, !message.isEmpty {
                                Text(hiding: message)
                                    .font(.footnote)
                                    .foregroundStyle(palette.textSecondary)
                            }
                        }
                        Spacer()
                        if state.busy {
                            ProgressView().controlSize(.small)
                        }
                        Text(model.t(state.key))
                            .font(.footnote)
                            .foregroundStyle(palette.tone(state.tone))
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    private func addByName(_ page: PlayersPage, _ palette: Palette) -> some View {
        let typed = typedName.trimmingCharacters(in: .whitespaces)
        let bad = !typed.isEmpty && !PlayerButtons.validName(typed, edition: page.edition)
        let bedrock = page.edition == "bedrock"
        var actions = [PlayerActions.WHITELIST_ADD]
        if canOp && !bedrock { actions.append(PlayerActions.OP) }
        if page.bans != false { actions.append(PlayerActions.BAN) }
        let busy = pages.playerBusy != nil
        return VStack(alignment: .leading, spacing: 12) {
            section(model.t("players.add_title"), palette)
            CardBox(palette: palette) {
                TextField(model.t("players.add_name"), text: $typedName)
                    .textFieldStyle(.roundedBorder)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .onChange(of: typedName) {
                        if typedName.count > 32 { typedName = String(typedName.prefix(32)) }
                    }
                Text(model.t(!bad ? "players.add_hint" : (bedrock ? "players.bad_gamertag" : "players.bad_name")))
                    .font(.footnote)
                    .foregroundStyle(bad ? palette.danger : palette.textSecondary)
                FlowLayout(spacing: 8) {
                    ForEach(actions, id: \.self) { action in
                        Button(model.t("players.do_\(action)")) {
                            press(action, typed)
                            if !PlayerActions.CONFIRM.contains(action) { typedName = "" }
                        }
                        .buttonStyle(.bordered)
                        .tint(action == PlayerActions.BAN ? palette.danger : palette.accentInk)
                        .disabled(busy || typed.isEmpty || bad)
                    }
                }
                if bedrock && canOp {
                    hint(model.t("players.bedrock_op_online"), palette)
                }
            }
        }
    }

    /// One of Minecraft's lists, with Remove on each name for someone allowed.
    @ViewBuilder
    private func listCard(
        _ titleKey: String, _ emptyKey: String, _ list: PlayerList?, _ kind: String,
        canRemove: Bool, _ palette: Palette
    ) -> some View {
        section(model.t(titleKey), palette)
        CardBox(palette: palette) {
            if let players = list?.players {
                if players.isEmpty {
                    Text(model.t(emptyKey)).foregroundStyle(palette.textSecondary)
                }
                ForEach(Array(players.enumerated()), id: \.offset) { _, entry in
                    listed(entry, kind, canRemove: canRemove, palette)
                }
            } else {
                Text(hiding: list?.reason ?? model.t("value.unknown"))
                    .foregroundStyle(palette.textSecondary)
            }
            if let file = list?.file {
                hint(model.t("players.from_file", ["file": file]), palette)
            }
        }
    }

    @ViewBuilder
    private func listed(_ entry: ListedPlayer, _ kind: String, canRemove: Bool, _ palette: Palette) -> some View {
        if let name = entry.name {
            let action = PlayerButtons.removeFrom(kind)
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(hiding: name).foregroundStyle(palette.textPrimary)
                    if kind == "banned", let reason = entry.reason, !reason.isEmpty {
                        Text(model.t("players.col_reason") + ": " + reason)
                            .font(.footnote)
                            .foregroundStyle(palette.textSecondary)
                    }
                }
                Spacer()
                if canRemove {
                    Button(model.t("players.do_\(action)")) { press(action, name) }
                        .buttonStyle(.borderless)
                        .disabled(pages.playerBusy != nil)
                }
            }
            .frame(minHeight: 44)
        } else {
            // Bedrock: an operator known only by Xbox number.
            VStack(alignment: .leading, spacing: 2) {
                Text(hiding: entry.uuid ?? model.t("value.unknown")).foregroundStyle(palette.textPrimary)
                hint(model.t("players.xuid_only"), palette)
            }
        }
    }

    @ViewBuilder
    private func everyone(_ page: PlayersPage, _ palette: Palette) -> some View {
        section(model.t("players.everyone"), palette)
        if page.known.isEmpty {
            EmptyCard(title: model.t("players.none"), hint: model.t("players.none_hint"), palette: palette)
        }
        TimelineView(.periodic(from: .now, by: 30)) { context in
            VStack(spacing: 12) {
                ForEach(page.known, id: \.username) { known in
                    let online = page.online.contains { $0.username.lowercased() == known.username.lowercased() }
                    let seen = model.t("players.col_last") + ": "
                        + Display.ago(model.strings, known.lastSeen, now: context.date.timeIntervalSince1970)
                    let tags = PlayerButtons.tags(known.username, page: page).map { model.t($0) }
                    CardBox(palette: palette) {
                        HStack(spacing: 10) {
                            Face(palette: palette)
                            Text(hiding: known.username)
                                .font(.headline)
                                .foregroundStyle(palette.textPrimary)
                        }
                        let modpack = PlayerButtons.modpack(model.strings, known).map { [$0] } ?? []
                        Text(([seen] + modpack + tags).joined(separator: " · "))
                            .font(.footnote)
                            .foregroundStyle(palette.textSecondary)
                        buttons(
                            PlayerButtons.forPlayer(known.username, online: online, page: page, canManage: canManage, canOp: canOp),
                            known.username, palette
                        )
                    }
                }
            }
        }
    }

    // MARK: - Upright phone

    @ViewBuilder
    private func compactContent(_ page: PlayersPage, _ palette: Palette) -> some View {
        section(Display.onlineNow(model.strings, page.onlineCount, page.maxPlayers), palette)
        CardBox(palette: palette) {
            if page.onlineCount == nil {
                Text(model.t("value.unknown")).foregroundStyle(palette.textSecondary)
            } else if page.online.isEmpty {
                Text(model.t("players.nobody")).foregroundStyle(palette.textSecondary)
            }
            ForEach(page.online, id: \.username) { player in
                playerRow(
                    player.username,
                    model.t("players.col_session") + ": " + Display.playingFor(model.strings, player)
                        + (player.edition == "bedrock" ? " · " + model.t("players.bedrock") : ""),
                    palette
                )
            }
        }
        if canManage && page.running == false {
            Text(model.t("players.start_first")).font(.footnote).foregroundStyle(palette.textSecondary)
        }
        recent(palette)
        if readsChat {
            chatPart(palette)
        }
        if let lists = page.lists {
            listsPart(page, lists, palette)
        }
        if canManage {
            linkedAccounts(palette)
            whitelistHelp(palette)
        }
        section(model.t("players.everyone"), palette)
        CardBox(palette: palette) {
            if page.known.isEmpty {
                Text(model.t("players.none")).foregroundStyle(palette.textSecondary)
            }
            TimelineView(.periodic(from: .now, by: 30)) { context in
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(page.known, id: \.username) { known in
                        let seen = model.t("players.col_last") + ": "
                            + Display.ago(model.strings, known.lastSeen, now: context.date.timeIntervalSince1970)
                        let modpack = PlayerButtons.modpack(model.strings, known).map { [$0] } ?? []
                        let tags = PlayerButtons.tags(known.username, page: page).map { model.t($0) }
                        playerRow(known.username, ([seen] + modpack + tags).joined(separator: " · "), palette)
                    }
                }
            }
        }
        if let hours = pages.hours {
            hoursCard(hours, palette)
        }
    }

    /// A player as one row that opens their sheet.
    private func playerRow(_ name: String, _ line: String, _ palette: Palette) -> some View {
        Button {
            open = name
        } label: {
            HStack(spacing: 10) {
                Face(palette: palette)
                VStack(alignment: .leading, spacing: 2) {
                    Text(hiding: name)
                        .font(.body.weight(.medium))
                        .foregroundStyle(palette.textPrimary)
                    Text(hiding: line)
                        .font(.footnote)
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
                Image(systemName: CbIcon.chev)
                    .foregroundStyle(palette.textSecondary)
                    .accessibilityHidden(true)
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
    }

    /// One player: who they are, what is known about them, and their buttons.
    private func playerSheet(_ name: String, _ page: PlayersPage, _ palette: Palette) -> some View {
        let online = page.online.first { $0.username.lowercased() == name.lowercased() }
        let known = page.known.first { $0.username.lowercased() == name.lowercased() }
        let all = PlayerButtons.forPlayer(name, online: online != nil, page: page, canManage: canManage, canOp: canOp)
        let rest = all.filter { $0 != PlayerActions.BAN }
        let busy = pages.playerBusy
        let strings = model.strings
        return TimelineView(.periodic(from: .now, by: 30)) { context in
            let now = context.date.timeIntervalSince1970
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 14) {
                    Face(palette: palette, side: 56)
                    VStack(alignment: .leading, spacing: 4) {
                        FlowLayout(spacing: 8) {
                            Text(hiding: name)
                                .font(CbType.h2)
                                .foregroundStyle(palette.textPrimary)
                            ForEach(PlayerButtons.tags(name, page: page), id: \.self) { tag in
                                Tag(text: model.t(tag), palette: palette)
                            }
                        }
                        Text(
                            online.map { model.t("players.col_session") + ": " + Display.playingFor(strings, $0) }
                                ?? model.t("players.col_last") + ": " + Display.ago(strings, known?.lastSeen, now: now)
                        )
                        .font(CbType.small)
                        .foregroundStyle(palette.textSecondary)
                    }
                }
                .accessibilityElement(children: .combine)
                if let known = known {
                    let stats = [
                        ("players.col_total", known.totalSecondsLive.map { Display.duration(strings, $0) } ?? model.t("value.unknown")),
                        ("players.col_sessions", known.sessions.map { String($0) } ?? model.t("value.unknown")),
                        ("players.col_first", Display.ago(strings, known.firstSeen, now: now)),
                        ("players.col_last", Display.ago(strings, known.lastSeen, now: now)),
                    ]
                    LazyVGrid(columns: [GridItem(.flexible(), alignment: .leading), GridItem(.flexible(), alignment: .leading)], spacing: 12) {
                        ForEach(stats, id: \.0) { key, value in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(model.t(key)).font(CbType.small).foregroundStyle(palette.textSecondary)
                                Text(hiding: value).foregroundStyle(palette.textPrimary)
                            }
                            .accessibilityElement(children: .combine)
                        }
                    }
                }
                if !rest.isEmpty {
                    FlowLayout(spacing: 8) {
                        ForEach(rest, id: \.self) { action in
                            Button(model.t(busy == "\(action):\(name)" ? "players.sending" : "players.do_\(action)")) {
                                press(action, name)
                            }
                            .buttonStyle(CbButtonStyle(kind: .plain, palette: palette))
                            .disabled(busy != nil)
                        }
                    }
                }
                if all.contains(PlayerActions.BAN) {
                    Button(model.t("players.do_ban")) { press(PlayerActions.BAN, name) }
                        .buttonStyle(CbButtonStyle(kind: .danger, palette: palette, big: true))
                        .disabled(busy != nil)
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 28)
            .padding(.bottom, 12)
        }
        .fitSheet(palette: palette)
    }

    /// The live chat in a console-coloured box, newest at the bottom, and a
    /// field to answer as Server.
    @ViewBuilder
    private func chatPart(_ palette: Palette) -> some View {
        let pages = self.pages
        let messages = pages.chat.value
        section(model.t("page.chat"), palette)
        if let problem = pages.chat.problem {
            ProblemCard(problem: problem, palette: palette) { await pages.loadChat() }
        }
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 4) {
                    if messages == nil {
                        ProgressView().frame(maxWidth: .infinity)
                    } else if messages?.isEmpty == true {
                        Text(model.t("chat.empty")).foregroundStyle(palette.textSecondary)
                    }
                    ForEach(Array((messages ?? []).enumerated()), id: \.offset) { _, message in
                        ChatMessageLine(message: message, palette: palette)
                    }
                    Color.clear.frame(height: 1).id("bottom")
                }
                .padding(12)
            }
            .frame(height: 240)
            .background(palette.consoleBg, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(palette.edge, lineWidth: 1.5))
            .onAppear { proxy.scrollTo("bottom", anchor: .bottom) }
            .onChange(of: messages?.last) { proxy.scrollTo("bottom", anchor: .bottom) }
        }
        if model.can(Permissions.CHAT_SEND) {
            if let problem = pages.chatProblem {
                Text(problem).font(.footnote).foregroundStyle(palette.danger)
            }
            if pages.chatRunning == false {
                Text(model.t("chat.offline")).font(.footnote).foregroundStyle(palette.textSecondary)
            }
            HStack(spacing: 8) {
                TextField(model.t("chat.placeholder"), text: $chatText)
                    .textFieldStyle(.roundedBorder)
                    .submitLabel(.send)
                    .accessibilityLabel(model.t("chat.input_label"))
                    .onSubmit { sendChat() }
                    .onChange(of: chatText) {
                        if chatText.count > ChatBuffer.MAX_LENGTH {
                            chatText = String(chatText.prefix(ChatBuffer.MAX_LENGTH))
                        }
                    }
                Button { sendChat() } label: {
                    Image(systemName: CbIcon.send).frame(width: 44, height: 44)
                }
                .tint(palette.accentInk)
                .accessibilityLabel(model.t("chat.send"))
                .disabled(pages.chatSending || chatText.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private func sendChat() {
        let pages = self.pages
        guard !pages.chatSending else { return }
        let typed = chatText
        Task {
            if await pages.sendChat(typed, model.strings) { chatText = "" }
        }
    }

    /// Whitelist, ops and banned players, one at a time, with Remove on each
    /// and a field to add by name.
    @ViewBuilder
    private func listsPart(_ page: PlayersPage, _ lists: PlayerLists, _ palette: Palette) -> some View {
        let list = listKind == "ops" ? lists.ops : listKind == "banned" ? lists.banned : lists.whitelist
        let canRemove = canManage && (listKind != "ops" || canOp)
        section(model.t("mobile.players.lists"), palette)
        Picker(model.t("mobile.players.lists"), selection: $listKind) {
            Text(model.t("players.whitelist")).tag("whitelist")
            Text(model.t("players.ops")).tag("ops")
            Text(model.t("players.banned")).tag("banned")
        }
        .pickerStyle(.segmented)
        CardBox(palette: palette) {
            if let players = list?.players {
                if players.isEmpty {
                    Text(model.t("players.\(listKind)_empty")).foregroundStyle(palette.textSecondary)
                }
                ForEach(Array(players.enumerated()), id: \.offset) { _, entry in
                    compactListed(entry, canRemove: canRemove, palette)
                }
            } else {
                Text(hiding: list?.reason ?? model.t("value.unknown"))
                    .foregroundStyle(palette.textSecondary)
            }
        }
        if model.technical, let file = list?.file {
            hint(model.t("players.from_file", ["file": file]), palette)
        }
        addToList(page, palette)
    }

    @ViewBuilder
    private func compactListed(_ entry: ListedPlayer, canRemove: Bool, _ palette: Palette) -> some View {
        if let name = entry.name {
            let action = PlayerButtons.removeFrom(listKind)
            HStack(spacing: 10) {
                Face(palette: palette)
                VStack(alignment: .leading, spacing: 2) {
                    Text(hiding: name).foregroundStyle(palette.textPrimary)
                    if listKind == "banned", let reason = entry.reason, !reason.isEmpty {
                        Text(model.t("players.col_reason") + ": " + reason)
                            .font(.footnote)
                            .foregroundStyle(palette.textSecondary)
                    }
                }
                .accessibilityElement(children: .combine)
                Spacer()
                if canRemove {
                    Button { press(action, name) } label: {
                        Image(systemName: CbIcon.bad).frame(width: 44, height: 44)
                    }
                    .tint(palette.textSecondary)
                    .accessibilityLabel(model.t("players.do_\(action)") + ": " + name)
                    .disabled(pages.playerBusy != nil)
                }
            }
            .frame(minHeight: 44)
        } else {
            VStack(alignment: .leading, spacing: 2) {
                Text(hiding: entry.uuid ?? model.t("value.unknown")).foregroundStyle(palette.textPrimary)
                Text(model.t("players.xuid_only")).font(.footnote).foregroundStyle(palette.textSecondary)
            }
            .accessibilityElement(children: .combine)
        }
    }

    @ViewBuilder
    private func addToList(_ page: PlayersPage, _ palette: Palette) -> some View {
        let add: String? = !canManage ? nil
            : listKind == "ops" ? (canOp && page.edition != "bedrock" ? PlayerActions.OP : nil)
            : listKind == "banned" ? (page.bans != false ? PlayerActions.BAN : nil)
            : PlayerActions.WHITELIST_ADD
        if let add = add {
            let typed = typedName.trimmingCharacters(in: .whitespaces)
            let bad = !typed.isEmpty && !PlayerButtons.validName(typed, edition: page.edition)
            HStack(alignment: .top, spacing: 8) {
                VStack(alignment: .leading, spacing: 4) {
                    TextField(model.t("players.add_title"), text: $typedName)
                        .textFieldStyle(.roundedBorder)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onChange(of: typedName) {
                            if typedName.count > 32 { typedName = String(typedName.prefix(32)) }
                        }
                    if bad {
                        Text(model.t(page.edition == "bedrock" ? "players.bad_gamertag" : "players.bad_name"))
                            .font(.footnote)
                            .foregroundStyle(palette.danger)
                    }
                }
                Button(model.t("mobile.players.add")) {
                    press(add, typed)
                    if !PlayerActions.CONFIRM.contains(add) { typedName = "" }
                }
                .buttonStyle(CbButtonStyle(kind: .tonal, palette: palette))
                .disabled(pages.playerBusy != nil || typed.isEmpty || bad)
            }
        }
    }

    // MARK: - Linked accounts and whitelist help

    /// Discord members and their Minecraft accounts, with Bedrock players'
    /// link requests to approve. Shown once there is something in it.
    @ViewBuilder
    private func linkedAccounts(_ palette: Palette) -> some View {
        if let links = pages.links, !links.links.isEmpty || !links.requests.isEmpty {
            let busy = pages.playerBusy != nil
            section(model.t("discord.links.title"), palette)
            ForEach(links.requests) { request in
                LinkRequestCard(request: request, players: links.players, busy: busy, palette: palette) { approve, uuid in
                    let pages = self.pages
                    Task { await pages.answerLink(request.id, approve: approve, uuid: uuid, model.strings) }
                }
            }
            if !links.links.isEmpty {
                CardBox(palette: palette) {
                    ForEach(links.links) { link in
                        HStack(alignment: .firstTextBaseline) {
                            Text(Community.linkLine(model.strings, link)).foregroundStyle(palette.textPrimary)
                            Spacer()
                            Button(model.t("discord.links.remove")) {
                                let pages = self.pages
                                Task { await pages.unlink(link.uuid, model.strings) }
                            }
                            .buttonStyle(.borderless)
                            .disabled(busy)
                        }
                        .frame(minHeight: 44)
                    }
                }
            }
        }
    }

    /// Requests to join from Discord, addresses an IP whitelist add-on
    /// turned away (always partly hidden), and what an offline-mode server uses.
    @ViewBuilder
    private func whitelistHelp(_ palette: Palette) -> some View {
        if let help = pages.whitelist {
            let note = Community.whitelistNote(model.strings, help)
            let busy = pages.playerBusy != nil
            if note != nil || !help.forms.isEmpty || !help.addresses.isEmpty {
                section(model.t("whitelist.title"), palette)
                if let note = note {
                    Text(note)
                        .font(.footnote)
                        .foregroundStyle(help.addon == nil ? palette.danger : palette.textSecondary)
                }
                ForEach(help.forms) { form in
                    CardBox(palette: palette) {
                        Text(model.t("whitelist.asks", ["member": form.discordName, "name": form.name, "why": form.why]))
                            .foregroundStyle(palette.textPrimary)
                        FlowLayout(spacing: 8) {
                            answerButton("discord.links.approve", busy, palette) { pages, s in await pages.answerForm(form.id, approve: true, s) }
                            answerButton("discord.links.refuse", busy, palette) { pages, s in await pages.answerForm(form.id, approve: false, s) }
                        }
                    }
                }
                ForEach(help.addresses) { address in
                    CardBox(palette: palette) {
                        Text(Community.addressLine(model.strings, address)).foregroundStyle(palette.textPrimary)
                        FlowLayout(spacing: 8) {
                            if address.state == "new" {
                                answerButton("whitelist.allow", busy, palette) { pages, s in await pages.answerAddress(address.id, allow: true, s) }
                                answerButton("whitelist.ignore", busy, palette) { pages, s in await pages.answerAddress(address.id, allow: false, s) }
                            }
                            answerButton("whitelist.remove", busy, palette) { pages, s in await pages.removeAddress(address.id, s) }
                        }
                    }
                }
                if !help.addresses.isEmpty {
                    hint(model.t("whitelist.addresses_hint", ["addon": help.ipAddon ?? ""]), palette)
                }
            }
        }
    }

    private func answerButton(
        _ key: String, _ busy: Bool, _ palette: Palette, _ call: @escaping (ServerPages, Strings) async -> Void
    ) -> some View {
        Button(model.t(key)) {
            let pages = self.pages
            let strings = model.strings
            Task { await call(pages, strings) }
        }
        .buttonStyle(.bordered)
        .tint(palette.accentInk)
        .disabled(busy)
    }

    // MARK: - Small parts

    @ViewBuilder
    private func buttons(_ actions: [String], _ name: String, _ palette: Palette) -> some View {
        if !actions.isEmpty {
            let busy = pages.playerBusy
            FlowLayout(spacing: 8) {
                ForEach(actions, id: \.self) { action in
                    let danger = action == PlayerActions.KICK || action == PlayerActions.BAN
                    Button(model.t(busy == "\(action):\(name)" ? "players.sending" : "players.do_\(action)")) {
                        press(action, name)
                    }
                    .buttonStyle(.bordered)
                    .tint(danger ? palette.danger : palette.accentInk)
                    .disabled(busy != nil)
                }
            }
        }
    }

    @ViewBuilder
    private func section(_ text: String, _ palette: Palette) -> some View {
        if compact {
            SectionHeading(text: text, palette: palette).padding(.top, 8)
        } else {
            Text(text)
                .font(.heading())
                .foregroundStyle(palette.textPrimary)
                .padding(.top, 8)
                .accessibilityAddTraits(.isHeader)
        }
    }

    /// When people play: one bar per hour of the day, the average busiest count.
    /// An hour never measured is a striped bar that reads Unknown, never 0.
    private func hoursCard(_ hours: PlayerHours, _ palette: Palette) -> some View {
        let top = PlayerButtons.hoursTop(hours)
        let bar = palette.accentInk
        let faint = palette.textSecondary
        return CardBox(palette: palette) {
            Text(model.t("activity.title"))
                .font(.body.weight(.medium))
                .foregroundStyle(palette.textPrimary)
            Canvas { context, size in
                let left: CGFloat = 24
                let bottom: CGFloat = 18
                let h = size.height - bottom
                let slot = (size.width - left) / 24
                context.draw(Text(verbatim: PlayerButtons.hoursCount(top)).font(.caption2).foregroundStyle(faint), at: CGPoint(x: left - 4, y: 0), anchor: .topTrailing)
                context.draw(Text(verbatim: "0").font(.caption2).foregroundStyle(faint), at: CGPoint(x: left - 4, y: h), anchor: .bottomTrailing)
                var axis = Path()
                axis.move(to: CGPoint(x: left, y: h))
                axis.addLine(to: CGPoint(x: size.width, y: h))
                context.stroke(axis, with: .color(faint.opacity(0.4)), lineWidth: 1)
                for hour in hours.hours {
                    let x = left + CGFloat(hour.hour) * slot + slot * 0.15
                    let w = slot * 0.7
                    if let average = hour.average {
                        let height = CGFloat(average / top) * h
                        context.fill(Path(CGRect(x: x, y: h - height, width: w, height: height)), with: .color(bar))
                    } else {
                        // Not measured: a full-height striped bar.
                        var stripes = Path()
                        var y: CGFloat = 0
                        while y < h {
                            stripes.move(to: CGPoint(x: x, y: Swift.min(h, y + w)))
                            stripes.addLine(to: CGPoint(x: x + w, y: y))
                            y += 6
                        }
                        context.stroke(stripes, with: .color(faint.opacity(0.35)), lineWidth: 1.5)
                    }
                    if hour.hour % 6 == 0 {
                        context.draw(Text(verbatim: PlayerButtons.clock(hour.hour)).font(.caption2).foregroundStyle(faint), at: CGPoint(x: x, y: size.height), anchor: .bottomLeading)
                    }
                }
            }
            .frame(height: 130)
            .accessibilityElement()
            .accessibilityLabel(model.t("activity.graph"))
            .accessibilityValue(PlayerButtons.hoursSummary(model.strings, hours))
            hint(PlayerButtons.hoursLine(model.strings, hours), palette)
        }
    }

    private func hint(_ text: String, _ palette: Palette) -> some View {
        Text(text)
            .font(.footnote)
            .foregroundStyle(palette.textSecondary)
    }

    // MARK: - Pressing

    private func press(_ action: String, _ name: String) {
        if PlayerActions.CONFIRM.contains(action) {
            reason = ""
            if open != nil {
                waiting = Asking(action: action, name: name)
                open = nil
            } else {
                asking = Asking(action: action, name: name)
            }
        } else {
            open = nil
            let pages = self.pages
            Task { await pages.playerAction(action, name: name, reason: nil, model.strings) }
        }
    }

    private var askTitle: String {
        guard let ask = asking else { return "" }
        return model.t("players.\(ask.action)_title", ["name": ask.name])
    }

    /// Kick or ban: asks first, with an optional reason the player sees.
    @ViewBuilder
    private func askButtons(_ ask: Asking) -> some View {
        TextField(model.t("players.reason"), text: $reason)
            .onChange(of: reason) {
                if reason.count > PlayerButtons.REASON_LENGTH {
                    reason = String(reason.prefix(PlayerButtons.REASON_LENGTH))
                }
            }
        Button(model.t("players.do_\(ask.action)"), role: .destructive) {
            let pages = self.pages
            let given = reason
            Task { await pages.playerAction(ask.action, name: ask.name, reason: given, model.strings) }
        }
        Button(model.t("mobile.common.cancel"), role: .cancel) {}
    }
}

/// A Bedrock player's link request: which recent player it is (the same
/// name picked first), then Approve or Say no.
private struct LinkRequestCard: View {
    let request: LinkRequest
    let players: [RecentPlayer]
    let busy: Bool
    let palette: Palette
    let answer: (Bool, String?) -> Void

    @Environment(AppModel.self) private var model
    @State private var picked: String?

    var body: some View {
        CardBox(palette: palette) {
            Text(model.t("discord.links.asks", ["member": request.discordName, "name": request.name]))
                .foregroundStyle(palette.textPrimary)
            if players.isEmpty {
                Text(model.t("discord.links.no_players"))
                    .font(.footnote)
                    .foregroundStyle(palette.textSecondary)
            } else {
                Picker(model.t("discord.links.pick"), selection: $picked) {
                    ForEach(players, id: \.uuid) { player in
                        Text(hiding: player.name).tag(Optional(player.uuid))
                    }
                }
            }
            FlowLayout(spacing: 8) {
                Button(model.t("discord.links.approve")) { answer(true, picked) }
                    .buttonStyle(.bordered)
                    .tint(palette.accentInk)
                    .disabled(busy || picked == nil)
                Button(model.t("discord.links.refuse")) { answer(false, nil) }
                    .buttonStyle(.bordered)
                    .tint(palette.accentInk)
                    .disabled(busy)
            }
        }
        .onAppear {
            if picked == nil { picked = Community.likelyPlayer(request, players)?.uuid }
        }
    }
}

/// Buttons in rows, wrapping onto the next row when they don't fit.
struct FlowLayout: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = arrange(subviews, width: proposal.width ?? .infinity)
        let width = rows.map(\.width).max() ?? 0
        let height = rows.map(\.height).reduce(0, +) + spacing * CGFloat(max(rows.count - 1, 0))
        return CGSize(width: proposal.width ?? width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for row in arrange(subviews, width: bounds.width) {
            var x = bounds.minX
            for index in row.items {
                let size = subviews[index].sizeThatFits(.unspecified)
                subviews[index].place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
                x += size.width + spacing
            }
            y += row.height + spacing
        }
    }

    private struct Row {
        var items: [Int] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
    }

    private func arrange(_ subviews: Subviews, width: CGFloat) -> [Row] {
        var rows: [Row] = []
        var row = Row()
        for index in subviews.indices {
            let size = subviews[index].sizeThatFits(.unspecified)
            let needed = row.items.isEmpty ? size.width : row.width + spacing + size.width
            if needed > width && !row.items.isEmpty {
                rows.append(row)
                row = Row()
            }
            row.width = row.items.isEmpty ? size.width : row.width + spacing + size.width
            row.height = max(row.height, size.height)
            row.items.append(index)
        }
        if !row.items.isEmpty { rows.append(row) }
        return rows
    }
}
