import XCTest
@testable import Core

/// The order the app tries the PC in: home Wi-Fi, its address, the meeting point.
final class WaysTests: XCTestCase {
    override func setUp() {
        super.setUp()
        StubAgent.reset()
    }

    private func client(home: String? = "192.168.1.20") -> AgentClient {
        let pairing = Pairing(
            host: "pc.example.org", port: 8765, fingerprint: String(repeating: "ab", count: 32), apiVersion: 1,
            pcId: "abcdefghijklmnopqrstuvwxyz", ca: String(repeating: "cd", count: 32), home: home
        )
        return AgentClient(pairing: pairing, token: { nil }, configuration: StubAgent.configuration())
    }

    private var hosts: [String] {
        StubAgent.requests.compactMap { $0.request.url?.host }
    }

    func testHomeWifiComesFirstThenTheAddress() async throws {
        StubAgent.health(api: 2)
        StubAgent.health(api: 2)
        let atHome = try await client().health()
        XCTAssertEqual(atHome.apiVersion, 2)
        XCTAssertEqual(hosts, ["192.168.1.20", "192.168.1.20"])

        StubAgent.reset()
        StubAgent.unreachable("192.168.1.20")
        StubAgent.health(api: 1)
        StubAgent.health(api: 1)
        let away = try await client().health()
        XCTAssertEqual(away.apiVersion, 1)
        XCTAssertEqual(hosts, ["192.168.1.20", "pc.example.org", "pc.example.org"])
    }

    func testTheWayIsKeptBetweenCalls() async throws {
        let client = client()
        (1...3).forEach { _ in StubAgent.health() }
        _ = try await client.health()
        _ = try await client.health()
        XCTAssertEqual(hosts, ["192.168.1.20", "192.168.1.20", "192.168.1.20"])
    }

    func testADroppedConnectionPicksTheWayAgain() async throws {
        let client = client()
        StubAgent.health()
        StubAgent.health()
        _ = try await client.health()
        StubAgent.unreachable("192.168.1.20") // the PC left the home Wi-Fi
        do {
            _ = try await client.health()
            XCTFail("the dropped call answered")
        } catch {
            XCTAssertEqual(error as? AgentError, .unreachable)
        }
        StubAgent.health(api: 3)
        StubAgent.health(api: 3)
        let again = try await client.health()
        XCTAssertEqual(again.apiVersion, 3)
        XCTAssertEqual(hosts.suffix(2), ["pc.example.org", "pc.example.org"])
    }

    func testNothingAnsweringIsCantReach() async {
        StubAgent.unreachable("192.168.1.20")
        StubAgent.unreachable("pc.example.org")
        do {
            _ = try await client().health()
            XCTFail("answered with no PC")
        } catch {
            XCTAssertEqual(error as? AgentError, .unreachable)
        }
    }

    func testWithoutAHomeAddressOrMeetingPointThereIsOnlyTheAddress() async throws {
        StubAgent.health()
        _ = try await client(home: nil).health()
        XCTAssertEqual(hosts, ["pc.example.org"])
    }
}
