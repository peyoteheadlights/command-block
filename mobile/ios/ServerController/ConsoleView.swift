import Core
import SwiftUI

/// The server's console: the newest lines, live, with a filter and level
/// chips. The owner gets a command box (commands go to Minecraft only,
/// never Windows; risky ones ask first) and Clear. Helpers read only.
struct ConsoleView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @State private var filter = ""
    @State private var chip = LevelChip.all
    // The typed command stays in memory only.
    @State private var command = ""
    @State private var atBottom = true
    @State private var editing = false
    @State private var buttonsSaved = false
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let bottom = "bottom"

    private var pages: ServerPages { model.pages(serverId) }
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let pages = self.pages
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("page.console")) { palette in
            VStack(spacing: 0) {
                if compact {
                    PageTitle(title: model.t("page.console"), palette: palette)
                        .padding(.horizontal, 16)
                        .padding(.top, 8)
                }
                header
                lineList(palette)
            }
            .safeAreaInset(edge: .bottom) { bottomBar(palette) }
            .toolbar { clearButton }
            .sheet(isPresented: $editing) { ButtonsEditor(serverId: serverId) { buttonsSaved = true } }
            .alert(
                model.t("console.run_title", ["command": pages.asking?.command ?? ""]),
                isPresented: asking,
                presenting: pages.asking,
                actions: { step in confirmButtons(step.command) },
                message: { step in Text(step.reason) }
            )
        }
        .task(id: serverId) {
            await pages.loadConsole()
            if model.can(Permissions.CONSOLE_SEND) {
                await pages.loadCommands()
                await pages.loadButtons()
            }
        }
    }

    // MARK: - Parts

    private var header: some View {
        VStack(spacing: 8) {
            TextField(model.t("console.filter_label"), text: $filter)
                .textFieldStyle(.roundedBorder)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            Picker(model.t("console.filter_label"), selection: $chip) {
                ForEach(LevelChip.allCases, id: \.self) { option in
                    Text(model.t(option.key)).tag(option)
                }
            }
            .pickerStyle(.segmented)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    private func lineList(_ palette: Palette) -> some View {
        let pages = self.pages
        let lines = ConsoleBuffer.shown(pages.console.value ?? [], filter: filter, chip: chip)
        return ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    note(palette, shown: lines.count)
                    ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                        Text(hiding: line.raw)
                            .font(.system(.footnote, design: .monospaced))
                            .foregroundStyle(color(ConsoleBuffer.look(line), palette))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    // On screen while the newest line is: new lines then keep
                    // it in view; scrolling up stops that.
                    Color.clear
                        .frame(height: 1)
                        .id(bottom)
                        .onAppear { atBottom = true }
                        .onDisappear { atBottom = false }
                }
                .padding(16)
            }
            .background(compact ? palette.consoleBg : .clear)
            .refreshable { await pages.loadConsole() }
            .onChange(of: lines.last) {
                if atBottom { proxy.scrollTo(bottom, anchor: .bottom) }
            }
            .overlay(alignment: .bottom) {
                if !atBottom && !lines.isEmpty {
                    Button {
                        withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(bottom, anchor: .bottom) }
                    } label: {
                        Label(model.t("mobile.console.jump"), systemImage: "arrow.down")
                            .padding(.horizontal, 14)
                            .padding(.vertical, 8)
                            .background(palette.surface, in: Capsule())
                            .foregroundStyle(palette.accentInk)
                    }
                    .buttonStyle(.plain)
                    .padding(.bottom, 12)
                }
            }
        }
    }

    /// Loading, a problem, or why no line shows.
    @ViewBuilder
    private func note(_ palette: Palette, shown: Int) -> some View {
        let pages = self.pages
        if let problem = pages.console.problem {
            ProblemCard(problem: problem, palette: palette) { await pages.loadConsole() }
        } else if let all = pages.console.value {
            if all.isEmpty {
                EmptyCard(title: model.t("console.empty"), hint: compact ? nil : model.t("console.empty_hint"), palette: palette)
            } else if shown == 0 && compact {
                EmptyCard(title: model.t("console.no_match"), palette: palette)
            } else if shown == 0 {
                EmptyCard(
                    title: model.t("console.no_match"),
                    hint: model.t("console.no_match_hint", ["filter": filter.trimmingCharacters(in: .whitespaces)]),
                    palette: palette
                )
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    @ViewBuilder
    private func bottomBar(_ palette: Palette) -> some View {
        if model.can(Permissions.CONSOLE_SEND) {
            commandBox(palette)
        } else {
            InputBar(palette: palette, notes: [model.t("mobile.console.owner_only")]) { EmptyView() }
        }
    }

    private func commandBox(_ palette: Palette) -> some View {
        let pages = self.pages
        let busy = pages.sending
        let completions = ServerListing.completions(pages.commands, typed: command)
        let notes = (buttonsSaved ? [model.t("buttons.saved")] : []) + (compact ? [] : [model.t("console.hint")])
        return InputBar(palette: palette, problem: pages.commandProblem, notes: notes) {
            if let buttons = pages.buttons, !buttons.isEmpty {
                // The owner's own buttons: a tap sends the command, risky ones ask first.
                Menu {
                    ForEach(Array(buttons.enumerated()), id: \.offset) { _, button in
                        Button(button.name) { press(button.command) }
                    }
                } label: {
                    Image(systemName: "square.grid.2x2")
                        .frame(minWidth: 44, minHeight: 44)
                }
                .disabled(busy)
                .accessibilityLabel(model.t("mobile.console.buttons"))
            }
            if !completions.isEmpty {
                // The server's own command names: a tap finishes the first word.
                Menu {
                    ForEach(completions, id: \.self) { name in
                        Button(name) { command = name + " " }
                    }
                } label: {
                    Image(systemName: "text.badge.plus")
                        .frame(minWidth: 44, minHeight: 44)
                }
                .accessibilityLabel(model.t("console.keys_hint"))
            }
            if !pages.history.isEmpty {
                Menu {
                    // Newest first.
                    ForEach(pages.history.reversed(), id: \.self) { previous in
                        Button(previous) { command = previous }
                    }
                } label: {
                    Image(systemName: "clock.arrow.circlepath")
                        .frame(minWidth: 44, minHeight: 44)
                }
                .accessibilityLabel(model.t("mobile.console.previous"))
            }
            TextField(model.t("console.command_placeholder"), text: $command)
                .font(.system(.body, design: .monospaced))
                .textFieldStyle(.roundedBorder)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .submitLabel(.send)
                .accessibilityLabel(model.t("console.command_label"))
                .onSubmit { send() }
                .onChange(of: command) {
                    if command.count > ConsoleCommands.MAX_LENGTH {
                        command = String(command.prefix(ConsoleCommands.MAX_LENGTH))
                    }
                }
            if compact {
                Button { send() } label: {
                    Image(systemName: CbIcon.send).frame(width: 44, height: 44)
                }
                .tint(palette.accentInk)
                .accessibilityLabel(model.t(busy ? "console.sending" : "console.send"))
                .disabled(busy || command.trimmingCharacters(in: .whitespaces).isEmpty)
            } else {
                Button(model.t(busy ? "console.sending" : "console.send")) { send() }
                    .buttonStyle(.borderedProminent)
                    .disabled(busy || command.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private var clearButton: some ToolbarContent {
        ToolbarItemGroup(placement: .topBarTrailing) {
            NavigationLink(model.t("console.older_logs")) { OlderLogsView(serverId: serverId) }
            if model.can(Permissions.CONSOLE_SEND) {
                if pages.buttons != nil {
                    Button(model.t("buttons.edit")) {
                        pages.buttonsProblem = nil
                        buttonsSaved = false
                        editing = true
                    }
                }
                Button(model.t("console.clear")) {
                    let pages = self.pages
                    Task { await pages.clearConsole(model.strings) }
                }
            }
        }
    }

    // MARK: - Sending

    private var asking: Binding<Bool> {
        let pages = self.pages
        return Binding(
            get: { pages.asking != nil },
            set: { shown in
                if !shown { pages.asking = nil }
            }
        )
    }

    @ViewBuilder
    private func confirmButtons(_ asked: String) -> some View {
        Button(model.t("console.run"), role: .destructive) {
            let pages = self.pages
            Task {
                if await pages.confirmCommand(asked, model.strings) { command = "" }
            }
        }
        Button(model.t("mobile.common.cancel"), role: .cancel) {}
    }

    private func send() {
        let pages = self.pages
        guard !pages.sending else { return }
        let typed = command
        Task {
            if await pages.submitCommand(typed, model.strings) {
                command = ""
                buttonsSaved = false
            }
        }
    }

    private func press(_ line: String) {
        let pages = self.pages
        Task {
            if await pages.submitCommand(line, model.strings) { buttonsSaved = false }
        }
    }

    private func color(_ look: LineLook, _ palette: Palette) -> Color {
        switch look {
        case .warning: return palette.tone(.warning)
        case .danger: return palette.tone(.danger)
        case .command: return palette.accentInk
        case .plain: return palette.textPrimary
        }
    }
}

/// Older logs: Minecraft's own log files in the server's logs folder
/// (latest.log and the zipped older ones), read-only.
struct OlderLogsView: View {
    let serverId: String

    @Environment(AppModel.self) private var model

    var body: some View {
        let pages = model.pages(serverId)
        ServerFrame(serverId: serverId, title: model.t("console.older_title")) { palette in
            List {
                if let problem = pages.logFiles.problem {
                    ProblemCard(problem: problem, palette: palette) { await pages.loadLogFiles() }
                } else if let files = pages.logFiles.value {
                    if files.isEmpty { Text(model.t("console.older_none")).foregroundStyle(.secondary) }
                    ForEach(files) { file in
                        NavigationLink(file.name) { LogFileView(serverId: serverId, name: file.name) }
                    }
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                }
            }
            .refreshable { await pages.loadLogFiles() }
        }
        .task(id: serverId) { await pages.loadLogFiles() }
    }
}

/// One log file's lines, read-only.
struct LogFileView: View {
    let serverId: String
    let name: String

    @Environment(AppModel.self) private var model

    var body: some View {
        let pages = model.pages(serverId)
        ServerFrame(serverId: serverId, title: name) { palette in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    if let problem = pages.logText.problem {
                        ProblemCard(problem: problem, palette: palette) { await pages.openLog(name) }
                    } else if let text = pages.logText.value {
                        if text.cut { Text(model.t("console.older_cut")).foregroundStyle(.secondary) }
                        ForEach(Array(text.lines.enumerated()), id: \.offset) { _, line in
                            Text(hiding: line)
                                .font(.system(.footnote, design: .monospaced))
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    } else {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                }
                .padding(16)
            }
        }
        .task(id: name) { await pages.openLog(name) }
    }
}

/// The buttons as text, one "Name: command" a line; the agent checks each
/// command on Save.
private struct ButtonsEditor: View {
    let serverId: String
    let onSaved: () -> Void

    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""

    var body: some View {
        let pages = model.pages(serverId)
        NavigationStack {
            Form {
                Section {
                    TextEditor(text: $text)
                        .font(.system(.body, design: .monospaced))
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .frame(minHeight: 160)
                } footer: {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(model.t("buttons.edit_hint"))
                        if let problem = pages.buttonsProblem {
                            Text(problem).foregroundStyle(.red)
                        }
                    }
                }
            }
            .navigationTitle(model.t("buttons.edit"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.t("mobile.common.cancel")) { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(model.t("buttons.save")) {
                        Task {
                            if await pages.saveButtons(text, model.strings) {
                                onSaved()
                                dismiss()
                            }
                        }
                    }
                    .disabled(pages.savingButtons)
                }
            }
        }
        .onAppear { text = ServerListing.buttonsText(pages.buttons ?? []) }
    }
}
