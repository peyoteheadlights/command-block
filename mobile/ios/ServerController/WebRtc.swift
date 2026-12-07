import Core
import Foundation
import LiveKitWebRTC

/// The meeting point's way on a real phone: LiveKit's build of Google's
/// WebRTC, data channels only, no camera or microphone.
final class WebRtc: Rtc {
    // Made the first time the meeting point is needed, not when the app starts.
    private static let factory: LKRTCPeerConnectionFactory = {
        LKRTCInitializeSSL()
        return LKRTCPeerConnectionFactory()
    }()

    func peer(_ iceServers: [IceServer]) throws -> RtcPeer {
        let configuration = LKRTCConfiguration()
        configuration.iceServers = iceServers.map {
            LKRTCIceServer(urlStrings: $0.urls, username: $0.username, credential: $0.credential)
        }
        let constraints = LKRTCMediaConstraints(mandatoryConstraints: nil, optionalConstraints: nil)
        guard let connection = WebRtc.factory.peerConnection(with: configuration, constraints: constraints, delegate: nil) else {
            throw URLError(.cannotConnectToHost)
        }
        return Peer(connection)
    }
}

/// One-time event that can be waited for.
private final class Latch: @unchecked Sendable {
    private let lock = NSLock()
    private var released = false
    private var waiting: [() -> Void] = []

    func release() {
        lock.lock()
        released = true
        let run = waiting
        waiting = []
        lock.unlock()
        run.forEach { $0() }
    }

    /// True once released; false when `timeout` seconds pass first.
    func wait(_ timeout: TimeInterval) async -> Bool {
        let up: Bool? = await within(timeout) { done in
            lock.lock()
            if released {
                lock.unlock()
                done(true)
            } else {
                waiting.append { done(true) }
                lock.unlock()
            }
        }
        return up ?? false
    }
}

/// Starts something that ends by calling `done`; nil when it doesn't in
/// `timeout` seconds. Only the first answer counts.
private func within<T>(_ timeout: TimeInterval, _ start: (@escaping (T?) -> Void) -> Void) async -> T? {
    await withCheckedContinuation { (continuation: CheckedContinuation<T?, Never>) in
        let lock = NSLock()
        var finished = false
        let done: (T?) -> Void = { value in
            lock.lock()
            let first = !finished
            finished = true
            lock.unlock()
            if first { continuation.resume(returning: value) }
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + max(timeout, 0)) { done(nil) }
        start(done)
    }
}

private func left(_ until: Date) -> TimeInterval { max(0, until.timeIntervalSinceNow) }

/// WebRTC calls its delegates on its own thread and may wait for them, so
/// the lock is never held while calling into WebRTC.
private final class Peer: NSObject, RtcPeer, LKRTCPeerConnectionDelegate, @unchecked Sendable {
    private let connection: LKRTCPeerConnection
    private let gathered = Latch()
    private let lock = NSLock()
    private var state = LKRTCPeerConnectionState.new
    private var closed = false
    private var probe: Opened?
    private var channels: [ObjectIdentifier: Opened] = [:]

    init(_ connection: LKRTCPeerConnection) {
        self.connection = connection
        super.init()
        connection.delegate = self
    }

    var connected: Bool {
        lock.lock()
        defer { lock.unlock() }
        return state == .connected
    }

    func offer(timeout: TimeInterval) async -> String? {
        let until = Date().addingTimeInterval(timeout)
        // WebRTC needs a channel to put data channels in the offer.
        guard let first = open(onMessage: { _ in }, onClose: {}) else { return nil }
        lock.lock()
        probe = first
        lock.unlock()
        let constraints = LKRTCMediaConstraints(mandatoryConstraints: nil, optionalConstraints: nil)
        let made: LKRTCSessionDescription? = await within(left(until)) { done in
            connection.offer(for: constraints) { description, _ in done(description) }
        }
        guard let made = made else { return nil }
        let set: Bool? = await within(left(until)) { done in
            connection.setLocalDescription(made) { error in done(error == nil ? true : nil) }
        }
        guard set != nil else { return nil }
        // Every candidate goes in the one offer: the meeting point passes only one message each way.
        guard await gathered.wait(left(until)) else { return nil }
        return connection.localDescription?.sdp
    }

