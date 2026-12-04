package io.github.peyoteheadlights.mcsc.core

import java.net.ServerSocket
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** The order the app tries the PC in: home Wi-Fi, its address, the meeting point. */
class WaysTest {
    private val ca = TestAgent.newCa()
    private val port = ServerSocket(0).use { it.localPort } // free on every 127.x address
    private val opened = mutableListOf<AutoCloseable>()

    /** A PC at [bind]:[port] that answers every health check with [api]. */
    private fun pc(bind: String, api: Int, pcCa: TestAgent? = null): TestAgent =
        (pcCa ?: TestAgent.fromCa(ca, bind = bind, port = port)).also { agent ->
            agent.server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse = agent.health(api)
            }
            opened += agent
        }

    private fun client(host: String, home: String? = null, meetingPoint: String? = null, rtc: Rtc? = null) = AgentClient(
        Pairing(
            host, port, "00".repeat(32), pcId = TestAgent.PC_ID, ca = certificateFingerprint(ca.certificate),
            home = home, meetingPoint = meetingPoint,
        ),
        { null },
        strict = true,
        systemTrust = TestAgent.trustingNothing(),
        rtc = rtc,
    ).also { opened += AutoCloseable { it.close() } }

    @After
    fun stop() = opened.reversed().forEach { it.close() }

    @Test
    fun `home Wi-Fi comes first, then the address`() = runBlocking {
        val home = pc("127.0.0.2", api = 2)
        pc("127.0.0.1", api = 1)
        assertEquals(2, client("127.0.0.1", home = "127.0.0.2").health().apiVersion)
        home.close()
        assertEquals(1, client("127.0.0.1", home = "127.0.0.2").health().apiVersion)
    }

    @Test
    fun `a dropped connection picks the way again`() = runBlocking {
        val home = pc("127.0.0.2", api = 2)
        pc("127.0.0.1", api = 1)
        val client = client("127.0.0.1", home = "127.0.0.2")
        assertEquals(2, client.health().apiVersion)
        home.close()
        runCatching { client.health() } // may fail once: the PC left the home Wi-Fi
        assertEquals(1, client.health().apiVersion)
    }

    @Test
    fun `the meeting point reaches the PC when nothing else does`() = runBlocking {
        val agent = pc("127.0.0.1", api = 1)
        FakeMeetingPoint(ca).use { meeting ->
            meeting.serve()
            val rtc = FakeRtc { agent.port }
            assertEquals(1, client("127.0.0.3", home = "127.0.0.2", meeting.url, rtc).health().apiVersion)
            assertEquals(FakeMeetingPoint.ANSWER, rtc.answered)
        }
    }

    @Test
    fun `a wrong certificate at home counts as can't reach`() {
        pc("127.0.0.2", api = 2, TestAgent.fromCa(bind = "127.0.0.2", port = port)) // another PC's CA
        val failed = assertThrows(AgentException::class.java) { runBlocking { client("127.0.0.3", home = "127.0.0.2").health() } }
        assertTrue(failed is AgentException.Unreachable)
    }

    @Test
    fun `a wrong certificate at the address stays the answer`() {
        pc("127.0.0.2", api = 2, TestAgent.fromCa(bind = "127.0.0.2", port = port))
        FakeMeetingPoint(ca).use { meeting ->
            meeting.serve("""{"type":"offline"}""")
            val failed = assertThrows(AgentException::class.java) {
                runBlocking { client("127.0.0.2", meetingPoint = meeting.url, rtc = FakeRtc { 0 }).health() }
            }
            assertTrue(failed is AgentException.CertificateChanged)
        }
    }

    @Test
    fun `the meeting point's own words show when it is the last way`() {
        FakeMeetingPoint(ca).use { meeting ->
            meeting.serve("""{"type":"paused","until":"2026-12-04T21:00:00Z"}""")
            val failed = assertThrows(AgentException::class.java) {
                runBlocking { client("127.0.0.3", meetingPoint = meeting.url, rtc = FakeRtc { 0 }).health() }
            }
            assertEquals("mobile.error.meeting_paused", failed.key)
            assertTrue((failed as AgentException.MeetingPoint).time!!.matches(Regex("\\d\\d:\\d\\d")))
        }
    }

    @Test
    fun `an answer from another PC counts as a changed certificate`() {
        FakeMeetingPoint(ca).use { meeting ->
            meeting.serve(reply = { meeting.answer(it, signer = TestAgent.newCa()) })
            val failed = assertThrows(AgentException::class.java) {
                runBlocking { client("127.0.0.3", meetingPoint = meeting.url, rtc = FakeRtc { 0 }).health() }
            }
            assertTrue(failed is AgentException.CertificateChanged)
        }
    }
}
