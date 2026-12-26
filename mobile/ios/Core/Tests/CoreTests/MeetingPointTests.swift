import Network
import XCTest
@testable import Core

/// The meeting point's way, with a pretend meeting point and WebRTC. The
/// answers are signed as agent/meetingpoint.py signs them, by the CAs in CaPinTests.
final class MeetingPointTests: XCTestCase {
    static let session = "0123456789abcdef0123456789abcdef"
    static let welcome = #"{"type":"welcome","session":"0123456789abcdef0123456789abcdef","iceServers":[{"urls":"stun:stun.example.org:3478"}]}"#
    // Signatures over FakeRtc.offer and "v=0 answer": by the CA, by the other CA,
    // for another offer and for another session.
    static let signed = "FoqWa1gtDDKxYVzBLpH7fLLLsHNLXhXWTs3DsgdLSQJ25ZgFdlCSY7fMG4/ZLe59/yXUamV+oIiiN/1pYsXLpgWsUp68VqbuqUVg4VhY/eFMZCx1dilXQrIJ6cuDMuBWVwJ9ooaqTtZBPTE7BCfGjzsvhfmNwc3NbnwbdN8XU2Zd3b2tgomKUqCJ4NtkM79lSlnqh9XgLVepfeZvB6WabiFoKNZClu+3ieri8tkJE1XwDUfQgCc/CeuAawcRRXRJYY3CEuN6e1hp2tL0fNR1ZKgquONvniTzUCu8L11jQqsex901U7vK/Gcbz8GGf4BR4OhRKENIFuA0ddR5Qcf8TV7+wEz6H3zKb3DZNt1UStQH6trDhOBUknInsuZt5UjiR0nVZYqaqfWHJJpyC/rl8UZ4gxSskkYUUW17EivJyHrRDLY2e2AuncbzMzw4jB4H1lRcVNbvIRfg9anlgNKaLG0EMpz+uJDfv8mg+9C371JXd6tVd7GV1/n3ksrt3A3XSwpvwdly4bf2rrjH8Jg4wopz2K+cHNQRWFoglATI3USbkQ2WS7Oj3uTaA+dc8SvzBvKxgnaS/IY825hI2S6NW9eA4pFb/DaCcyhl40zmDR5cdr0DcyMsB6s4VzjtwZtC6pIP/PZDLSs1H1QczdJQPNpdZiPigiX9RIsyciaMKmE="
    static let signedByOther = "5VOo8Y1ZeYqMMm6KN65Oxkpslr2toEJ8nWKlrqvI4ByPkRDCLtMK7tP1xvuE0nM82OYUe08VQiqs+TfFUvCQC0BuV8gZ+VJmMnT8618V1B8eku48fivtRmjy0xXGQsDXekf5bVYCGYGmMHn+sZTcMslddNolv3Mlt5+7EA5JY4cNaEcETZPhCE4vNKZTBy7mwAHpZvKGoOPtn7H4BVBcYYerPc7rY1bKqqB+u3tGTLV0GtjqT2FbDZgcTFvhP9ixt+C4rBRW/8dJGeVtl5ijeb5ofVTah7XzPP2SLWplehD1OfcvKoIjacJ1sg/zZKGZnzpLm7Aplwpui2JEzWVmebBXawfFZ80+NERDYbj9H9bQPVb4y/jRiuEvyT8xhH9F5MpVtCDpNy3/HvRdTIt4XIJ6CsZYXBVGmoqGnLWf3z8KqyApGqpZS0xMKOH7rI+jEZEVrf9weA2qB/ZmPAvCLuZz2FAxu0usney77Ci8+N4KipiTJnthTsLQwMBb4+Z24W0JXw6YNQCvV3uHZMOXRkCnb1KtZxB2IOWVaFnBjcs7NgUMlx5XDlAlKBvJkSFwIEXsyYQnbwPbk+DwenkgvmoH4PhzLInDBQTP2bibUed2/1OI9OFWOUJBYkWpubofM0gbSuFv3TyVeQyHdLPjZdxjvEHhHBJe+AKBXBJr4+Y="
    static let signedForAnotherOffer = "ASYmZsPeMG4zlNhjKTTltNN6SD9KtxpRe+tM7Q6hD95g4g1QKt9ZK73af88pr7v/o7UYcofpAeHb4pOBAvvO7u8rAuNap+89hL7G7LEH50V8R3BYiW6t7LMxK7f4UbFIRWVtMaPePHAW72J2WncTH8YWts1w1uTZQOkzJg86EfsOCpvxv5z/iwqVZprRRaKg11dM5Sj32OxH5E+G5kSAB9Pv5PtWZNS5vCiIuNEV/i6uwGea/7CH24CA+ARibx8VfazU/MleKho9gRLDavONDorm/lkoD2RYwMb1xz+tEZ3z9GzKQB+KbcAhFeKeKKQZ3M3PwcLGKzUQ+3d5Q+1Ay6/hGbZRrfcy1ppe91kh+9LeAnEpnZsc7w7fH6WO1+MKbV08fqsrE9NA+iW8U5e99MYGwzaOvn1S2Qgq1VgSOnedGdnzJPXT8vdZEI/Lz+OmT+vyJOTGxo/mmP578HoRLI8K+6JMHyI6trT3GbovaxUF+rbwNP7pYpepBgXaWIG2rcba1qXOZc1fNlgswvSCRgSLxJ/XBltO+hzejq2sFcyb+ZyqCoV8Fwgit0rGWvpfiMUM3x8edNZUL3p/Af6Us1lCNkmEZnD6HHAnVvEzETji4kljL4fimwXqZ3FAWnoBv9E8yvvFuuhzf/uKwJfQ3kA91L51rRNHHcvNWV0InhY="
    static let signedForAnotherSession = "EgyRhZ70PNl95N175aSTMWgB3cZopFEf/azsmt33VAQbTLYFE6nsw/puKiaRlJc2P9hntl6ArjUOl3irBgLSVOQAA1s/WiqIB8zaQHubrrhPetz4JvdNGckvPto28L8ohdR8uxwzkA61NS79La8HWzeUPhcilQPXKSAiDpdOh+2jPixu+q3sFcvMlnbYrHWNSTfNR7qHuadEDAAuJXJpGRKtPvAsa3MNpUr4kETwGdIJaFGMN/jC3v/e3aB4tWW1CuZNz2Y9cwrEBzkc7zpOFIQSNSPli8PTCTdzOsMSoFQDSFxedgSg8fA/7A/Cc6avWI7/a9A29ENzR6E3CpqENdw1vxUMbGBGmsJ4Mwh3vYEIqiYLAX0bmvGryRzNFE9nbdxJXgMoz3qbWqnRNTLrL5biM+NX0i1/xsgcbhsclLZv+35P3MZUVtnyLx43RgyLB7o6DEk0EqhJpm3R6YbwP3loHCtqs/PqyNLAbAl30dEPzsNzg17f7FnZRzGEQeo2mSM2KhDRkNuzfvlY5oDM8cz8SPhqVNfQNhk0XwGiFOMe3VwfYWIVoJBuIpP8l7X6VfLVw2SkcUtp30lpxddMvxnFVF1znpdCS9VlK2FpRlY03pvt8ZP1NeW0Cfg9jLU2Fbp5MBu2IEOoA545Y2NJcOfI+0CSySraFawrzVOS6zg="
    static let ecCaB64 = "MIIBBTCBraADAgECAgEBMAoGCCqGSM49BAMCMA0xCzAJBgNVBAMMAmVjMB4XDTI2MTIwMTAwMDAwMFoXDTM2MTEyODAwMDAwMFowDTELMAkGA1UEAwwCZWMwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAARC0PxLJX9Z0lb/6DFDCeNgTVDTWMZZW5CwKCEjPDa1fkTZ11zPT+SzdUQRi9IQS47fT0EwS9ET2QmrAE70YvXfMAoGCCqGSM49BAMCA0cAMEQCICRAaGkiq76/wKsKhbruFx/Iv7X3tQal7qkkjIR//33qAiBcSQzMouq7RTJsQtN2wsKChvE5UdmMZ9ZmZoY9J7eIKA=="

