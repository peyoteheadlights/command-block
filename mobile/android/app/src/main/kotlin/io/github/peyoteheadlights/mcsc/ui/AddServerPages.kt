package io.github.peyoteheadlights.mcsc.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.peyoteheadlights.mcsc.core.AddServer
import io.github.peyoteheadlights.mcsc.core.AgentClient
import io.github.peyoteheadlights.mcsc.core.AgentException
import io.github.peyoteheadlights.mcsc.core.BackedUpServer
import io.github.peyoteheadlights.mcsc.core.BringBack
import io.github.peyoteheadlights.mcsc.core.Job
import io.github.peyoteheadlights.mcsc.core.ModSearch
import io.github.peyoteheadlights.mcsc.core.ModpackInspected
import io.github.peyoteheadlights.mcsc.core.ModrinthHit
import io.github.peyoteheadlights.mcsc.core.NewServerOptions
import io.github.peyoteheadlights.mcsc.core.NewServerRequest
import io.github.peyoteheadlights.mcsc.core.OfferedVersion
import io.github.peyoteheadlights.mcsc.core.PickedFile
import io.github.peyoteheadlights.mcsc.core.ServerAdded
import io.github.peyoteheadlights.mcsc.core.ServerTypeInfo
import io.github.peyoteheadlights.mcsc.core.Strings
import io.github.peyoteheadlights.mcsc.core.TypeVersions
import io.github.peyoteheadlights.mcsc.core.VersionChange
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/**
 * The "+" on All servers: a new server, one from a modpack, one already
 * on the PC, or servers brought back from a backup folder. Kept for the whole app, so a server being set up still shows
 * its progress when the screen is opened again. [opened] is the server to
 * open once it exists; the screen opens it and calls [openedShown].
 */
