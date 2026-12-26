package io.github.peyoteheadlights.mcsc.core

import java.net.URI
import java.net.URISyntaxException

/** The agent's port when an address is typed without one (config.example.yaml). */
const val DEFAULT_PORT = 8765

/**
 * Which PC the app talks to: its address and, from the pairing code, the
 * SHA-256 fingerprint of its certificate (64 lowercase hex digits).
 *
 * The pairing code is an ordinary link (agent/pairing.py):
 *   https://<address>:<port>/?pair=1&fp=<certificate SHA-256>&api=<API version>
 * and, from newer agents, &id=<PC id>&ca=<SHA-256 of the PC's own CA>
 * &home=<home Wi-Fi address>&mp=<meeting point>, and on a code the PC is
 * showing right now &key=<pairing key>, which lets the app in at the meeting
 * point until it is signed in. With [pcId] and [ca] the
 * app trusts any certificate the PC's CA made for `<id>.commandblock.invalid`,
 * and can reach the PC at home, at its address or through the meeting point.
 * A typed address has no fingerprint: the app then only accepts a
 * certificate the phone already trusts, or one the person confirms by
 * comparing the fingerprint shown in the desktop app.
 */
data class Pairing(
    val host: String,
    val port: Int,
    val fingerprint: String?,
    val apiVersion: Int? = null,
    val pcId: String? = null,
    val ca: String? = null,
    val home: String? = null,
    val meetingPoint: String? = null,
    val key: String? = null,
) {
    val origin: String
        get() = "https://${if (host.contains(':')) "[$host]" else host}:$port"

    /** The same address and port: a new code for this PC (a renewed
     * certificate) may keep the sign-in. Anything else is another PC, and
     * the sign-in is never sent there. */
    fun samePc(other: Pairing): Boolean = host.equals(other.host, ignoreCase = true) && port == other.port
}

sealed class PairingProblem(val key: String) {
    /** Nothing that looks like an address or a pairing link. */
    data object NotAnAddress : PairingProblem("mobile.pair.error_not_address")

    /** http:// or another scheme: only HTTPS is ever used. */
    data object NotHttps : PairingProblem("mobile.pair.error_not_https")

    /** A pairing link whose fingerprint (or id, ca, home or mp) isn't right. */
    data object BadFingerprint : PairingProblem("mobile.pair.error_bad_code")
}

class PairingParseException(val problem: PairingProblem) : Exception(problem.key)

object PairingLink {
    private val HEX64 = Regex("^[0-9a-fA-F]{64}$")
    private val HOST = Regex("^[A-Za-z0-9.-]+$|^\\[?[0-9A-Fa-f:]+]?$")
    private val PC_ID = Regex("^[a-z2-7]{26}$")
    private val PAIRING_KEY = Regex("^[A-Za-z0-9_-]{43}$")
    private val IPV4 = Regex("^(\\d{1,3})\\.(\\d{1,3})\\.(\\d{1,3})\\.(\\d{1,3})$")
    private val LOCAL_HOSTS = setOf("localhost", "127.0.0.1", "::1")

    /** A scanned code or a typed address. Throws [PairingParseException]. */
    fun parse(input: String): Pairing {
        val text = input.trim()
        if (text.isEmpty() || text.any { it.isWhitespace() }) {
            throw PairingParseException(PairingProblem.NotAnAddress)
        }
        val withScheme = when {
            text.startsWith("https://", ignoreCase = true) -> text
            text.contains("://") -> throw PairingParseException(PairingProblem.NotHttps)
            else -> "https://$text"
        }
        val uri = try {
            URI(withScheme)
        } catch (e: URISyntaxException) {
            throw PairingParseException(PairingProblem.NotAnAddress)
        }
        val host = uri.host?.trim('[', ']')
        if (host.isNullOrEmpty() || !HOST.matches(host) || uri.userInfo != null) {
            throw PairingParseException(PairingProblem.NotAnAddress)
        }
        val port = if (uri.port == -1) DEFAULT_PORT else uri.port
        if (port !in 1..65535) throw PairingParseException(PairingProblem.NotAnAddress)
        val query = parseQuery(uri.rawQuery)
        if (query["pair"] != "1") return Pairing(host.lowercase(), port, null)
        val fp = query["fp"] ?: throw PairingParseException(PairingProblem.BadFingerprint)
        if (!HEX64.matches(fp)) throw PairingParseException(PairingProblem.BadFingerprint)
        fun extra(key: String, check: (String) -> String?): String? {
            val value = query[key]?.takeIf { it.isNotEmpty() } ?: return null
            return check(value) ?: throw PairingParseException(PairingProblem.BadFingerprint)
        }
        return Pairing(
            host.lowercase(), port, fp.lowercase(), query["api"]?.toIntOrNull(),
            pcId = extra("id") { it.takeIf(PC_ID::matches) },
            ca = extra("ca") { it.takeIf(HEX64::matches)?.lowercase() },
            home = extra("home") { it.takeIf(::isHomeAddress) },
            meetingPoint = extra("mp", ::meetingPointUrl),
            key = extra("key") { it.takeIf(PAIRING_KEY::matches) },
        )
    }

    /** A private IPv4 address (10/8, 172.16/12, 192.168/16), as home Wi-Fi uses. */
    private fun isHomeAddress(text: String): Boolean {
        val parts = IPV4.matchEntire(text)?.groupValues?.drop(1)?.map { it.toInt() } ?: return false
        if (parts.any { it > 255 }) return false
        val (a, b) = parts
        return a == 10 || (a == 172 && b in 16..31) || (a == 192 && b == 168)
    }

    /** The meeting point's WebSocket address (wss://name), or null when the
     * link's `mp` isn't one: only https/wss, so the PC is never asked for in
     * the clear; http/ws only to this device itself (tests). */
    fun meetingPointUrl(text: String): String? {
        val uri = try {
            URI(text.trim())
        } catch (e: URISyntaxException) {
            return null
        }
        val host = uri.host?.trim('[', ']')?.lowercase() ?: return null
        val scheme = when (uri.scheme?.lowercase()) {
            "https", "wss" -> "wss"
            "http", "ws" -> if (host in LOCAL_HOSTS) "ws" else return null
            else -> return null
        }
        if (uri.rawPath !in listOf(null, "", "/") || uri.rawQuery != null || uri.rawFragment != null ||
            uri.rawUserInfo != null || !HOST.matches(host) || uri.port > 65535
        ) {
            return null
        }
        return "$scheme://${uri.rawAuthority.lowercase()}"
    }

    private fun parseQuery(raw: String?): Map<String, String> {
        if (raw.isNullOrEmpty()) return emptyMap()
        return raw.split('&').mapNotNull { part ->
            val eq = part.indexOf('=')
            if (eq <= 0) null else part.substring(0, eq) to java.net.URLDecoder.decode(part.substring(eq + 1), "UTF-8")
        }.toMap()
    }
}

/** "ab12…" as the apps show it in Technical mode: pairs split by colons. */
fun formatFingerprint(hex: String): String =
    hex.uppercase().chunked(2).joinToString(":")
