package io.github.peyoteheadlights.mcsc.core

import java.net.InetAddress
import javax.net.ssl.X509TrustManager
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate

/** A pretend agent on https://localhost with its own self-signed certificate,
 * like the one installer/make_certs.py makes. */
class TestAgent(
    names: List<String> = listOf("localhost"),
    expired: Boolean = false,
    /** The PC's own CA: when set, it signs [certificate] and is sent with it. */
    val ca: HeldCertificate? = null,
    /** What is sent along with [certificate]. */
    sentAlong: List<HeldCertificate> = listOfNotNull(ca),
    /** Where it listens: another 127.x address can share the port. */
    bind: String = "localhost",
    port: Int = 0,
) : AutoCloseable {
    val certificate: HeldCertificate = HeldCertificate.Builder()
        .commonName("Command Block")
        .apply { names.forEach { addSubjectAlternativeName(it) } }
        .apply {
            if (expired) {
                val day = 86_400_000L
                val now = System.currentTimeMillis()
                validityInterval(now - 400 * day, now - day)
            }
        }
        .apply { if (ca != null) signedBy(ca) }
        .build()
    val server = MockWebServer()
    val fingerprint: String = certificateFingerprint(certificate.certificate)

    init {
        server.useHttps(
            HandshakeCertificates.Builder()
                .heldCertificate(certificate, *sentAlong.map { it.certificate }.toTypedArray())
                .build().sslSocketFactory(),
            false,
        )
        server.start(InetAddress.getByName(bind), port)
    }

    val port: Int get() = server.port

    fun pairing(pin: String? = fingerprint) = Pairing("localhost", port, pin)

    fun json(body: String, code: Int = 200): MockResponse =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    fun health(api: Int = 1) = json("""{"ok": true, "agent_uptime": 12.5, "auth_configured": true, "api_version": $api}""")

    override fun close() = server.shutdown()

    companion object {
        const val PC_ID = "abcdefghijklmnopqrstuvwxyz"

        /** A PC's own CA, as agent/security/tls.py makes one. */
        fun newCa(): HeldCertificate = HeldCertificate.Builder().commonName("Command Block CA").certificateAuthority(0).rsa2048().build()

        /** A pretend agent whose certificate [ca] made for the PC's name. */
        fun fromCa(
            ca: HeldCertificate = newCa(),
            name: String = PinnedTrust.pcName(PC_ID),
            expired: Boolean = false,
            bind: String = "localhost",
            port: Int = 0,
        ) = TestAgent(listOf(name), expired, ca, bind = bind, port = port)

        /** A phone whose own trust store accepts [certificate] (as it
         * would a Tailscale certificate): no pin needed. */
        fun trusting(certificate: HeldCertificate): X509TrustManager =
            HandshakeCertificates.Builder().addTrustedCertificate(certificate.certificate).build().trustManager

        /** A phone whose trust store holds only some unrelated authority. */
        fun trustingNothing(): X509TrustManager =
            HandshakeCertificates.Builder()
                .addTrustedCertificate(HeldCertificate.Builder().certificateAuthority(0).build().certificate)
                .build().trustManager
    }
}
