package io.github.peyoteheadlights.mcsc.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Test

class DisplayTest {
    private val s = Strings(Shared.strings)

    @Test
    fun `the agent's label reads the same as in the other apps`() {
        assertEquals("Online", s.t(Display.state("online").key))
        assertEquals("Not answering", s.t(Display.state("not_answering").key))
        assertEquals(Tone.DANGER, Display.state("not_answering").tone)
        assertEquals("Crashed", s.t(Display.state("crashed").key))
        assertEquals("Unknown", s.t(Display.state("something_new").key))
        assertEquals("Unknown", s.t(Display.state(null).key))
        assertTrue(Display.state("starting").busy)
    }

    @Test
    fun `a rented server's panel state reads the same words`() {
        assertEquals("Online", s.t(Display.state("ONLINE").key))
        assertEquals("Offline", s.t(Display.state("OFFLINE").key))
    }

    @Test
    fun `the answering check is read from the server list`() {
        val row = AgentJson.decodeFromString(ServerRow.serializer(), """{"id": "s", "name": "S", "state": "ONLINE", "answering": {"ok": false, "checked_at": 1.0}}""")
        assertEquals(false, row.answering?.ok)
    }

    @Test
    fun `durations and players`() {
        assertEquals("40s", Display.duration(s, 40.9))
        assertEquals("5m", Display.duration(s, 300.0))
        assertEquals("2h 10m", Display.duration(s, 7800.0))
        assertEquals("3d 4h", Display.duration(s, 3 * 86400.0 + 4 * 3600))
        assertEquals("5m ago", Display.ago(s, 1000.0, 1300.0))
        assertEquals("Never", Display.ago(s, null, 1300.0))
        assertEquals("3 of 20", Display.players(s, 3, 20))
        assertEquals("Unknown", Display.players(s, null, 20))
        assertEquals("Up for 5m", Display.uptime(s, "ONLINE", 300.0))
        assertNull(Display.uptime(s, "ONLINE", null))
        assertNull(Display.uptime(s, "OFFLINE", 300.0))
    }

    @Test
    fun `the buttons are the agent's list, starting asks nothing, the rest ask first`() {
        assertEquals(listOf("start"), Display.actions(listOf("start", "change"), true).map { it.action })
        assertEquals(false, Display.actions(listOf("start"), true).single().confirm)
        val online = Display.actions(listOf("stop", "restart"), true)
        assertEquals(listOf("restart", "stop"), online.map { it.action })
        assertTrue(online.all { it.confirm })
        val left = Display.actions(listOf("force_stop"), true).single()
        assertTrue(left.confirm && left.danger)
        assertEquals("action.force_stop", left.labelKey)
        assertEquals(emptyList<QuickAction>(), Display.actions(emptyList(), true))
        assertEquals(emptyList<QuickAction>(), Display.actions(listOf("start"), canControl = false))
    }

    @Test
    fun `values the agent didn't give read Unknown`() {
        assertEquals("Players not known", Display.onlineNow(s, null, 20))
        assertEquals("Online now (3 of 20)", Display.onlineNow(s, 3, 20))
        assertEquals("Online now (3)", Display.onlineNow(s, 3, null))
        assertEquals("Unknown", Display.exitCode(s, null))
        assertEquals("1", Display.exitCode(s, 1))
        assertEquals("Unknown", Display.playingFor(s, OnlinePlayer("Alex", sessionSeconds = 0.0)))
        assertEquals("5m", Display.playingFor(s, OnlinePlayer("Alex", sessionSeconds = 300.0, sessionStarted = 1.0)))
        assertEquals("Unknown", s.t(Display.actionState("something_new").key))
        assertEquals("Not sure", s.t(Display.confidence(null).key))
    }

    @Test
    fun `crash causes and confidence read the same as in the other apps`() {
        assertEquals("Not known", Display.cause(s, null))
        assertEquals("Not known", Display.cause(s, "Unknown"))
        assertEquals("The server ran out of memory", Display.cause(s, "OutOfMemoryError"))
        assertEquals("SomethingNew", Display.cause(s, "SomethingNew"))
        assertEquals(Tone.DANGER, Display.confidence("confirmed").tone)
        assertEquals("Likely", s.t(Display.confidence("likely").key))
        val technical = Strings(Shared.strings).also { it.technical = true }
        assertEquals("OutOfMemoryError", Display.cause(technical, "OutOfMemoryError"))
    }

