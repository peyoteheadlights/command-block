package io.github.peyoteheadlights.mcsc.core

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class CaPinTest {
    private fun client(agent: TestAgent, ca: String = certificateFingerprint(agent.ca!!.certificate)) = AgentClient(
        Pairing("localhost", agent.port, "00".repeat(32), pcId = TestAgent.PC_ID, ca = ca),
        { null },
        strict = true,
        systemTrust = TestAgent.trusting(agent.certificate),
    )

    @Test
    fun `any certificate the PC's CA made for its name is accepted`() = runBlocking {
        val ca = TestAgent.newCa()
        for (round in 1..2) { // a renewed certificate from the same CA still works
            TestAgent.fromCa(ca).use { agent ->
                agent.server.enqueue(agent.health())
                assertEquals(1, client(agent).health().apiVersion)
            }
        }
    }

    @Test
    fun `another CA is refused even if the phone trusts it`() {
        TestAgent.fromCa().use { agent ->
            val other = certificateFingerprint(TestAgent.newCa().certificate)
            assertThrows(AgentException.CertificateChanged::class.java) { runBlocking { client(agent, other).health() } }
        }
    }

    @Test
    fun `the CA's certificate for another name is refused`() {
        TestAgent.fromCa(name = "localhost").use { agent ->
            assertThrows(AgentException.CertificateChanged::class.java) { runBlocking { client(agent).health() } }
        }
        TestAgent.fromCa(name = PinnedTrust.pcName("bbbbbbbbbbbbbbbbbbbbbbbbbb")).use { agent ->
            assertThrows(AgentException.CertificateChanged::class.java) { runBlocking { client(agent).health() } }
        }
    }

    @Test
    fun `a certificate from another CA that sends the PC's CA along is refused`() {
        val pcCa = TestAgent.newCa()
        val name = listOf(PinnedTrust.pcName(TestAgent.PC_ID))
        TestAgent(name, ca = TestAgent.newCa(), sentAlong = listOf(pcCa)).use { agent ->
            assertThrows(AgentException.CertificateChanged::class.java) {
                runBlocking { client(agent, certificateFingerprint(pcCa.certificate)).health() }
            }
        }
    }

    @Test
    fun `an expired certificate from the PC's CA says so`() {
        TestAgent.fromCa(expired = true).use { agent ->
            assertThrows(AgentException.CertificateExpired::class.java) { runBlocking { client(agent).health() } }
        }
    }
}
