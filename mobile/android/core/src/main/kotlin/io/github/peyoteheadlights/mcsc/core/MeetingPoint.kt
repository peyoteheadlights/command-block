package io.github.peyoteheadlights.mcsc.core

import java.io.ByteArrayInputStream
import java.io.Closeable
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.security.Signature
import java.security.cert.CertificateFactory
import java.security.interfaces.RSAPublicKey
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.util.Base64
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.concurrent.thread
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/** A STUN or TURN server the meeting point gave for one connection. */
data class IceServer(val urls: List<String>, val username: String?, val credential: String?)

/** WebRTC, as the meeting point's way needs it. The app module gives the
 * real one; tests give a stand-in, so this module needs no WebRTC library. */
fun interface Rtc {
    fun peer(iceServers: List<IceServer>): RtcPeer
}

/** One WebRTC connection to the PC. */
interface RtcPeer : Closeable {
    /** Makes a data channel (WebRTC needs one to make an offer) and the
     * offer, with every candidate already in it. Null when it isn't ready in time. */
    fun offer(timeoutMillis: Long): String?

    /** Takes the PC's answer and waits for the first data channel to open,
     * then closes that channel. False when it doesn't open in time. */
    fun answer(sdp: String, timeoutMillis: Long): Boolean

    /** A new data channel named "api", once it is open; null when it doesn't
     * open in time. [onMessage] gets what the PC sends; [onClose] is called once. */
    fun channel(timeoutMillis: Long, onMessage: (ByteArray) -> Unit, onClose: () -> Unit): RtcChannel?

    val connected: Boolean
}

interface RtcChannel : Closeable {
    /** Bytes sent but not yet gone out. */
    val buffered: Long

    /** False once the channel is closed. */
    fun send(data: ByteArray): Boolean
}

/** No way reached the PC; [problem] says why, for the app to show. */
class NoWayException(val problem: AgentException) : IOException(problem.key)

/**
 * The way to a PC through the meeting point (agent/meetingclient.py does the
 * same on the desktop). It sends one WebRTC offer to the meeting point for
 * this PC's id and checks the answer was signed by the PC's own CA ([ca],
 * from the pairing link) for exactly this offer. Then [open] gives a port on
 * 127.0.0.1: each connection to it gets its own data channel to the PC, and
 * the app's pinned HTTPS runs inside it. Never logs offers, answers or candidates.
 */
