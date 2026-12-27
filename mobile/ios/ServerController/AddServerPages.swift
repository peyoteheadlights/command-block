import Core
import Foundation
import Observation

/// The "+" on All servers (mirrors AddServerPages.kt): a new server, one
/// from a modpack, one already on the PC, or servers brought back from a
/// backup folder. Kept for the whole app, so a
/// server being set up still shows its progress when the screen is opened
/// again. `opened` is the server to open once it exists.
@MainActor
@Observable
final class AddServerPages {
    @ObservationIgnored private let client: () -> AgentClient?
    @ObservationIgnored private let noted: (AgentError) -> Void
    @ObservationIgnored private let listChanged: () async -> Void

    init(client: @escaping () -> AgentClient?, noted: @escaping (AgentError) -> Void, listChanged: @escaping () async -> Void) {
        self.client = client
        self.noted = noted
        self.listChanged = listChanged
    }

    private(set) var way: String?
    private(set) var options = PageRead<NewServerOptions>()
    private(set) var edition = "java"
    private(set) var type: ServerTypeInfo?
    private(set) var versions = PageRead<TypeVersions>()
    var snapshots = false
    private(set) var version: OfferedVersion?
    var loader: String?
    var name = ""
    var color: String?
    var memoryMb: Int?
    /// The folder picked on the PC; the server's own folder goes inside it.
    var parent: String?
    /// Technical mode's typed folder, used as it is.
    var typedFolder: String?
    var ruled = false
    /// "Who's this server for?", from this PC's first-run answer; and friends' names.
    var playedBy = ""
    var players = ""
    var jar = ""
    private(set) var pack: ModpackInspected?
    var packQuery = ""
    /// Modpacks found by name; picking one reads it like a picked file.
    private(set) var packsFound: ModSearch?
    private(set) var task: Job?
    /// The set-up steps seen so far while a new server is made; the last is the one running now.
    private(set) var stepsSeen: [String] = []
    private(set) var busy: String?
    var said: Said?
    /// Shown after adding a server already on the PC: its name and the agent's warnings.
    private(set) var addedLines: [String] = []
    private(set) var opened: String?
    /// A server already on the PC that came with warnings: it opens when the person is ready.
    private(set) var added: ServerAdded?
    /// Bringing servers back: the backup folder on the PC, what it holds, which are ticked and their typed versions.
    var backFolder = ""
    private(set) var backFound: [BackedUpServer]?
    var backTicked: [String: Bool] = [:]
    var backVersions: [String: String] = [:]

    /// The folder that will be sent: the typed one, or a new one inside the picked one.
    var folder: String {
        if let typedFolder { return typedFolder }
        guard let parent else { return "" }
        return way == AddServer.HAVE || way == AddServer.BACK ? parent : AddServer.folderFor(parent, name)
    }

    var choices: [OfferedVersion] {
        guard let read = versions.value else { return [] }
        return VersionChange.choices(read, snapshots: snapshots)
    }

    func begin(_ chosen: String) async {
        way = chosen
        said = nil
        addedLines = []
        added = nil
        if options.value == nil { await loadOptions() }
    }

    /// Back to the ways; a pack read but not used is thrown away.
    func startOver() async {
        await dropPack()
        way = nil
        type = nil
        version = nil
        loader = nil
        versions = PageRead()
        name = ""
        parent = nil
        typedFolder = nil
        ruled = false
        jar = ""
        packQuery = ""
        packsFound = nil
        backFolder = ""
        backFound = nil
        backTicked = [:]
        backVersions = [:]
        said = nil
        addedLines = []
        added = nil
        stepsSeen = []
    }

    /// Leaving the screen: a pack read but not used is thrown away, unless it is being made into a server now.
    func leave() async {
        if busy != "create" { await dropPack() }
    }

    /// Opens the server added with warnings, once they've been read.
    func openAdded() {
        opened = added?.server.id
    }

    func loadOptions() async {
        guard let client = client() else { return }
        options.loading = true
        do {
            let read = try await client.newServerOptions()
            color = color ?? read.color
            memoryMb = memoryMb ?? read.memoryMb
            playedBy = read.playedBy
            options = PageRead(value: read)
        } catch let problem as AgentError {
            noted(problem)
            options = PageRead(problem: problem)
        } catch {
            options.loading = false
        }
        await resume()
    }

