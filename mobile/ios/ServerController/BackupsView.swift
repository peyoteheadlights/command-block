import Core
import SwiftUI
import UniformTypeIdentifiers

/// A heading over a group of cards.
struct SectionTitle: View {
    let text: String
    let palette: Palette

    var body: some View {
        Text(text)
            .font(.heading())
            .foregroundStyle(palette.textPrimary)
            .padding(.top, 8)
            .accessibilityAddTraits(.isHeader)
    }
}

/// A small grey line under a card or a value.
struct Hint: View {
    let text: String
    let palette: Palette

    var body: some View {
        Text(hiding: text)
            .font(.footnote)
            .foregroundStyle(palette.textSecondary)
    }
}

/// A warning or tip with "Don't show again" (kept per account on the agent).
/// [key] is its words' key; a hidden one shows nothing. Never for questions
/// that protect a world.
struct HideableNote: View {
    @Environment(AppModel.self) private var model
    let key: String
    var text: String? = nil
    let palette: Palette

    var body: some View {
        if !model.hidden.contains(key) {
            VStack(alignment: .leading, spacing: 4) {
                Text(text ?? model.t(key))
                    .font(.footnote)
                    .foregroundStyle(palette.tone(.warning))
                Button(model.t("tips.dont_show")) { model.hide(key) }
                    .font(.footnote)
            }
        }
    }
}

/// What the last button did, in green or in the warning color.
struct SaidRow: View {
    let said: Said?
    let palette: Palette

    var body: some View {
        if let said = said {
            Label(said.text, systemImage: said.good ? "checkmark.circle" : "exclamationmark.triangle")
                .foregroundStyle(palette.tone(said.good ? .success : .warning))
        }
    }
}

/// What Save did, with a short grow and settle when it worked, unless
/// Reduce Motion is on. VoiceOver reads the words as one line.
struct SavedPulse: View {
    let said: Said?
    let palette: Palette

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var grown = false

    var body: some View {
        if let said = said {
            Label(said.text, systemImage: said.good ? CbIcon.ok : CbIcon.warn)
                .foregroundStyle(palette.tone(said.good ? .success : .warning))
                .scaleEffect(grown ? 1.06 : 1)
                .accessibilityElement(children: .combine)
                .task(id: said.stamp) {
                    guard said.good && !reduceMotion else { return }
                    withAnimation(.easeOut(duration: 0.2)) { grown = true }
                    try? await Task.sleep(for: .milliseconds(200))
                    withAnimation(.easeIn(duration: 0.2)) { grown = false }
                }
        }
    }
}

/// One button in a row of them.
struct Press: Identifiable {
    let title: String
    var danger = false
    var enabled = true
    let run: () -> Void

    var id: String { title }
}

/// Buttons in rows, wrapping when they don't fit.
struct Presses: View {
    let presses: [Press]
    let palette: Palette

    var body: some View {
        if !presses.isEmpty {
            FlowLayout(spacing: 8) {
                ForEach(presses) { press in
                    Button(press.title, action: press.run)
                        .buttonStyle(.bordered)
                        .tint(press.danger ? palette.danger : palette.accentInk)
                        .disabled(!press.enabled)
                }
            }
        }
    }
}

/// A destructive step waiting for "yes".
private struct Confirming: Identifiable {
    let title: String
    let body: String
    let confirm: String
    let run: () -> Void

    var id: String { title }
}

/// Back up now and Save world, the last change with Undo, each backup with
/// Check, Download, Restore and Delete, the second copy off the PC, and the
/// worlds. A download is saved where the person picks, with the sign-in in
/// a header; nothing else ever leaves the PC.
struct BackupsView: View {
    let serverId: String
    /// Opened from Restore world: scroll down to the world.
    var toWorld = false

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var opened: Backup?
    @State private var scrolled = false
    @State private var undoRedo = false
    /// A step picked in a sheet, run once the sheet has closed.
    @State private var waiting: (() -> Void)?
    @State private var asking: Confirming?
    @State private var picking = false
    @State private var moving = false
    @State private var typedFolder = ""

