import Core
import SwiftUI

/// Server settings: how Command Block runs this server (Game settings are
/// the game's own rules; mirrors ServerSettings.kt). Name and color, what
/// happens after a crash, sleep when empty, backups kept, and the start and
/// stop limits. Save sends only what changed; a refused value says why
/// under its field. Someone who may only look sees it all read-only.
struct ServerSettingsView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @State private var asking: SetupAsk?

    private var setup: SetupPages { model.pages(serverId).setup }

    var body: some View {
        let setup = self.setup
        ServerFrame(serverId: serverId, title: model.t("page.server_settings")) { palette in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    PageLinkCard(title: model.t("page.game_settings"), route: .game(serverId), palette: palette)
                    ServerSettingsSection(serverId: serverId, setup: setup, compact: false, palette: palette) { asking = $0 }
                }
                .padding(16)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .refreshable { await Self.reload(setup) }
            .modifier(ServerSettingsAsks(serverId: serverId, setup: setup, asking: $asking))
        }
        .task(id: serverId) {
            setup.said = nil
            await Self.load(setup, copies: Duplicate.allowed(model.me))
        }
    }

    static func load(_ setup: SetupPages, copies: Bool) async {
        await setup.loadSettings()
        await setup.loadMemory()
        await setup.loadVersion()
        await setup.loadCrossplay()
        await setup.loadInternet()
        await setup.loadDdns()
        if copies { await setup.loadCopyOptions() }
    }

    static func reload(_ setup: SetupPages) async {
        await load(setup, copies: false)
        await setup.loadPlayit()
    }
}

/// The questions Server settings asks before a big step, and what each
/// answer does.
struct ServerSettingsAsks: ViewModifier {
    let serverId: String
    let setup: SetupPages
    @Binding var asking: SetupAsk?

    @Environment(AppModel.self) private var model

    func body(content: Self.Content) -> some View {
        content.alert(askTitle, isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } })) {
            Button(askButton,
                   role: asking == .remove || (asking == .change && setup.report?.value.map(VersionChange.danger) == true) ? .destructive : nil) {
                let strings = model.strings
                let what = asking
                asking = nil
                Task {
                    switch what {
                    case .rollBack: await setup.rollBack(strings)
                    case .change: await setup.changeVersion(strings)
                    case .crossplayOn: await setup.setCrossplay(true, strings)
                    case .mcsrvstat: await setup.testInternet(allow: true, strings)
                    case .removeDuckDns: await setup.ddnsCall(strings) { try await $0.removeDdns(kind: "duckdns") }
                    case .removeNoIp: await setup.ddnsCall(strings) { try await $0.removeDdns(kind: "noip") }
                    case .playitMcsrvstat: await setup.playitCall(strings) { try await $0.testPlayit(serverId: serverId, allow: true) }
                    case .playitStop: await setup.playitCall(strings) { try await $0.playitAction(serverId: serverId, action: "stop") }
                    case .waterdogOn:
                        let box = setup.waterdogBox
                        await setup.playitCall(strings) { try await $0.setUpWaterdog(serverId: serverId, box: box) }
                    case .waterdogOff: await setup.playitCall(strings) { try await $0.stopWaterdog(serverId: serverId) }
                    case .consoleOn: await setup.setConsoleFriends(true, strings)
                    // The server is gone: back to All servers, not to its page.
                    case .remove: if await setup.removeServer(strings) { model.serversPath = [] }
                    case nil: break
                    }
                }
            }
            Button(model.t("mobile.common.cancel"), role: .cancel) { asking = nil }
        } message: {
            Text(askBody)
        }
    }

    private var askTitle: String {
        switch asking {
        case .rollBack: return model.t("version.back_title")
        case .change: return model.t("version.confirm_title", ["name": setup.report?.value.map(VersionChange.target) ?? ""])
        case .crossplayOn: return model.t("cross.on_title")
        case .mcsrvstat: return model.t("address.test")
        case .removeDuckDns, .removeNoIp: return model.t("ddns.remove")
        case .playitMcsrvstat: return model.t("address.test")
        case .playitStop: return model.t("playit.stop")
        case .waterdogOn: return model.t("playit.bedrock_confirm_title")
        case .waterdogOff: return model.t("playit.waterdog_stop")
        case .consoleOn: return model.t("console.risk_title")
        case .remove: return model.t("serverset.remove_title", ["name": model.servers.first(where: { $0.id == serverId })?.name ?? serverId])
        case nil: return ""
        }
    }

    private var askButton: String {
        switch asking {
        case .rollBack: return model.t("version.back_button")
        case .crossplayOn: return model.t("cross.on_button")
        case .mcsrvstat: return model.t("address.test")
        case .removeDuckDns, .removeNoIp: return model.t("ddns.remove")
        case .playitMcsrvstat: return model.t("address.test")
        case .playitStop: return model.t("playit.stop")
        case .waterdogOn: return model.t("playit.bedrock_set_up")
        case .consoleOn: return model.t("console.risk_button")
        case .waterdogOff: return model.t("playit.waterdog_stop")
        case .remove: return model.t("serverset.remove_confirm")
        default: return model.t("version.confirm_button")
        }
    }

    private var askBody: String {
        switch asking {
        case .rollBack: return model.t("version.back_body")
        case .crossplayOn: return Crossplay.confirm(model.strings, setup.crossPort)
        case .mcsrvstat: return model.t("address.test_ask", ["address": setup.internet.value.flatMap(Internet.address) ?? ""])
        case .removeDuckDns: return model.t("ddns.remove_body", ["name": setup.ddns.value?.duckdns?.name ?? ""])
        case .removeNoIp: return model.t("ddns.remove_body", ["name": setup.ddns.value?.noip?.name ?? ""])
        case .playitMcsrvstat: return model.t("address.test_ask", ["address": setup.playit.value.flatMap(Playit.javaAddress) ?? ""])
        case .playitStop: return model.t("playit.stop_body")
        case .waterdogOn: return model.t("playit.bedrock_confirm_body")
        case .waterdogOff: return model.t("playit.waterdog_stop_body")
        case .consoleOn: return model.t("console.risk_body")
        case .remove: return model.t("serverset.remove_body")
        default: return model.t("version.confirm_body")
        }
    }
}

