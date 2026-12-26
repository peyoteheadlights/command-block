import CryptoKit
import Foundation
import Network
import Security

/// A STUN or TURN server the meeting point gave for one connection.
public struct IceServer: Equatable, Sendable {
    public let urls: [String]
    public let username: String?
    public let credential: String?

    public init(urls: [String], username: String?, credential: String?) {
        self.urls = urls
        self.username = username
        self.credential = credential
    }
}

/// WebRTC, as the meeting point's way needs it. The app gives the real one;
/// tests give a stand-in, so Core needs no WebRTC library.
public protocol Rtc: AnyObject {
    func peer(_ iceServers: [IceServer]) throws -> RtcPeer
}

/// One WebRTC connection to the PC.
public protocol RtcPeer: AnyObject {
    /// Makes a data channel (WebRTC needs one to make an offer) and the
    /// offer, with every candidate already in it. Nil when it isn't ready in time.
    func offer(timeout: TimeInterval) async -> String?
    /// Takes the PC's answer and waits for the first data channel to open,
    /// then closes that channel. False when it doesn't open in time.
    func answer(_ sdp: String, timeout: TimeInterval) async -> Bool
    /// A new data channel named "api", once it is open; nil when it doesn't
    /// open in time. `onMessage` gets what the PC sends; `onClose` is called once.
    func channel(timeout: TimeInterval, onMessage: @escaping (Data) -> Void, onClose: @escaping () -> Void) async -> RtcChannel?
    var connected: Bool { get }
    func close()
}

public protocol RtcChannel: AnyObject {
    /// Bytes sent but not yet gone out.
    var buffered: Int { get }
    /// False once the channel is closed.
    func send(_ data: Data) -> Bool
    func close()
}

/// The meeting point's socket, as the tunnel uses it; tests give a stand-in.
public protocol Signalling: AnyObject {
    /// The next text message. Throws `SignalClosed` once the socket is closed.
    func receive() async throws -> String
    func send(_ text: String) async throws
    func close()
}

public struct SignalClosed: Error {
    /// The HTTP status when the meeting point refused the socket.
    public let status: Int?

    public init(status: Int?) {
        self.status = status
    }
}

/// A WebSocket to the meeting point, checked like any https address.
final class WebSocketSignalling: Signalling {
    private let session: URLSession
    private let task: URLSessionWebSocketTask

    init(request: URLRequest, configuration: URLSessionConfiguration) {
        session = URLSession(configuration: configuration)
        task = session.webSocketTask(with: request)
        task.resume()
    }

    func receive() async throws -> String {
        do {
            switch try await task.receive() {
            case .string(let text): return text
            case .data(let data): return String(decoding: data, as: UTF8.self)
            @unknown default: return ""
            }
        } catch {
            throw SignalClosed(status: (task.response as? HTTPURLResponse)?.statusCode)
        }
    }

    func send(_ text: String) async throws {
        try await task.send(.string(text))
    }

    func close() {
        task.cancel(with: .normalClosure, reason: nil)
        session.invalidateAndCancel()
    }
}

/// The way to a PC through the meeting point (agent/meetingclient.py does the
/// same on the desktop). It sends one WebRTC offer to the meeting point for
/// this PC's id and checks the answer was signed by the PC's own CA (`ca`,
/// from the pairing link) for exactly this offer. Then `open` gives a port on
/// 127.0.0.1: each connection to it gets its own data channel to the PC, and
/// the app's pinned HTTPS runs inside it. Never logs offers, answers or candidates.
public final class MeetingPointTunnel: @unchecked Sendable {
    public static let openWait: TimeInterval = 20 // the meeting point, the offer, the answer and WebRTC connecting
    public static let channelWait: TimeInterval = 15 // one new data channel opening
    public static let maxChannels = 6 // agent/meetingpoint.py
    public static let maxMessage = 16 * 1024 // the meeting point closes the socket over this
    public static let readSize = 16 * 1024 // one data channel message (agent/databridge.py)
    public static let sendHigh = 1024 * 1024
    public static let writeHigh = 2 * 1024 * 1024
    public static let signedAs = "commandblock-webrtc-v1"
    public static let directAs = "commandblock-direct-v1"
    public static let meetingAs = "commandblock-meeting-v1"

    private let url: URL?
    private let ca: String
    private let rtc: Rtc
    private let openWait: TimeInterval
    private let token: () -> String? // the signed-in session's: proves who made the offer
    private let key: () -> String? // the digest the app key comes from (agent/security/auth.py meeting_digests)
    private let signalling: (URLRequest) -> Signalling
    private let lock = NSLock()
    private var peer: RtcPeer?
    private var socket: Signalling?
    private var bridge: Bridge?
    private var isClosed = false
    private var openPort = 0

