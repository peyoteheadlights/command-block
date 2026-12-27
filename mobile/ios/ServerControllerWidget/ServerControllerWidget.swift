import Core
import SwiftUI
import WidgetKit

/// The home-screen widget: each server's state and players, from the last
/// reading the app or this widget saved. A reading that isn't fresh reads
/// Unknown, with when the PC was last checked.
@main
struct ServerControllerWidgets: WidgetBundle {
    var body: some Widget {
        ServersWidget()
    }
}

struct ServersWidget: Widget {
    let kind = "ServersWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: ServersProvider()) { entry in
            ServersWidgetView(entry: entry)
        }
        .configurationDisplayName(Text(verbatim: WidgetWords.t("mobile.widget.name")))
        .description(Text(verbatim: WidgetWords.t("mobile.widget.description")))
        .supportedFamilies([.systemSmall, .systemMedium])
    }
}

/// The widget's words, in the wording chosen in the app.
enum WidgetWords {
    static let strings = Strings(Bundled.english)

    static func t(_ key: String, _ values: [String: CustomStringConvertible] = [:]) -> String {
        strings.technical = SharedStore().technical
        return strings.t(key, values)
    }
}

struct ServersEntry: TimelineEntry {
    let date: Date
    let paired: Bool
    let snapshot: WidgetSnapshot?
}

struct ServersProvider: TimelineProvider {
    func placeholder(in context: Context) -> ServersEntry {
        ServersEntry(date: Date(), paired: true, snapshot: nil)
    }

    func getSnapshot(in context: Context, completion: @escaping (ServersEntry) -> Void) {
        completion(ServersProvider.entry(at: Date()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<ServersEntry>) -> Void) {
        Task {
            await WidgetRefresh.refresh()
            let now = Date()
            // Entries along the next hour and a quarter, so "Checked …" stays
            // true and an old reading turns Unknown even if no refresh comes.
            var entries: [ServersEntry] = []
            for minutes in stride(from: 0, through: 75, by: 15) {
                entries.append(ServersProvider.entry(at: now.addingTimeInterval(Double(minutes) * 60)))
            }
            completion(Timeline(entries: entries, policy: .after(now.addingTimeInterval(30 * 60))))
        }
    }

    static func entry(at date: Date) -> ServersEntry {
        let store = SharedStore()
        // Signed out (here or on the PC): nothing from before is shown.
        let signedIn = store.pairing != nil && TokenStore.read() != nil
        return ServersEntry(date: date, paired: signedIn, snapshot: store.widgetSnapshot)
    }
}

/// Reads the PC with the app's own sign-in (shared through the Keychain
/// group) and saves what it saw. Only GET /api/servers: the widget never
/// starts or stops anything.
enum WidgetRefresh {
    static func refresh() async {
        let store = SharedStore()
        guard let pairing = store.pairing, TokenStore.read() != nil else { return }
        let client = AgentClient(
            pairing: pairing,
            token: { TokenStore.read() },
            onSignedOut: { TokenStore.delete() }
        )
        let now = Date().timeIntervalSince1970
        do {
            let list = try await client.servers()
            store.widgetSnapshot = WidgetSnapshot.read(list, now: now)
        } catch let problem as AgentError {
            store.widgetSnapshot = WidgetSnapshot.failed(store.widgetSnapshot, problem: problem, now: now)
        } catch {}
    }
}

struct ServersWidgetView: View {
    let entry: ServersEntry

    @Environment(\.widgetFamily) private var family
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        _ = Bundled.fonts  // Archivo, for the names
        return content
            .containerBackground(palette.sheet, for: .widget)
            .widgetURL(DeepLink.home)
    }

    private var theme: String { colorScheme == .dark ? "dark" : "light" }

    private var palette: Palette { Palette.base(Bundled.themes, theme) }