    private let rtc = FakeRtc()
    private var tunnels: [MeetingPointTunnel] = []

    override func tearDown() {
        tunnels.forEach { $0.close() }
        super.tearDown()
    }

    static func answer(signature: String, ca: String = CaPinTests.caB64) -> String {
        #"{"type":"answer","sdp":"v=0 answer","ca":"\#(ca)","signature":"\#(signature)"}"#
    }

    private func tunnel(_ meeting: FakeSignalling, pin: String = CaPinTests.caB64, openWait: TimeInterval = MeetingPointTunnel.openWait, token: @escaping () -> String? = { nil }) -> MeetingPointTunnel {
        let ca = certificateFingerprint(der: Data(base64Encoded: pin)!)
        let made = MeetingPointTunnel(meetingPoint: "wss://meet.example.org", pcId: "abcdefghijklmnopqrstuvwxyz", ca: ca, rtc: rtc, openWait: openWait, token: token, signalling: { request in
            meeting.url = request.url
            meeting.appKey = request.value(forHTTPHeaderField: "Authorization")
            return meeting
        })
        tunnels.append(made)
        return made
    }

    private func problem(_ meeting: FakeSignalling, pin: String = CaPinTests.caB64, openWait: TimeInterval = MeetingPointTunnel.openWait) async -> AgentError? {
        do {
            _ = try await tunnel(meeting, pin: pin, openWait: openWait).open()
            return nil
        } catch {
            return error as? AgentError
        }
    }

