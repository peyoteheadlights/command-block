import XCTest
@testable import Core

final class PairingLinkTests: XCTestCase {
    private let fp = String(repeating: "AB", count: 32)

    private func problem(_ text: String) -> PairingProblem? {
        do {
            _ = try PairingLink.parse(text)
            return nil
        } catch let error as PairingParseError {
            return error.problem
        } catch {
            return nil
        }
    }

    func testAPairingCodeGivesTheAddressPortFingerprintAndApi() throws {
        let p = try PairingLink.parse("https://My-PC.tail1234.ts.net:9000/?pair=1&fp=\(fp)&api=1")
        XCTAssertEqual(p, Pairing(host: "my-pc.tail1234.ts.net", port: 9000, fingerprint: fp.lowercased(), apiVersion: 1))
        XCTAssertEqual(p.origin, "https://my-pc.tail1234.ts.net:9000")
    }

    func testATypedAddressUsesTheAgentsPortAndHasNoFingerprint() throws {
        let p = try PairingLink.parse("  my-pc.tail1234.ts.net ")
        XCTAssertEqual(p.port, DEFAULT_PORT)
        XCTAssertNil(p.fingerprint)
        XCTAssertEqual(try PairingLink.parse("100.101.102.103:8000").port, 8000)
    }

    func testAnIPv6AddressKeepsItsBracketsInTheOrigin() throws {
        let p = try PairingLink.parse("[fd7a:115c:a1e0::1]:8765")
        XCTAssertEqual(p.origin, "https://[fd7a:115c:a1e0::1]:8765")
    }

    func testHttpAndOtherSchemesAreRefused() {
        for text in ["http://my-pc:8765", "ftp://my-pc", "javascript://x"] {
            XCTAssertEqual(problem(text), .notHttps, text)
        }
    }

    func testThingsThatArentAddressesAreRefused() {
        for text in ["", "my pc", "https://", "https://user:pw@my-pc", "https://my-pc:99999", "héllo"] {
            XCTAssertEqual(problem(text), .notAnAddress, text)
        }
    }

    func testAPairingCodeWithABrokenFingerprintIsRefused() {
        for bad in ["", "abc", String(repeating: "zz", count: 32), fp + "00"] {
            XCTAssertEqual(problem("https://my-pc:8765/?pair=1&fp=\(bad)"), .badFingerprint, bad)
        }
        XCTAssertEqual(problem("https://my-pc:8765/?pair=1"), .badFingerprint)
    }

    func testFingerprintsReadAsTheDesktopAppShowsThem() {
        XCTAssertEqual(formatFingerprint("abcd01"), "AB:CD:01")
    }

    func testDeepLinksCarryAServerIdSafely() throws {
        let url = try XCTUnwrap(DeepLink.server("my world/x"))
        XCTAssertEqual(url.absoluteString, "mcsc://server/my%20world%2Fx")
        XCTAssertEqual(DeepLink.serverId(from: url), "my world/x")
        XCTAssertNil(DeepLink.serverId(from: DeepLink.home))
        XCTAssertNil(DeepLink.serverId(from: try XCTUnwrap(URL(string: "https://server/x"))))
        let crash = try XCTUnwrap(DeepLink.server("my world/x", page: "crashes"))
        XCTAssertEqual(DeepLink.serverId(from: crash), "my world/x")
        XCTAssertEqual(DeepLink.page(from: crash), "crashes")
        XCTAssertNil(DeepLink.page(from: url))
    }

    func testANewCodeKeepsTheSignInOnlyForTheSameAddressAndPort() {
        let current = Pairing(host: "my-pc.tail1234.ts.net", port: 9000, fingerprint: fp.lowercased())
        XCTAssertTrue(current.samePc(Pairing(host: "MY-PC.tail1234.ts.net", port: 9000, fingerprint: String(repeating: "cd", count: 32))))
        XCTAssertFalse(current.samePc(Pairing(host: "my-pc.tail1234.ts.net", port: 9001, fingerprint: nil)))
        XCTAssertFalse(current.samePc(Pairing(host: "other-pc.tail1234.ts.net", port: 9000, fingerprint: nil)))
    }

    private let id = "abcdefghijklmnopqrstuvwxyz"
    private var link: String { "https://my-pc:8765/?pair=1&fp=\(fp)" }

    func testANewerCodeAlsoGivesThePcIdItsCaHomeAddressAndMeetingPoint() throws {
        let p = try PairingLink.parse("\(link)&id=\(id)&ca=\(String(repeating: "CD", count: 32))&home=192.168.1.20&mp=https://Meet.example.workers.dev/")
        XCTAssertEqual(p.pcId, id)
        XCTAssertEqual(p.ca, String(repeating: "cd", count: 32))
        XCTAssertEqual(p.home, "192.168.1.20")
        XCTAssertEqual(p.meetingPoint, "wss://meet.example.workers.dev")
        XCTAssertNil(try PairingLink.parse(link).pcId)
        XCTAssertNil(try PairingLink.parse("\(link)&id=&mp=").meetingPoint)
    }

    func testACodeThePcIsShowingAlsoGivesItsPairingKey() throws {
        let key = String(repeating: "k", count: 42) + "-"
        XCTAssertEqual(try PairingLink.parse("\(link)&key=\(key)").key, key)
        XCTAssertNil(try PairingLink.parse(link).key)
    }

    func testHomeAddressesMustBeHomeWifiOnes() throws {
        for good in ["10.0.0.5", "172.16.0.1", "172.31.255.255", "192.168.0.10"] {
            XCTAssertEqual(try PairingLink.parse("\(link)&home=\(good)").home, good)
        }
        for bad in ["8.8.8.8", "172.32.0.1", "192.169.0.1", "10.0.0.256", "10.0.0", "my-pc", "fd00::1"] {
            XCTAssertEqual(problem("\(link)&home=\(bad)"), .badFingerprint, bad)
        }
    }

    func testABrokenIdCaKeyOrMeetingPointRefusesTheWholeCode() {
        let bad = [
            "id=ABCDEFGHIJKLMNOPQRSTUVWXYZ", "id=abc", "id=abcdefghijklmnopqrstuvwxy1",
            "ca=abc", "ca=\(String(repeating: "zz", count: 32))",
            "key=short", "key=\(String(repeating: "x", count: 42))!",
            "mp=http://meet.example.dev", "mp=ftp://meet.example.dev", "mp=https://meet.example.dev/path",
            "mp=https://meet.example.dev/?x=1", "mp=https://user@meet.example.dev", "mp=meet.example.dev",
        ]
        for extra in bad {
            XCTAssertEqual(problem("\(link)&\(extra)"), .badFingerprint, extra)
        }
    }

    func testAPlainMeetingPointIsOnlyAllowedOnThisDevice() {
        XCTAssertEqual(PairingLink.meetingPointUrl("http://127.0.0.1:8787"), "ws://127.0.0.1:8787")
        XCTAssertEqual(PairingLink.meetingPointUrl("wss://meet.example.dev:444"), "wss://meet.example.dev:444")
        XCTAssertNil(PairingLink.meetingPointUrl("ws://192.168.1.2:8787"))
    }

    func testOldSavedPairingsStillLoad() throws {
        let old = #"{"host":"my-pc","port":8765,"fingerprint":null}"#
        let p = try JSONDecoder().decode(Pairing.self, from: Data(old.utf8))
        XCTAssertNil(p.pcId)
        XCTAssertNil(p.meetingPoint)
        XCTAssertNil(p.key)
    }
}