/// The Server settings cards. `compact` is the upright phone's Settings
/// page: no help lines, address, name and memory first, and the Technical
/// parts (cores, version, Java options, files) only in Technical mode.
/// Duplicate and Remove are then the page's own buttons at the bottom.
struct ServerSettingsSection: View {
    let serverId: String
    let setup: SetupPages
    let compact: Bool
    let palette: Palette
    let ask: (SetupAsk) -> Void

    @Environment(AppModel.self) private var model

    var body: some View {
        let canEdit = ServerForm.editable(model.me)
        let read = setup.settings
        if !compact {
            Text(model.t("mobile.serverset.intro"))
                .foregroundStyle(palette.textPrimary)
        }
        if !canEdit && model.me != nil {
            Hint(text: model.t("mobile.serverset.read_only"), palette: palette)
        }
        if let problem = read.problem {
            ProblemCard(problem: problem, palette: palette) { await setup.loadSettings() }
        }
        if let settings = read.value {
            if compact {
                address
                identity(settings, canEdit)
                memory(canEdit)
                // Bedrock players is for Java servers; a Bedrock server has them already.
                if edition != "bedrock" { crossplay(canEdit) }
                groups(settings, canEdit)
                if model.technical {
                    cores(settings, canEdit)
                    version(canEdit)
                    javaOptions
                    files
                }
            } else {
                address
                identity(settings, canEdit)
                groups(settings, canEdit)
                files
                cores(settings, canEdit)
                version(canEdit)
                crossplay(canEdit)
                memory(canEdit)
                javaOptions
                if Duplicate.allowed(model.me) {
                    SectionTitle(text: model.t("dup.title"), palette: palette)
                    CardBox(palette: palette) { DuplicateCardView(setup: setup, serverId: serverId, palette: palette) }
                }
                if RemoveServer.allowed(model.me) {
                    SectionTitle(text: model.t("serverset.remove"), palette: palette)
                    CardBox(palette: palette) { RemoveCardView(setup: setup, palette: palette, ask: ask) }
                }
            }
        } else if read.problem == nil {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    private var edition: String? { model.servers.first(where: { $0.id == serverId })?.edition }

    @ViewBuilder
    private var address: some View {
        if !compact { SectionTitle(text: model.t("address.title"), palette: palette) }
        CardBox(palette: palette) {
            AddressCardView(setup: setup, serverId: serverId, palette: palette, compact: compact, ask: ask)
        }
    }

    @ViewBuilder
    private func identity(_ settings: ServerSettings, _ canEdit: Bool) -> some View {
        if !compact { SectionTitle(text: model.t("serverset.identity"), palette: palette) }
        CardBox(palette: palette) {
            SettingField(
                label: model.t("serverset.name"), kind: "text", value: setup.shown(ServerForm.NAME),
                locked: !canEdit, problem: setup.fieldProblems[ServerForm.NAME], palette: palette
            ) { setup.edit(ServerForm.NAME, String($0.prefix(ServerForm.NAME_LIMIT))) }
            ServerColorPicker(
                colors: settings.palette, current: setup.color ?? settings.color, locked: !canEdit, palette: palette, hint: !compact
            ) { setup.pickColor($0) }
        }
    }

    @ViewBuilder
    private func groups(_ settings: ServerSettings, _ canEdit: Bool) -> some View {
        let strings = model.strings
        ForEach(ServerForm.GROUPS.filter { ServerForm.shown($0, technical: model.technical, me: model.me, edition: edition) }, id: \.titleKey) { group in
            SectionTitle(text: model.t(group.titleKey), palette: palette)
            CardBox(palette: palette) {
                ForEach(group.fields, id: \.key) { field in
                    SettingField(
                        label: model.t(field.labelKey), kind: field.kind, value: setup.shown(field.key),
                        locked: !canEdit, problem: setup.fieldProblems[field.key], palette: palette,
                        hint: compact ? nil : field.hintKey.map { model.t($0, ["minutes": ServerForm.initial(settings, "monitor.crash_window_minutes")]) }
                    ) { setup.edit(field.key, $0) }
                }
                if group.titleKey == "serverset.sleep" {
                    Text(ServerForm.sleepLine(strings, settings))
                        .foregroundStyle(palette.textSecondary)
                }
                if !compact, let note = group.noteKey {
                    Hint(text: model.t(note), palette: palette)
                }
            }
        }
        if canEdit {
            let words = model.t(setup.busy == "settings" ? "action.saving" : "mobile.serverset.save")
            if compact {
                Button(words) { Task { await setup.saveSettings(strings) } }
                    .buttonStyle(CbButtonStyle(kind: .primary, palette: palette))
                    .disabled(setup.busy != nil)
            } else {
                Button {
                    Task { await setup.saveSettings(strings) }
                } label: {
                    Text(words).frame(minHeight: 32)
                }
                .buttonStyle(.borderedProminent)
                .tint(palette.accent)
                .disabled(setup.busy != nil)
            }
        }
        if compact {
            SavedPulse(said: setup.said, palette: palette)
        } else {
            SaidRow(said: setup.said, palette: palette)
        }
    }

    @ViewBuilder
    private var files: some View {
        if FolderPicker.allowed(model.me) {
            if compact {
                CardBox(palette: palette) {
                    NavigationLink { FilesView(serverId: serverId) } label: {
                        Label(model.t("files.open"), systemImage: CbIcon.folder)
                            .foregroundStyle(palette.textPrimary)
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    }
                }
            } else {
                SectionTitle(text: model.t("files.title"), palette: palette)
                CardBox(palette: palette) {
                    NavigationLink(model.t("files.open")) { FilesView(serverId: serverId) }
                    Hint(text: model.t("files.hint"), palette: palette)
                }
            }
        }
    }

    @ViewBuilder
    private func cores(_ settings: ServerSettings, _ canEdit: Bool) -> some View {
        SectionTitle(text: model.t("serverset.cpu"), palette: palette)
        CardBox(palette: palette) { coresCard(setup, settings.cpu, canEdit, palette) }
    }

    @ViewBuilder
    private func version(_ canEdit: Bool) -> some View {
        SectionTitle(text: model.t("version.title"), palette: palette)
        CardBox(palette: palette) {
            VersionCardView(setup: setup, canEdit: canEdit, palette: palette, ask: ask)
        }
    }

    @ViewBuilder
    private func crossplay(_ canEdit: Bool) -> some View {
        SectionTitle(text: model.t("cross.title"), palette: palette)
        CardBox(palette: palette) {
            CrossplayCardView(setup: setup, canEdit: canEdit, palette: palette, ask: ask)
        }
    }

    @ViewBuilder
    private func memory(_ canEdit: Bool) -> some View {
        if !compact { SectionTitle(text: model.t("memory.title"), palette: palette) }
        CardBox(palette: palette) { memoryCard(setup, canEdit, palette) }
    }

    @ViewBuilder
    private var javaOptions: some View {
        if let memory = setup.memory.value, RawText.allowed(model.me, technical: model.technical) {
            CardBox(palette: palette) {
                RawEditorView(
                    title: model.t("mobile.raw.args_title"),
                    hint: model.t("mobile.raw.args_hint"),
                    saved: memory.jvmArgs.joined(separator: " "),
                    changes: { RawText.argChanges(memory.jvmArgs, RawText.args($0)) },
                    busy: setup.busy != nil,
                    palette: palette
                ) { typed in
                    let strings = model.strings
                    Task { await setup.saveJavaOptions(RawText.args(typed), strings) }
                }
                HideableNote(key: "memory.raw_warning", palette: palette)
                if let before = setup.argsBefore {
                    let strings = model.strings
                    Presses(presses: [
                        Press(title: model.t("changes.undo"), enabled: setup.busy == nil) {
                            Task { await setup.saveJavaOptions(before, strings, undoing: true) }
                        },
                    ], palette: palette)
                }
            }
        }
    }
}

extension ServerSettingsSection {
    /// Which CPU cores the server may use, who else uses each, and what the
    /// running server really got; or why this PC can't limit them.
    @ViewBuilder
    func coresCard(_ setup: SetupPages, _ cpu: CpuOverview, _ canEdit: Bool, _ palette: Palette) -> some View {
        if !cpu.supported || (cpu.logicalCores ?? 0) == 0 {
            Text(cpu.unsupportedReason ?? model.t("serverset.cpu_unreadable"))
                .foregroundStyle(palette.textSecondary)
        } else {
            let count = cpu.logicalCores ?? 0
            let shared = CpuCores.sharedBy(cpu)
            Toggle(model.t("serverset.all_cores", ["count": count]), isOn: Binding(get: { setup.everyCore }, set: { setup.setAllCores($0) }))
                .disabled(!canEdit)
                .foregroundStyle(palette.textPrimary)
            if !setup.everyCore {
                ForEach(0..<count, id: \.self) { core in
                    Toggle(isOn: Binding(get: { setup.pickedCores.contains(core) }, set: { _ in setup.toggleCore(core) })) {
                        VStack(alignment: .leading) {
                            Text(model.t("serverset.core", ["n": core + 1]))
                            if let names = shared[core] {
                                Text(model.t("serverset.core_shared", ["names": names.joined(separator: ", ")]))
                                    .font(.footnote)
                                    .foregroundStyle(palette.textSecondary)
                            }
                        }
                    }
                    .disabled(!canEdit)
                    .foregroundStyle(palette.textPrimary)
                }
            }
            Text(CpuCores.nowLine(model.strings, cpu))
                .foregroundStyle(palette.textSecondary)
            if let problem = cpu.status.problems.first {
                Text(hiding: problem).foregroundStyle(palette.danger)
            }
            if canEdit {
                HStack {
                    Button(model.t(setup.busy == "cores" ? "action.saving" : "action.save")) {
                        let strings = model.strings
                        Task { await setup.saveCores(strings) }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(palette.accent)
                    Button(model.t("serverset.half_cores")) { setup.pickHalf(count) }
                        .buttonStyle(.bordered)
                }
                .disabled(setup.busy != nil)
            }
        }
    }

    /// The memory slider: bounded by the PC's memory, with the warning when
    /// every running server together may use more than the PC has.
    @ViewBuilder
    func memoryCard(_ setup: SetupPages, _ canEdit: Bool, _ palette: Palette) -> some View {
        if let problem = setup.memory.problem {
            Text(problem.message(model.strings)).foregroundStyle(palette.danger)
        }
        if let memory = setup.memory.value {
            let bedrock = model.servers.first(where: { $0.id == serverId })?.edition == "bedrock"
            Text(model.t("memory.label")).foregroundStyle(palette.textPrimary)
            Text(memory.totalMb.map { model.t("memory.pc_has", ["total": Memory.gb($0)]) } ?? model.t("memory.pc_unknown"))
                .foregroundStyle(palette.textSecondary)
            if Memory.slider(memory) {
                let chosen = setup.memoryChoice ?? Memory.start(memory)
                HStack {
                    // Stops at every whole GB.
                    SnapSlider(
                        value: chosen, marks: Memory.marks(memory), label: model.t("memory.label"),
                        say: Memory.gb, palette: palette, change: { setup.slideMemory(Double($0)) }
                    )
                    .disabled(!canEdit)
                    Text(Memory.gb(chosen)).foregroundStyle(palette.textPrimary).monospacedDigit()
                }
                Text(Memory.nowLine(model.strings, memory)).foregroundStyle(palette.textSecondary)
                if let warning = Memory.warning(model.strings, memory, chosen) {
                    Text(warning).foregroundStyle(palette.tone(.warning))
                }
                if canEdit {
                    Button(model.t(setup.busy == "memory" ? "action.saving" : "memory.save")) {
                        let strings = model.strings
                        Task { await setup.saveMemory(strings) }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(palette.accent)
                    .disabled(setup.busy != nil)
                }
            } else if !memory.takesMemoryLimit {
                Text(Memory.noSlider(model.strings, memory, bedrock: bedrock)).foregroundStyle(palette.textSecondary)
            }
        } else if setup.memory.problem == nil {
            ProgressView().frame(maxWidth: .infinity)
        }
    }
}

/// One setting: a switch, or a box for a number or words.
struct SettingField: View {
    let label: String
    let kind: String
    let value: String
    let locked: Bool
    let problem: String?
    let palette: Palette
    var hint: String? = nil
    let change: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if kind == "bool" {
                Toggle(label, isOn: Binding(get: { value == "true" }, set: { change($0 ? "true" : "false") }))
                    .disabled(locked)
                    .foregroundStyle(palette.textPrimary)
            } else {
                Text(label)
                    .foregroundStyle(palette.textPrimary)
                TextField(label, text: Binding(get: { value }, set: { change($0) }))
                    .textFieldStyle(.roundedBorder)
                    .keyboardType(kind == "int" ? .numberPad : kind == "number" ? .decimalPad : .default)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(kind == "text" ? .sentences : .never)
                    .disabled(locked)
            }
            if let problem {
                Text(hiding: problem)
                    .font(.footnote)
                    .foregroundStyle(palette.danger)
            }
            if let hint, !hint.isEmpty {
                Hint(text: hint, palette: palette)
            }
        }
        .frame(minHeight: 44, alignment: .leading)
    }
}

/// The palette as dots, and a box for any color typed as #RRGGBB. The
/// preview is the server's badge, so its text is checked to stay readable.
struct ServerColorPicker: View {
    let colors: [PaletteColor]
    let current: String?
    let locked: Bool
    let palette: Palette
    var hint = true
    let pick: (String) -> Void

    @Environment(AppModel.self) private var model
    @State private var typed = ""

    var body: some View {
        let typedColor = ServerForm.color(typed)
        let bad = !typed.isEmpty && typedColor == nil
        VStack(alignment: .leading, spacing: 8) {
            Text(model.t("serverset.color"))
                .foregroundStyle(palette.textPrimary)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 44))], alignment: .leading, spacing: 10) {
                ForEach(colors, id: \.id) { color in
                    let chosen = color.hex.caseInsensitiveCompare(current ?? "") == .orderedSame
                    Button {
                        pick(color.hex)
                    } label: {
                        Circle()
                            .fill(Color.fromHex(color.hex) ?? .gray)
                            .frame(width: 36, height: 36)
                            .overlay(Circle().stroke(chosen ? palette.textPrimary : palette.textSecondary, lineWidth: chosen ? 3 : 1))
                            .frame(width: 44, height: 44)
                    }
                    .disabled(locked)
                    .accessibilityLabel(model.t("color.\(color.id)"))
                    .accessibilityAddTraits(chosen ? .isSelected : [])
                }
            }
            TextField(model.t("serverset.custom_color"), text: Binding(get: { typed }, set: { text in
                typed = String(text.prefix(7))
                if let hex = ServerForm.color(typed) { pick(hex) }
            }))
            .textFieldStyle(.roundedBorder)
            .autocorrectionDisabled()
            .textInputAutocapitalization(.characters)
            .disabled(locked)
            if bad || hint {
                Text(model.t(bad ? "mobile.serverset.color_bad" : "mobile.serverset.color_hint"))
                    .font(.footnote)
                    .foregroundStyle(bad ? palette.danger : palette.textSecondary)
            }
            if let rgb = ServerColors.rgb(current) {
                let fill = ServerColors.fillWithText(rgb)
                Text(hiding: (current ?? "").uppercased())
                    .padding(.horizontal, 12)
                    .padding(.vertical, 4)
                    .foregroundStyle(Color.fromHex(ServerColors.hex(fill.text)) ?? palette.textPrimary)
                    .background(RoundedRectangle(cornerRadius: 8).fill(Color.fromHex(ServerColors.hex(fill.fill)) ?? .gray))
            }
        }
        .onAppear { typed = current ?? "" }
    }
}