    private var world: WorldPages { model.pages(serverId).world }
    private var serverName: String { model.servers.first { $0.id == serverId }?.name ?? serverId }
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        @Bindable var world = self.world
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("page.backups")) { palette in
            ScrollViewReader { proxy in
                ScrollView {
                    TimelineView(.periodic(from: .now, by: 30)) { context in
                        VStack(alignment: .leading, spacing: 12) {
                            if compact {
                                phoneContent(world, palette, now: context.date.timeIntervalSince1970)
                            } else {
                                content(world, palette, now: context.date.timeIntervalSince1970)
                            }
                        }
                        .padding(16)
                        .frame(maxWidth: 640)
                        .frame(maxWidth: .infinity)
                    }
                }
                .task(id: world.backups.value != nil) {
                    if toWorld && compact && !scrolled && world.backups.value != nil {
                        proxy.scrollTo("world", anchor: .top)
                        scrolled = true
                    }
                }
            }
            .refreshable { await world.loadBackups() }
            .sheet(item: $opened, onDismiss: runWaiting) { backup in
                backupSheet(world, backup, palette)
            }
            .sheet(isPresented: $undoRedo, onDismiss: runWaiting) {
                VStack(alignment: .leading, spacing: 16) {
                    Text(model.t("changes.title"))
                        .font(CbType.h1)
                        .foregroundStyle(palette.textPrimary)
                        .accessibilityAddTraits(.isHeader)
                    if let lists = world.changes {
                        undoRedoLines(world, lists, world.busy, palette, now: Date().timeIntervalSince1970) { direction in
                            waiting = { world.askMove(direction) }
                            undoRedo = false
                        }
                    }
                }
                .padding(.horizontal, 20)
                .padding(.top, 28)
                .padding(.bottom, 12)
                .fitSheet(palette: palette)
            }
            .alert(
                asking?.title ?? "",
                isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                presenting: asking,
                actions: { ask in
                    Button(ask.confirm, role: .destructive, action: ask.run)
                    Button(model.t("mobile.common.cancel"), role: .cancel) {}
                },
                message: { ask in Text(ask.body) }
            )
            .sheet(isPresented: $picking) {
                FolderPickerView(title: model.t("offsite.pick_title"), start: world.offsite?.directory) { folder in
                    let strings = model.strings
                    Task { await world.setOffsite(folder, strings) }
                }
            }
            .sheet(item: $world.moving) { ask in
                MoveSheet(ask: ask) { startAfter in
                    let strings = model.strings
                    Task { await world.move(ask, startAfter: startAfter, strings) }
                }
            }
            .sheet(item: $world.restoring) { ask in
                RestoreSheet(ask: ask, palette: palette) { startAfter in
                    let strings = model.strings
                    Task { await world.restore(ask, startAfter: startAfter, strings) }
                }
            }
            .fileMover(
                isPresented: $moving,
                file: world.downloaded?.file,
                onCompletion: { result in world.finishDownload(result, model.strings) },
                onCancellation: { world.finishDownload(nil, model.strings) }
            )
            .onChange(of: world.downloaded?.id) {
                moving = world.downloaded != nil
            }
            .onAppear {
                // A download that finished while another screen was open.
                if world.downloaded != nil { moving = true }
            }
        }
        .task(id: serverId) {
            await world.loadBackups()
            if model.can(Permissions.SETTINGS_SERVER) { await world.loadSize() }
        }
    }

    private func runWaiting() {
        waiting?()
        waiting = nil
    }

    // MARK: - The page

    /// Upright phones: big buttons, a row per backup that opens its sheet,
    /// then the world with its points as rows.
    @ViewBuilder
    private func phoneContent(_ world: WorldPages, _ palette: Palette, now: Double) -> some View {
        let busy = world.busy
        let strings = model.strings
        PageTitle(title: model.t("page.backups"), palette: palette)
        if model.can(Permissions.BACKUPS_CREATE) {
            Button(model.t(busy == "backup" ? "backup.working" : "action.back_up_now")) {
                Task { await world.backUp(strings) }
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            .disabled(busy != nil)
        }
        if model.canControl {
            Button(model.t("backups.save_world")) {
                Task { await world.saveWorld(strings) }
            }
            .buttonStyle(CbButtonStyle(kind: .tonal, palette: palette, big: true))
            .disabled(busy != nil)
        }
        SaidRow(said: world.said, palette: palette)
        UndoPress(world: world, palette: palette)
        if let progress = world.downloading {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Hint(text: downloadText(progress), palette: palette)
            }
        }

        SectionHeading(text: model.t("backups.list"), palette: palette)
        if let problem = world.backups.problem {
            ProblemCard(problem: problem, palette: palette) { await world.loadBackups() }
        } else if let list = world.backups.value {
            if list.backups.isEmpty {
                EmptyCard(title: model.t("backups.none"), hint: nil, palette: palette)
            } else {
                CardBox(palette: palette) {
                    ForEach(list.backups) { backup in
                        backupRow(world, backup, busy, palette)
                    }
                }
            }
            if let keeping = Backups.keeping(strings, list.retention) {
                Hint(text: keeping, palette: palette)
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
        if model.can(Permissions.SETTINGS_SERVER) {
            leftOutCard(world, busy, palette)
        }
        if model.can(Permissions.BACKUPS_DELETE) {
            cleanupCard(world, busy, palette)
        }

        HStack {
            SectionHeading(text: model.t("page.world"), palette: palette)
            if let lists = world.changes, !lists.undo.isEmpty || !lists.redo.isEmpty {
                Button(model.t("changes.title")) { undoRedo = true }
                    .font(CbType.button)
                    .foregroundStyle(palette.accentInk)
            }
        }
        .id("world")
        WorldSection(serverId: serverId, palette: palette, now: now) {
            offsiteCard(world, busy, palette)
            worldsCard(world, palette, now: now)
        }
    }

    /// When (or the file name in Technical) and what it is; Restore beside it.
    private func backupRow(_ world: WorldPages, _ backup: Backup, _ busy: String?, _ palette: Palette) -> some View {
        let strings = model.strings
        return HStack(spacing: 12) {
            Button { opened = backup } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(hiding: model.technical ? backup.name : Display.dateTime(strings, backup.createdAt))
                        .foregroundStyle(palette.textPrimary)
                    Text(hiding: backupDetails(backup).joined(separator: " · "))
                        .font(CbType.small)
                        .foregroundStyle(palette.textSecondary)
                }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .combine)
            if model.can(Permissions.BACKUPS_RESTORE) && Backups.onDisk(backup) {
                Button(model.t(busy == "restore:\(backup.id)" ? "mobile.backups.restore_working" : "backups.restore")) {
                    Task { await world.askRestore(backup, strings) }
                }
                .buttonStyle(CbButtonStyle(kind: .tonal, palette: palette))
                .accessibilityLabel(model.t("backups.restore") + ", " + Display.dateTime(strings, backup.createdAt))
                .disabled(busy != nil)
            }
        }
    }

    /// One backup: what it is, where its second copy is, and every step.
    /// A step runs once the sheet has closed, so its own question can open.
    private func backupSheet(_ world: WorldPages, _ backup: Backup, _ palette: Palette) -> some View {
        let strings = model.strings
        let copy = Backups.copy(strings, backup.copy)
        return VStack(alignment: .leading, spacing: 12) {
            Text(hiding: model.technical ? backup.name : Display.dateTime(strings, backup.createdAt))
                .font(CbType.h1)
                .foregroundStyle(palette.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Text(hiding: backupDetails(backup).joined(separator: " · "))
                .font(CbType.small)
                .foregroundStyle(palette.textSecondary)
            Text(hiding: model.t("offsite.col") + ": " + copy.text)
                .font(CbType.small)
                .foregroundStyle(copy.tone == .neutral ? palette.textSecondary : palette.tone(copy.tone))
            ForEach(backupPresses(world, backup, world.busy)) { press in
                Button(press.title) {
                    waiting = press.run
                    opened = nil
                }
                .buttonStyle(CbButtonStyle(kind: press.danger ? .danger : .tonal, palette: palette, big: true))
                .disabled(!press.enabled)
            }
        }
        .padding(.horizontal, 20)
        .padding(.top, 28)
        .padding(.bottom, 12)
        .fitSheet(palette: palette)
    }

    @ViewBuilder
    private func content(_ world: WorldPages, _ palette: Palette, now: Double) -> some View {
        let busy = world.busy
        Presses(presses: topButtons(world, busy), palette: palette)
        SaidRow(said: world.said, palette: palette)
        if let progress = world.downloading {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Hint(text: downloadText(progress), palette: palette)
            }
        }
        if let lists = world.changes, !lists.undo.isEmpty || !lists.redo.isEmpty {
            undoRedoCard(world, lists, busy, palette, now: now)
        }

        SectionTitle(text: model.t("backups.list"), palette: palette)
        if let problem = world.backups.problem {
            ProblemCard(problem: problem, palette: palette) { await world.loadBackups() }
        } else if let list = world.backups.value {
            if list.backups.isEmpty {
                EmptyCard(title: model.t("backups.none"), hint: model.t("backups.none_hint"), palette: palette)
            }
            ForEach(list.backups) { backup in
                backupCard(world, backup, busy, palette)
            }
            if let keeping = Backups.keeping(model.strings, list.retention) {
                Hint(text: keeping, palette: palette)
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
        if model.can(Permissions.SETTINGS_SERVER) {
            leftOutCard(world, busy, palette)
        }
        if model.can(Permissions.BACKUPS_DELETE) {
            cleanupCard(world, busy, palette)
        }

        SectionTitle(text: model.t("page.world"), palette: palette)
        NavigationLink(value: ServerRoute.page(serverId, .world)) {
            CardBox(palette: palette) {
                HStack {
                    Text(model.t("world.lead"))
                        .foregroundStyle(palette.textPrimary)
                        .multilineTextAlignment(.leading)
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(palette.textSecondary)
                        .accessibilityHidden(true)
                }
            }
        }
        .buttonStyle(.plain)

        offsiteCard(world, busy, palette)
        worldsCard(world, palette, now: now)
    }

    private func topButtons(_ world: WorldPages, _ busy: String?) -> [Press] {
        let strings = model.strings
        var presses: [Press] = []
        if model.can(Permissions.BACKUPS_CREATE) {
            presses.append(Press(title: model.t(busy == "backup" ? "backup.working" : "action.back_up_now"), enabled: busy == nil) {
                Task { await world.backUp(strings) }
            })
        }
        if model.canControl {
            presses.append(Press(title: model.t("backups.save_world"), enabled: busy == nil) {
                Task { await world.saveWorld(strings) }
            })
        }
        return presses
    }

    private func downloadText(_ progress: Downloading) -> String {
        let share: String
        if let size = progress.size, size > 0 {
            share = "\(progress.done * 100 / size)%"
        } else {
            share = Display.bytes(model.strings, progress.done)
        }
        return model.t("mobile.backups.downloading", ["name": progress.name]) + " " + share
    }

    /// The Undo and Redo lists (changesCard in backups.js): the newest
    /// change, the one undone last, and the next few Undo would go on to.
    @ViewBuilder
    private func undoRedoCard(_ world: WorldPages, _ lists: UndoRedo, _ busy: String?, _ palette: Palette, now: Double) -> some View {
        SectionTitle(text: model.t("changes.title"), palette: palette)
        undoRedoLines(world, lists, busy, palette, now: now) { world.askMove($0) }
    }

    private func undoRedoLines(
        _ world: WorldPages, _ lists: UndoRedo, _ busy: String?, _ palette: Palette, now: Double, move: @escaping (String) -> Void
    ) -> some View {
        let strings = model.strings
        let canRestore = model.can(Permissions.BACKUPS_RESTORE)
        return CardBox(palette: palette) {
            Text(ChangeList.next(strings, lists, now: now))
                .foregroundStyle(palette.textPrimary)
            if let redo = ChangeList.nextRedo(strings, lists, now: now) {
                Text(redo).foregroundStyle(palette.textPrimary)
            }
            let later = ChangeList.later(strings, lists, now: now)
            if !later.isEmpty {
                Hint(text: ([model.t("changes.then")] + later.map { "• " + $0 }).joined(separator: "\n"), palette: palette)
            }
            let laterRedo = ChangeList.laterRedo(strings, lists, now: now)
            if !laterRedo.isEmpty {
                Hint(text: ([model.t("mobile.changes.then_redo")] + laterRedo.map { "• " + $0 }).joined(separator: "\n"), palette: palette)
            }
            if let job = lists.blockedBy {
                Text(model.t("world.busy", ["job": job])).foregroundStyle(palette.tone(.warning))
            }
            if canRestore {
                Presses(presses: [
                    Press(title: model.t("changes.undo"), danger: true,
                          enabled: busy == nil && ChangeList.canMove(lists, "undo", canRestore: canRestore)) {
                        move("undo")
                    },
                    Press(title: model.t("changes.redo"), danger: true,
                          enabled: busy == nil && ChangeList.canMove(lists, "redo", canRestore: canRestore)) {
                        move("redo")
                    },
                ], palette: palette)
            }
        }
    }

    /// Kind, kept, status and size; the date too in Technical, where the
    /// name is the title.
    private func backupDetails(_ backup: Backup) -> [String] {
        let kind = Backups.kind(backup.kind).map { model.t($0.key) } ?? backup.kind ?? model.t("value.unknown")
        var details = [kind, model.t(Backups.status(backup.status).key), Display.bytes(model.strings, backup.sizeBytes)]
        if backup.kept == true && backup.kind != "season" { details.insert(model.t("backups.kept"), at: 1) }
        if model.technical { details.append(Display.dateTime(model.strings, backup.createdAt)) }
        return details
    }

    private func backupCard(_ world: WorldPages, _ backup: Backup, _ busy: String?, _ palette: Palette) -> some View {
        let copy = Backups.copy(model.strings, backup.copy)
        let when = Display.dateTime(model.strings, backup.createdAt)
        return CardBox(palette: palette) {
            Text(hiding: model.technical ? backup.name : when)
                .font(.headline)
                .foregroundStyle(palette.textPrimary)
            Hint(text: backupDetails(backup).joined(separator: " · "), palette: palette)
            Text(hiding: model.t("offsite.col") + ": " + copy.text)
                .font(.footnote)
                .foregroundStyle(copy.tone == .neutral ? palette.textSecondary : palette.tone(copy.tone))
            Presses(presses: backupPresses(world, backup, busy), palette: palette)
        }
    }

    private func backupPresses(_ world: WorldPages, _ backup: Backup, _ busy: String?) -> [Press] {
        let strings = model.strings
        let idle = busy == nil
        var presses = [
            Press(title: model.t(busy == "check:\(backup.id)" ? "backups.checking" : "backups.verify"), enabled: idle) {
                Task { await world.check(backup, strings) }
            },
        ]
        if model.can(Permissions.BACKUPS_DOWNLOAD) && Backups.onDisk(backup) {
            presses.append(Press(title: model.t("backups.download"), enabled: idle) {
                Task { await world.download(backup, strings) }
            })
        }
        if model.can(Permissions.BACKUPS_RESTORE) && Backups.onDisk(backup) {
            let working = busy == "restore:\(backup.id)"
            presses.append(Press(title: model.t(working ? "mobile.backups.restore_working" : "backups.restore"), enabled: idle) {
                Task { await world.askRestore(backup, strings) }
            })
        }
        if Backups.canCopyAgain(backup, offsite: world.offsite, canCreate: model.can(Permissions.BACKUPS_CREATE)) {
            presses.append(Press(title: model.t(busy == "copy:\(backup.id)" ? "offsite.copying" : "offsite.copy_now"), enabled: idle) {
                Task { await world.copyAgain(backup, strings) }
            })
        }
        if Backups.canKeep(backup, canDelete: model.can(Permissions.BACKUPS_DELETE)) {
            let keep = backup.kept != true
            presses.append(Press(title: model.t(keep ? "backups.keep" : "backups.unkeep"), enabled: idle) {
                Task { await world.keep(backup, keep, strings) }
            })
        }
        if Backups.canOpenAsServer(backup, canManage: model.can(Permissions.SERVERS_MANAGE)) {
            let name = serverName
            presses.append(Press(title: model.t(backup.kind == "season" ? "season.open" : "backups.open_as_server"), enabled: idle) {
                Task { await world.openAsServer(backup, serverName: name, strings) }
            })
        }
        if model.can(Permissions.BACKUPS_DELETE) {
            presses.append(Press(title: model.t("backups.delete"), danger: true, enabled: idle) {
                asking = Confirming(
                    title: model.t("backups.delete_title", ["name": backup.name]),
                    body: model.t("backups.delete_body"),
                    confirm: model.t("backups.delete_confirm")
                ) {
                    Task { await world.delete(backup, strings) }
                }
            })
        }
        return presses
    }

    /// Left out of backups: what a backup weighs now, each folder left out
    /// with "Back it up again", and map tiles that could be left out.
    @ViewBuilder
    private func leftOutCard(_ world: WorldPages, _ busy: String?, _ palette: Palette) -> some View {
        let strings = model.strings
        let size = world.size.value
        SectionTitle(text: model.t("leftout.title"), palette: palette)
        CardBox(palette: palette) {
            if !compact {
                Text(model.t("leftout.lead"))
                    .foregroundStyle(palette.textPrimary)
            }
            if let size {
                Hint(
                    text: model.t("leftout.size", ["size": Display.bytes(strings, size.totalBytes), "free": Display.bytes(strings, size.freeBytes)]),
                    palette: palette
                )
                if size.excluded.isEmpty {
                    Hint(text: model.t("leftout.none"), palette: palette)
                }
                ForEach(size.excluded, id: \.path) { folder in
                    Text(hiding: folder.path + " · " + Display.bytes(strings, folder.sizeBytes))
                        .foregroundStyle(palette.textPrimary)
                    Presses(presses: [
                        Press(title: model.t("leftout.put_back"), enabled: busy == nil) {
                            Task { await world.saveExcludes(Backups.excludes(size, remove: folder.path), strings) }
                        },
                    ], palette: palette)
                }
                ForEach(size.suggested, id: \.path) { tip in
                    Text(hiding: model.t("leftout.suggest", ["name": tip.name ?? "", "path": tip.path, "size": Display.bytes(strings, tip.sizeBytes)]))
                        .foregroundStyle(palette.textPrimary)
                    Presses(presses: [
                        Press(title: model.t("leftout.leave_out"), enabled: busy == nil) {
                            Task { await world.saveExcludes(Backups.excludes(size, add: tip.path), strings) }
                        },
                    ], palette: palette)
                }
                if model.technical {
                    TextField(model.t("leftout.path_hint"), text: $typedFolder)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Presses(presses: [
                        Press(title: model.t("leftout.leave_out"), enabled: busy == nil && !typedFolder.trimmingCharacters(in: .whitespaces).isEmpty) {
                            let typed = typedFolder
                            typedFolder = ""
                            Task { await world.saveExcludes(Backups.excludes(size, add: typed), strings) }
                        },
                    ], palette: palette)
                }
            } else if world.size.loading {
                Hint(text: model.t("leftout.measuring"), palette: palette)
            } else if let problem = world.size.problem {
                Hint(text: problem.message(strings), palette: palette)
            }
            Presses(presses: [
                Press(title: model.t("leftout.measure"), enabled: !world.size.loading) {
                    Task { await world.loadSize() }
                },
            ], palette: palette)
        }
    }

    /// Clean up: shown first, ticked, moved to the bin; Undo and Empty now.
    @ViewBuilder
    private func cleanupCard(_ world: WorldPages, _ busy: String?, _ palette: Palette) -> some View {
        let strings = model.strings
        let found = world.cleanup.value
        let bin = found?.bin ?? []
        SectionTitle(text: model.t("cleanup.title"), palette: palette)
        CardBox(palette: palette) {
            if !compact {
                Text(model.t("cleanup.lead", ["days": "7"]))
                    .foregroundStyle(palette.textPrimary)
            }
            if let problem = world.cleanup.problem {
                Hint(text: problem.message(strings), palette: palette)
            }
            if let found, found.items.isEmpty {
                Hint(text: model.t("cleanup.nothing"), palette: palette)
            }
            ForEach(found?.items ?? [], id: \.path) { item in
                Toggle(
                    Backups.cleanupLine(strings, item, technical: model.technical),
                    isOn: Binding(
                        get: { world.picked.contains(item.path) },
                        set: { on in
                            if on { world.picked.insert(item.path) } else { world.picked.remove(item.path) }
                        }
                    )
                )
                .foregroundStyle(palette.textPrimary)
            }
            if found?.dimensionsChecked == false {
                Hint(text: model.t("cleanup.dimensions_unknown"), palette: palette)
            }
            if !bin.isEmpty {
                let total = bin.reduce(Int64(0)) { $0 + ($1.sizeBytes ?? 0) }
                let until = bin.compactMap(\.emptiesAt).min()
                Hint(text: model.t("cleanup.bin", ["size": Display.bytes(strings, total), "when": Display.dateTime(strings, until)]), palette: palette)
            }
            Presses(presses: cleanupPresses(world, busy, items: found?.items ?? [], bin: bin), palette: palette)
        }
    }

    private func cleanupPresses(_ world: WorldPages, _ busy: String?, items: [CleanupItem], bin: [CleanupBatch]) -> [Press] {
        let strings = model.strings
        var presses = [
            Press(title: model.t("cleanup.look"), enabled: busy == nil && !world.cleanup.loading) {
                Task { await world.loadCleanup() }
            },
        ]
        if !items.isEmpty {
            presses.append(Press(title: model.t("cleanup.move"), enabled: busy == nil && !world.picked.isEmpty) {
                Task { await world.cleanUp(strings) }
            })
        }
        if let newest = world.lastBatch ?? bin.first?.batch {
            presses.append(Press(title: model.t("cleanup.undo_last"), enabled: busy == nil) {
                Task { await world.cleanupUndo(newest, strings) }
            })
            presses.append(Press(title: model.t("cleanup.empty"), danger: true, enabled: busy == nil) {
                asking = Confirming(
                    title: model.t("cleanup.empty_title"),
                    body: model.t("cleanup.empty_body"),
                    confirm: model.t("cleanup.empty")
                ) {
                    Task { await world.cleanupEmpty(strings) }
                }
            })
        }
        return presses
    }

    private func offsitePresses(_ world: WorldPages, _ busy: String?, folder: String, canPick: Bool) -> [Press] {
        let strings = model.strings
        var presses: [Press] = []
        if canPick {
            presses.append(Press(title: model.t(folder.isEmpty ? "offsite.choose" : "offsite.change"), enabled: busy == nil) { picking = true })
        }
        if !folder.isEmpty {
            presses.append(Press(title: model.t(busy == "offsite" ? "action.saving" : "offsite.turn_off"), enabled: busy == nil) {
                Task { await world.offsiteOff(strings) }
            })
        }
        return presses
    }

    @ViewBuilder
    private func offsiteCard(_ world: WorldPages, _ busy: String?, _ palette: Palette) -> some View {
        let canEdit = model.can(Permissions.PC_SETTINGS)
        let offsite = world.offsite
        let folder = offsite?.directory ?? ""
        SectionTitle(text: model.t("offsite.title"), palette: palette)
        CardBox(palette: palette) {
            if !compact {
                Text(model.t("offsite.lead"))
                    .foregroundStyle(palette.textPrimary)
            }
            if offsite == nil {
                Hint(text: model.t("value.unknown"), palette: palette)
            } else if folder.isEmpty {
                Hint(text: model.t("offsite.off"), palette: palette)
            } else if let reason = offsite?.unavailable {
                Text(hiding: model.t("offsite.folder_unavailable", ["folder": folder, "reason": reason]))
                    .font(.footnote)
                    .foregroundStyle(palette.tone(.warning))
            } else {
                Hint(text: model.t("offsite.folder_ok", ["folder": folder]), palette: palette)
            }
            if model.technical, let subfolder = offsite?.subfolder {
                Hint(text: subfolder, palette: palette)
            }
            // Choosing a folder needs the PC folder picker, which is the owner's.
            let canPick = canEdit && FolderPicker.allowed(model.me)
            if canEdit && !canPick {
                Hint(text: model.t("mobile.offsite.choose_on_pc"), palette: palette)
            }
            if canEdit && offsite != nil {
                Presses(presses: offsitePresses(world, busy, folder: folder, canPick: canPick), palette: palette)
            }
        }
    }

    @ViewBuilder
    private func worldsCard(_ world: WorldPages, _ palette: Palette, now: Double) -> some View {
        if let worlds = world.worlds.value?.worlds, !worlds.isEmpty {
            let strings = model.strings
            SectionTitle(text: model.t("backups.worlds"), palette: palette)
            CardBox(palette: palette) {
                ForEach(worlds) { w in
                    let last = w.lastBackup?.createdAt.map { Display.ago(strings, $0, now: now) } ?? model.t("time.never")
                    let lastText = model.technical && w.lastBackup?.name != nil ? "\(w.lastBackup?.name ?? "") (\(last))" : last
                    VStack(alignment: .leading, spacing: 2) {
                        Text(hiding: w.label)
                            .foregroundStyle(palette.textPrimary)
                        Hint(
                            text: !w.exists ? model.t("backups.world_missing") : [
                                Display.bytes(strings, w.sizeBytes),
                                model.t("backups.col_modified") + ": " + Display.dateTime(strings, w.modified),
                                model.t("backups.col_last_backup") + ": " + lastText,
                            ].joined(separator: " · "),
                            palette: palette
                        )
                    }
                    .frame(minHeight: 44, alignment: .leading)
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }
}

/// Undo or Redo: what goes back and what would be lost, "start the server
/// after", then yes or no.
private struct MoveSheet: View {
    let ask: MoveAsk
    let move: (Bool) -> Void

    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var startAfter = false

    var body: some View {
        let asked = ChangeList.ask(model.strings, ask.direction, ask.change, now: Date().timeIntervalSince1970)
        NavigationStack {
            Form {
                Section {
                    Text(asked.body)
                }
                Section {
                    Toggle(model.t("backups.start_after"), isOn: $startAfter)
                }
                Section {
                    Button(model.t("changes.\(ask.direction)"), role: .destructive) {
                        move(startAfter)
                        dismiss()
                    }
                }
            }
            .navigationTitle(asked.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.t("mobile.common.cancel")) { dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }
}

/// What the agent says a restore will do, "start the server after", then
/// yes or no.
private struct RestoreSheet: View {
    let ask: RestoreAsk
    let palette: Palette
    let restore: (Bool) -> Void

    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var startAfter = false

    var body: some View {
        if CompactPhone(horizontal: horizontal, vertical: vertical).on {
            phone
        } else {
            form
        }
    }

    /// Upright phones: a sheet sized to what it holds, with big buttons.
    private var phone: some View {
        let strings = model.strings
        return VStack(alignment: .leading, spacing: 12) {
            Text(model.t("backups.restore_title"))
                .font(CbType.h1)
                .foregroundStyle(palette.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Text(hiding: Display.dateTime(strings, ask.backup.createdAt) + " · " + Display.bytes(strings, ask.backup.sizeBytes))
                .font(CbType.small)
                .foregroundStyle(palette.textSecondary)
            ForEach(Array(ask.willHappen.enumerated()), id: \.offset) { _, step in
                Label(step, systemImage: "arrow.right.circle")
                    .font(CbType.small)
                    .foregroundStyle(palette.textSecondary)
            }
            Toggle(model.t("backups.start_after"), isOn: $startAfter)
                .tint(palette.accent)
                .foregroundStyle(palette.textPrimary)
                .frame(minHeight: 44)
            Button(model.t("backups.restore_confirm")) {
                restore(startAfter)
                dismiss()
            }
            .buttonStyle(CbButtonStyle(kind: .danger, palette: palette, big: true))
            Button(model.t("mobile.common.cancel")) { dismiss() }
                .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
        }
        .padding(.horizontal, 20)
        .padding(.top, 28)
        .padding(.bottom, 12)
        .fitSheet(palette: palette)
    }

    private var form: some View {
        NavigationStack {
            Form {
                Section {
                    Text(model.t("backups.restore_question", [
                        "name": ask.backup.name, "when": Display.dateTime(model.strings, ask.backup.createdAt),
                    ]))
                    ForEach(Array(ask.willHappen.enumerated()), id: \.offset) { _, step in
                        Label(step, systemImage: "arrow.right.circle")
                            .foregroundStyle(palette.textSecondary)
                    }
                }
                Section {
                    Toggle(model.t("backups.start_after"), isOn: $startAfter)
                }
                Section {
                    Button(model.t("backups.restore_confirm"), role: .destructive) {
                        restore(startAfter)
                        dismiss()
                    }
                }
            }
            .navigationTitle(model.t("backups.restore_title"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.t("mobile.common.cancel")) { dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }
}

/// Restore world: the world as it was at a point in time. Every point is a
/// backup the agent checked; going back makes a backup of the world as it
/// is now first, and the server has to be off.
struct WorldRestoreView: View {
    let serverId: String

    @Environment(AppModel.self) private var model

    private var world: WorldPages { model.pages(serverId).world }

    var body: some View {
        @Bindable var world = self.world
        ServerFrame(serverId: serverId, title: model.t("page.world")) { palette in
            ScrollView {
                TimelineView(.periodic(from: .now, by: 30)) { context in
                    VStack(alignment: .leading, spacing: 12) {
                        Text(model.t("world.lead"))
                            .foregroundStyle(palette.textPrimary)
                        SaidRow(said: world.said, palette: palette)
                        UndoPress(world: world, palette: palette)
                        WorldSection(serverId: serverId, palette: palette, now: context.date.timeIntervalSince1970) { EmptyView() }
                    }
                    .padding(16)
                    .frame(maxWidth: 640)
                    .frame(maxWidth: .infinity)
                }
            }
            .refreshable { await world.loadTimeline() }
            .sheet(item: $world.moving) { ask in
                MoveSheet(ask: ask) { startAfter in
                    let strings = model.strings
                    Task { await world.move(ask, startAfter: startAfter, strings) }
                }
            }
        }
    }
}

/// Undo, under a "done" line that can be undone.
private struct UndoPress: View {
    let world: WorldPages
    let palette: Palette

    @Environment(AppModel.self) private var model

    var body: some View {
        if world.said?.undo == true, model.can(Permissions.BACKUPS_RESTORE) {
            Presses(presses: [
                Press(title: model.t("changes.undo"), danger: true, enabled: world.busy == nil && world.changes != nil) {
                    world.askMove("undo")
                },
            ], palette: palette)
        }
    }
}

/// The points the world can go back to, what's in [middle], then bringing
/// a world in, a new season and taking the world home. Upright phones get
/// rows; the rest get a card per point.
private struct WorldSection<Middle: View>: View {
    let serverId: String
    let palette: Palette
    let now: Double
    @ViewBuilder let middle: () -> Middle

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var asking: WorldPoint?
    @State private var stopping = false
    @State private var pickingZip = false
    @State private var pickingFolder = false
    @State private var season = false

    private var world: WorldPages { model.pages(serverId).world }
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }
    private var bedrock: Bool { model.servers.first { $0.id == serverId }?.edition == "bedrock" }

    var body: some View {
        @Bindable var world = self.world
        VStack(alignment: .leading, spacing: 12) {
            if compact { rows(world) } else { content(world) }
            middle()
            WorldImportCards(
                world: world, timeline: world.timeline.value, bedrock: bedrock, palette: palette,
                pickZip: { pickingZip = true }, pickFolder: { pickingFolder = true }, stop: { stopping = true },
                newSeason: { season = true }, now: now, leads: !compact
            )
        }
        .alert(
            askTitle,
            isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
            presenting: asking,
            actions: { point in
                Button(model.t("world.confirm_action"), role: .destructive) {
                    let strings = model.strings
                    Task { await world.restoreWorld(point, strings) }
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) {}
            },
            message: { point in
                Text(model.t("world.confirm_body", ["loss": WorldRestore.lossLine(model.strings, point)]) + "\n\n" + model.t("world.confirm_safety"))
            }
        )
        .alert(model.t("season.confirm_title", ["name": model.servers.first { $0.id == serverId }?.name ?? serverId]), isPresented: $season) {
            Button(model.t("season.button"), role: .destructive) {
                let strings = model.strings
                Task { await world.newSeason(strings) }
            }
            Button(model.t("mobile.common.cancel"), role: .cancel) {}
        } message: {
            Text(model.t("season.confirm_body"))
        }
        .alert(model.t("confirm.stop_title"), isPresented: $stopping) {
            Button(model.t("action.stop"), role: .destructive) { stop() }
            Button(model.t("mobile.common.cancel"), role: .cancel) {}
        } message: {
            Text(model.t("confirm.stop_body"))
        }
        .fileImporter(isPresented: $pickingZip, allowedContentTypes: [.item]) { result in
            guard case .success(let url) = result else { return }
            pickedZip(url)
        }
        .sheet(isPresented: $pickingFolder) {
            FolderPickerView(title: model.t("import.pick_title"), start: nil) { folder in
                let strings = model.strings
                Task { await world.pickWorldFolder(folder, strings) }
            }
        }
        .sheet(item: $world.worldRead, onDismiss: { world.forgetWorld() }) { read in
            NavigationStack {
                WorldReadSheet(read: read) {
                    // importWorld takes the read off first, which closes
                    // the sheet without forgetting it on the agent.
                    let strings = model.strings
                    Task { await world.importWorld(strings) }
                }
            }
        }
        .sheet(item: $world.sharing, onDismiss: { world.finishSharing() }) { done in
            ShareSheet(file: done.file)
        }
        .task(id: serverId) { await world.loadTimeline() }
        .task(id: "\(serverId):\(bedrock)") {
            if !bedrock && WorldImport.canImport(model.me) { await world.loadSaves() }
        }
    }

    /// Stops the server after asking, then reads the page again: a world
    /// can come in once it is off.
    private func stop() {
        let world = self.world
        Task {
            let words = await model.perform("stop", serverId: serverId)
            world.said = Said(text: words, good: words == model.t("mobile.server.done_stop"))
            await world.loadTimeline()
        }
    }

    private func pickedZip(_ url: URL) {
        let strings = model.strings
        let world = self.world
        guard WorldImport.accepts(url.lastPathComponent) else {
            world.said = Said(text: strings.t("mobile.import.not_a_world"), good: false)
            return
        }
        Task {
            do {
                let file = try await Task.detached { try PickedCopy.make(url) }.value
                world.sendWorld(file, strings)
            } catch {
                world.said = Said(text: strings.t("mobile.error.failed", ["reason": error.localizedDescription]), good: false)
            }
        }
    }

    private var askTitle: String {
        guard let point = asking else { return "" }
        return model.t("world.confirm_title", ["when": WorldRestore.whenLabel(model.strings, point.createdAt, now: Date().timeIntervalSince1970)])
    }

    private func tags(_ point: WorldPoint) -> [String] {
        [
            point.kind == "safety" ? model.t("world.tag_safety") : nil,
            point.checked ? nil : model.t("backup.unchecked"),
        ].compactMap { $0 }
    }

    /// The upright phone's points: one row each, Restore at its end.
    @ViewBuilder
    private func rows(_ world: WorldPages) -> some View {
        let strings = model.strings
        if let problem = world.timeline.problem {
            ProblemCard(problem: problem, palette: palette) { await world.loadTimeline() }
        } else if let timeline = world.timeline.value {
            if let why = WorldRestore.blocked(strings, timeline), !timeline.points.isEmpty {
                Label(why, systemImage: "exclamationmark.triangle")
                    .foregroundStyle(palette.tone(.warning))
            }
            CardBox(palette: palette) {
                if timeline.points.isEmpty {
                    Text(model.t("world.none")).foregroundStyle(palette.textSecondary)
                }
                let canRestore = model.can(Permissions.BACKUPS_RESTORE)
                ForEach(timeline.points) { point in
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(WorldRestore.whenLabel(strings, point.createdAt, now: now))
                                .foregroundStyle(palette.textPrimary)
                            let technical = model.technical ? ["\(point.name) · \(Display.bytes(strings, point.sizeBytes))"] : []
                            Text(hiding: ([WorldRestore.lossLine(strings, point)] + tags(point) + technical).joined(separator: " · "))
                                .font(CbType.small)
                                .foregroundStyle(palette.textSecondary)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityElement(children: .combine)
                        if canRestore && point.checked {
                            let working = world.busy == "world:\(point.backupId)"
                            Button(model.t(working ? "world.working" : "backups.restore")) { asking = point }
                                .buttonStyle(CbButtonStyle(kind: .tonal, palette: palette))
                                .disabled(world.busy != nil || !timeline.canRestore)
                        }
                    }
                    .frame(minHeight: 44)
                }
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    @ViewBuilder
    private func content(_ world: WorldPages) -> some View {
        let strings = model.strings
        if let problem = world.timeline.problem {
            // Whether the server is off is a current state: not shown after a failed read.
            ProblemCard(problem: problem, palette: palette) { await world.loadTimeline() }
        } else if let timeline = world.timeline.value {
            if timeline.points.isEmpty {
                EmptyCard(title: model.t("world.none"), hint: model.t("world.none_hint"), palette: palette)
            } else {
                if let why = WorldRestore.blocked(strings, timeline) {
                    Label(why, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(palette.tone(.warning))
                }
                let canRestore = model.can(Permissions.BACKUPS_RESTORE)
                ForEach(timeline.points) { point in
                    CardBox(palette: palette) {
                        Text(WorldRestore.whenLabel(strings, point.createdAt, now: now))
                            .font(.headline)
                            .foregroundStyle(palette.textPrimary)
                        Hint(text: ([WorldRestore.lossLine(strings, point)] + tags(point)).joined(separator: " · "), palette: palette)
                        if model.technical {
                            Hint(text: "\(point.name) · \(Display.bytes(strings, point.sizeBytes))", palette: palette)
                        }
                        if !point.checked {
                            Hint(text: model.t("world.not_offered"), palette: palette)
                        } else if canRestore {
                            let working = world.busy == "world:\(point.backupId)"
                            Presses(presses: [
                                Press(
                                    title: model.t(working ? "world.working" : "world.go_back"), danger: true,
                                    enabled: world.busy == nil && timeline.canRestore
                                ) { asking = point },
                            ], palette: palette)
                        }
                    }
                }
                Hint(text: model.t("world.footer"), palette: palette)
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }
}
