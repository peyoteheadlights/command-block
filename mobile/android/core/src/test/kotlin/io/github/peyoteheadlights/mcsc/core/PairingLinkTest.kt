package io.github.peyoteheadlights.mcsc.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingLinkTest {
    private val fp = "AB".repeat(32)

    @Test
    fun `a pairing code gives the address, port, fingerprint and API`() {
        val p = PairingLink.parse("https://My-PC.tail1234.ts.net:9000/?pair=1&fp=$fp&api=1")
        assertEquals(Pairing("my-pc.tail1234.ts.net", 9000, fp.lowercase(), 1), p)
        assertEquals("https://my-pc.tail1234.ts.net:9000", p.origin)
    }

    @Test
    fun `a typed address uses the agent's port and has no fingerprint`() {
        val p = PairingLink.parse("  my-pc.tail1234.ts.net ")
        assertEquals(DEFAULT_PORT, p.port)
        assertNull(p.fingerprint)
        assertEquals(8000, PairingLink.parse("100.101.102.103:8000").port)
    }

    @Test
    fun `an IPv6 address keeps its brackets in the origin`() {
        val p = PairingLink.parse("[fd7a:115c:a1e0::1]:8765")
        assertEquals("https://[fd7a:115c:a1e0::1]:8765", p.origin)
    }

    @Test
    fun `http and other schemes are refused`() {
        for (text in listOf("http://my-pc:8765", "ftp://my-pc", "javascript://x")) {
            val e = assertThrows(PairingParseException::class.java) { PairingLink.parse(text) }
            assertEquals(PairingProblem.NotHttps, e.problem)
        }
    }

    @Test
    fun `things that aren't addresses are refused`() {
        for (text in listOf("", "my pc", "https://", "https://user:pw@my-pc", "https://my-pc:99999", "héllo")) {
            val e = assertThrows(PairingParseException::class.java) { PairingLink.parse(text) }
            assertEquals(text, PairingProblem.NotAnAddress, e.problem)
        }
    }

    @Test
    fun `a pairing code with a broken fingerprint is refused`() {
        for (bad in listOf("", "abc", "zz".repeat(32), fp + "00")) {
            val e = assertThrows(PairingParseException::class.java) {
                PairingLink.parse("https://my-pc:8765/?pair=1&fp=$bad")
            }
            assertEquals(PairingProblem.BadFingerprint, e.problem)
        }
        val e = assertThrows(PairingParseException::class.java) { PairingLink.parse("https://my-pc:8765/?pair=1") }
        assertEquals(PairingProblem.BadFingerprint, e.problem)
    }

    @Test
    fun `a new code keeps the sign-in only for the same address and port`() {
        val now = PairingLink.parse("https://my-pc.tail1234.ts.net:8765/?pair=1&fp=$fp")
        val renewed = PairingLink.parse("https://My-PC.tail1234.ts.net:8765/?pair=1&fp=${"ab".repeat(32)}")
        assertTrue(now.samePc(renewed))
        assertFalse(now.samePc(PairingLink.parse("https://my-pc.tail1234.ts.net:9000/?pair=1&fp=$fp")))
        assertFalse(now.samePc(PairingLink.parse("https://other-pc.tail1234.ts.net:8765/?pair=1&fp=$fp")))
    }

    @Test
    fun `fingerprints read as the desktop app shows them`() {
        assertEquals("AB:CD:01", formatFingerprint("abcd01"))
    }

    private val id = "abcdefghijklmnopqrstuvwxyz"
    private val link = "https://my-pc:8765/?pair=1&fp=$fp"

    @Test
    fun `a newer code also gives the PC id, its CA, home address and meeting point`() {
        val p = PairingLink.parse("$link&id=$id&ca=${"CD".repeat(32)}&home=192.168.1.20&mp=https://Meet.example.workers.dev/")
        assertEquals(id, p.pcId)
        assertEquals("cd".repeat(32), p.ca)
        assertEquals("192.168.1.20", p.home)
        assertEquals("wss://meet.example.workers.dev", p.meetingPoint)
        assertNull(PairingLink.parse(link).pcId)
        assertNull(PairingLink.parse("$link&id=&mp=").meetingPoint)
    }

    @Test
    fun `a code the PC is showing also gives its pairing key`() {
        val key = "Ab_-" + "x".repeat(39)
        assertEquals(key, PairingLink.parse("$link&key=$key").key)
        assertNull(PairingLink.parse(link).key)
    }

    @Test
    fun `home addresses must be home Wi-Fi ones`() {
        for (good in listOf("10.0.0.5", "172.16.0.1", "172.31.255.255", "192.168.0.10")) {
            assertEquals(good, PairingLink.parse("$link&home=$good").home)
        }
        for (bad in listOf("8.8.8.8", "172.32.0.1", "192.169.0.1", "10.0.0.256", "10.0.0", "my-pc", "fd00::1")) {
            val e = assertThrows(bad, PairingParseException::class.java) { PairingLink.parse("$link&home=$bad") }
            assertEquals(PairingProblem.BadFingerprint, e.problem)
        }
    }

    @Test
    fun `a broken id, ca, key or meeting point refuses the whole code`() {
        val bad = listOf(
            "id=ABCDEFGHIJKLMNOPQRSTUVWXYZ", "id=abc", "id=abcdefghijklmnopqrstuvwxy1",
            "ca=abc", "ca=${"zz".repeat(32)}", "key=short", "key=${"x".repeat(42)}!",
            "mp=http://meet.example.dev", "mp=ftp://meet.example.dev", "mp=https://meet.example.dev/path",
            "mp=https://meet.example.dev/?x=1", "mp=https://user@meet.example.dev", "mp=meet.example.dev",
        )
        for (extra in bad) {
            val e = assertThrows(extra, PairingParseException::class.java) { PairingLink.parse("$link&$extra") }
            assertEquals(PairingProblem.BadFingerprint, e.problem)
        }
    }

    @Test
    fun `a plain meeting point is only allowed on this device`() {
        assertEquals("ws://127.0.0.1:8787", PairingLink.meetingPointUrl("http://127.0.0.1:8787"))
        assertEquals("wss://meet.example.dev:444", PairingLink.meetingPointUrl("wss://meet.example.dev:444"))
        assertNull(PairingLink.meetingPointUrl("ws://192.168.1.2:8787"))
    }
}
