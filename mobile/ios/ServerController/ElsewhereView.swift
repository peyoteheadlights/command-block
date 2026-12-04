import Core
import SwiftUI

/// One of the owner's other PCs on All servers: its servers, or why they aren't there.
struct PcServers: Identifiable {
    var pc: YourPc
    var rows: [ServerRow]? = nil
    var problem: AgentError? = nil
    var id: String { pc.id }
}

/// The owner's other PCs (Your PCs) on All servers, like the desktop app:
/// the paired agent lists them, then each one is asked for its servers with
/// this same sign-in, pinned to the fingerprint the paired agent gave.
/// Mirrors Elsewhere.kt.
@MainActor
@Observable
final class ElsewherePages {
    static let every: TimeInterval = 30

    @ObservationIgnored private let client: () -> AgentClient?
    @ObservationIgnored private let clientFor: (Pairing) -> AgentClient
    @ObservationIgnored private var askedAt: Date = .distantPast

    init(client: @escaping () -> AgentClient?, clientFor: @escaping (Pairing) -> AgentClient) {
        self.client = client
        self.clientFor = clientFor
    }

    private(set) var pcs = YourPcs()
    private(set) var others: [PcServers] = []
    private(set) var said: AgentError? = nil

    /// Asks again only every `every` seconds unless `now` is set.
    func load(now: Bool = false) async {
        guard let client = client() else { return }
        if !now && Date().timeIntervalSince(askedAt) < Self.every { return }
        askedAt = Date()
        // A PC list that can't be read (an older agent, a moderator) shows no other PCs.
        guard let list = try? await client.yourPcs() else { return }
        pcs = list
        let reachable = OtherPcs.reachable(list)
        others = reachable.map { pc in others.first(where: { $0.pc.id == pc.id }).map { PcServers(pc: pc, rows: $0.rows, problem: $0.problem) } ?? PcServers(pc: pc) }
        await withTaskGroup(of: Void.self) { group in
            for pc in reachable {
                group.addTask { @MainActor in
                    var found = PcServers(pc: pc)
                    do {
                        found.rows = try await self.clientFor(OtherPcs.pairing(pc)).servers().servers
                    } catch {
                        found.problem = error as? AgentError ?? .unreachable
                    }
                    self.others = self.others.map { $0.pc.id == pc.id ? found : $0 }
                }
            }
        }
    }

    func act(_ pc: YourPc, _ row: ServerRow, _ action: String) async {
        said = nil
        do {
            _ = try await clientFor(OtherPcs.pairing(pc)).serverAction(serverId: row.id, action: action)
        } catch let problem as AgentError {
            said = problem
        } catch {}
        await load(now: true)
    }

    func hereName(_ strings: Strings) -> String { OtherPcs.hereName(strings, pcs) }
}

/// Each other PC's servers under its name; only Start, Stop or Force stop from here.
struct ElsewhereSection: View {
    let search: String
    @Environment(AppModel.self) private var model

    var body: some View {
        let pages = model.elsewhere
        if let said = pages.said {
            Section { Text(said.message(model.strings)).foregroundStyle(.red) }
        }
        ForEach(pages.others) { other in
            Section(other.pc.name) {
                if let problem = other.problem {
                    Text(problem.message(model.strings)).foregroundStyle(.red)
                } else if let rows = other.rows {
                    if rows.isEmpty {
                        Text(model.t("servers.none")).foregroundStyle(.secondary)
                    }
                    ForEach(rows.filter { ServerListing.matches($0, search) && (model.technical || !$0.test) }) { row in
                        let (action, can) = OtherPcs.mainAction(row)
                        HStack {
                            ServerRowView(row: row, fresh: true)
                            Spacer()
                            Button(model.t("action.\(action)"), role: action == "force_stop" ? .destructive : nil) {
                                Task { await pages.act(other.pc, row, action) }
                            }
                            .buttonStyle(.bordered)
                            .disabled(!can)
                        }
                    }
                } else {
                    Text(model.t("desktop.pcs.loading")).foregroundStyle(.secondary)
                }
            }
        }
    }
}
