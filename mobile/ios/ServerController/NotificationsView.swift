import Core
import SwiftUI

/// Every alert from the servers this account may see, newest first. Tapping
/// one about a server opens that server.
struct NotificationsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        let palette = model.basePalette(colorScheme)
        NavigationStack {
            List {
                if compact {
                    Section {
                        PageTitle(title: model.t("mobile.tab.notifications"), palette: palette)
                        if model.alertState.unread > 0 {
                            Button(model.t("mobile.alerts.mark_read")) {
                                model.markAllRead()
                            }
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(palette.accentInk)
                            .buttonStyle(.plain)
                            .frame(minHeight: 44)
                        }
                    }
                    .listRowBackground(Color.clear)
                    .listRowSeparator(.hidden)
                }
                if model.alertState.alerts.isEmpty {
                    Section {
                        Text(model.t("mobile.alerts.empty"))
                            .padding(.vertical, 8)
                    }
                } else {
                    TimelineView(.periodic(from: .now, by: 60)) { context in
                        ForEach(model.alertState.newestFirst) { alert in
                            VStack(alignment: .leading, spacing: 8) {
                                Button {
                                    if let id = alert.serverId {
                                        model.openServer(id, page: alert.page)
                                    }
                                } label: {
                                    if compact {
                                        PhoneAlertRow(alert: alert, unread: alert.id > model.alertState.readUpTo, palette: palette)
                                    } else {
                                        AlertRowView(alert: alert, unread: alert.id > model.alertState.readUpTo)
                                    }
                                }
                                .buttonStyle(.plain)
                                StartRequestButtons(alert: alert, now: context.date.timeIntervalSince1970)
                            }
                        }
                    }
                }
            }
            .scrollContentBackground(compact ? .hidden : .automatic)
            .background(compact ? palette.sheet : .clear)
            .refreshable {
                await model.syncAlerts()
            }
            .navigationTitle(model.t(compact ? "mobile.tab.notifications" : "mobile.alerts.title"))
            .navigationBarTitleDisplayMode(compact ? .inline : .automatic)
            .toolbar {
                if compact {
                    // The big page title says it.
                    ToolbarItem(placement: .principal) { Color.clear }
                } else {
                    ToolbarItem(placement: .primaryAction) {
                        Button(model.t("mobile.alerts.mark_read")) {
                            model.markAllRead()
                        }
                        .disabled(model.alertState.unread == 0)
                    }
                }
            }
            .task {
                await model.syncAlerts()
            }
        }
    }
}

/// An alert on an upright phone: a picture for its kind in its colour, the
/// desktop's sentence for it (bold while new), and which server and when.
private struct PhoneAlertRow: View {
    let alert: AppAlert
    let unread: Bool
    let palette: Palette

    @Environment(AppModel.self) private var model

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: picture.icon)
                .foregroundStyle(picture.color)
                .frame(width: 24)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(Display.alertSentence(model.strings, feed: Bundled.feed, alert))
                    .fontWeight(unread ? .semibold : .regular)
                    .foregroundStyle(palette.textPrimary)
                TimelineView(.periodic(from: .now, by: 60)) { context in
                    Text((alert.serverId == nil ? model.t("mobile.alerts.pc") : model.serverName(alert.serverId))
                        + " · " + Display.ago(model.strings, alert.ts, now: context.date.timeIntervalSince1970))
                }
                .font(.footnote)
                .foregroundStyle(palette.textSecondary)
            }
            Spacer(minLength: 0)
            if unread {
                Circle()
                    .fill(palette.accent)
                    .frame(width: 8, height: 8)
                    .accessibilityHidden(true)
            }
        }
        .frame(minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint(unread ? model.t("mobile.alerts.new") : "")
    }

    private var picture: (icon: String, color: Color) {
        let tone = palette.tone(Display.eventTone(alert.level))
        switch Display.alertKind(alert.event, level: alert.level) {
        case .crash: return (CbIcon.fire, palette.danger)
        case .players: return (CbIcon.players, palette.accentInk)
        case .backup: return (CbIcon.backup, tone)
        case .mods: return (CbIcon.mods, tone)
        case .lock: return (CbIcon.shield, palette.danger)
        case .warn: return (CbIcon.warn, tone)
        case .news: return (CbIcon.bell, palette.accentInk)
        }
    }
}

/// Start / Say no under a start request from Discord, while it can still
/// be open, for someone who may start that server; then what it did.
private struct StartRequestButtons: View {
    let alert: AppAlert
    let now: Double

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let palette = model.basePalette(colorScheme)
        if let said = model.startAnswers[alert.id] {
            SaidRow(said: said, palette: palette)
        } else if model.answersStartRequest(alert, now: now) {
            let waiting = model.answering != nil
            Presses(presses: [
                Press(title: model.t("desktop.start_request.start"), enabled: !waiting) { answer(true) },
                Press(title: model.t("desktop.start_request.no"), enabled: !waiting) { answer(false) },
            ], palette: palette)
        }
    }

    private func answer(_ start: Bool) {
        let model = self.model
        let alert = self.alert
        Task { await model.answerStartRequest(alert, start: start) }
    }
}

struct AlertRowView: View {
    let alert: AppAlert
    let unread: Bool

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Circle()
                .fill(unread ? model.basePalette(colorScheme).accentInk : Color.clear)
                .frame(width: 10, height: 10)
                .padding(.top, 6)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(alert.title)
                    .font(.headline)
                if !alert.body.isEmpty {
                    Text(alert.body)
                        .font(.subheadline)
                } else if let words = model.feedWords(alert.event) {
                    Text(words)
                        .font(.subheadline)
                }
                HStack(spacing: 6) {
                    ColorBadge(hex: serverColor, size: 10)
                    Text(model.serverName(alert.serverId))
                    Text(hiding: "·")
                        .accessibilityHidden(true)
                    TimelineView(.periodic(from: .now, by: 60)) { context in
                        Text(Display.ago(model.strings, alert.ts, now: context.date.timeIntervalSince1970))
                    }
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            if alert.serverId != nil {
                Image(systemName: "chevron.right")
                    .font(.footnote)
                    .foregroundStyle(.tertiary)
                    .accessibilityHidden(true)
            }
        }
        .frame(minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint(unread ? model.t("mobile.alerts.new") : "")
    }

    private var serverColor: String? {
        guard let id = alert.serverId else { return nil }
        return model.servers.first(where: { $0.id == id })?.color
    }
}