class AddServerPages(
    private val scope: CoroutineScope,
    private val client: () -> AgentClient?,
    private val noted: (AgentException) -> Unit,
    private val onListChanged: () -> Unit,
) {
    var way: String? by mutableStateOf(null)
        private set
    var options: Read<NewServerOptions> by mutableStateOf(Read())
        private set
    var edition: String by mutableStateOf("java")
        private set
    var type: ServerTypeInfo? by mutableStateOf(null)
        private set
    var versions: Read<TypeVersions> by mutableStateOf(Read())
        private set
    var snapshots: Boolean by mutableStateOf(false)
        private set
    var version: OfferedVersion? by mutableStateOf(null)
        private set
    var loader: String? by mutableStateOf(null)
        private set
    var name: String by mutableStateOf("")
    var color: String? by mutableStateOf(null)
    var memoryMb: Int? by mutableStateOf(null)
    /** The folder picked on the PC; the server's own folder goes inside it. */
    var parent: String? by mutableStateOf(null)
    /** Technical mode's typed folder, used as it is. */
    var typedFolder: String? by mutableStateOf(null)
    var ruled: Boolean by mutableStateOf(false)
    /** "Who's this server for?", from this PC's first-run answer; and friends' names. */
    var playedBy: String by mutableStateOf("")
    var players: String by mutableStateOf("")
    var jar: String by mutableStateOf("")
    var pack: ModpackInspected? by mutableStateOf(null)
        private set
    var packQuery: String by mutableStateOf("")
    /** Modpacks found by name; picking one reads it like a picked file. */
    var packsFound: ModSearch? by mutableStateOf(null)
        private set
    var task: Job? by mutableStateOf(null)
        private set
    /** The new server's set-up steps seen so far, in order; the last one is going on now. */
    val stepsSeen = mutableStateListOf<String>()
    var busy: String? by mutableStateOf(null)
        private set
    var said: Said? by mutableStateOf(null)
        private set
    /** Lines shown after adding a server already on the PC: its name and the agent's warnings. */
    var addedLines: List<String> by mutableStateOf(emptyList())
        private set
    var opened: String? by mutableStateOf(null)
        private set
    /** A server already on the PC that came with warnings: it opens when the person is ready. */
    var added: ServerAdded? by mutableStateOf(null)
        private set

    /** Bringing servers back: the backup folder on the PC, what it holds, which are ticked and their typed versions. */
    var backFolder: String by mutableStateOf("")
    var backFound: List<BackedUpServer>? by mutableStateOf(null)
        private set
    val backTicked = mutableStateMapOf<String, Boolean>()
    val backVersions = mutableStateMapOf<String, String>()

    /** The folder that will be sent: the typed one, or a new one inside the picked one. */
    val folder: String
        get() = typedFolder ?: parent?.let { if (way == AddServer.HAVE || way == AddServer.BACK) it else AddServer.folderFor(it, name) }.orEmpty()

    fun begin(chosen: String) {
        way = chosen
        said = null
        addedLines = emptyList()
        added = null
        if (options.value == null) loadOptions()
    }

    /** Back to the ways; a pack read but not used is thrown away. */
    fun startOver() {
        dropPack()
        way = null
        type = null
        version = null
        loader = null
        versions = Read()
        name = ""
        parent = null
        typedFolder = null
        ruled = false
        jar = ""
        packQuery = ""
        packsFound = null
        backFolder = ""
        backFound = null
        backTicked.clear()
        backVersions.clear()
        stepsSeen.clear()
        said = null
        addedLines = emptyList()
        added = null
    }

    /** Leaving the screen: a pack read but not used is thrown away, unless it is being made into a server now. */
    fun leave() {
        if (busy != "create") dropPack()
    }

    /** Opens the server added with warnings, once they've been read. */
    fun openAdded() {
        opened = added?.server?.id
    }

    fun loadOptions() {
        val c = client() ?: return
        options = options.copy(loading = true)
        scope.launch {
            options = try {
                val read = c.newServerOptions()
                color = color ?: read.color
                memoryMb = memoryMb ?: read.memoryMb
                playedBy = read.playedBy
                Read(read)
            } catch (e: AgentException) {
                noted(e)
                Read(problem = Message.of(e))
            }
        }
        resume()
    }

    /** A new server still being set up after the app was closed shows its progress again. */
    fun resume() {
        val c = client() ?: return
        scope.launch {
            try {
                // None running: a missed "done" must not keep Create locked.
                task = AddServer.creating(c.runningJobs().jobs)
            } catch (e: AgentException) {
                noted(e)
            }
        }
    }

    fun pickEdition(chosen: String) {
        edition = chosen
        ruled = false
        val read = options.value ?: return
        if (chosen == "bedrock") AddServer.bedrockType(read)?.let(::pickType) else {
            type = null
            version = null
            versions = Read()
        }
    }

    fun pickType(chosen: ServerTypeInfo) {
        type = chosen
        if (way == AddServer.HAVE) return
        version = null
        loader = null
        val c = client() ?: return
        versions = Read(loading = true)
        scope.launch {
            val answer: Read<TypeVersions> = try {
                Read(c.typeVersions(chosen.id))
            } catch (e: AgentException) {
                noted(e)
                Read(problem = Message.of(e))
            }
            // Another kind was tapped meanwhile: its own answer is the one shown.
            if (type?.id != chosen.id) return@launch
            versions = answer
            version = answer.value?.let(AddServer::firstVersion)
            loader = version?.loaders?.firstOrNull()
        }
    }

    fun showSnapshots(on: Boolean) {
        snapshots = on
    }

    fun choices(): List<OfferedVersion> = versions.value?.let { VersionChange.choices(it, snapshots) }.orEmpty()

    fun pickVersion(minecraft: String) {
        version = versions.value?.versions?.firstOrNull { it.minecraft == minecraft }
        loader = version?.loaders?.firstOrNull()
    }

    fun pickLoader(chosen: String) {
        loader = chosen
    }

    fun nudgeMemory(stepMb: Int) {
        val now = memoryMb ?: return
        memoryMb = AddServer.nudged(now, stepMb, options.value?.totalMb)
    }

    fun create(strings: Strings) {
        val c = client() ?: return
        val kind = type ?: return
        val chosen = version ?: return
        if (busy != null) return
        busy = "create"
        said = null
        stepsSeen.clear()
        val request = NewServerRequest(
            name.trim(), folder, kind.id, chosen.minecraft, loader.takeIf { kind.picksLoader },
            memoryMb.takeIf { AddServer.memoryShown(kind) }, color, eulaAccepted = ruled,
            playedBy = playedBy, players = AddServer.players(playedBy, players),
        )
        scope.launch {
            try {
                val made = c.createServer(request)
                done(strings, made.serverId, made.name)
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
                // Lost track of it: the PC may still be making it, so read what it's doing.
                if (e is AgentException.StillWorking) resume()
            } finally {
                busy = null
                task = null
            }
        }
    }

    fun add(strings: Strings) {
        val c = client() ?: return
        val kind = type ?: return
        if (busy != null) return
        busy = "add"
        said = null
        scope.launch {
            try {
                val result = c.addServer(name.trim(), folder, kind.id, jar.trim())
                addedLines = AddServer.addedLines(strings, result)
                onListChanged()
                // Warnings stay on screen so they can be fixed before starting.
                if (result.warnings.isEmpty()) opened = result.server.id else added = result
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
            } finally {
                busy = null
            }
        }
    }

    /** Reads which servers have copies in [backFolder]; the folder is only read. */
    fun readBackups(strings: Strings) {
        val c = client() ?: return
        if (busy != null || backFolder.isBlank()) return
        busy = "back_read"
        said = null
        backFound = null
        scope.launch {
            try {
                val found = c.readBackupFolder(backFolder).servers
                backTicked.clear()
                backVersions.clear()
                found.forEach { backTicked[it.id] = BringBack.ticked(it) }
                backFound = found
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
            } finally {
                busy = null
            }
        }
    }

    /** Starts one task per ticked server, each in a new folder named after it inside the picked one; one failing doesn't stop the rest. */
    fun bringBack(strings: Strings) {
        val c = client() ?: return
        val chosen = backFound.orEmpty().filter { it.problem == null && backTicked[it.id] == true }
        val where = typedFolder ?: parent.orEmpty()
        BringBack.blocked(strings, chosen.size, where, ruled)?.let {
            said = Said(it, good = false)
            return
        }
        if (busy != null) return
        busy = "back"
        said = null
        val source = backFolder
        scope.launch {
            val lines = mutableListOf<String>()
            var good = true
            try {
                for (server in chosen) {
                    val folder = BringBack.folderFor(where, server.name)
                    if (folder == null) {
                        lines += strings.t("back.no_folder", "name" to server.name)
                        good = false
                        continue
                    }
                    val version = backVersions[server.id].takeIf { BringBack.needsVersion(server) }
                    try {
                        c.bringBack(source, server, folder, version, eulaAccepted = true)
                        lines += strings.t("bring.started", "name" to server.name)
                    } catch (e: AgentException) {
                        noted(e)
                        lines += server.name + ": " + Message.of(e).text(strings)
                        good = false
                    }
                }
                said = Said(lines.joinToString("\n"), good)
            } finally {
                busy = null
            }
        }
    }

    fun inspect(file: PickedFile, strings: Strings) {
        val c = client() ?: return
        if (busy != null) return
        busy = "inspect"
        said = null
        scope.launch {
            try {
                dropPack()
                pack = c.inspectModpack(null, file).also { if (name.isBlank()) name = it.pack.name }
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
            } finally {
                busy = null
            }
        }
    }

    fun findPacks(strings: Strings) {
        val c = client() ?: return
        if (busy != null || packQuery.isBlank()) return
        busy = "find"
        said = null
        scope.launch {
            try {
                packsFound = c.searchModpacks(packQuery.trim())
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
            } finally {
                busy = null
            }
        }
    }

    fun readFound(hit: ModrinthHit, strings: Strings) {
        val c = client() ?: return
        if (busy != null) return
        busy = "inspect"
        said = null
        scope.launch {
            try {
                dropPack()
                pack = c.fetchModpack(hit, null).also { if (name.isBlank()) name = it.pack.name }
                packsFound = null
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
            } finally {
                busy = null
            }
        }
    }

    fun createFromPack(strings: Strings) {
        val c = client() ?: return
        val read = pack ?: return
        if (busy != null) return
        busy = "create"
        said = null
        stepsSeen.clear()
        scope.launch {
            try {
                val made = c.modpackServer(read.token, name.trim(), folder, memoryMb, color, eulaAccepted = ruled, ownJars = read.pack.ownJars.isNotEmpty())
                pack = null
                done(strings, made.serverId, made.name)
            } catch (e: AgentException) {
                noted(e)
                said = Said(Message.of(e).text(strings), good = false)
                // Lost track of it: the PC may still be making it, so read what it's doing.
                if (e is AgentException.StillWorking) resume()
            } finally {
                busy = null
                task = null
            }
        }
    }

    /** Throws an uploaded pack away on the agent. */
    fun dropPack() {
        val token = pack?.token ?: return
        pack = null
        val c = client() ?: return
        scope.launch {
            try {
                c.forgetModpack(token)
            } catch (e: AgentException) {
                noted(e)
            }
        }
    }

    fun onTask(job: Job) {
        if (job.kind == "bring_in" && job.state == "succeeded") onListChanged()
        if (job.kind != "server_create") return
        task = job.takeIf { it.state == "running" }
        job.step?.takeIf { busy == "create" && job.state == "running" && it != stepsSeen.lastOrNull() }?.let(stepsSeen::add)
        if (job.state == "succeeded") onListChanged()
    }

    fun openedShown() {
        opened = null
        startOver()
    }

    private fun done(strings: Strings, serverId: String, made: String) {
        said = Said(strings.t("new.created", "name" to made), good = true)
        onListChanged()
        opened = serverId
    }
}