    public init(
        meetingPoint: String,
        pcId: String,
        ca: String,
        rtc: Rtc,
        configuration: URLSessionConfiguration = .ephemeral,
        openWait: TimeInterval = MeetingPointTunnel.openWait,
        token: @escaping () -> String? = { nil },
        key: (() -> String?)? = nil,
        signalling: ((URLRequest) -> Signalling)? = nil
    ) {
        url = URL(string: "\(meetingPoint)/v1/pc/\(pcId)/app")
        self.ca = ca
        self.rtc = rtc
        self.openWait = openWait
        self.token = token
        self.key = key ?? { token().map { certificateFingerprint(der: Data($0.utf8)) } }
        self.signalling = signalling ?? { WebSocketSignalling(request: $0, configuration: configuration) }
    }

    /// The port on 127.0.0.1 that leads to the PC, once open.
    public var port: Int {
        lock.lock()
        defer { lock.unlock() }
        return openPort
    }

    public var working: Bool {
        lock.lock()
        defer { lock.unlock() }
        return !isClosed && peer?.connected == true
    }

    /// Connects and gives the port, or throws the `AgentError` saying why not.
    public func open() async throws -> Int {
        do {
            return try await start()
        } catch {
            close()
            // WebRTC failing to start is one more way that can't reach the PC.
            throw (error as? AgentError) ?? AgentError.unreachable
        }
    }

    public func close() {
        lock.lock()
        isClosed = true
        let oldBridge = bridge
        let oldPeer = peer
        let oldSocket = socket
        lock.unlock()
        oldSocket?.close() // ends a receive that is still waiting
        oldBridge?.close()
        oldPeer?.close()
    }

    private var closedNow: Bool {
        lock.lock()
        defer { lock.unlock() }
        return isClosed
    }