    func testASignedAnswerOpensAPortWhoseBytesReachThePcAndComeBack() async throws {
        let meeting = FakeSignalling()
        let made = tunnel(meeting)
        let port = try await made.open()
        let socket = try await Socket(port: port)
        socket.send(Data("hello".utf8))
        let back = try await socket.read(5)
        XCTAssertEqual(String(decoding: back, as: UTF8.self), "hello")
        XCTAssertTrue(made.working)
        socket.close()
        XCTAssertEqual(rtc.answered, "v=0 answer")
        XCTAssertEqual(meeting.url?.absoluteString, "wss://meet.example.org/v1/pc/abcdefghijklmnopqrstuvwxyz/app")
        XCTAssertEqual(meeting.appKey, "Bearer \(MeetingPointTunnel.meetingKey(digest: ""))", "no sign-in yet: the key from nothing")
        XCTAssertEqual(rtc.iceServers, [[IceServer(urls: ["stun:stun.example.org:3478"], username: nil, credential: nil)]])
        XCTAssertTrue(meeting.closed, "the meeting point's socket stays open")
        made.close()
        XCTAssertFalse(made.working)
    }

    func testAnAnswerNotSignedByThePcsCaCountsAsAChangedCertificate() async {
        let wrong = [
            Self.answer(signature: Self.signedByOther, ca: CaPinTests.otherCaB64), // another PC
            Self.answer(signature: Self.signedByOther), // the PC's CA, someone else's signature
            Self.answer(signature: Self.signedForAnotherOffer),
            Self.answer(signature: Self.signedForAnotherSession),
            #"{"type":"answer","sdp":"v=0","ca":"not base64!","signature":""}"#,
        ]
        for answer in wrong {
            let failed = await problem(FakeSignalling(reply: { _ in answer }))
            XCTAssertEqual(failed, .certificateChanged(presented: nil), answer)
        }
        // Only an RSA CA can sign an answer.
        let ecdsa = FakeSignalling(reply: { _ in Self.answer(signature: "", ca: Self.ecCaB64) })
        let failed = await problem(ecdsa, pin: Self.ecCaB64)
        XCTAssertEqual(failed, .certificateChanged(presented: nil))
    }

