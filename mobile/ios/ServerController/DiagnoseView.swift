import Core
import Observation
import SwiftUI

/// Diagnose server on the phone (mirrors Diagnose.kt): the same run as the
/// desktop window (desktop/diagnose.py). The agent does the work and keeps
/// the list; this reads it once a second while it runs. The Microsoft
/// sign-ins stay in the desktop app, so a join that needs one says so.
@MainActor
@Observable
final class DiagnosePage {
    let serverId: String
    @ObservationIgnored private let client: () -> AgentClient?
    @ObservationIgnored private let noted: (AgentError) -> Void

    init(serverId: String, client: @escaping () -> AgentClient?, noted: @escaping (AgentError) -> Void) {
        self.serverId = serverId
        self.client = client
        self.noted = noted
    }

    private(set) var result: Diagnosis? = nil
    /// A question the agent asked before starting (the owner is playing, or a mod server).
    private(set) var asking: DiagnoseStarted? = nil
    private(set) var problem: AgentError? = nil
    private(set) var busy = false
    private(set) var notStarted = false
    @ObservationIgnored private var goAhead = false
    @ObservationIgnored private var mods: Bool? = nil

    func load() async {
        await work { client in self.result = try await client.diagnosis(serverId: self.serverId) }
    }

    func start() async {
        await work { client in
            self.notStarted = false
            let answer = try await client.startDiagnose(serverId: self.serverId, goAhead: self.goAhead, mods: self.mods)
            if answer.ask != nil || answer.askMods != nil {
                self.asking = answer
            } else {
                self.goAhead = false
                self.mods = nil
                self.result = try await client.diagnosis(serverId: self.serverId)
            }
        }
    }

    /// The answer to `asking`: yes or no.
    func answer(_ yes: Bool) async {
        guard let question = asking else { return }
        asking = nil
        if question.askMods != nil {
            mods = yes  // no still runs the other joins, like the desktop app
            await start()
        } else if yes {
            goAhead = true
            await start()
        } else {
            notStarted = true
        }
    }

    /// Apply all ("all"), Apply safe ("safe") or Deny all ("none").
    func pick(_ pick: String) async {
        await work { client in
            _ = try await client.diagnoseChanges(serverId: self.serverId, pick: pick)
            self.result = try await client.diagnosis(serverId: self.serverId)
        }
    }

    private func work(_ block: (AgentClient) async throws -> Void) async {
        guard let client = client() else { return }
        busy = true
        problem = nil
        defer { busy = false }
        do {
            try await block(client)
        } catch let failed as AgentError {
            noted(failed)
            problem = failed
        } catch {}
    }
}