    @Test
    fun `activity and clock`() {
        assertEquals(Tone.DANGER, Display.eventTone("error"))
        assertEquals(Tone.NEUTRAL, Display.eventTone(null))
        assertTrue(Display.worthShowing("server_started", technical = false))
        assertFalse(Display.worthShowing("state", technical = false))
        assertTrue(Display.worthShowing("state", technical = true))
        assertEquals("22:13:20", Display.clock(1_700_000_000.0, java.time.ZoneOffset.UTC))
    }

    @Test
    fun `events sit under Today, Yesterday, a weekday or a date`() {
        val utc = java.time.ZoneOffset.UTC
        val en = java.util.Locale.ENGLISH
        val now = 1_700_000_000.0 // Tuesday 14 Nov 2023, 22:13 UTC
        assertEquals("Today", Display.day(s, now - 3600, now, utc, en))
        assertEquals("Yesterday", Display.day(s, now - 86_400, now, utc, en))
        assertEquals("Saturday", Display.day(s, now - 3 * 86_400, now, utc, en))
        assertEquals("04 Nov 2023", Display.day(s, now - 10 * 86_400, now, utc, en))
    }

    @Test
    fun `changes waiting for a restart offer restart when nobody's on`() {
        val status = AgentJson.decodeFromString(
            ServerStatus.serializer(),
            """{"state": "ONLINE", "restart_waiting": ["mods", "settings"], "restart_when_empty": false}""",
        )
        val (words, action) = Display.restartWaiting(s, status, canControl = true)!!
        assertEquals("Changes are waiting for a restart: mods, game settings.", words)
        assertEquals("restart-when-empty", action?.action)
        // A moderator who can't control the server reads it, with no button.
        assertNull(Display.restartWaiting(s, status, canControl = false)!!.second)
        val set = status.copy(restartWhenEmpty = true)
        assertEquals("cancel-restart-when-empty", Display.restartWaiting(s, set, true)!!.second?.action)
        assertNull(Display.restartWaiting(s, status.copy(restartWaiting = emptyList()), true))
        // An older agent sends neither field: nothing shows.
        val old = AgentJson.decodeFromString(ServerStatus.serializer(), """{"state": "ONLINE"}""")
        assertNull(Display.restartWaiting(s, old, true))
    }

    @Test
    fun `alerts read in the desktop's words under the server's name`() {
        val feed = AgentJson.parseToJsonElement(Shared.text("feed.json")).jsonObject.mapValues { it.value.jsonPrimitive.content }
        fun alert(event: String, server: String? = "s1", body: String = "Exit code 1") =
            AppAlert(1, 0.0, server, event, "Survival crashed", body, "", "")
        assertEquals("The server crashed.", Display.alertSentence(s, feed, alert("server_crashed")))
        // A sentence with a player's name to fill in keeps the PC's words.
        assertEquals("Steve joined", Display.alertSentence(s, feed, alert("player_joined", body = "Steve joined")))
        assertEquals("Survival crashed", Display.alertSentence(s, feed, alert("start_request", body = "")))
        assertEquals("Survival", Display.alertTitle(s, alert("server_crashed"), "Survival"))
        assertEquals("Survival crashed", Display.alertTitle(s, alert("server_crashed"), null))
        assertEquals("Your PC", Display.alertTitle(s, alert("high_ram", server = null), null))
    }

    @Test
    fun `each alert row gets a picture for its kind`() {
        val alert = AgentJson.decodeFromString(
            AppAlert.serializer(),
            """{"id": 1, "ts": 0, "event": "backup_failed", "level": "error", "title": "t", "body": "", "page": "p", "url": "/"}""",
        )
        assertEquals("error", alert.level)
        assertEquals(Display.AlertKind.BACKUP, Display.alertKind(alert.event, alert.level))
        assertEquals(Display.AlertKind.CRASH, Display.alertKind("server_crashed", "error"))
        assertEquals(Display.AlertKind.PLAYERS, Display.alertKind("player_joined", "info"))
        assertEquals(Display.AlertKind.PLAYERS, Display.alertKind("start_request", "info"))
        assertEquals(Display.AlertKind.MODS, Display.alertKind("jar_changed", "warn"))
        assertEquals(Display.AlertKind.MODS, Display.alertKind("modpack_imported", "success"))
        assertEquals(Display.AlertKind.NEWS, Display.alertKind("moderator_renamed", "info"))
        assertEquals(Display.AlertKind.LOCK, Display.alertKind("auth_failure", "error"))
        assertEquals(Display.AlertKind.WARN, Display.alertKind("high_ram", "warn"))
        assertEquals(Display.AlertKind.NEWS, Display.alertKind("server_started", null))
    }
}