    func testTheMeetingPointsRefusalsEachHaveTheirOwnWords() async {
        let refusals = [
            #"{"type":"offline"}"#: "mobile.error.meeting_offline",
            #"{"type":"paused","until":"not a time"}"#: "mobile.error.meeting_paused_today",
            #"{"type":"busy"}"#: "mobile.error.meeting_busy",
            #"{"type":"bye"}"#: "mobile.error.meeting_refused",
            #"{"type":"unknown_app"}"#: "mobile.error.meeting_unknown_app",
            #"{"type":"welcome","session":"short"}"#: "mobile.error.meeting_unexpected",
            "not json": "mobile.error.meeting_closed",
            "{\"type\":\"welcome\",\"pad\":\"" + String(repeating: "x", count: 16 * 1024) + "\"}": "mobile.error.meeting_closed",
        ]
        for (first, key) in refusals {
            let failed = await problem(FakeSignalling(first: .success(first)))
            XCTAssertEqual(failed?.key, key, first)
        }
        // The PC turned it down after the offer.
        var failed = await problem(FakeSignalling(reply: { _ in #"{"type":"bye"}"# }))
        XCTAssertEqual(failed?.key, "mobile.error.meeting_refused")
        failed = await problem(FakeSignalling(first: .failure(SignalClosed(status: 429))))
        XCTAssertEqual(failed?.key, "mobile.error.meeting_busy")
        failed = await problem(FakeSignalling(first: .failure(SignalClosed(status: 401))))
        XCTAssertEqual(failed?.key, "mobile.error.meeting_unknown_app")
        failed = await problem(FakeSignalling(first: .failure(SignalClosed(status: 404))))
        XCTAssertEqual(failed?.key, "mobile.error.meeting_unreachable")
        failed = await problem(FakeSignalling(first: .failure(SignalClosed(status: nil))))
        XCTAssertEqual(failed?.key, "mobile.error.meeting_unreachable")
        failed = await problem(FakeSignalling(reply: { _ in nil }, closeAfterOffer: true))
        XCTAssertEqual(failed?.key, "mobile.error.meeting_closed")
        failed = await problem(FakeSignalling(reply: { _ in nil }), openWait: 0.5)
        XCTAssertEqual(failed?.key, "mobile.error.meeting_no_answer")
    }

    func testTheDirectProofMatchesTheAgents() {
        // The same token and offer as agent/security/auth.py direct_proof gives this for.
        let tokenHash = "53bb395ebbf1b64d40a9dbb7d4ab65bc23f546a44c43be86cff3390d054cb56e"
        XCTAssertEqual(
            MeetingPointTunnel.directProof(tokenHash: tokenHash, offer: "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\n"),
            "5d97cdaab851a7ab83787c6b9efd4eb7d398d0b19179ae0cf7bc5829f2deeb44"
        )
    }

    func testTheAppKeyMatchesTheAgentsAndComesFromTheSignInNeverTheTokenItself() async throws {
        // The same digests as agent/security/auth.py meeting_key gives these for.
        XCTAssertEqual(
            MeetingPointTunnel.meetingKey(digest: "53bb395ebbf1b64d40a9dbb7d4ab65bc23f546a44c43be86cff3390d054cb56e"),
            "8377df2f3d5ba2d36c63ededed68bacad8d13df30530fa4d6f6c160bb0d12a42"
        )
        XCTAssertEqual(
            MeetingPointTunnel.meetingKey(digest: String(repeating: "k", count: 43)),
            "0528cc89d7c5adc061f1fd65309ba4deff7045a1df496dfe5ad4f7119a6eb8ee"
        )
        let meeting = FakeSignalling()
        _ = try await tunnel(meeting, token: { "tok-1" }).open()
        XCTAssertEqual(meeting.appKey, "Bearer 3e7d852661f6b3daa9035e7197259a2aca23444928e90fd120b2244255a8d7e4")
    }

    func testAPauseShowsWhenItEndsInThisPhonesTime() {
        let cairo = TimeZone(identifier: "Africa/Cairo")! // UTC+2 in December
        XCTAssertEqual(MeetingPointTunnel.paused("2026-12-04T21:00:00+00:00", zone: cairo), .meetingPoint(key: "mobile.error.meeting_paused", time: "23:00"))
        XCTAssertEqual(MeetingPointTunnel.paused("2026-12-04T21:00:00.250Z", zone: cairo), .meetingPoint(key: "mobile.error.meeting_paused", time: "23:00"))
        XCTAssertEqual(MeetingPointTunnel.paused(nil, zone: cairo), .meetingPoint(key: "mobile.error.meeting_paused_today"))
    }

    func testOnlyStunAndTurnServersAreKeptAtMost4With8AddressesEach() throws {
        let nine = (1...9).map { "\"stun:\($0)\"" }.joined(separator: ",")
        let raw = try JSONSerialization.jsonObject(with: Data("""
            [{"urls":["stun:a","http://evil","turns:b"],"username":"u","credential":"c"},
             {"urls":"ftp:x"}, "junk", {"urls":[\(nine)]},
             {"urls":"stun:c"}, {"urls":"stun:d"}, {"urls":"stun:e"}]
            """.utf8))
        XCTAssertEqual(MeetingPointTunnel.iceServers(raw), [
            IceServer(urls: ["stun:a", "turns:b"], username: "u", credential: "c"),
            IceServer(urls: (1...8).map { "stun:\($0)" }, username: nil, credential: nil),
        ])
    }

    func testA7thConnectionWaitsUntilOneOfThe6Closes() async throws {
        let made = tunnel(FakeSignalling())
        let port = try await made.open()
        var sockets: [Socket] = []
        for _ in 1...7 {
            sockets.append(try await Socket(port: port))
        }
        try await waitFor { self.rtc.channels == 6 }
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(rtc.channels, 6)
        sockets[0].close()
        try await waitFor { self.rtc.channels == 7 }
        sockets.forEach { $0.close() }
    }

    func testThePcClosingItsChannelEndsTheConnectionAfterWhatItSent() async throws {
        let made = tunnel(FakeSignalling())
        let socket = try await Socket(port: try await made.open())
        socket.send(Data("bye".utf8))
        let back = try await socket.read(3)
        XCTAssertEqual(back, Data("bye".utf8))
        rtc.closeChannels()
        let ended = try await socket.ended()
        XCTAssertTrue(ended)
        socket.close()
    }

    private func waitFor(_ check: @escaping () -> Bool) async throws {
        let until = Date().addingTimeInterval(5)
        while !check() {
            XCTAssertLessThan(Date(), until, "timed out")
            if Date() >= until { return }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }
}

/// A pretend meeting point: `first` is what it says on connecting, then
/// `reply` answers the offer (the default: signed by the PC's CA).
final class FakeSignalling: Signalling {
    var url: URL?
    var appKey: String?
    private let lock = NSLock()
    private var pending: [Result<String, SignalClosed>]
    private var waiter: CheckedContinuation<String, Error>?
    private var isClosed = false
    private let reply: (String) -> String?
    private let closeAfterOffer: Bool

    init(
        first: Result<String, SignalClosed> = .success(MeetingPointTests.welcome),
        reply: @escaping (String) -> String? = { _ in MeetingPointTests.answer(signature: MeetingPointTests.signed) },
        closeAfterOffer: Bool = false
    ) {
        pending = [first]
        self.reply = reply
        self.closeAfterOffer = closeAfterOffer
    }

    var closed: Bool {
        lock.lock()
        defer { lock.unlock() }
        return isClosed
    }

    func receive() async throws -> String {
        try await withCheckedThrowingContinuation { continuation in
            lock.lock()
            if !pending.isEmpty {
                let next = pending.removeFirst()
                lock.unlock()
                continuation.resume(with: next.mapError { $0 as Error })
            } else if isClosed {
                lock.unlock()
                continuation.resume(throwing: SignalClosed(status: nil))
            } else {
                waiter = continuation
                lock.unlock()
            }
        }
    }

    func send(_ text: String) async throws {
        let message = try JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any]
        guard message?["type"] as? String == "offer", let offer = message?["sdp"] as? String else { return }
        if let answer = reply(offer) {
            push(.success(answer))
        } else if closeAfterOffer {
            push(.failure(SignalClosed(status: nil)))
        }
    }

    func close() {
        lock.lock()
        isClosed = true
        let waiting = waiter
        waiter = nil
        lock.unlock()
        waiting?.resume(throwing: SignalClosed(status: nil))
    }

    private func push(_ next: Result<String, SignalClosed>) {
        lock.lock()
        if let waiting = waiter {
            waiter = nil
            lock.unlock()
            waiting.resume(with: next.mapError { $0 as Error })
        } else {
            pending.append(next)
            lock.unlock()
        }
    }
}

/// WebRTC stand-in: each data channel sends back what it gets, as the PC's
/// port would answer.
final class FakeRtc: Rtc {
    static let offer = "v=0 offer"
    private let lock = NSLock()
    private var seenIce: [[IceServer]] = []
    private var made = 0
    private var open: [FakeChannel] = []
    private var given: String?

    var iceServers: [[IceServer]] { locked { seenIce } }
    var channels: Int { locked { made } }
    var answered: String? { locked { given } }

    func peer(_ iceServers: [IceServer]) throws -> RtcPeer {
        locked { seenIce.append(iceServers) }
        return Peer(rtc: self)
    }

    func closeChannels() {
        locked { open }.forEach { $0.close() }
    }

    private func locked<T>(_ body: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return body()
    }

    private final class Peer: RtcPeer {
        let rtc: FakeRtc
        private var up = false

        init(rtc: FakeRtc) {
            self.rtc = rtc
        }

        func offer(timeout: TimeInterval) async -> String? { FakeRtc.offer }

        func answer(_ sdp: String, timeout: TimeInterval) async -> Bool {
            rtc.locked { rtc.given = sdp }
            up = true
            return true
        }

        func channel(timeout: TimeInterval, onMessage: @escaping (Data) -> Void, onClose: @escaping () -> Void) async -> RtcChannel? {
            let channel = FakeChannel(onMessage: onMessage, onClose: onClose)
            rtc.locked {
                rtc.made += 1
                rtc.open.append(channel)
            }
            return channel
        }

        var connected: Bool { up }

        func close() {
            up = false
            rtc.closeChannels()
        }
    }
}

final class FakeChannel: RtcChannel {
    private let lock = NSLock()
    private var isClosed = false
    private let onMessage: (Data) -> Void
    private let onClose: () -> Void

    init(onMessage: @escaping (Data) -> Void, onClose: @escaping () -> Void) {
        self.onMessage = onMessage
        self.onClose = onClose
    }

    var buffered: Int { 0 }

    func send(_ data: Data) -> Bool {
        lock.lock()
        let gone = isClosed
        lock.unlock()
        if gone { return false }
        onMessage(data)
        return true
    }

    func close() {
        lock.lock()
        let was = isClosed
        isClosed = true
        lock.unlock()
        if !was { onClose() }
    }
}

/// A plain TCP connection to 127.0.0.1, as the app's HTTPS makes one.
final class Socket {
    private let connection: NWConnection

    init(port: Int) async throws {
        connection = NWConnection(host: "127.0.0.1", port: NWEndpoint.Port(rawValue: UInt16(port))!, using: .tcp)
        let started = connection
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            let answered = Once()
            started.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    if answered.first() { continuation.resume() }
                case .failed(let error):
                    if answered.first() { continuation.resume(throwing: error) }
                default:
                    break
                }
            }
            started.start(queue: .global())
        }
    }

    func send(_ data: Data) {
        connection.send(content: data, completion: .idempotent)
    }

    func read(_ count: Int) async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: count, maximumLength: count) { data, _, _, error in
                if let error = error {
                    continuation.resume(throwing: error)
                } else {
                    continuation.resume(returning: data ?? Data())
                }
            }
        }
    }

    /// True once the other side has closed its end.
    func ended() async throws -> Bool {
        try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: 1, maximumLength: 1) { data, _, isComplete, error in
                continuation.resume(returning: (data ?? Data()).isEmpty && (isComplete || error != nil))
            }
        }
    }

    func close() {
        connection.cancel()
    }
}
