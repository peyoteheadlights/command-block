package io.github.peyoteheadlights.mcsc

import android.content.Context
import io.github.peyoteheadlights.mcsc.core.IceServer
import io.github.peyoteheadlights.mcsc.core.Rtc
import io.github.peyoteheadlights.mcsc.core.RtcChannel
import io.github.peyoteheadlights.mcsc.core.RtcPeer
import java.io.IOException
import java.nio.ByteBuffer
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import org.webrtc.DataChannel
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStream
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription

/** The meeting point's way on a real phone: Google's WebRTC (the webrtc-sdk
 * build), data channels only, no camera or microphone. */
class WebRtc(context: Context) : Rtc {
    private val app = context.applicationContext

    // Loaded the first time the meeting point is needed, not when the app starts.
    private val factory: PeerConnectionFactory by lazy {
        PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(app).createInitializationOptions())
        PeerConnectionFactory.builder().createPeerConnectionFactory()
    }

    override fun peer(iceServers: List<IceServer>): RtcPeer = Peer(factory, iceServers)

    private class Peer(factory: PeerConnectionFactory, iceServers: List<IceServer>) : RtcPeer {
        private val gathered = CountDownLatch(1)
        private val channels = CopyOnWriteArrayList<Opened>()
        private var probe: Opened? = null
        @Volatile private var state = PeerConnection.PeerConnectionState.NEW
        private var disposed = false // guarded by this: a freed connection crashes the app when used

        private val connection: PeerConnection = factory.createPeerConnection(
            PeerConnection.RTCConfiguration(
                iceServers.map { server ->
                    PeerConnection.IceServer.builder(server.urls).apply {
                        server.username?.let { setUsername(it) }
                        server.credential?.let { setPassword(it) }
                    }.createIceServer()
                },
            ),
            object : PeerConnection.Observer {
                override fun onIceGatheringChange(change: PeerConnection.IceGatheringState) {
                    if (change == PeerConnection.IceGatheringState.COMPLETE) gathered.countDown()
                }

                override fun onConnectionChange(change: PeerConnection.PeerConnectionState) {
                    state = change
                }

                override fun onSignalingChange(change: PeerConnection.SignalingState) = Unit
                override fun onIceConnectionChange(change: PeerConnection.IceConnectionState) = Unit
                override fun onIceConnectionReceivingChange(receiving: Boolean) = Unit
                override fun onIceCandidate(candidate: IceCandidate) = Unit
                override fun onIceCandidatesRemoved(candidates: Array<out IceCandidate>) = Unit
                override fun onAddStream(stream: MediaStream) = Unit
                override fun onRemoveStream(stream: MediaStream) = Unit
                override fun onDataChannel(channel: DataChannel) = Unit // only the phone opens channels
                override fun onRenegotiationNeeded() = Unit
            },
        ) ?: throw IOException("WebRTC could not start")

        override val connected: Boolean get() = state == PeerConnection.PeerConnectionState.CONNECTED

        override fun offer(timeoutMillis: Long): String? {
            val until = System.currentTimeMillis() + timeoutMillis
            probe = open({}, {}) ?: return null // WebRTC needs a channel to put data channels in the offer
            val made = step(until) { connection.createOffer(it, MediaConstraints()) } as? SessionDescription ?: return null
            step(until) { connection.setLocalDescription(it, made) } ?: return null
            // Every candidate goes in the one offer: the meeting point passes only one message each way.
            if (!gathered.await(left(until), TimeUnit.MILLISECONDS)) return null
            return live { connection.localDescription?.description }
        }

        override fun answer(sdp: String, timeoutMillis: Long): Boolean {
            val until = System.currentTimeMillis() + timeoutMillis
            val first = probe ?: return false
            step(until) { connection.setRemoteDescription(it, SessionDescription(SessionDescription.Type.ANSWER, sdp)) } ?: return false
            val up = first.opened.await(left(until), TimeUnit.MILLISECONDS)
            first.close()
            return up
        }

        override fun channel(timeoutMillis: Long, onMessage: (ByteArray) -> Unit, onClose: () -> Unit): RtcChannel? {
            if (!connected) return null
            val made = open(onMessage, onClose) ?: return null
            if (made.opened.await(timeoutMillis, TimeUnit.MILLISECONDS)) return made
            made.close()
            return null
        }

        override fun close() {
            synchronized(this) {
                if (disposed) return
                disposed = true
                connection.dispose() // closes the connection and every channel in it
            }
            channels.forEach { it.dispose() }
        }

        /** Runs [use] unless the connection is already freed (then null). */
        private fun <T> live(use: () -> T?): T? = synchronized(this) { if (disposed) null else use() }

        /** A new "api" channel (agent/databridge.py opens one TCP connection for each). */
        private fun open(onMessage: (ByteArray) -> Unit, onClose: () -> Unit): Opened? = live {
            connection.createDataChannel("api", DataChannel.Init())?.let { Opened(it, onMessage, onClose) { gone -> channels -= gone }.also { made -> channels += made } }
        }

        /** Runs one of WebRTC's offer/answer steps and waits for it.
         * Null when it fails or takes too long; else what it made (Unit for a set). */
        private fun step(until: Long, start: (SdpObserver) -> Unit): Any? {
            val done = CountDownLatch(1)
            var result: Any? = null
            live { start(object : SdpObserver {
                override fun onCreateSuccess(made: SessionDescription) {
                    result = made
                    done.countDown()
                }

                override fun onSetSuccess() {
                    result = Unit
                    done.countDown()
                }

                override fun onCreateFailure(error: String?) = done.countDown()
                override fun onSetFailure(error: String?) = done.countDown()
            }) } ?: return null
            return if (done.await(left(until), TimeUnit.MILLISECONDS)) result else null
        }

        private fun left(until: Long) = maxOf(0, until - System.currentTimeMillis())
    }

    private class Opened(
        val channel: DataChannel,
        onMessage: (ByteArray) -> Unit,
        private val onClose: () -> Unit,
        private val forget: (Opened) -> Unit,
    ) : RtcChannel {
        val opened = CountDownLatch(1)
        private val ended = AtomicBoolean()
        private var freed = false // guarded by this: a freed channel crashes the app when used

        init {
            // The observer never takes the lock: dispose() can wait for it to return.
            channel.registerObserver(object : DataChannel.Observer {
                override fun onBufferedAmountChange(previous: Long) = Unit

                override fun onStateChange() {
                    when (runCatching { channel.state() }.getOrNull()) {
                        DataChannel.State.OPEN -> opened.countDown()
                        DataChannel.State.CLOSED -> if (ended.compareAndSet(false, true)) onClose()
                        else -> Unit
                    }
                }

                override fun onMessage(buffer: DataChannel.Buffer) {
                    val data = ByteArray(buffer.data.remaining())
                    buffer.data.get(data)
                    onMessage(data)
                }
            })
        }

        /** Runs [use] unless the channel is already freed (then null). */
        private fun <T> live(use: () -> T): T? = synchronized(this) { if (freed) null else runCatching(use).getOrNull() }

        override val buffered: Long get() = live { channel.bufferedAmount() } ?: 0L

        override fun send(data: ByteArray): Boolean = live { channel.send(DataChannel.Buffer(ByteBuffer.wrap(data), true)) } ?: false

        override fun close() = dispose(closeFirst = true)

        /** Frees the channel (after the connection is gone, there is nothing
         * left to close); the bridge hears it closed. */
        fun dispose(closeFirst: Boolean = false) {
            synchronized(this) {
                if (freed) return
                freed = true
                runCatching {
                    if (closeFirst) channel.close()
                    channel.unregisterObserver()
                    channel.dispose()
                }
            }
            forget(this)
            if (ended.compareAndSet(false, true)) onClose()
        }
    }
}