    private func start() async throws -> Int {
        guard let url = url, !closedNow else { throw AgentError.unreachable }
        let deadline = Date().addingTimeInterval(openWait)
        func left() -> TimeInterval { max(0, deadline.timeIntervalSinceNow) }
        // The app key: the meeting point only lets in apps the PC lists.
        var request = URLRequest(url: url)
        request.setValue("Bearer \(MeetingPointTunnel.meetingKey(digest: key() ?? ""))", forHTTPHeaderField: "Authorization")
        let ws = signalling(request)
        lock.lock()
        socket = ws
        lock.unlock()
        let wait = openWait
        // Out of time: closing the socket ends the receive that waits.
        let timer = Task {
            try await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            ws.close()
        }
        var heard = false
        func next() async throws -> [String: Any] {
            let text: String
            do {
                text = try await ws.receive()
            } catch {
                if left() <= 0 { throw MeetingPointTunnel.problem("mobile.error.meeting_no_answer") }
                if (error as? SignalClosed)?.status == 429 { throw MeetingPointTunnel.problem("mobile.error.meeting_busy") }
                if (error as? SignalClosed)?.status == 401 { throw MeetingPointTunnel.problem("mobile.error.meeting_unknown_app") }
                throw MeetingPointTunnel.problem(heard ? "mobile.error.meeting_closed" : "mobile.error.meeting_unreachable")
            }
            heard = true
            guard text.utf8.count <= MeetingPointTunnel.maxMessage,
                  let message = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any]
            else { throw MeetingPointTunnel.problem("mobile.error.meeting_closed") }
            switch message["type"] as? String {
            case "offline": throw MeetingPointTunnel.problem("mobile.error.meeting_offline")
            case "paused": throw MeetingPointTunnel.paused(message["until"])
            case "busy": throw MeetingPointTunnel.problem("mobile.error.meeting_busy")
            case "bye": throw MeetingPointTunnel.problem("mobile.error.meeting_refused")
            case "unknown_app": throw MeetingPointTunnel.problem("mobile.error.meeting_unknown_app")
            default: return message
            }
        }
        let pc: RtcPeer
        do {
            // Only the offer and answer go through the meeting point.
            defer {
                timer.cancel()
                ws.close()
            }
            let welcome = try await next()
            guard welcome["type"] as? String == "welcome",
                  let session = welcome["session"] as? String,
                  MeetingPointTunnel.isSession(session)
            else { throw MeetingPointTunnel.problem("mobile.error.meeting_unexpected") }
            pc = try rtc.peer(MeetingPointTunnel.iceServers(welcome["iceServers"]))
            lock.lock()
            peer = pc
            let gone = isClosed
            lock.unlock()
            if gone { throw AgentError.unreachable } // closed meanwhile: open() frees it
            guard let offer = await pc.offer(timeout: left()) else { throw MeetingPointTunnel.problem("mobile.error.meeting_no_answer") }
            var message = ["type": "offer", "sdp": offer]
            if let signedIn = token() {
                // Without it the PC answers with relay candidates only.
                message["direct"] = MeetingPointTunnel.directProof(tokenHash: certificateFingerprint(der: Data(signedIn.utf8)), offer: offer)
            }
            let sent = try JSONSerialization.data(withJSONObject: message, options: [.sortedKeys])
            // A failed send shows up as a closed socket on the next receive.
            try? await ws.send(String(decoding: sent, as: UTF8.self))
            var answer = try await next()
            while answer["type"] as? String != "answer" { answer = try await next() }
            let sdp = try MeetingPointTunnel.checkAnswer(answer, session: session, offer: offer, ca: ca)
            guard await pc.answer(sdp, timeout: left()) else { throw MeetingPointTunnel.problem("mobile.error.meeting_no_answer") }
        }
        let made = Bridge(peer: pc)
        let port = try await made.start()
        lock.lock()
        let gone = isClosed
        if !gone {
            bridge = made
            openPort = port
        }
        lock.unlock()
        if gone {
            made.close()
            throw AgentError.unreachable
        }
        return port
    }

    static func problem(_ key: String) -> AgentError {
        .meetingPoint(key: key)
    }

    static func isSession(_ text: String) -> Bool {
        text.count == 32 && text.allSatisfy { "0123456789abcdef".contains($0) }
    }

    /// "Paused until 23:00" in this phone's time, or "for today" when the time can't be read.
    static func paused(_ until: Any?, zone: TimeZone = .current) -> AgentError {
        let text = until as? String ?? ""
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        let fraction = ISO8601DateFormatter()
        fraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard let at = plain.date(from: text) ?? fraction.date(from: text) else {
            return .meetingPoint(key: "mobile.error.meeting_paused_today")
        }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = zone
        format.dateFormat = "HH:mm"
        return .meetingPoint(key: "mobile.error.meeting_paused", time: format.string(from: at))
    }

    /// The servers the meeting point gave, at most 4 with at most 8
    /// STUN/TURN addresses each; never a default server.
    static func iceServers(_ raw: Any?) -> [IceServer] {
        guard let list = raw as? [Any] else { return [] }
        return list.prefix(4).compactMap { item in
            guard let entry = item as? [String: Any] else { return nil }
            let given: [Any] = (entry["urls"] as? String).map { [$0] } ?? (entry["urls"] as? [Any]) ?? []
            let urls = given.compactMap { $0 as? String }.filter { url in
                guard let colon = url.firstIndex(of: ":") else { return false }
                return ["stun", "turn", "turns"].contains(String(url[..<colon]))
            }
            if urls.isEmpty { return nil }
            return IceServer(urls: Array(urls.prefix(8)), username: entry["username"] as? String, credential: entry["credential"] as? String)
        }
    }

    /// The app key: HMAC-SHA256 of `meetingAs`, keyed with the digest (agent/security/auth.py meeting_key).
    static func meetingKey(digest: String) -> String {
        let mac = HMAC<SHA256>.authenticationCode(for: Data(meetingAs.utf8), using: SymmetricKey(data: Data(digest.utf8)))
        return mac.map { String(format: "%02x", $0) }.joined()
    }

    /// HMAC-SHA256 of the offer, keyed with the session's token hash (agent/security/auth.py direct_proof).
    static func directProof(tokenHash: String, offer: String) -> String {
        let message = "\(directAs)\n\(certificateFingerprint(der: Data(offer.utf8)))"
        let mac = HMAC<SHA256>.authenticationCode(for: Data(message.utf8), using: SymmetricKey(data: Data(tokenHash.utf8)))
        return mac.map { String(format: "%02x", $0) }.joined()
    }

    /// The answer's SDP, once it is sure the PC whose CA has the SHA-256
    /// `ca` signed it for this session and this offer. An answer from
    /// anything else counts as a changed certificate.
    static func checkAnswer(_ answer: [String: Any], session: String, offer: String, ca: String) throws -> String {
        let wrong = AgentError.certificateChanged(presented: nil)
        guard let sdp = answer["sdp"] as? String,
              let der = (answer["ca"] as? String).flatMap({ Data(base64Encoded: $0) }),
              let signature = (answer["signature"] as? String).flatMap({ Data(base64Encoded: $0) }),
              certificateFingerprint(der: der) == ca.lowercased(),
              let certificate = SecCertificateCreateWithData(nil, der as CFData),
              let key = SecCertificateCopyKey(certificate)
        else { throw wrong }
        let signed = "\(signedAs)\n\(session)\n\(certificateFingerprint(der: Data(offer.utf8)))\n\(sdp)"
        guard SecKeyVerifySignature(key, .rsaSignatureMessagePKCS1v15SHA256, Data(signed.utf8) as CFData, signature as CFData, nil)
        else { throw wrong }
        return sdp
    }
}

