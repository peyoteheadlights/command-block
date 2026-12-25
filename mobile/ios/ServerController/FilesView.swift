import Core
import SwiftUI

/// Server files: tap through the server's folder, download a file (then
/// the share sheet saves it to Files or sends it), upload one into the
/// folder that's open. The owner's alone (files.browse); the agent checks
/// every path and never replaces a file that's already there.
struct FilesView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var picking = false

    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let pages = model.pages(serverId)
        let strings = model.strings
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("files.title")) { palette in
            Group {
                if compact { phone(pages, palette) } else { list(pages, palette) }
            }
            .refreshable { await pages.loadFiles() }
            .fileImporter(isPresented: $picking, allowedContentTypes: [.item]) { result in
                if case .success(let url) = result, let file = try? PickedCopy.make(url) {
                    Task { await pages.uploadFile(file, strings) }
                }
            }
        }
        .task(id: serverId) { await pages.loadFiles("") }
        .sheet(
            item: Binding(get: { pages.sharingFile }, set: { _ in }),
            onDismiss: { pages.finishSharingFile() }
        ) { done in
            ShareSheet(file: done.file)
        }
    }

    /// The upright phone: a path bar with Up, the folder as rows, and a big
    /// Upload button under them.
    private func phone(_ pages: ServerPages, _ palette: Palette) -> some View {
        let strings = model.strings
        let folder = pages.files.value
        return ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                PageTitle(title: model.t("files.title"), palette: palette)
                HStack(spacing: 10) {
                    Button {
                        if let parent = folder?.parent { Task { await pages.loadFiles(parent) } }
                    } label: {
                        Label(model.t("files.up"), systemImage: CbIcon.up)
                    }
                    .buttonStyle(CbButtonStyle(kind: .plain, palette: palette))
                    .disabled(folder?.parent == nil)
                    Text(hiding: "/" + (folder?.path ?? ""))
                        .font(.footnote.monospaced())
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.head)
                }
                SavedPulse(said: pages.filesSaid, palette: palette)
                if let problem = pages.files.problem {
                    ProblemCard(problem: problem, palette: palette) { await pages.loadFiles() }
                } else if let folder {
                    if folder.entries.isEmpty { Hint(text: model.t("files.empty"), palette: palette) }
                    if folder.truncated { Hint(text: model.t("files.truncated"), palette: palette) }
                    if !folder.entries.isEmpty {
                        CardBox(palette: palette) {
                            ForEach(folder.entries) { entry in
                                Button {
                                    Task {
                                        if entry.folder {
                                            await pages.loadFiles(folder.inside(entry.name))
                                        } else {
                                            await pages.downloadFile(folder.inside(entry.name), strings)
                                        }
                                    }
                                } label: {
                                    HStack(spacing: 12) {
                                        Image(systemName: entry.folder ? CbIcon.folder : CbIcon.file)
                                            .foregroundStyle(palette.textSecondary)
                                            .accessibilityLabel(entry.folder ? model.t("files.folder") : "")
                                            .accessibilityHidden(!entry.folder)
                                        Text(hiding: entry.name).foregroundStyle(palette.textPrimary)
                                        Spacer()
                                        if !entry.folder {
                                            Text(Display.bytes(strings, entry.size))
                                                .font(.footnote)
                                                .foregroundStyle(palette.textSecondary)
                                        }
                                    }
                                    .frame(minHeight: 44)
                                    .contentShape(Rectangle())
                                }
                                .disabled(!entry.folder && pages.filesBusy)
                            }
                        }
                    }
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                }
                Button {
                    picking = true
                } label: {
                    Label(model.t("files.upload"), systemImage: CbIcon.upload)
                }
                .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
                .disabled(folder == nil || pages.filesBusy)
            }
            .padding(16)
        }
    }

    /// iPads and phones on their side.
    private func list(_ pages: ServerPages, _ palette: Palette) -> some View {
        let strings = model.strings
        return List {
                Text(model.t("files.hint")).foregroundStyle(.secondary)
                HStack {
                    Button(model.t("files.up")) {
                        if let parent = pages.files.value?.parent { Task { await pages.loadFiles(parent) } }
                    }
                    .disabled(pages.files.value?.parent == nil)
                    Spacer()
                    Button(model.t("files.upload")) { picking = true }
                        .disabled(pages.files.value == nil || pages.filesBusy)
                }
                .buttonStyle(.borderless)
                Text(hiding: "/" + (pages.files.value?.path ?? "")).font(.footnote.monospaced())
                SaidRow(said: pages.filesSaid, palette: palette)
                if let problem = pages.files.problem {
                    ProblemCard(problem: problem, palette: palette) { await pages.loadFiles() }
                } else if let folder = pages.files.value {
                    if folder.entries.isEmpty { Text(model.t("files.empty")).foregroundStyle(.secondary) }
                    if folder.truncated { Text(model.t("files.truncated")).foregroundStyle(.secondary) }
                    ForEach(folder.entries) { entry in
                        if entry.folder {
                            Button(entry.name + "/") { Task { await pages.loadFiles(folder.inside(entry.name)) } }
                        } else {
                            Button {
                                Task { await pages.downloadFile(folder.inside(entry.name), strings) }
                            } label: {
                                VStack(alignment: .leading) {
                                    Text(hiding: entry.name)
                                    Text(Display.bytes(strings, entry.size)).font(.footnote).foregroundStyle(.secondary)
                                }
                            }
                            .disabled(pages.filesBusy)
                        }
                    }
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                }
        }
    }
}