    /// A new server still being set up after the app was closed shows its progress again.
    func resume() async {
        guard let client = client() else { return }
        do {
            // None running: a missed "done" must not keep Create locked.
            task = AddServer.creating(try await client.runningJobs().jobs)
        } catch let problem as AgentError {
            noted(problem)
        } catch {}
    }

    func pickEdition(_ chosen: String) async {
        edition = chosen
        ruled = false
        if chosen == "bedrock", let read = options.value, let bedrock = AddServer.bedrockType(read) {
            await pickType(bedrock)
        } else {
            type = nil
            version = nil
            versions = PageRead()
        }
    }

    func pickType(_ chosen: ServerTypeInfo) async {
        type = chosen
        guard way != AddServer.HAVE, let client = client() else { return }
        version = nil
        loader = nil
        versions = PageRead(loading: true)
        do {
            let read = try await client.typeVersions(typeId: chosen.id)
            // Another kind was tapped meanwhile: its own answer is the one shown.
            guard type?.id == chosen.id else { return }
            version = AddServer.firstVersion(read)
            loader = version?.loaders.first
            versions = PageRead(value: read)
        } catch let problem as AgentError {
            noted(problem)
            if type?.id == chosen.id { versions = PageRead(problem: problem) }
        } catch {
            if type?.id == chosen.id { versions.loading = false }
        }
    }

    func pickVersion(_ minecraft: String) {
        version = versions.value?.versions.first { $0.minecraft == minecraft }
        loader = version?.loaders.first
    }

    func nudgeMemory(_ stepMb: Int) {
        guard let now = memoryMb else { return }
        memoryMb = AddServer.nudged(now, stepMb, totalMb: options.value?.totalMb)
    }

    func create(_ strings: Strings) async {
        guard let client = client(), let kind = type, let chosen = version, busy == nil else { return }
        busy = "create"
        said = nil
        stepsSeen = []
        var lost = false
        defer {
            busy = nil
            if !lost { task = nil }
        }
        let request = NewServerRequest(
            name: name.trimmingCharacters(in: .whitespaces), directory: folder, type: kind.id, minecraft: chosen.minecraft,
            loader: kind.picksLoader ? loader : nil, memoryMb: AddServer.memoryShown(kind) ? memoryMb : nil,
            color: color, eulaAccepted: ruled,
            playedBy: playedBy, players: AddServer.players(playedBy, players)
        )
        do {
            let made = try await client.createServer(request)
            await done(strings, made.serverId, made.name)
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
            // Lost track of it: the PC may still be making it, so read what it's doing.
            if problem == .stillWorking {
                lost = true
                await resume()
            }
        } catch {}
    }

    func add(_ strings: Strings) async {
        guard let client = client(), let kind = type, busy == nil else { return }
        busy = "add"
        said = nil
        defer { busy = nil }
        do {
            let result = try await client.addServer(
                name: name.trimmingCharacters(in: .whitespaces), directory: folder, type: kind.id,
                jar: jar.trimmingCharacters(in: .whitespaces)
            )
            addedLines = AddServer.addedLines(strings, result)
            await listChanged()
            // Warnings stay on screen so they can be fixed before starting.
            if result.warnings.isEmpty { opened = result.server.id } else { added = result }
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
        } catch {}
    }

    /// Reads which servers have copies in `backFolder`; the folder is only read.
    func readBackups(_ strings: Strings) async {
        guard let client = client(), busy == nil, !backFolder.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        busy = "back_read"
        said = nil
        backFound = nil
        defer { busy = nil }
        do {
            let found = try await client.readBackupFolder(backFolder).servers
            backTicked = Dictionary(uniqueKeysWithValues: found.map { ($0.id, BringBack.ticked($0)) })
            backVersions = [:]
            backFound = found
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
        } catch {}
    }