/// The port on 127.0.0.1: each connection to it is joined to a new data
/// channel. The PC takes `maxChannels` of them per app; one more waits until
/// one of those closes. Everything but the WebRTC calls runs on `queue`.
final class Bridge: @unchecked Sendable {
    private final class Link {
        let connection: NWConnection
        var channel: RtcChannel?
        var unwritten = 0
        var gone = false // the PC closed the channel
        var done = false // the connection ended
        init(_ connection: NWConnection) {
            self.connection = connection
        }
    }

    private let peer: RtcPeer
    private let queue = DispatchQueue(label: "meeting-point")
    private var listener: NWListener?
    private var waiting: [NWConnection] = []
    private var links: [ObjectIdentifier: Link] = [:]
    private var closed = false

    init(peer: RtcPeer) {
        self.peer = peer
    }

    /// Listens on 127.0.0.1 and gives the port.
    func start() async throws -> Int {
        let parameters = NWParameters.tcp
        parameters.requiredInterfaceType = .loopback
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
        let listening = try NWListener(using: parameters)
        queue.sync { listener = listening }
        return try await withCheckedThrowingContinuation { continuation in
            let answered = Once()
            listening.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    if answered.first() { continuation.resume(returning: Int(listening.port?.rawValue ?? 0)) }
                case .failed, .cancelled, .waiting:
                    // Waiting would wait for a network change, but 127.0.0.1 has none.
                    if answered.first() {
                        listening.cancel()
                        continuation.resume(throwing: AgentError.unreachable)
                    }
                default:
                    break
                }
            }
            listening.newConnectionHandler = { [weak self] connection in self?.arrived(connection) }
            listening.start(queue: queue)
        }
    }

    func close() {
        queue.async {
            self.closed = true
            self.listener?.cancel()
            self.waiting.forEach { $0.cancel() }
            self.waiting.removeAll()
            self.links.values.forEach { $0.connection.cancel() }
        }
    }

    private func arrived(_ connection: NWConnection) {
        if closed {
            connection.cancel()
        } else if links.count < MeetingPointTunnel.maxChannels {
            serve(connection)
        } else {
            waiting.append(connection)
        }
    }

    private func serve(_ connection: NWConnection) {
        let link = Link(connection)
        links[ObjectIdentifier(link)] = link
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .failed, .waiting:
                connection.cancel()
            case .cancelled:
                self?.ended(link)
            default:
                break
            }
        }
        connection.start(queue: queue)
        let peer = self.peer
        Task {
            let channel = await peer.channel(timeout: MeetingPointTunnel.channelWait, onMessage: { [weak self] data in
                self?.queue.async { self?.toApp(link, data) }
            }, onClose: { [weak self] in
                self?.queue.async {
                    link.gone = true
                    // Everything the PC sent goes out first, then the end.
                    link.connection.send(content: nil, contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { _ in
                        link.connection.cancel()
                    })
                }
            })
            self.queue.async {
                guard let channel = channel else {
                    connection.cancel()
                    return
                }
                link.channel = channel
                if link.done {
                    channel.close()
                } else {
                    self.fromApp(link)
                }
            }
        }
    }

    private func toApp(_ link: Link, _ data: Data) {
        guard !link.done else { return }
        link.unwritten += data.count
        // The PC sent more than this phone could take in.
        if link.unwritten > MeetingPointTunnel.writeHigh {
            link.connection.cancel()
            return
        }
        link.connection.send(content: data, completion: .contentProcessed { [weak self] _ in
            self?.queue.async { link.unwritten -= data.count }
        })
    }

    private func fromApp(_ link: Link) {
        link.connection.receive(minimumIncompleteLength: 1, maximumLength: MeetingPointTunnel.readSize) { [weak self] data, _, isComplete, error in
            guard let self = self, let channel = link.channel else { return }
            let more = !isComplete && error == nil
            guard let data = data, !data.isEmpty else {
                if more { self.fromApp(link) } else { channel.close() }
                return
            }
            self.whenRoom(link, channel) {
                if !channel.send(data) {
                    link.connection.cancel()
                } else if more {
                    self.fromApp(link)
                } else {
                    channel.close()
                }
            }
        }
    }

    /// Runs `then` once the channel has sent most of what it holds.
    private func whenRoom(_ link: Link, _ channel: RtcChannel, then: @escaping () -> Void) {
        if channel.buffered > MeetingPointTunnel.sendHigh, !closed, !link.gone, !link.done {
            queue.asyncAfter(deadline: .now() + .milliseconds(10)) { self.whenRoom(link, channel, then: then) }
        } else {
            then()
        }
    }

    private func ended(_ link: Link) {
        guard !link.done else { return }
        link.done = true
        link.channel?.close()
        links[ObjectIdentifier(link)] = nil
        if !closed, !waiting.isEmpty {
            serve(waiting.removeFirst())
        }
    }
}

/// True for the first caller only, from any thread.
final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false

    func first() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if done { return false }
        done = true
        return true
    }
}
