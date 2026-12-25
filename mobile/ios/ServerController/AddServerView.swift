import Core
import SwiftUI
import UniformTypeIdentifiers

/// The "+" on All servers (mirrors AddServer.kt): a new server (Java or
/// Bedrock, the kinds compared, a version, name, color, memory and folder,
/// then Minecraft's rules ticked by the person), one from a modpack file on
/// the phone, one already on the PC, or servers brought back from a backup
/// folder. Nothing is started; the new server
/// opens once it's there. On upright phones each way is its own page
/// (`page`), and New server has a second page for its details.
struct AddServerView: View {
    /// Upright phones only: a way (AddServer.NEW and so on) or `details`; nil is the first page.
    var page: String? = nil

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var pickingFolder = false
    @State private var pickingPack = false
    @State private var pickingBackups = false
    @State private var web: WebLink?

    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let adding = model.adding
        let palette = model.basePalette(colorScheme)
        // Only a server this phone asked for; one being made elsewhere just locks Create.
        let settingUp = compact && adding.busy == "create"
        let title = compact ? phoneTitle(adding, settingUp: settingUp) : model.t("mobile.add.title")
        Form {
            if compact {
                Section {
                    PageTitle(title: title, sub: page == "details" && !settingUp ? adding.type?.name : nil, palette: palette)
                }
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }
            if settingUp {
                settingUpPart(adding, palette)
            } else if let job = adding.task {
                Section {
                    Text(model.t("mobile.add.working", ["step": job.step ?? job.title]))
                    if !compact { Text(model.t("mobile.add.leave_ok")).font(.footnote).foregroundStyle(.secondary) }
                }
            }
            if compact && !settingUp {
                phonePage(adding, palette)
            } else if !compact {
                tabletPage(adding)
            }
        }
        .scrollContentBackground(compact ? .hidden : .automatic)
        .background(compact ? palette.sheet : .clear)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        // The big page title says it; the bar keeps it only for the next page's back label.
        .toolbar {
            if compact { ToolbarItem(placement: .principal) { Color.clear } }
        }
        .toolbar(compact ? .hidden : .automatic, for: .tabBar)
        .onAppear {
            // Back on the first page from a way: start again from the ways.
            if compact && page == nil && adding.way != nil && !settingUp { Task { await adding.startOver() } }
        }
        .task {
            if adding.options.value == nil { await adding.loadOptions() } else { await adding.resume() }
        }
        .onDisappear {
            // Leaving half way: an uploaded pack isn't left on the PC.
            Task { await adding.leave() }
        }
        .onChange(of: adding.opened) {
            guard let id = adding.opened else { return }
            // The new server opens in place of the "+" screen.
            model.serversPath = [.server(id)]
            Task { await adding.openedShown() }
        }
        .sheet(isPresented: $pickingFolder) {
            FolderPickerView(title: model.t("mobile.add.pick_folder"), start: adding.parent) { folder in
                adding.parent = folder
                adding.typedFolder = nil
            }
        }
        .sheet(isPresented: $pickingBackups) {
            FolderPickerView(title: model.t("back.folder"), start: adding.backFolder.nonEmpty) { folder in
                adding.backFolder = folder
            }
        }
        .sheet(item: $web) { page in
            SafariView(url: page.url).ignoresSafeArea()
        }
        .fileImporter(isPresented: $pickingPack, allowedContentTypes: [.item]) { result in
            guard case .success(let url) = result else { return }
            let strings = model.strings
            guard Content.accepts(.mods, url.lastPathComponent, modpack: true) else {
                adding.said = Said(text: strings.t("mobile.content.wrong_file", ["kind": Content.MODPACK]), good: false)
                return
            }
            Task {
                do {
                    let file = try await Task.detached { try PickedCopy.make(url) }.value
                    await adding.inspect(file, strings)
                } catch {
                    adding.said = Said(text: strings.t("mobile.error.failed", ["reason": error.localizedDescription]), good: false)
                }
            }
        }
    }

    @ViewBuilder
    private func tabletPage(_ adding: AddServerPages) -> some View {
        if let problem = adding.options.problem {
            Section {
                Text(problem.message(model.strings)).foregroundStyle(.red)
                Button(model.t("mobile.common.retry")) { Task { await adding.loadOptions() } }
            }
        }
        if let options = adding.options.value {
            if let way = adding.way {
                Section {
                    Button(model.t("mobile.add.start_over")) { Task { await adding.startOver() } }
                }
                switch way {
                case AddServer.NEW: newServer(adding, options)
                case AddServer.MODPACK: fromModpack(adding, options)
                case AddServer.BACK: bringBack(adding, options)
                default: alreadyThere(adding, options)
                }
                ForEach(adding.addedLines, id: \.self) { line in Text(line) }
                if let added = adding.added {
                    Button(model.t("mobile.add.open", ["name": added.server.name])) { adding.openAdded() }
                }
            } else {
                Section(model.t("add.ways")) {
                    wayButton(adding, AddServer.NEW, "add.way_new", "mobile.add.way_new_hint")
                    wayButton(adding, AddServer.MODPACK, "add.way_modpack", "mobile.add.way_modpack_hint")
                    wayButton(adding, AddServer.HAVE, "add.way_have", "mobile.add.way_have_hint")
                    wayButton(adding, AddServer.BACK, "back.title", "mobile.add.way_back_hint")
                }
            }
            if let said = adding.said {
                Section { Text(said.text).foregroundStyle(said.good ? Color.primary : Color.red) }
            }
        } else if adding.options.problem == nil {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    private func wayButton(_ adding: AddServerPages, _ way: String, _ title: String, _ hint: String) -> some View {
        Button {
            Task { await adding.begin(way) }
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                Text(model.t(title)).foregroundStyle(.primary)
                Text(model.t(hint)).font(.footnote).foregroundStyle(.secondary)
            }
            .frame(minHeight: 44)
        }
    }

    // MARK: - Upright phones

    private func phoneTitle(_ adding: AddServerPages, settingUp: Bool) -> String {
        if settingUp { return adding.name.trimmingCharacters(in: .whitespaces).nonEmpty ?? adding.task?.title ?? "" }
        switch page ?? "" {
        case "": return model.t("mobile.add.title")
        case AddServer.NEW, "details": return model.t("add.way_new")
        case AddServer.MODPACK: return model.t("add.way_modpack")
        case AddServer.BACK: return model.t("back.title")
        default: return model.t("add.way_have")
        }
    }

    @ViewBuilder
    private func phonePage(_ adding: AddServerPages, _ palette: Palette) -> some View {
        if let problem = adding.options.problem {
            Section {
                Text(problem.message(model.strings)).foregroundStyle(palette.danger)
                Button(model.t("mobile.common.retry")) { Task { await adding.loadOptions() } }
            }
        }
        if let options = adding.options.value {
            switch page ?? "" {
            case "": phoneWays(adding, palette)
            case AddServer.NEW: newServerKind(adding, options, palette)
            case "details": newServerDetails(adding, options, palette)
            case AddServer.MODPACK: fromModpack(adding, options)
            case AddServer.BACK: bringBack(adding, options)
            default: alreadyThere(adding, options)
            }
            if page != nil {
                ForEach(adding.addedLines, id: \.self) { line in Text(line) }
                if let added = adding.added {
                    bigButton(model.t("mobile.add.open", ["name": added.server.name]), palette) { adding.openAdded() }
                }
            }
            if let said = adding.said {
                Section { Text(said.text).foregroundStyle(said.good ? palette.textPrimary : palette.danger) }
            }
        } else if adding.options.problem == nil {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    /// The ways as rows that each open their page, then Connect a rented server on its own.
    @ViewBuilder
    private func phoneWays(_ adding: AddServerPages, _ palette: Palette) -> some View {
        let ways = [
            (AddServer.NEW, "add.way_new", CbIcon.plus),
            (AddServer.MODPACK, "add.way_modpack", CbIcon.mods),
            (AddServer.HAVE, "add.way_have", CbIcon.folder),
            (AddServer.BACK, "back.title", CbIcon.backup),
        ]
        Section {
            ForEach(ways, id: \.0) { way in
                Button {
                    Task { await adding.begin(way.0) }
                    model.serversPath.append(.addPage(way.0))
                } label: {
                    phoneRow(model.t(way.1), way.2, palette)
                }
            }
        } header: {
            SectionHeading(text: model.t("add.ways"), palette: palette)
        }
        if Rented.mayConnect(model.me) {
            Section {
                Button {
                    model.serversPath.append(.connectRented)
                } label: {
                    phoneRow(model.t("desktop.rented.connect"), CbIcon.cloud, palette)
                }
            }
        }
    }

    private func phoneRow(_ text: String, _ icon: String, _ palette: Palette) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).foregroundStyle(palette.accentInk).frame(width: 24).accessibilityHidden(true)
            Text(text).foregroundStyle(palette.textPrimary)
            Spacer()
            Image(systemName: CbIcon.chev)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(palette.textSecondary)
                .accessibilityHidden(true)
        }
        .frame(minHeight: 44)
        .contentShape(Rectangle())
    }

    /// The big full-width button each phone page ends with.
    private func bigButton(_ text: String, _ palette: Palette, enabled: Bool = true, _ action: @escaping () -> Void) -> some View {
        Section {
            Button(text, action: action)
                .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
                .disabled(!enabled)
        }
        .listRowBackground(Color.clear)
        .listRowInsets(EdgeInsets())
    }

    /// Setting up: what the PC is doing now, the steps it finished, and
    /// Open stays greyed while the PC makes the server; the server opens by itself once it's there.
    @ViewBuilder
    private func settingUpPart(_ adding: AddServerPages, _ palette: Palette) -> some View {
        let job = adding.task
        Section {
            HStack(spacing: 12) {
                Text(model.t("mobile.add.working", ["step": job?.step ?? job?.title ?? adding.stepsSeen.last ?? ""]))
                    .font(.body.weight(.medium))
                    .foregroundStyle(palette.textPrimary)
                Spacer()
                // No made-up percentage: it only says it's still going, and is left out with Reduce Motion.
                if !reduceMotion { ProgressView().accessibilityHidden(true) }
            }
            ForEach(Array(adding.stepsSeen.dropLast().enumerated()), id: \.offset) { _, step in
                Label {
                    Text(step).foregroundStyle(palette.textPrimary)
                } icon: {
                    Image(systemName: CbIcon.ok).foregroundStyle(palette.success)
                }
            }
        }
        let name = adding.name.trimmingCharacters(in: .whitespaces).nonEmpty ?? job?.title ?? ""
        bigButton(model.t("mobile.add.open", ["name": name]), palette, enabled: false) {}
    }

    /// New server's first page: Java or Bedrock, then the kind, then Next.
    @ViewBuilder
    private func newServerKind(_ adding: AddServerPages, _ options: NewServerOptions, _ palette: Palette) -> some View {
        Section {
            ForEach([("java", "new.java"), ("bedrock", "new.bedrock")], id: \.0) { edition in
                let chosen = adding.edition == edition.0
                Button {
                    Task { await adding.pickEdition(edition.0) }
                } label: {
                    HStack {
                        Text(model.t(edition.1)).foregroundStyle(palette.textPrimary)
                        Spacer()
                        if chosen { Image(systemName: CbIcon.ok).foregroundStyle(palette.accentInk).accessibilityHidden(true) }
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .accessibilityAddTraits(chosen ? .isSelected : [])
            }
        } header: {
            SectionHeading(text: model.t("new.step_edition"), palette: palette)
        }
        if adding.edition == "java" {
            Section {
                ForEach(AddServer.kinds(options), id: \.id) { kind in
                    kindPick(adding, kind, recommended: kind.id == options.recommended, palette)
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets(top: 6, leading: 0, bottom: 6, trailing: 0))
                }
            } header: {
                SectionHeading(text: model.t("new.step_kind"), palette: palette)
            }
        }
        bigButton(model.t("welcome.next"), palette, enabled: adding.type != nil) {
            model.serversPath.append(.addPage("details"))
        }
    }

    /// A kind of server as a card to tap: the picked one has the ring, pale
    /// fill and a tick. VoiceOver reads it as one choice.
    private func kindPick(_ adding: AddServerPages, _ kind: ServerTypeInfo, recommended: Bool, _ palette: Palette) -> some View {
        let chosen = adding.type?.id == kind.id
        return Button {
            Task { await adding.pickType(kind) }
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Text(kind.name).font(CbType.h2).foregroundStyle(palette.textPrimary)
                    if recommended { Tag(text: model.t("new.recommended"), tone: .success, palette: palette) }
                    Spacer()
                    if chosen { Image(systemName: CbIcon.ok).foregroundStyle(palette.accentInk) }
                }
                ForEach(Array(AddServer.rows(model.strings, kind, technical: model.technical).enumerated()), id: \.offset) { _, row in
                    Text(hiding: "\(row.0): \(row.1)").font(.footnote).foregroundStyle(palette.textSecondary)
                }
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(chosen ? palette.accentSoft : palette.surface, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(chosen ? palette.accent : palette.edge, lineWidth: chosen ? 2 : 1))
            .contentShape(RoundedRectangle(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    /// New server's second page: version, name and the rest, Minecraft's rules, then Create.
    @ViewBuilder
    private func newServerDetails(_ adding: AddServerPages, _ options: NewServerOptions, _ palette: Palette) -> some View {
        if let kind = adding.type {
            if let tip = AddServer.tip(options, kind, hidden: model.hidden) {
                Section { HideableNote(key: tip, palette: palette) }
            }
            versionStep(adding, compact: true)
            detailsStep(adding, options, memory: AddServer.memoryShown(kind), compact: true)
            rulesStep(adding, options, kind.edition, compact: true)
            bigButton(model.t(adding.busy == "create" ? "new.creating" : "new.create"), palette, enabled: canCreate(adding)) {
                let strings = model.strings
                Task { await adding.create(strings) }
            }
        }
    }

    private func canCreate(_ adding: AddServerPages) -> Bool {
        AddServer.ready(name: adding.name, folder: adding.folder, version: adding.version?.minecraft, ruled: adding.ruled)
            && adding.busy == nil && adding.task == nil
    }

    /// A step's heading: the paper look's on upright phones.
    @ViewBuilder
    private func heading(_ key: String, _ compact: Bool) -> some View {
        if compact { SectionHeading(text: model.t(key), palette: model.basePalette(colorScheme)) } else { Text(model.t(key)) }
    }

    // MARK: - New server

    @ViewBuilder
    private func newServer(_ adding: AddServerPages, _ options: NewServerOptions) -> some View {
        Section(model.t("new.step_edition")) {
            Picker(model.t("new.edition"), selection: Binding(get: { adding.edition }, set: { edition in Task { await adding.pickEdition(edition) } })) {
                Text(model.t("new.java")).tag("java")
                Text(model.t("new.bedrock")).tag("bedrock")
            }
            .pickerStyle(.inline)
            .labelsHidden()
            Text(model.t(adding.edition == "bedrock" ? "new.bedrock_hint" : "new.java_hint")).font(.footnote).foregroundStyle(.secondary)
        }
        if adding.edition == "java" {
            Section {
                ForEach(AddServer.kinds(options), id: \.id) { kind in
                    kindCard(adding, kind, recommended: kind.id == options.recommended)
                }
            } header: {
                Text(model.t("new.step_kind"))
            } footer: {
                Text(model.t("new.kind_hint"))
            }
        } else {
            Section { Text(model.t("new.bedrock_versions")).font(.footnote).foregroundStyle(.secondary) }
        }
        if let kind = adding.type {
            // This kind's tips: always with tips on, else once when it's new to them.
            if let tip = AddServer.tip(options, kind, hidden: model.hidden) {
                Section { HideableNote(key: tip, palette: model.basePalette(colorScheme)) }
            }
            versionStep(adding)
            detailsStep(adding, options, memory: AddServer.memoryShown(kind))
            rulesStep(adding, options, kind.edition)
            Section {
                Button(model.t(adding.busy == "create" ? "new.creating" : "new.create")) {
                    let strings = model.strings
                    Task { await adding.create(strings) }
                }
                .disabled(!canCreate(adding))
            } footer: {
                Text(model.t("new.create_hint"))
            }
        }
    }

    private func kindCard(_ adding: AddServerPages, _ kind: ServerTypeInfo, recommended: Bool) -> some View {
        let chosen = adding.type?.id == kind.id
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(kind.name).font(.headline)
                Spacer()
                if recommended { Text(model.t("new.recommended")).font(.footnote).foregroundStyle(.green) }
            }
            ForEach(Array(AddServer.rows(model.strings, kind, technical: model.technical).enumerated()), id: \.offset) { _, row in
                Text(hiding: "\(row.0): \(row.1)").font(.footnote).foregroundStyle(.secondary)
            }
            Button(model.t(chosen ? "new.chosen" : "new.choose")) { Task { await adding.pickType(kind) } }
                .buttonStyle(.bordered)
                .disabled(chosen)
        }
        .padding(.vertical, 4)
    }

    @ViewBuilder
    private func versionStep(_ adding: AddServerPages, compact: Bool = false) -> some View {
        Section {
            if let problem = adding.versions.problem {
                Text(problem.message(model.strings)).foregroundStyle(.red)
            }
            if let versions = adding.versions.value {
                if !compact, let source = versions.source {
                    Text(model.t("new.version_hint", ["source": source])).font(.footnote).foregroundStyle(.secondary)
                }
                if versions.snapshots {
                    Toggle(model.t("new.show_snapshots"), isOn: Binding(get: { adding.snapshots }, set: { adding.snapshots = $0 }))
                }
                Picker(model.t("new.version"), selection: Binding(get: { adding.version?.minecraft ?? "" }, set: { adding.pickVersion($0) })) {
                    if adding.version == nil { Text(model.t("mobile.version.pick")).tag("") }
                    ForEach(adding.choices, id: \.minecraft) { offered in
                        Text(offered.stable ? offered.minecraft : model.t("new.snapshot_option", ["version": offered.minecraft])).tag(offered.minecraft)
                    }
                }
                if adding.type?.picksLoader == true, let loaders = adding.version?.loaders, !loaders.isEmpty {
                    Picker(model.t("new.loader_choice"), selection: Binding(get: { adding.loader ?? loaders[0] }, set: { adding.loader = $0 })) {
                        ForEach(loaders, id: \.self) { Text($0).tag($0) }
                    }
                    if !compact { Text(model.t("new.loader_hint")).font(.footnote).foregroundStyle(.secondary) }
                }
            } else if adding.versions.problem == nil {
                ProgressView().frame(maxWidth: .infinity)
            }
        } header: {
            heading("new.step_version", compact)
        }
    }

    @ViewBuilder
    private func detailsStep(_ adding: AddServerPages, _ options: NewServerOptions, memory: Bool, compact: Bool = false) -> some View {
        Section {
            TextField(model.t("add.name"), text: Binding(get: { adding.name }, set: { adding.name = String($0.prefix(60)) }))
            folderRows(adding, label: "new.folder", hint: compact ? nil : "new.folder_hint")
            Picker(model.t("welcome.who_question"), selection: Binding(get: { adding.playedBy }, set: { adding.playedBy = $0 })) {
                Text(model.t("welcome.for_unset")).tag("")
                ForEach(AddServer.playedBy.indices, id: \.self) { i in
                    Text(model.t(AddServer.playedBy[i].key)).tag(AddServer.playedBy[i].value)
                }
            }
            if AddServer.namesAsked(adding.playedBy) {
                TextField(model.t("new.players"), text: Binding(get: { adding.players }, set: { adding.players = $0 }), prompt: Text(model.t("new.players_placeholder")))
                if !compact { Text(model.t("new.players_hint")).font(.footnote).foregroundStyle(.secondary) }
            }
            // Whole gigabytes up to what the PC has; a PC with under 2 GB keeps the stepper.
            let marks = (1...max(1, (options.totalMb ?? 64 * 1024) / 1024)).map { $0 * 1024 }
            if compact, memory, marks.count > 1, let mb = adding.memoryMb {
                LabeledContent {
                    Text(hiding: Memory.gb(mb))
                } label: {
                    Text(model.t("new.memory"))
                }
                SnapSlider(
                    value: mb, marks: marks,
                    label: model.t("new.memory"), say: { Memory.gb($0) }, palette: model.basePalette(colorScheme)
                ) { adding.memoryMb = $0 }
            } else if memory, let mb = adding.memoryMb {
                Stepper(value: Binding(get: { mb }, set: { adding.nudgeMemory($0 - mb) }), in: 1024...(64 * 1024), step: 512) {
                    Text(hiding: model.t("new.memory") + ": " + Memory.gb(mb))
                }
            }
            ServerColorPicker(colors: options.palette, current: adding.color, locked: false, palette: model.serverPalette(adding.color, colorScheme)) { adding.color = $0 }
        } header: {
            heading("new.step_details", compact)
        }
    }

    @ViewBuilder
    private func folderRows(_ adding: AddServerPages, label: String, hint: String?) -> some View {
        if model.technical {
            TextField(model.t(label), text: Binding(get: { adding.typedFolder ?? adding.folder }, set: { adding.typedFolder = $0 }))
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
        } else {
            LabeledContent(model.t(label), value: adding.folder.isEmpty ? model.t("mobile.add.no_folder") : adding.folder)
        }
        Button(model.t("mobile.add.pick_folder")) { pickingFolder = true }
        if let hint { Text(model.t(hint)).font(.footnote).foregroundStyle(.secondary) }
    }

    @ViewBuilder
    private func rulesStep(_ adding: AddServerPages, _ options: NewServerOptions, _ edition: String, compact: Bool = false) -> some View {
        let bedrock = edition == "bedrock"
        Section {
            if !compact { Text(model.t(bedrock ? "new.bedrock_terms_intro" : "new.eula_intro")) }
            Button {
                if let url = URL(string: bedrock ? options.bedrock.eulaUrl : options.eulaUrl) { web = WebLink(url: url) }
            } label: {
                if compact { Label(model.t("new.eula_link"), systemImage: CbIcon.link) } else { Text(model.t("new.eula_link")) }
            }
            if bedrock {
                Button {
                    if let url = URL(string: options.bedrock.privacyUrl) { web = WebLink(url: url) }
                } label: {
                    if compact { Label(model.t("new.privacy_link"), systemImage: CbIcon.link) } else { Text(model.t("new.privacy_link")) }
                }
            }
            Toggle(model.t(AddServer.ruleKey(edition)), isOn: Binding(get: { adding.ruled }, set: { adding.ruled = $0 }))
        } header: {
            heading("new.step_rules", compact)
        }
    }

    // MARK: - From a modpack

    @ViewBuilder
    private func fromModpack(_ adding: AddServerPages, _ options: NewServerOptions) -> some View {
        Section {
            if adding.busy == "inspect" { Text(model.t("mobile.content.reading")).foregroundStyle(.secondary) }
            Button(model.t("mobile.content.modpack_choose")) { pickingPack = true }
                .disabled(adding.busy != nil)
            TextField(model.t("pack.find_placeholder"), text: Binding(get: { adding.packQuery }, set: { adding.packQuery = String($0.prefix(100)) }))
            Button(model.t(adding.busy == "find" ? "mods.searching" : "pack.find")) {
                let strings = model.strings
                Task { await adding.findPacks(strings) }
            }
            .disabled(adding.busy != nil || adding.packQuery.trimmingCharacters(in: .whitespaces).isEmpty)
        }
        if let found = adding.packsFound {
            Section {
                ForEach(found.problems, id: \.self) { Text($0).font(.footnote).foregroundStyle(.secondary) }
                Text(model.t(found.hits.isEmpty ? "mods.nothing_found" : "pack.find_pick")).font(.footnote)
                ForEach(found.hits) { hit in
                    Button {
                        let strings = model.strings
                        Task { await adding.readFound(hit, strings) }
                    } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(hit.title)
                            Text(Modpacks.about(model.strings, hit)).font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    .disabled(adding.busy != nil)
                }
            }
        }
        if let inspected = adding.pack {
            let pack = inspected.pack
            let unknown = model.t("value.unknown")
            Section(model.t("mobile.add.pack_name", ["name": pack.name.isEmpty ? unknown : pack.name])) {
                Text(model.t("pack.minecraft") + ": " + (pack.minecraftVersion ?? unknown))
                Text(model.t("pack.loader") + ": " + ([pack.typeName, pack.loaderVersion].compactMap { $0 }.joined(separator: " ").nonEmpty ?? unknown))
                Text(model.t("pack.files") + ": " + model.t("pack.files_value", ["count": pack.downloadCount, "size": Display.bytes(model.strings, pack.downloadBytes)]))
                ForEach(pack.problems, id: \.self) { Text("• " + $0).foregroundStyle(.red) }
                if !pack.clientOnly.isEmpty {
                    Text(model.t("pack.client_only", ["names": pack.clientOnly.joined(separator: ", ")])).font(.footnote)
                }
                ForEach(Modpacks.notes(model.strings, pack), id: \.self) { Text(hiding: $0).font(.footnote).foregroundStyle(.orange) }
            }
            if pack.canImport {
                detailsStep(adding, options, memory: true)
                rulesStep(adding, options, "java")
                Section {
                    Button(model.t(adding.busy == "create" ? "new.creating" : "new.create")) {
                        let strings = model.strings
                        Task { await adding.createFromPack(strings) }
                    }
                    .disabled(!AddServer.ready(name: adding.name, folder: adding.folder, version: pack.minecraftVersion, ruled: adding.ruled)
                        || adding.busy != nil || adding.task != nil)
                }
            }
        }
    }

    // MARK: - Bring servers back

    @ViewBuilder
    private func bringBack(_ adding: AddServerPages, _ options: NewServerOptions) -> some View {
        Section {
            Text(model.t("back.intro")).font(.footnote).foregroundStyle(.secondary)
            TextField(model.t("back.folder"), text: Binding(get: { adding.backFolder }, set: { adding.backFolder = String($0.prefix(260)) }))
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
            Button(model.t("mobile.add.pick_folder")) { pickingBackups = true }
            Button(model.t(adding.busy == "back_read" ? "bring.reading" : "bring.read")) {
                let strings = model.strings
                Task { await adding.readBackups(strings) }
            }
            .disabled(adding.busy != nil || adding.backFolder.trimmingCharacters(in: .whitespaces).isEmpty)
        } header: {
            Text(model.t("back.title"))
        }
        if let found = adding.backFound {
            Section {
                ForEach(found, id: \.id) { server in
                    Toggle(isOn: Binding(get: { adding.backTicked[server.id] == true }, set: { adding.backTicked[server.id] = $0 })) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(server.name)
                            Text(BringBack.about(model.strings, server, when: Display.dateTime(model.strings, server.backupAt)))
                                .font(.footnote).foregroundStyle(server.problem == nil ? Color.secondary : Color.red)
                        }
                    }
                    .disabled(server.problem != nil)
                    if server.problem == nil && BringBack.needsVersion(server) {
                        TextField(model.t("back.version"), text: Binding(get: { adding.backVersions[server.id] ?? "" }, set: { adding.backVersions[server.id] = String($0.prefix(64)) }))
                            .autocorrectionDisabled()
                            .textInputAutocapitalization(.never)
                    }
                }
            }
            Section { folderRows(adding, label: "back.where", hint: "back.where_hint") }
            rulesStep(adding, options, "java")
            Section {
                Button(model.t("back.button")) {
                    let strings = model.strings
                    Task { await adding.bringBack(strings) }
                }
                .disabled(adding.busy != nil)
            }
        }
    }

    // MARK: - Already on the PC

    @ViewBuilder
    private func alreadyThere(_ adding: AddServerPages, _ options: NewServerOptions) -> some View {
        Section {
            TextField(model.t("add.name"), text: Binding(get: { adding.name }, set: { adding.name = String($0.prefix(60)) }))
            Picker(model.t("add.kind"), selection: Binding(get: { adding.type?.id ?? "" }, set: { id in
                if let kind = options.types.first(where: { $0.id == id }) { Task { await adding.pickType(kind) } }
            })) {
                if adding.type == nil { Text(model.t("mobile.version.pick")).tag("") }
                ForEach(options.types, id: \.id) { Text($0.name).tag($0.id) }
            }
            Text(model.t("add.kind_hint")).font(.footnote).foregroundStyle(.secondary)
            folderRows(adding, label: "add.folder", hint: "add.existing_hint")
            if model.technical {
                TextField(model.t("add.jar"), text: Binding(get: { adding.jar }, set: { adding.jar = String($0.prefix(180)) }))
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                Text(model.t("add.jar_hint")).font(.footnote).foregroundStyle(.secondary)
            }
            Button(model.t(adding.busy == "add" ? "add.adding" : "add.submit")) {
                let strings = model.strings
                Task { await adding.add(strings) }
            }
            .disabled(adding.busy != nil || adding.type == nil || adding.name.trimmingCharacters(in: .whitespaces).isEmpty || adding.folder.isEmpty)
        } header: {
            Text(model.t("add.existing"))
        } footer: {
            Text(model.t("add.existing_hint"))
        }
    }
}

private extension String {
    var nonEmpty: String? { isEmpty ? nil : self }
}