    @ViewBuilder
    private var content: some View {
        let now = entry.date.timeIntervalSince1970
        let servers = entry.snapshot?.shown(now).servers ?? []
        VStack(alignment: .leading, spacing: 8) {
            if !entry.paired {
                title(WidgetWords.t("mobile.widget.name"), checked: nil)
                Text(WidgetWords.t("mobile.widget.not_paired"))
                    .font(.footnote)
                    .foregroundStyle(palette.textSecondary)
            } else if let snapshot = entry.snapshot, !snapshot.reached {
                title(WidgetWords.t("mobile.widget.name"), checked: nil)
                Text(WidgetWords.t("mobile.widget.unreachable"))
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(palette.danger)
                checked(now)
            } else if family == .systemSmall, let server = servers.first {
                title(server.name, checked: nil)
                small(server)
                Spacer(minLength: 0)
                checked(now)
            } else {
                title(WidgetWords.t("mobile.widget.name"), checked: now)
                if servers.isEmpty {
                    Text(WidgetWords.t("value.unknown"))
                        .font(.footnote)
                        .foregroundStyle(palette.textSecondary)
                }
                ForEach(servers.prefix(family == .systemSmall ? 3 : 4)) { server in
                    row(server)
                }
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    /// The logo and a name, with when the PC was checked at the end.
    private func title(_ text: String, checked now: Double?) -> some View {
        HStack(spacing: 6) {
            Image("Logo")
                .resizable()
                .frame(width: 20, height: 20)
                .accessibilityHidden(true)
            Text(text)
                .font(.custom("Archivo-Bold", size: 14, relativeTo: .subheadline))
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)
            Spacer(minLength: 4)
            if let now {
                checked(now)
            }
        }
    }

    private func checked(_ now: Double) -> some View {
        Text(WidgetWords.t("mobile.widget.checked", ["when": Display.ago(WidgetWords.strings, entry.snapshot?.checkedAt, now: now)]))
            .font(.caption2.weight(.medium))
            .foregroundStyle(palette.textSecondary)
            .lineLimit(1)
    }

    /// The small square: one server's state and how many are playing.
    private func small(_ server: WidgetServer) -> some View {
        let look = Palette.server(server.color, Bundled.themes, theme)
        return VStack(alignment: .leading, spacing: 2) {
            StatusMark(label: server.label, strings: WidgetWords.strings, palette: look)
            if server.state == "ONLINE" {
                Text(Display.players(WidgetWords.strings, server.playersOnline, server.maxPlayers))
                    .font(.system(size: 26, weight: .bold).monospacedDigit())
                    .foregroundStyle(palette.textPrimary)
                    .minimumScaleFactor(0.6)
                    .lineLimit(1)
            }
        }
        .accessibilityElement(children: .combine)
    }

    /// One server on its own tab colour, with its edge, name and state.
    @ViewBuilder
    private func row(_ server: WidgetServer) -> some View {
        let look = Palette.server(server.color, Bundled.themes, theme)
        let words = Display.state(server.label)
        let line = HStack(spacing: 8) {
            RoundedRectangle(cornerRadius: 2)
                .fill(look.accentEdge)
                .frame(width: 4, height: 18)
                .accessibilityHidden(true)
            Text(server.name)
                .font(.custom("Archivo-SemiBold", size: 13, relativeTo: .caption))
                .lineLimit(1)
            Spacer(minLength: 4)
            Circle()
                .fill(words.tone == .neutral ? look.neutral : look.tone(words.tone))
                .frame(width: 7, height: 7)
                .accessibilityHidden(true)
            Group {
                if server.state == "ONLINE", family != .systemSmall {
                    Text(WidgetWords.t(words.key) + " · " + Display.players(WidgetWords.strings, server.playersOnline, server.maxPlayers))
                } else {
                    Text(WidgetWords.t(words.key))
                }
            }
            .font(.caption2.weight(.medium))
            .lineLimit(1)
        }
        .foregroundStyle(look.tabText)
        .padding(.vertical, 5)
        .padding(.leading, 6)
        .padding(.trailing, 8)
        .background(look.tabFill, in: RoundedRectangle(cornerRadius: 10))
        .accessibilityElement(children: .combine)
        if family == .systemSmall {
            line
        } else if let url = DeepLink.server(server.id) {
            Link(destination: url) {
                line
            }
        } else {
            line
        }
    }
}