    /// Starts one task per ticked server, each in a new folder named after it inside the picked one; one failing doesn't stop the rest.
    func bringBack(_ strings: Strings) async {
        guard let client = client() else { return }
        let chosen = (backFound ?? []).filter { $0.problem == nil && backTicked[$0.id] == true }
        let place = typedFolder ?? parent ?? ""
        if let blocked = BringBack.blocked(strings, picked: chosen.count, parent: place, ruled: ruled) {
            said = Said(text: blocked, good: false)
            return
        }
        guard busy == nil else { return }
        busy = "back"
        said = nil
        defer { busy = nil }
        let source = backFolder
        var lines: [String] = []
        var good = true
        for server in chosen {
            guard let folder = BringBack.folderFor(place, server.name) else {
                lines.append(strings.t("back.no_folder", ["name": server.name]))
                good = false
                continue
            }
            let version = BringBack.needsVersion(server) ? backVersions[server.id] : nil
            do {
                _ = try await client.bringBack(folder: source, server: server, directory: folder, minecraft: version, eulaAccepted: true)
                lines.append(strings.t("bring.started", ["name": server.name]))
            } catch let problem as AgentError {
                noted(problem)
                lines.append(server.name + ": " + problem.message(strings))
                good = false
            } catch {
                good = false
            }
        }
        said = Said(text: lines.joined(separator: "\n"), good: good)
    }

    func inspect(_ file: PickedFile, _ strings: Strings) async {
        guard let client = client(), busy == nil else { return }
        busy = "inspect"
        said = nil
        defer { busy = nil }
        await dropPack()
        do {
            let read = try await client.inspectModpack(serverId: nil, file: file)
            pack = read
            if name.trimmingCharacters(in: .whitespaces).isEmpty { name = read.pack.name }
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
        } catch {}
    }

    func findPacks(_ strings: Strings) async {
        let query = packQuery.trimmingCharacters(in: .whitespaces)
        guard let client = client(), busy == nil, !query.isEmpty else { return }
        busy = "find"
        said = nil
        defer { busy = nil }
        do {
            packsFound = try await client.searchModpacks(query: query)
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
        } catch {}
    }

    func readFound(_ hit: ModrinthHit, _ strings: Strings) async {
        guard let client = client(), busy == nil else { return }
        busy = "inspect"
        said = nil
        defer { busy = nil }
        await dropPack()
        do {
            let read = try await client.fetchModpack(hit, serverId: nil)
            pack = read
            packsFound = nil
            if name.trimmingCharacters(in: .whitespaces).isEmpty { name = read.pack.name }
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
        } catch {}
    }

    func createFromPack(_ strings: Strings) async {
        guard let client = client(), let read = pack, busy == nil else { return }
        busy = "create"
        said = nil
        stepsSeen = []
        var lost = false
        defer {
            busy = nil
            if !lost { task = nil }
        }
        do {
            let made = try await client.modpackServer(
                token: read.token, name: name.trimmingCharacters(in: .whitespaces), directory: folder,
                memoryMb: memoryMb, color: color, eulaAccepted: ruled, ownJars: !read.pack.ownJars.isEmpty
            )
            pack = nil
            await done(strings, made.serverId, made.name)
        } catch let problem as AgentError {
            noted(problem)
            said = Said(text: problem.message(strings), good: false)
            // Lost track of it: the PC may still be making it, so read what it's doing.
            if problem == .stillWorking {
                lost = true
                await resume()
            }
        } catch {}
    }

    /// Throws an uploaded pack away on the agent.
    func dropPack() async {
        guard let token = pack?.token else { return }
        pack = nil
        guard let client = client() else { return }
        do {
            try await client.forgetModpack(token: token)
        } catch let problem as AgentError {
            noted(problem)
        } catch {}
    }

    func onTask(_ job: Job) {
        if job.kind == "bring_in" && job.state == "succeeded" { Task { await listChanged() } }
        guard job.kind == "server_create" else { return }
        task = job.state == "running" ? job : nil
        if busy == "create", job.state == "running", let step = job.step, step != stepsSeen.last { stepsSeen.append(step) }
        if job.state == "succeeded" { Task { await listChanged() } }
    }

    func openedShown() async {
        opened = nil
        await startOver()
    }

    private func done(_ strings: Strings, _ serverId: String, _ made: String) async {
        said = Said(text: strings.t("new.created", ["name": made]), good: true)
        await listChanged()
        opened = serverId
    }
}
