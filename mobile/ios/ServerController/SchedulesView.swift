import Core
import SwiftUI

/// What runs on its own at set times: a form to add one, then each schedule
/// with when it runs next and how its last run went, Turn on or off, Run now
/// and Delete. Only someone allowed to manage schedules gets the buttons.
struct SchedulesView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var deleting: Schedule?

    private var world: WorldPages { model.pages(serverId).world }
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let world = self.world
        ServerFrame(serverId: serverId, title: compact ? "" : model.t("page.schedules")) { palette in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if compact { phoneContent(world, palette) } else { content(world, palette) }
                }
                .padding(16)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .refreshable { await world.loadSchedules() }
            .alert(
                deleting.map { model.t("schedules.delete_title", ["name": $0.name]) } ?? "",
                isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                presenting: deleting,
                actions: { schedule in
                    Button(model.t("schedules.delete"), role: .destructive) {
                        let strings = model.strings
                        Task { await world.deleteSchedule(schedule, strings) }
                    }
                    Button(model.t("mobile.common.cancel"), role: .cancel) {}
                },
                message: { _ in Text(model.t("schedules.delete_body")) }
            )
        }
        .task(id: serverId) { await world.loadSchedules() }
    }

    /// Upright phones: a card per schedule with its switch, then Add
    /// schedule, which opens its own page.
    @ViewBuilder
    private func phoneContent(_ world: WorldPages, _ palette: Palette) -> some View {
        let canManage = model.can(Permissions.SCHEDULES_MANAGE)
        PageTitle(title: model.t("page.schedules"), palette: palette)
        SaidRow(said: world.said, palette: palette)
        if let problem = world.schedules.problem {
            ProblemCard(problem: problem, palette: palette) { await world.loadSchedules() }
        } else if let list = world.schedules.value {
            if list.schedules.isEmpty {
                EmptyCard(title: model.t("schedules.none"), palette: palette)
            }
            ForEach(list.schedules) { schedule in
                scheduleCard(world, schedule, list.tasks, canManage, palette)
            }
            if canManage {
                NavigationLink(value: ServerRoute.addSchedule(serverId)) {
                    Label(model.t("schedules.add"), systemImage: CbIcon.plus)
                }
                .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }

    /// Name, what it does and when, its switch; next run and last run;
    /// Run now and Delete.
    private func scheduleCard(_ world: WorldPages, _ schedule: Schedule, _ tasks: [String], _ canManage: Bool, _ palette: Palette) -> some View {
        let strings = model.strings
        let idle = world.busy == nil
        return CardBox(palette: palette) {
            HStack(spacing: 12) {
                Image(systemName: CbIcon.clock)
                    .foregroundStyle(palette.accentInk)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(hiding: schedule.name)
                        .font(.body.weight(.semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(hiding: Schedules.summary(strings, schedule, tasks: tasks) + " · " + Schedules.whenText(strings, schedule))
                        .font(CbType.small)
                        .foregroundStyle(palette.textSecondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityHidden(true)
                Toggle(
                    schedule.name,
                    isOn: Binding(get: { schedule.enabled }, set: { _ in Task { await world.toggle(schedule, strings) } })
                )
                .labelsHidden()
                .tint(palette.accent)
                .disabled(!canManage || !idle)
                .accessibilityLabel(schedule.name)
                .accessibilityHint(Schedules.summary(strings, schedule, tasks: tasks) + ", " + Schedules.whenText(strings, schedule))
            }
            fact(model.t("schedules.col_next"), Schedules.next(strings, schedule), palette)
            fact(model.t("schedules.col_result"), schedule.lastResult ?? "—", palette)
            if canManage {
                HStack(spacing: 8) {
                    Button { Task { await world.runNow(schedule, strings) } } label: {
                        Label(model.t("schedules.run_now"), systemImage: CbIcon.play)
                    }
                    .buttonStyle(CbButtonStyle(kind: .tonal, palette: palette))
                    Button(model.t("schedules.delete")) { deleting = schedule }
                        .buttonStyle(CbButtonStyle(kind: .plain, palette: palette))
                }
                .disabled(!idle)
            }
        }
    }

    private func fact(_ label: String, _ value: String, _ palette: Palette) -> some View {
        HStack {
            Text(label).foregroundStyle(palette.textSecondary)
            Spacer()
            Text(hiding: value).foregroundStyle(palette.textPrimary)
        }
        .font(CbType.small)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private func content(_ world: WorldPages, _ palette: Palette) -> some View {
        let strings = model.strings
        let canManage = model.can(Permissions.SCHEDULES_MANAGE)
        let busy = world.busy
        SaidRow(said: world.said, palette: palette)
        if let problem = world.schedules.problem {
            ProblemCard(problem: problem, palette: palette) { await world.loadSchedules() }
        } else if let list = world.schedules.value {
            // Above the list ("Add one above").
            if canManage {
                AddScheduleForm(world: world, tasks: list.tasks, palette: palette)
            }
            SectionTitle(text: model.t("schedules.list"), palette: palette)
            if list.schedules.isEmpty {
                EmptyCard(title: model.t("schedules.none"), hint: model.t("schedules.none_hint"), palette: palette)
            }
            ForEach(list.schedules) { schedule in
                CardBox(palette: palette) {
                    Text(hiding: schedule.name)
                        .font(.headline)
                        .foregroundStyle(palette.textPrimary)
                    Hint(
                        text: Schedules.summary(strings, schedule, tasks: list.tasks) + " · " + Schedules.whenText(strings, schedule),
                        palette: palette
                    )
                    Text(hiding: model.t("schedules.col_next") + ": " + Schedules.next(strings, schedule))
                        .font(.footnote)
                        .foregroundStyle(palette.textPrimary)
                    Hint(text: model.t("schedules.col_result") + ": " + (schedule.lastResult ?? "—"), palette: palette)
                    if canManage {
                        Presses(presses: [
                            Press(title: model.t(schedule.enabled ? "schedules.turn_off" : "schedules.turn_on"), enabled: busy == nil) {
                                Task { await world.toggle(schedule, strings) }
                            },
                            Press(title: model.t("schedules.run_now"), enabled: busy == nil) {
                                Task { await world.runNow(schedule, strings) }
                            },
                            Press(title: model.t("schedules.delete"), danger: true, enabled: busy == nil) {
                                deleting = schedule
                            },
                        ], palette: palette)
                    }
                }
            }
        } else {
            ProgressView().frame(maxWidth: .infinity)
        }
    }
}

/// Name, the steps, how often and when; Create sends it.
private struct AddScheduleForm: View {
    let world: WorldPages
    let tasks: [String]
    let palette: Palette
    /// Upright phones: its own page, with the parts in the desktop's order.
    var compact = false
    var added: () -> Void = {}

    @Environment(AppModel.self) private var model
    @State private var name = ""
    @State private var steps: [Schedules.Step] = []
    @State private var kind = Schedules.KINDS[0]
    @State private var expr = ""
    @State private var keepGoing = false
    @State private var onlyIfRunning = false
    @State private var skipWhenEmpty = false

    var body: some View {
        let adding = world.busy == "add"
        let choices = Schedules.stepTasks(tasks, technical: model.strings.technical)
        let shown = steps.isEmpty ? [Schedules.Step(task: choices.first ?? "")] : steps
        let ready = !adding && world.busy == nil && !shown.contains { $0.task.isEmpty } && !expr.trimmingCharacters(in: .whitespaces).isEmpty
        VStack(alignment: .leading, spacing: 12) {
            if compact {
                phoneForm(shown, choices, adding: adding, ready: ready)
            } else {
                SectionTitle(text: model.t("schedules.add"), palette: palette)
                CardBox(palette: palette) {
                    TextField(model.t("schedules.name_placeholder"), text: $name)
                        .textFieldStyle(.roundedBorder)
                        .accessibilityLabel(model.t("schedules.name"))
                        .onChange(of: name) {
                            if name.count > Schedules.NAME_LENGTH { name = String(name.prefix(Schedules.NAME_LENGTH)) }
                        }
                    ForEach(shown.indices, id: \.self) { index in
                        stepFields(index, shown, choices)
                    }
                    Button(model.t("schedules.add_step")) { steps = shown + [Schedules.Step(task: choices.first ?? "")] }
                        .disabled(shown.count >= Schedules.MAX_STEPS)
                    if shown.count > 1 {
                        Toggle(model.t("schedules.keep_going"), isOn: $keepGoing)
                    }
                    Toggle(model.t("schedules.only_if_running"), isOn: $onlyIfRunning)
                    Toggle(model.t("schedules.skip_when_empty"), isOn: $skipWhenEmpty)
                    Picker(model.t("schedules.repeat"), selection: $kind) {
                        ForEach(Schedules.kinds(technical: model.strings.technical), id: \.self) { option in
                            Text(model.t(Schedules.kindKey(option))).tag(option)
                        }
                    }
                    .pickerStyle(.menu)
                    TextField(model.t("schedules.when_placeholder"), text: $expr)
                        .textFieldStyle(.roundedBorder)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .accessibilityLabel(model.t("schedules.when"))
                        .onChange(of: expr) {
                            if expr.count > Schedules.EXPR_LENGTH { expr = String(expr.prefix(Schedules.EXPR_LENGTH)) }
                        }
                    Hint(text: model.t("schedules.when_hint"), palette: palette)
                    Button(model.t(adding ? "action.saving" : "schedules.create")) { save(shown) }
                        .buttonStyle(.borderedProminent)
                        .tint(palette.accent)
                        .disabled(!ready)
                }
            }
        }
        .alert(
            model.t("schedules.confirm_title"),
            isPresented: Binding(get: { world.scheduleDanger != nil }, set: { _ in }),
            actions: {
                Button(model.t("action.save"), role: .destructive) {
                    let strings = model.strings
                    Task { if await world.answerDanger(true, strings) { emptied() } }
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) {
                    let strings = model.strings
                    Task { _ = await world.answerDanger(false, strings) }
                }
            },
            message: { Text(hiding: world.scheduleDanger ?? "") }
        )
    }

    private func emptied() {
        name = ""
        expr = ""
        steps = []
        added()
    }

    private func save(_ shown: [Schedules.Step]) {
        let strings = model.strings
        let sent = (name, shown, kind, expr, keepGoing, onlyIfRunning, skipWhenEmpty)
        let body: (Bool) -> ScheduleBody = { confirm in
            Schedules.newBody(
                strings, name: sent.0, steps: sent.1, kind: sent.2, expr: sent.3, tasks: tasks,
                keepGoing: sent.4, onlyIfRunning: sent.5, skipWhenEmpty: sent.6, confirm: confirm
            )
        }
        Task {
            if await world.addSchedule(body, strings) { emptied() }
        }
    }

    /// Name, how often as rows, when (with a clock), the steps, the
    /// switches, then a big Save.
    @ViewBuilder
    private func phoneForm(_ shown: [Schedules.Step], _ choices: [String], adding: Bool, ready: Bool) -> some View {
        TextField(model.t("schedules.name_placeholder"), text: $name)
            .textFieldStyle(.roundedBorder)
            .accessibilityLabel(model.t("schedules.name"))
            .onChange(of: name) {
                if name.count > Schedules.NAME_LENGTH { name = String(name.prefix(Schedules.NAME_LENGTH)) }
            }
        SectionHeading(text: model.t("schedules.repeat"), palette: palette)
        CardBox(palette: palette) {
            ForEach(Schedules.kinds(technical: model.strings.technical), id: \.self) { option in
                Button { kind = option } label: {
                    HStack {
                        Text(model.t(Schedules.kindKey(option))).foregroundStyle(palette.textPrimary)
                        Spacer()
                        if kind == option {
                            Image(systemName: CbIcon.ok).foregroundStyle(palette.accentInk)
                        }
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(kind == option ? .isSelected : [])
            }
        }
        HStack(spacing: 8) {
            Image(systemName: CbIcon.clock)
                .foregroundStyle(palette.textSecondary)
                .accessibilityHidden(true)
            TextField(model.t("schedules.when_placeholder"), text: $expr)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .accessibilityLabel(model.t("schedules.when"))
                .onChange(of: expr) {
                    if expr.count > Schedules.EXPR_LENGTH { expr = String(expr.prefix(Schedules.EXPR_LENGTH)) }
                }
        }
        .padding(.horizontal, 8)
        .frame(minHeight: 44)
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(palette.borderStrong, lineWidth: 1))
        SectionHeading(text: model.t("schedules.task"), palette: palette)
        CardBox(palette: palette) {
            ForEach(shown.indices, id: \.self) { index in
                stepFields(index, shown, choices)
            }
            Button { steps = shown + [Schedules.Step(task: choices.first ?? "")] } label: {
                Label(model.t("schedules.add_step"), systemImage: CbIcon.plus)
            }
            .disabled(shown.count >= Schedules.MAX_STEPS)
        }
        CardBox(palette: palette) {
            if shown.count > 1 {
                Toggle(model.t("schedules.keep_going"), isOn: $keepGoing).tint(palette.accent)
            }
            Toggle(model.t("schedules.only_if_running"), isOn: $onlyIfRunning).tint(palette.accent)
            Toggle(model.t("schedules.skip_when_empty"), isOn: $skipWhenEmpty).tint(palette.accent)
        }
        .foregroundStyle(palette.textPrimary)
        Button(model.t(adding ? "action.saving" : "action.save")) { save(shown) }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            .disabled(!ready)
    }

    /// One step: what it does, its words, and Remove when there are more.
    @ViewBuilder
    private func stepFields(_ index: Int, _ shown: [Schedules.Step], _ choices: [String]) -> some View {
        let step = shown[index]
        let edit = { (change: (inout Schedules.Step) -> Void) in
            var next = shown
            change(&next[index])
            steps = next
        }
        Picker(
            model.t("schedules.task"),
            selection: Binding(get: { step.task }, set: { value in edit { $0.task = value } })
        ) {
            ForEach(choices, id: \.self) { option in
                Text(Schedules.taskName(model.strings, option, tasks: tasks)).tag(option)
            }
        }
        .pickerStyle(.menu)
        if let key = Schedules.wordsKey(step.task) {
            TextField(model.t(key), text: Binding(get: { step.words }, set: { value in edit { $0.words = value } }))
                .textFieldStyle(.roundedBorder)
                .accessibilityLabel(model.t(key))
        }
        if step.task == "backup" {
            TextField(model.t("schedules.after"), text: Binding(get: { step.after }, set: { value in edit { $0.after = value } }))
                .textFieldStyle(.roundedBorder)
                .accessibilityLabel(model.t("schedules.after"))
        }
        if shown.count > 1 {
            Button(model.t("schedules.remove_step"), role: .destructive) {
                var next = shown
                next.remove(at: index)
                steps = next
            }
        }
    }
}

/// Add schedule on its own page (upright phones); goes back once saved.
struct AddScheduleView: View {
    let serverId: String

    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss

    private var world: WorldPages { model.pages(serverId).world }

    var body: some View {
        let world = self.world
        ServerFrame(serverId: serverId, title: "") { palette in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    PageTitle(title: model.t("schedules.add"), palette: palette)
                    SaidRow(said: world.said, palette: palette)
                    if let list = world.schedules.value {
                        AddScheduleForm(world: world, tasks: list.tasks, palette: palette, compact: true) { dismiss() }
                    } else if let problem = world.schedules.problem {
                        ProblemCard(problem: problem, palette: palette) { await world.loadSchedules() }
                    } else {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                }
                .padding(16)
            }
        }
        .task(id: serverId) {
            if world.schedules.value == nil { await world.loadSchedules() }
        }
    }
}