class MeetingPointTunnel(
    meetingPoint: String,
    pcId: String,
    private val ca: String,
    private val rtc: Rtc,
    private val client: OkHttpClient,
    private val openMillis: Long = OPEN_MILLIS,
    /** The signed-in session's token: it proves who made the offer, so the PC may answer directly. */
    private val token: () -> String? = { null },
    /** What the app key is made from: the sign-in's token hash, else an
     * invite's, else the pairing link's key (agent/meetingclient.py). */
    private val key: () -> String? = { token()?.let { sha256(it.toByteArray()) } },
) : Closeable {
    private val url = "$meetingPoint/v1/pc/$pcId/app"

    @Volatile private var peer: RtcPeer? = null
    @Volatile private var server: ServerSocket? = null
    @Volatile private var closed = false

    /** The port on 127.0.0.1 that leads to the PC, once open. */
    var port = 0
        private set

    val working: Boolean get() = !closed && peer?.connected == true

    /** Connects and gives the port, or throws [NoWayException]. */
    fun open(): Int = try {
        start()
    } catch (e: Throwable) {
        close()
        // WebRTC failing to load or start is one more way that can't reach the PC.
        throw if (e is RuntimeException || e is LinkageError) NoWayException(AgentException.Unreachable()) else e
    }

    override fun close() {
        closed = true
        runCatching { server?.close() }
        runCatching { peer?.close() }
    }

    private fun start(): Int {
        if (closed) throw NoWayException(AgentException.Unreachable())
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(openMillis)
        fun left() = maxOf(0, TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime()))
        val events = LinkedBlockingQueue<Any>()
        // The meeting point lets in only apps the PC listed; it never sees the token or key itself.
        val request = Request.Builder().url(url).header("Authorization", "Bearer ${meetingKey(key().orEmpty())}").build()
        val ws = client.newWebSocket(request, object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                events.put(text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                events.put(Closed(null))
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                events.put(Closed(response?.code))
            }
        })
        var heard = false
        fun next(): JsonObject {
            val event = events.poll(left(), TimeUnit.MILLISECONDS) ?: throw problem("mobile.error.meeting_no_answer")
            if (event is Closed) {
                throw when {
                    event.status == 429 -> problem("mobile.error.meeting_busy")
                    event.status == 401 -> problem("mobile.error.meeting_unknown_app")
                    !heard -> problem("mobile.error.meeting_unreachable")
                    else -> problem("mobile.error.meeting_closed")
                }
            }
            heard = true
            val text = event as String
            if (text.toByteArray().size > MAX_MESSAGE) throw problem("mobile.error.meeting_closed")
            val message = runCatching { AgentJson.parseToJsonElement(text) as JsonObject }
                .getOrElse { throw problem("mobile.error.meeting_closed") }
            when (message.text("type")) {
                "offline" -> throw problem("mobile.error.meeting_offline")
                "paused" -> throw NoWayException(paused(message.text("until")))
                "busy" -> throw problem("mobile.error.meeting_busy")
                "bye" -> throw problem("mobile.error.meeting_refused")
                "unknown_app" -> throw problem("mobile.error.meeting_unknown_app")
            }
            return message
        }
        try {
            val welcome = next()
            val session = welcome.text("session")
            if (welcome.text("type") != "welcome" || session == null || !SESSION.matches(session)) {
                throw problem("mobile.error.meeting_unexpected")
            }
            val pc = rtc.peer(iceServers(welcome["iceServers"]))
            peer = pc
            if (closed) throw NoWayException(AgentException.Unreachable()) // closed meanwhile: open() frees it
            val offer = pc.offer(left()) ?: throw problem("mobile.error.meeting_no_answer")
            val signedIn = token()
            ws.send(buildJsonObject {
                put("type", "offer")
                put("sdp", offer)
                // Without it the PC answers with relay candidates only.
                if (signedIn != null) put("direct", directProof(sha256(signedIn.toByteArray()), offer))
            }.toString())
            var answer = next()
            while (answer.text("type") != "answer") answer = next()
            val sdp = checkAnswer(answer, session, offer, ca)
            if (!pc.answer(sdp, left())) throw problem("mobile.error.meeting_no_answer")
        } finally {
            // Only the offer and answer go through the meeting point.
            ws.close(1000, null)
        }
        val listening = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
        server = listening
        if (closed) throw NoWayException(AgentException.Unreachable())
        thread(isDaemon = true, name = "meeting-point") { accept(listening) }
        port = listening.localPort
        return port
    }

    private class Closed(val status: Int?)

    /** The PC takes [MAX_CHANNELS] connections per app this way; one more
     * waits until one of those closes. */
    private fun accept(listening: ServerSocket) {
        val slots = Semaphore(MAX_CHANNELS)
        while (!closed) {
            if (!slots.tryAcquire(1, TimeUnit.SECONDS)) continue
            val socket = try {
                listening.accept()
            } catch (e: IOException) {
                return
            }
            thread(isDaemon = true, name = "meeting-point-channel") {
                try {
                    bridge(socket)
                } finally {
                    slots.release()
                }
            }
        }
    }

    /** One connection to the port, joined to a new data channel. */
    private fun bridge(socket: Socket) {
        socket.use {
            val pc = peer ?: return
            val toApp = LinkedBlockingQueue<ByteArray>()
            val unwritten = AtomicLong()
            val ended = ByteArray(0)
            val gone = AtomicBoolean()
            val channel = pc.channel(CHANNEL_MILLIS, { data ->
                // The PC sent more than this phone could take in.
                if (unwritten.addAndGet(data.size.toLong()) > WRITE_HIGH) runCatching { socket.close() } else toApp.put(data)
            }, {
                gone.set(true)
                toApp.put(ended)
            }) ?: return
            thread(isDaemon = true, name = "meeting-point-write") {
                try {
                    val out = socket.getOutputStream()
                    while (true) {
                        val data = toApp.take()
                        if (data === ended) break
                        out.write(data)
                        unwritten.addAndGet(-data.size.toLong())
                    }
                } catch (e: IOException) {
                    // The app closed its side.
                } finally {
                    runCatching { socket.close() }
                    runCatching { channel.close() }
                }
            }
            try {
                val input = socket.getInputStream()
                val buffer = ByteArray(READ_SIZE)
                while (true) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    while (channel.buffered > SEND_HIGH && !closed && !gone.get()) Thread.sleep(10)
                    if (!channel.send(buffer.copyOf(read))) break
                }
            } catch (e: IOException) {
                // Closed by the other side.
            } finally {
                runCatching { channel.close() }
            }
        }
    }

    companion object {
        const val OPEN_MILLIS = 20_000L // the meeting point, the offer, the answer and WebRTC connecting
        const val CHANNEL_MILLIS = 15_000L // one new data channel opening
        const val MAX_CHANNELS = 6 // agent/meetingpoint.py
        const val MAX_MESSAGE = 16 * 1024 // the meeting point closes the socket over this
        const val READ_SIZE = 16 * 1024 // one data channel message (agent/databridge.py)
        const val SEND_HIGH = 1024 * 1024L
        const val WRITE_HIGH = 2 * 1024 * 1024L
        const val SIGNED_AS = "commandblock-webrtc-v1"
        const val DIRECT_AS = "commandblock-direct-v1"
        const val MEETING_AS = "commandblock-meeting-v1"
        private val SESSION = Regex("^[0-9a-f]{32}$")
        private val TIME = DateTimeFormatter.ofPattern("HH:mm")

        private fun problem(key: String) = NoWayException(AgentException.MeetingPoint(key))

        private fun JsonObject.text(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content

        internal fun sha256(data: ByteArray): String =
            MessageDigest.getInstance("SHA-256").digest(data).joinToString("") { "%02x".format(it) }

        /** HMAC-SHA256 of the offer, keyed with the session's token hash (agent/security/auth.py direct_proof). */
        internal fun directProof(tokenHash: String, offer: String): String {
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(tokenHash.toByteArray(), "HmacSHA256"))
            val message = "$DIRECT_AS\n${sha256(offer.toByteArray())}"
            return mac.doFinal(message.toByteArray()).joinToString("") { "%02x".format(it) }
        }

        /** The app key: HMAC-SHA256 keyed with [digest] (agent/security/auth.py meeting_key). */
        internal fun meetingKey(digest: String): String {
            val mac = Mac.getInstance("HmacSHA256")
            // Java refuses an empty key. HMAC pads a short key with zeros to 64 bytes,
            // so 64 zero bytes give the same answer as Python's empty key.
            val secret = digest.toByteArray().takeIf { it.isNotEmpty() } ?: ByteArray(64)
            mac.init(SecretKeySpec(secret, "HmacSHA256"))
            return mac.doFinal(MEETING_AS.toByteArray()).joinToString("") { "%02x".format(it) }
        }

        /** "Paused until 23:00" in this phone's time, or "for today" when the time can't be read. */
        internal fun paused(until: String?, zone: ZoneId = ZoneId.systemDefault()): AgentException.MeetingPoint = try {
            val at = OffsetDateTime.parse(until.orEmpty()).atZoneSameInstant(zone)
            AgentException.MeetingPoint("mobile.error.meeting_paused", at.format(TIME))
        } catch (e: DateTimeParseException) {
            AgentException.MeetingPoint("mobile.error.meeting_paused_today")
        }

        /** The servers the meeting point gave, at most 4 with at most 8
         * STUN/TURN addresses each; never a default server. */
        internal fun iceServers(raw: Any?): List<IceServer> = (raw as? JsonArray).orEmpty().take(4).mapNotNull { item ->
            val entry = item as? JsonObject ?: return@mapNotNull null
            val urls = when (val given = entry["urls"]) {
                is JsonPrimitive -> listOf(given)
                is JsonArray -> given
                else -> emptyList()
            }.mapNotNull { (it as? JsonPrimitive)?.takeIf { url -> url.isString }?.content }
                .filter { it.substringBefore(':', "") in setOf("stun", "turn", "turns") }
            if (urls.isEmpty()) null else IceServer(urls.take(8), entry.text("username"), entry.text("credential"))
        }

        /** The answer's SDP, once it is sure the PC whose CA has the SHA-256
         * [ca] signed it for this session and this offer. An answer from
         * anything else counts as a changed certificate. */
        internal fun checkAnswer(answer: JsonObject, session: String, offer: String, ca: String): String {
            val wrong = NoWayException(AgentException.CertificateChanged(null))
            val sdp = answer.text("sdp") ?: throw wrong
            val (der, signature) = runCatching {
                Base64.getDecoder().decode(answer.text("ca").orEmpty()) to Base64.getDecoder().decode(answer.text("signature").orEmpty())
            }.getOrElse { throw wrong }
            if (sha256(der) != ca.lowercase()) throw wrong
            val key = runCatching {
                CertificateFactory.getInstance("X.509").generateCertificate(ByteArrayInputStream(der)).publicKey
            }.getOrNull() as? RSAPublicKey ?: throw wrong
            val signed = "$SIGNED_AS\n$session\n${sha256(offer.toByteArray())}\n$sdp"
            val good = runCatching {
                Signature.getInstance("SHA256withRSA").run {
                    initVerify(key)
                    update(signed.toByteArray())
                    verify(signature)
                }
            }.getOrDefault(false)
            if (!good) throw wrong
            return sdp
        }
    }
}