struct DiagnoseView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let compact = CompactPhone(horizontal: horizontal, vertical: vertical).on
        let page = model.pages(serverId).diagnose
        let result = page.result
        let running = result?.running == true
        let waiting = result.map(Diagnose.waiting) ?? []
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("action.diagnose")) { palette in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 8) {
                    if compact {
                        PageTitle(title: model.t("diagnose.title", ["name": model.serverName(serverId)]), palette: palette)
                    }
                    CardBox(palette: palette) {
                        Text(model.t(status(page)))
                            .foregroundStyle(palette.textSecondary)
                        if !running && waiting.isEmpty && compact {
                            Button {
                                Task { await page.start() }
                            } label: {
                                if result == nil {
                                    Text(model.t("action.diagnose"))
                                } else {
                                    Label(model.t("diagnose.again"), systemImage: CbIcon.restart)
                                }
                            }
                            .buttonStyle(CbButtonStyle(kind: result == nil ? .primary : .tonal, palette: palette, big: true))
                            .disabled(page.busy)
                        } else if !running && waiting.isEmpty {
                            Button(model.t(result == nil ? "action.diagnose" : "diagnose.again")) {
                                Task { await page.start() }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(page.busy)
                        }
                    }
                    if let problem = page.problem {
                        ProblemRow(text: problem.message(model.strings), palette: palette)
                    }
                    if let result = result {
                        details(result, waiting, page, palette, compact: compact)
                    }
                }
                .padding(16)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .refreshable { await page.load() }
            .alert(
                model.t("action.diagnose"),
                isPresented: Binding(get: { page.asking != nil }, set: { _ in }),
                presenting: page.asking,
                actions: { question in
                    let mods = question.askMods != nil
                    Button(model.t(mods ? "diagnose.mods_yes" : "diagnose.go_ahead")) { Task { await page.answer(true) } }
                    Button(model.t(mods ? "mobile.diagnose.mods_no" : "mobile.common.cancel"), role: .cancel) {
                        Task { await page.answer(false) }
                    }
                },
                message: { question in Text(hiding: question.askMods ?? question.ask ?? "") }
            )
        }
        .task(id: serverId) { await page.load() }
        .task(id: running) {
            guard running else { return }
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                await page.load()
            }
        }
    }

    private func status(_ page: DiagnosePage) -> String {
        if page.notStarted { return "diagnose.not_started" }
        guard let result = page.result else { return "mobile.diagnose.intro" }
        return Diagnose.statusKey(result)
    }

    @ViewBuilder
    private func details(_ result: Diagnosis, _ waiting: [DiagnoseChange], _ page: DiagnosePage, _ palette: Palette, compact: Bool) -> some View {
        if result.signIn { Hint(text: model.t("mobile.diagnose.sign_in"), palette: palette) }
        if result.signInMods { Hint(text: model.t("mobile.diagnose.sign_in_mods"), palette: palette) }
        ForEach(Array(Diagnose.groups(result.lines).enumerated()), id: \.offset) { _, group in
            if compact {
                SectionHeading(text: group.group, palette: palette)
                CardBox(palette: palette) { steps(group.lines, palette) }
            } else {
                SectionTitle(text: group.group, palette: palette)
                CardBox(palette: palette) {
                    ForEach(Array(group.lines.enumerated()), id: \.offset) { _, line in
                        row("\(Diagnose.mark(line.ok))  \(line.what)", line.detail, palette, danger: line.ok == false)
                    }
                }
            }
        }
        if compact && result.running {
            testing(palette)
        }
        if !result.known.isEmpty {
            SectionTitle(text: model.t("diagnose.known"), palette: palette)
            CardBox(palette: palette) {
                ForEach(Array(result.known.enumerated()), id: \.offset) { _, known in
                    let more = [known.change.map { model.t("diagnose.known_change", ["change": $0]) }, known.link]
                        .compactMap { $0 }
                    row(known.say, more.isEmpty ? nil : more.joined(separator: "\n"), palette)
                }
            }
        }
        if !result.done.isEmpty {
            SectionTitle(text: model.t("diagnose.made"), palette: palette)
            CardBox(palette: palette) {
                ForEach(Array(result.done.enumerated()), id: \.offset) { _, done in
                    row("\(Diagnose.doneMark(done))  \(done.title)", done.detail, palette)
                }
            }
        }
        if !result.steps.isEmpty {
            SectionTitle(text: model.t("diagnose.yourself"), palette: palette)
            CardBox(palette: palette) {
                ForEach(Array(result.steps.enumerated()), id: \.offset) { _, step in row(step, nil, palette) }
            }
        }
        ForEach([true, false], id: \.self) { safe in
            let group = waiting.filter { $0.safe == safe }
            if !group.isEmpty {
                SectionTitle(text: model.t(safe ? "diagnose.safe" : "diagnose.risky"), palette: palette)
                CardBox(palette: palette) {
                    ForEach(Array(group.enumerated()), id: \.offset) { _, change in
                        row(change.title, change.why.isEmpty ? nil : change.why, palette)
                    }
                }
            }
        }
        if !waiting.isEmpty {
            HStack(spacing: 8) {
                ForEach(Diagnose.picks, id: \.self) { pick in
                    let enabled = !page.busy && (pick != "safe" || waiting.contains { $0.safe })
                    let button = Button { Task { await page.pick(pick) } } label: {
                        Text(model.t("diagnose.apply_\(pick)")).frame(maxWidth: .infinity)
                    }
                    .disabled(!enabled)
                    if compact {
                        button.buttonStyle(CbButtonStyle(kind: pick == "safe" && enabled ? .primary : .tonal, palette: palette))
                    } else if pick == "all" {
                        button.buttonStyle(.borderedProminent)
                    } else {
                        button.buttonStyle(.bordered)
                    }
                }
            }
            .padding(.top, 8)
        }
    }

    /// The desktop's step list (desktop/parts.py Steps): each test under the
    /// one before with its round mark (worked, failed, not tried) and a line
    /// between the marks. In Simple a test that worked keeps only its name.
    private func steps(_ lines: [DiagnoseLine], _ palette: Palette) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(lines.enumerated()), id: \.offset) { index, line in
                let (icon, tone) = mark(line.ok, palette)
                let last = index == lines.count - 1
                let detail = model.technical || line.ok != true ? line.detail ?? "" : ""
                HStack(alignment: .top, spacing: 12) {
                    VStack(spacing: 0) {
                        Image(systemName: icon)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(tone)
                            .frame(width: 24, height: 24)
                            .overlay(Circle().strokeBorder(tone, lineWidth: 2))
                            .accessibilityLabel(Diagnose.mark(line.ok))
                        if !last {
                            Rectangle().fill(palette.borderStrong).frame(width: 2).frame(maxHeight: .infinity)
                        }
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        Text(hiding: line.what)
                            .fontWeight(.medium)
                            .foregroundStyle(palette.textPrimary)
                        if !detail.isEmpty {
                            Text(hiding: detail)
                                .font(.footnote)
                                .foregroundStyle(line.ok == false ? palette.danger : palette.textSecondary)
                        }
                    }
                    .padding(.bottom, last ? 0 : 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .fixedSize(horizontal: false, vertical: true)
                // VoiceOver reads the mark, the test and its line as one.
                .accessibilityElement(children: .combine)
            }
        }
    }

    private func mark(_ ok: Bool?, _ palette: Palette) -> (String, Color) {
        switch ok {
        case true?: return (CbIcon.ok, palette.success)
        case false?: return (CbIcon.bad, palette.danger)
        case nil: return (CbIcon.skip, palette.textTertiary)
        }
    }

    /// A turning wheel under the list while the test player is still going;
    /// it stands still with Reduce Motion. VoiceOver skips it, since the
    /// status above already says Testing….
    @ViewBuilder
    private func testing(_ palette: Palette) -> some View {
        Group {
            if reduceMotion {
                Circle()
                    .trim(from: 0, to: 0.25)
                    .stroke(palette.accent, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                    .frame(width: 20, height: 20)
            } else {
                ProgressView().tint(palette.accent)
            }
        }
        .padding(.horizontal, 20)
        .accessibilityHidden(true)
    }

    private func row(_ title: String, _ detail: String?, _ palette: Palette, danger: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(hiding: title)
                .foregroundStyle(danger ? palette.danger : palette.textPrimary)
            if let detail = detail, !detail.isEmpty {
                Text(hiding: detail)
                    .font(.footnote)
                    .foregroundStyle(palette.textSecondary)
            }
        }
        .accessibilityElement(children: .combine)
    }
}
