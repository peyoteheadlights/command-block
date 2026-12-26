package io.github.peyoteheadlights.mcsc.core

import java.net.ServerSocket
import java.net.Socket
import java.time.ZoneId
import kotlin.concurrent.thread
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MeetingPointTest {
    private val ca = TestAgent.newCa()
    private val meeting = FakeMeetingPoint(ca)

    /** Sends back whatever reaches it, like the PC's port would answer. */
    private val echo = ServerSocket(0).also { server ->
        thread(isDaemon = true) {
            while (true) {
                val socket = runCatching { server.accept() }.getOrNull() ?: break
                thread(isDaemon = true) { runCatching { socket.getInputStream().copyTo(socket.getOutputStream()) } }
            }
        }
    }
    private val rtc = FakeRtc { echo.localPort }

    private fun tunnel(openMillis: Long = MeetingPointTunnel.OPEN_MILLIS) = MeetingPointTunnel(
        meeting.url, TestAgent.PC_ID, certificateFingerprint(ca.certificate), rtc, OkHttpClient(), openMillis,
    )

    private fun problem(openMillis: Long = MeetingPointTunnel.OPEN_MILLIS): AgentException =
        assertThrows(NoWayException::class.java) { tunnel(openMillis).open() }.problem

    @After
    fun stop() {
        meeting.close()
        echo.close()
    }

    @Test
    fun `a signed answer opens a port whose bytes reach the PC and come back`() {
        meeting.serve()
        tunnel().use { tunnel ->
            Socket("127.0.0.1", tunnel.open()).use { socket ->
                socket.getOutputStream().write("hello".toByteArray())
                assertEquals("hello", String(socket.getInputStream().readNBytes(5)))
            }
            assertTrue(tunnel.working)
        }
        assertEquals(FakeMeetingPoint.ANSWER, rtc.answered)
        val request = meeting.server.takeRequest()
        assertEquals("/v1/pc/${TestAgent.PC_ID}/app", request.path)
        // Not signed in and no key: an app key the PC never lists, so it is turned away.
        assertEquals("Bearer ${MeetingPointTunnel.meetingKey("")}", request.getHeader("Authorization"))
        assertEquals(listOf(listOf(IceServer(listOf("stun:stun.example.org:3478"), null, null))), rtc.iceServers)
    }

    @Test
    fun `an answer not signed by the PC's CA counts as a changed certificate`() {
        val other = TestAgent.newCa()
        val ecdsa = HeldCertificate.Builder().certificateAuthority(0).build()
        val wrong = listOf<(String) -> String>(
            { meeting.answer(it, signer = other) }, // another PC
            { meeting.answer(it, signer = other, sentCa = ca) }, // the PC's CA, someone else's signature
            { meeting.answer("v=0 another offer") }, // signed for another offer
            { meeting.answer(it, session = "f".repeat(32)) }, // for another session
            { """{"type":"answer","sdp":"v=0","ca":"not base64!","signature":""}""" },
        )
        for (answer in wrong) {
            meeting.serve(reply = answer)
            assertTrue(problem() is AgentException.CertificateChanged)
        }
        // Only an RSA CA can sign an answer.
        meeting.serve(reply = { """{"type":"answer","sdp":"v=0","ca":"${java.util.Base64.getEncoder().encodeToString(ecdsa.certificate.encoded)}","signature":""}""" })
        val ecdsaTunnel = MeetingPointTunnel(meeting.url, TestAgent.PC_ID, certificateFingerprint(ecdsa.certificate), rtc, OkHttpClient())
        assertTrue(assertThrows(NoWayException::class.java) { ecdsaTunnel.open() }.problem is AgentException.CertificateChanged)
    }

    @Test
    fun `the meeting point's refusals each have their own words`() {
        val refusals = mapOf(
            """{"type":"offline"}""" to "mobile.error.meeting_offline",
            """{"type":"paused","until":"not a time"}""" to "mobile.error.meeting_paused_today",
            """{"type":"busy"}""" to "mobile.error.meeting_busy",
            """{"type":"bye"}""" to "mobile.error.meeting_refused",
            """{"type":"unknown_app"}""" to "mobile.error.meeting_unknown_app",
            """{"type":"welcome","session":"short"}""" to "mobile.error.meeting_unexpected",
            "not json" to "mobile.error.meeting_closed",
        )
        for ((first, key) in refusals) {
            meeting.serve(first)
            assertEquals(first, key, problem().key)
        }
        meeting.serve(reply = { """{"type":"bye"}""" }) // the PC turned it down after the offer
        assertEquals("mobile.error.meeting_refused", problem().key)
        meeting.server.enqueue(MockResponse().setResponseCode(429))
        assertEquals("mobile.error.meeting_busy", problem().key)
        meeting.server.enqueue(MockResponse().setResponseCode(401))
        assertEquals("mobile.error.meeting_unknown_app", problem().key)
        meeting.server.enqueue(MockResponse().setResponseCode(404))
        assertEquals("mobile.error.meeting_unreachable", problem().key)
        meeting.serve(reply = { null })
        assertEquals("mobile.error.meeting_no_answer", problem(openMillis = 500).key)
        meeting.close()
        assertEquals("mobile.error.meeting_unreachable", problem().key)
    }

    @Test
    fun `the app key matches the agent's and comes from the sign-in, never the token itself`() {
        // The same digests as agent/security/auth.py meeting_key gives these for.
        assertEquals(
            "8377df2f3d5ba2d36c63ededed68bacad8d13df30530fa4d6f6c160bb0d12a42",
            MeetingPointTunnel.meetingKey("53bb395ebbf1b64d40a9dbb7d4ab65bc23f546a44c43be86cff3390d054cb56e"),
        )
        meeting.serve()
        MeetingPointTunnel(
            meeting.url, TestAgent.PC_ID, certificateFingerprint(ca.certificate), rtc, OkHttpClient(), token = { "tok-1" },
        ).use { it.open() }
        assertEquals(
            "Bearer 3e7d852661f6b3daa9035e7197259a2aca23444928e90fd120b2244255a8d7e4",
            meeting.server.takeRequest().getHeader("Authorization"),
        )
    }

    @Test
    fun `the direct proof matches the agent's`() {
        // The same token and offer as agent/security/auth.py direct_proof gives this for.
        val tokenHash = "53bb395ebbf1b64d40a9dbb7d4ab65bc23f546a44c43be86cff3390d054cb56e"
        assertEquals(
            "5d97cdaab851a7ab83787c6b9efd4eb7d398d0b19179ae0cf7bc5829f2deeb44",
            MeetingPointTunnel.directProof(tokenHash, "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\n"),
        )
    }

    @Test
    fun `a pause shows when it ends in this phone's time`() {
        val cairo = ZoneId.of("Africa/Cairo") // UTC+2 in December
        val paused = MeetingPointTunnel.paused("2026-12-04T21:00:00+00:00", cairo)
        assertEquals("mobile.error.meeting_paused" to "23:00", paused.key to paused.time)
        assertEquals("mobile.error.meeting_paused_today", MeetingPointTunnel.paused(null, cairo).key)
    }

    @Test
    fun `only STUN and TURN servers are kept, at most 4 with 8 addresses each`() {
        val raw = AgentJson.parseToJsonElement(
            """[{"urls":["stun:a","http://evil","turns:b"],"username":"u","credential":"c"},
               {"urls":"ftp:x"}, "junk", {"urls":${(1..9).map { "\"stun:$it\"" }}},
               {"urls":"stun:c"}, {"urls":"stun:d"}, {"urls":"stun:e"}]""",
        )
        assertEquals(
            listOf(
                IceServer(listOf("stun:a", "turns:b"), "u", "c"),
                IceServer((1..8).map { "stun:$it" }, null, null),
            ),
            MeetingPointTunnel.iceServers(raw),
        )
    }

    @Test
    fun `a 7th connection waits until one of the 6 closes`() {
        meeting.serve()
        tunnel().use { tunnel ->
            val port = tunnel.open()
            val sockets = (1..7).map { Socket("127.0.0.1", port) }
            waitFor { rtc.channels.get() == 6 }
            Thread.sleep(300)
            assertEquals(6, rtc.channels.get())
            sockets.first().close()
            waitFor { rtc.channels.get() == 7 }
            sockets.forEach { it.close() }
        }
    }

    private fun waitFor(check: () -> Boolean) {
        val until = System.currentTimeMillis() + 5_000
        while (!check()) {
            assertTrue("timed out", System.currentTimeMillis() < until)
            Thread.sleep(20)
        }
    }
}