    func answer(_ sdp: String, timeout: TimeInterval) async -> Bool {
        let until = Date().addingTimeInterval(timeout)
        lock.lock()
        let first = probe
        lock.unlock()
        guard let first = first else { return false }
        let description = LKRTCSessionDescription(type: .answer, sdp: sdp)
        let set: Bool? = await within(left(until)) { done in
            connection.setRemoteDescription(description) { error in done(error == nil ? true : nil) }
        }
        guard set != nil else { return false }
        let up = await first.opened.wait(left(until))
        first.close()
        return up
    }

    func channel(timeout: TimeInterval, onMessage: @escaping (Data) -> Void, onClose: @escaping () -> Void) async -> RtcChannel? {
        guard connected, let made = open(onMessage: onMessage, onClose: onClose) else { return nil }
        if await made.opened.wait(timeout) { return made }
        made.close()
        return nil
    }

    func close() {
        lock.lock()
        if closed {
            lock.unlock()
            return
        }
        closed = true
        let all = Array(channels.values)
        lock.unlock()
        connection.close() // closes every channel in it
        all.forEach { $0.end() }
    }

    /// A new "api" channel (agent/databridge.py opens one TCP connection for each).
    private func open(onMessage: @escaping (Data) -> Void, onClose: @escaping () -> Void) -> Opened? {
        lock.lock()
        let gone = closed
        lock.unlock()
        if gone { return nil }
        guard let channel = connection.dataChannel(forLabel: "api", configuration: LKRTCDataChannelConfiguration()) else { return nil }
        let made = Opened(channel, onMessage: onMessage, onClose: onClose) { [weak self] ended in
            guard let self = self else { return }
            self.lock.lock()
            self.channels[ObjectIdentifier(ended)] = nil
            self.lock.unlock()
        }
        lock.lock()
        let late = closed
        if !late { channels[ObjectIdentifier(made)] = made }
        lock.unlock()
        if late {
            made.close()
            return nil
        }
        return made
    }

    func peerConnection(_: LKRTCPeerConnection, didChange state: LKRTCPeerConnectionState) {
        lock.lock()
        self.state = state
        lock.unlock()
    }

    func peerConnection(_: LKRTCPeerConnection, didChange state: LKRTCIceGatheringState) {
        if state == .complete { gathered.release() }
    }

    func peerConnection(_: LKRTCPeerConnection, didChange _: LKRTCSignalingState) {}
    func peerConnection(_: LKRTCPeerConnection, didAdd _: LKRTCMediaStream) {}
    func peerConnection(_: LKRTCPeerConnection, didRemove _: LKRTCMediaStream) {}
    func peerConnectionShouldNegotiate(_: LKRTCPeerConnection) {}
    func peerConnection(_: LKRTCPeerConnection, didChange _: LKRTCIceConnectionState) {}
    func peerConnection(_: LKRTCPeerConnection, didGenerate _: LKRTCIceCandidate) {}
    func peerConnection(_: LKRTCPeerConnection, didRemove _: [LKRTCIceCandidate]) {}
    func peerConnection(_: LKRTCPeerConnection, didOpen _: LKRTCDataChannel) {} // only the phone opens channels
}

private final class Opened: NSObject, RtcChannel, LKRTCDataChannelDelegate, @unchecked Sendable {
    let opened = Latch()
    private let channel: LKRTCDataChannel
    private let onMessage: (Data) -> Void
    private let onClose: () -> Void
    private let forget: (Opened) -> Void
    private let lock = NSLock()
    private var ended = false

    init(_ channel: LKRTCDataChannel, onMessage: @escaping (Data) -> Void, onClose: @escaping () -> Void, forget: @escaping (Opened) -> Void) {
        self.channel = channel
        self.onMessage = onMessage
        self.onClose = onClose
        self.forget = forget
        super.init()
        channel.delegate = self
        if channel.readyState == .open { opened.release() }
    }

    var buffered: Int { Int(channel.bufferedAmount) }

    func send(_ data: Data) -> Bool {
        guard channel.readyState == .open else { return false }
        return channel.sendData(LKRTCDataBuffer(data: data, isBinary: true))
    }

    func close() {
        channel.close()
        end()
    }

    /// Tells the bridge the channel is gone, once.
    func end() {
        lock.lock()
        let first = !ended
        ended = true
        lock.unlock()
        guard first else { return }
        forget(self)
        onClose()
    }

    func dataChannelDidChangeState(_ channel: LKRTCDataChannel) {
        switch channel.readyState {
        case .open: opened.release()
        case .closed: end()
        default: break
        }
    }

    func dataChannel(_: LKRTCDataChannel, didReceiveMessageWith buffer: LKRTCDataBuffer) {
        onMessage(buffer.data)
    }
}
