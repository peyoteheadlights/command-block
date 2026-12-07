package io.github.peyoteheadlights.mcsc.core

import java.io.IOException
import java.net.InetAddress
import java.net.Socket
import java.security.MessageDigest
import java.security.Signature
import java.util.Base64
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HeldCertificate

/** A pretend meeting point (relay/ in the repo) with a PC behind it whose own CA is [ca]. */
class FakeMeetingPoint(private val ca: HeldCertificate) : AutoCloseable {
    val server = MockWebServer().apply { start(InetAddress.getByName("127.0.0.1"), 0) }
    val url: String get() = "ws://127.0.0.1:${server.port}"

    /** The PC answers [offer] (the default: as the real agent does). */
    fun serve(
        first: String = WELCOME,
        reply: (offer: String) -> String? = { answer(it) },
    ) {
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                webSocket.send(first)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                val offer = (AgentJson.parseToJsonElement(text) as JsonObject)["sdp"]!!.jsonPrimitive.content
                reply(offer)?.let { webSocket.send(it) }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, null)
            }
        }))
    }

    /** An answer signed as agent/meetingpoint.py signs one, by [signer] for [forOffer]. */
    fun answer(forOffer: String, signer: HeldCertificate = ca, session: String = SESSION, sentCa: HeldCertificate = signer): String {
        val hash = MessageDigest.getInstance("SHA-256").digest(forOffer.toByteArray()).joinToString("") { "%02x".format(it) }
        val signature = Signature.getInstance("SHA256withRSA").run {
            initSign(signer.keyPair.private)
            update("${MeetingPointTunnel.SIGNED_AS}\n$session\n$hash\n$ANSWER".toByteArray())
            sign()
        }
        val b64 = Base64.getEncoder()
        return """{"type":"answer","sdp":"$ANSWER","ca":"${b64.encodeToString(sentCa.certificate.encoded)}","signature":"${b64.encodeToString(signature)}"}"""
    }

    override fun close() = server.shutdown()

    companion object {
        const val SESSION = "0123456789abcdef0123456789abcdef"
        const val ANSWER = "v=0 answer"
        const val WELCOME = """{"type":"welcome","session":"$SESSION","iceServers":[{"urls":"stun:stun.example.org:3478"}]}"""
    }
}

/** WebRTC stand-in: each data channel is a plain TCP connection to the
 * port [target] gives, as the agent's side of the bridge makes one. */
class FakeRtc(private val target: () -> Int) : Rtc {
    val channels = AtomicInteger()
    val iceServers = CopyOnWriteArrayList<List<IceServer>>()
    @Volatile var answered: String? = null

    override fun peer(iceServers: List<IceServer>): RtcPeer {
        this.iceServers += iceServers
        return Peer()
    }

    private inner class Peer : RtcPeer {
        @Volatile private var up = false
        private val sockets = CopyOnWriteArrayList<Socket>()

        override fun offer(timeoutMillis: Long) = OFFER

        override fun answer(sdp: String, timeoutMillis: Long): Boolean {
            answered = sdp
            up = true
            return true
        }

        override val connected: Boolean get() = up

        override fun channel(timeoutMillis: Long, onMessage: (ByteArray) -> Unit, onClose: () -> Unit): RtcChannel? {
            if (!up) return null
            val socket = Socket("127.0.0.1", target())
            sockets += socket
            channels.incrementAndGet()
            thread(isDaemon = true) {
                try {
                    val buffer = ByteArray(16 * 1024)
                    while (true) {
                        val read = socket.getInputStream().read(buffer)
                        if (read < 0) break
                        onMessage(buffer.copyOf(read))
                    }
                } catch (e: IOException) {
                    // closed
                } finally {
                    socket.close()
                    onClose()
                }
            }
            return object : RtcChannel {
                override val buffered = 0L

                override fun send(data: ByteArray) = try {
                    socket.getOutputStream().write(data)
                    true
                } catch (e: IOException) {
                    false
                }

                override fun close() = socket.close()
            }
        }

        override fun close() {
            up = false
            sockets.forEach { it.close() }
        }
    }

    companion object {
        const val OFFER = "v=0 offer"
    }
}
