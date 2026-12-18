import Foundation

/// The agent's port when an address is typed without one (config.example.yaml).
public let DEFAULT_PORT = 8765

/// Which PC the app talks to: its address and, from the pairing code, the
/// SHA-256 fingerprint of its certificate (64 lowercase hex digits).
///
/// The pairing code is an ordinary link (agent/pairing.py):
///   https://<address>:<port>/?pair=1&fp=<certificate SHA-256>&api=<API version>
/// and, from newer agents, &id=<PC id>&ca=<SHA-256 of the PC's own CA>
/// &home=<home Wi-Fi address>&mp=<meeting point>. With `pcId` and `ca` the
/// app trusts any certificate the PC's CA made for `<id>.commandblock.invalid`,
/// and can reach the PC at home, at its address or through the meeting point.
/// A typed address has no fingerprint: the app then only accepts a
/// certificate the phone already trusts, or one the person confirms by
/// comparing the fingerprint shown in the desktop app.
public struct Pairing: Codable, Equatable, Hashable, Sendable {
    public var host: String
    public var port: Int
    public var fingerprint: String?
    public var apiVersion: Int?
    public var pcId: String?
    public var ca: String?
    public var home: String?
    public var meetingPoint: String?
    public var key: String? // the pairing key: lets this phone past the meeting point before it signs in

    public init(
        host: String, port: Int, fingerprint: String?, apiVersion: Int? = nil,
        pcId: String? = nil, ca: String? = nil, home: String? = nil, meetingPoint: String? = nil,
        key: String? = nil
    ) {
        self.host = host
        self.port = port
        self.fingerprint = fingerprint
        self.apiVersion = apiVersion
        self.pcId = pcId
        self.ca = ca
        self.home = home
        self.meetingPoint = meetingPoint
        self.key = key
    }

    public var origin: String {
        let shown = host.contains(":") ? "[\(host)]" : host
        return "https://\(shown):\(port)"
    }

    /// The same address and port: a new code for this PC (a renewed
    /// certificate) may keep the sign-in. Anything else is another PC, and
    /// the sign-in is never sent there.
    public func samePc(_ other: Pairing) -> Bool {
        host.lowercased() == other.host.lowercased() && port == other.port
    }
}

public enum PairingProblem: Equatable, Sendable {
    /// Nothing that looks like an address or a pairing link.
    case notAnAddress
    /// http:// or another scheme: only HTTPS is ever used.
    case notHttps
    /// A pairing link whose fingerprint (or id, ca, home or mp) isn't right.
    case badFingerprint

    public var key: String {
        switch self {
        case .notAnAddress: return "mobile.pair.error_not_address"
        case .notHttps: return "mobile.pair.error_not_https"
        case .badFingerprint: return "mobile.pair.error_bad_code"
        }
    }
}

public struct PairingParseError: Error, Equatable {
    public let problem: PairingProblem
    public init(_ problem: PairingProblem) { self.problem = problem }
}

public enum PairingLink {
    /// A scanned code or a typed address. Throws `PairingParseError`.
    public static func parse(_ input: String) throws -> Pairing {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty || text.unicodeScalars.contains(where: { CharacterSet.whitespacesAndNewlines.contains($0) }) {
            throw PairingParseError(.notAnAddress)
        }
        let rest: String
        if text.lowercased().hasPrefix("https://") {
            rest = String(text.dropFirst("https://".count))
        } else if text.contains("://") {
            throw PairingParseError(.notHttps)
        } else {
            rest = text
        }
        // Only plain ASCII addresses: anything else isn't one the agent has.
        if !rest.unicodeScalars.allSatisfy({ $0.isASCII }) {
            throw PairingParseError(.notAnAddress)
        }

        // authority [/path] [?query] [#fragment]
        var authorityEnd = rest.endIndex
        if let stop = rest.firstIndex(where: { $0 == "/" || $0 == "?" || $0 == "#" }) {
            authorityEnd = stop
        }
        let authority = String(rest[rest.startIndex..<authorityEnd])
        let tail = String(rest[authorityEnd...])
        var query: String? = nil
        if let q = tail.firstIndex(of: "?") {
            var raw = String(tail[tail.index(after: q)...])
            if let hash = raw.firstIndex(of: "#") {
                raw = String(raw[raw.startIndex..<hash])
            }
            query = raw
        }

        if authority.isEmpty || authority.contains("@") {
            throw PairingParseError(.notAnAddress)
        }
        let (host, portText) = try splitHostPort(authority)
        let port: Int
        if let portText = portText, !portText.isEmpty {
            guard portText.allSatisfy({ ($0.asciiValue ?? 0) >= 48 && ($0.asciiValue ?? 0) <= 57 }), let value = Int(portText) else {
                throw PairingParseError(.notAnAddress)
            }
            port = value
        } else {
            port = DEFAULT_PORT
        }
        if port < 1 || port > 65535 {
            throw PairingParseError(.notAnAddress)
        }

        let fields = parseQuery(query)
        if fields["pair"] != "1" {
            return Pairing(host: host.lowercased(), port: port, fingerprint: nil)
        }
        guard let fp = fields["fp"], isHex64(fp) else {
            throw PairingParseError(.badFingerprint)
        }
        let api = fields["api"].flatMap { Int($0) }
        func extra(_ key: String, _ check: (String) -> String?) throws -> String? {
            guard let value = fields[key], !value.isEmpty else { return nil }
            guard let good = check(value) else { throw PairingParseError(.badFingerprint) }
            return good
        }
        return try Pairing(
            host: host.lowercased(), port: port, fingerprint: fp.lowercased(), apiVersion: api,
            pcId: extra("id") { isPcId($0) ? $0 : nil },
            ca: extra("ca") { isHex64($0) ? $0.lowercased() : nil },
            home: extra("home") { isHomeAddress($0) ? $0 : nil },
            meetingPoint: extra("mp", meetingPointUrl),
            key: extra("key") { isPairingKey($0) ? $0 : nil }
        )
    }

    /// 26 characters of lowercase base32, as agent/meetingpoint.py makes it.
    private static func isPcId(_ text: String) -> Bool {
        text.count == 26 && text.allSatisfy { c in
            guard let v = c.asciiValue else { return false }
            return (v >= 97 && v <= 122) || (v >= 50 && v <= 55)
        }
    }

    /// A private IPv4 address (10/8, 172.16/12, 192.168/16), as home Wi-Fi uses.
    private static func isHomeAddress(_ text: String) -> Bool {
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return false }
        var numbers: [Int] = []
        for part in parts {
            guard (1...3).contains(part.count), part.allSatisfy({ ($0.asciiValue ?? 0) >= 48 && ($0.asciiValue ?? 0) <= 57 }),
                  let value = Int(part), value <= 255
            else { return false }
            numbers.append(value)
        }
        let (a, b) = (numbers[0], numbers[1])
        return a == 10 || (a == 172 && (16...31).contains(b)) || (a == 192 && b == 168)
    }

    private static let LOCAL_HOSTS: Set<String> = ["localhost", "127.0.0.1", "::1"]

    /// The meeting point's WebSocket address (wss://name), or nil when the
    /// link's `mp` isn't one: only https/wss, so the PC is never asked for in
    /// the clear; http/ws only to this device itself (tests).
    public static func meetingPointUrl(_ text: String) -> String? {
        guard let url = URLComponents(string: text.trimmingCharacters(in: .whitespaces)),
              let rawHost = url.host, !rawHost.isEmpty
        else { return nil }
        let host = rawHost.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        let scheme: String
        switch url.scheme?.lowercased() {
        case "https", "wss": scheme = "wss"
        case "http", "ws":
            guard LOCAL_HOSTS.contains(host) else { return nil }
            scheme = "ws"
        default: return nil
        }
        let ipv6 = host.contains(":")
        let hostOk = ipv6
            ? host.allSatisfy { isHexDigit($0) || $0 == ":" }
            : host.allSatisfy { isNameCharacter($0) }
        guard ["", "/"].contains(url.percentEncodedPath), url.percentEncodedQuery == nil,
              url.percentEncodedFragment == nil, url.user == nil, url.password == nil, hostOk
        else { return nil }
        var out = "\(scheme)://\(ipv6 ? "[\(host)]" : host)"
        if let port = url.port {
            guard (1...65535).contains(port) else { return nil }
            out += ":\(port)"
        }
        return out
    }

    /// "[v6]:port", "[v6]", "name:port" or "name".
    private static func splitHostPort(_ authority: String) throws -> (String, String?) {
        if authority.hasPrefix("[") {
            guard let close = authority.firstIndex(of: "]") else {
                throw PairingParseError(.notAnAddress)
            }
            let host = String(authority[authority.index(after: authority.startIndex)..<close])
            let after = String(authority[authority.index(after: close)...])
            if !host.isEmpty, host.allSatisfy({ isHexDigit($0) || $0 == ":" }), host.contains(":") {
                if after.isEmpty { return (host, nil) }
                if after.hasPrefix(":") { return (host, String(after.dropFirst())) }
            }
            throw PairingParseError(.notAnAddress)
        }
        let parts = authority.split(separator: ":", omittingEmptySubsequences: false)
        if parts.count > 2 {
            throw PairingParseError(.notAnAddress)
        }
        let host = String(parts[0])
        if host.isEmpty || !host.allSatisfy({ isNameCharacter($0) }) {
            throw PairingParseError(.notAnAddress)
        }
        return (host, parts.count == 2 ? String(parts[1]) : nil)
    }

    private static func isHexDigit(_ c: Character) -> Bool {
        guard let v = c.asciiValue else { return false }
        return (v >= 48 && v <= 57) || (v >= 65 && v <= 70) || (v >= 97 && v <= 102)
    }

    private static func isNameCharacter(_ c: Character) -> Bool {
        guard let v = c.asciiValue else { return false }
        let digit = v >= 48 && v <= 57
        let upper = v >= 65 && v <= 90
        let lower = v >= 97 && v <= 122
        return digit || upper || lower || c == "." || c == "-"
    }

    /// 43 characters of base64url, as agent/security/pairing.py makes it.
    static func isPairingKey(_ text: String) -> Bool {
        text.count == 43 && text.allSatisfy { c in
            guard let v = c.asciiValue else { return false }
            return (v >= 48 && v <= 57) || (v >= 65 && v <= 90) || (v >= 97 && v <= 122) || c == "-" || c == "_"
        }
    }

    static func isHex64(_ text: String) -> Bool {
        text.count == 64 && text.allSatisfy { isHexDigit($0) }
    }

    private static func parseQuery(_ raw: String?) -> [String: String] {
        guard let raw = raw, !raw.isEmpty else { return [:] }
        var out: [String: String] = [:]
        for part in raw.split(separator: "&", omittingEmptySubsequences: false) {
            guard let eq = part.firstIndex(of: "="), eq != part.startIndex else { continue }
            let key = String(part[part.startIndex..<eq])
            let encoded = String(part[part.index(after: eq)...]).replacingOccurrences(of: "+", with: " ")
            guard let value = encoded.removingPercentEncoding else { continue }
            out[key] = value
        }
        return out
    }
}

/// "ab12…" as the apps show it in Technical mode: pairs split by colons.
public func formatFingerprint(_ hex: String) -> String {
    let upper = Array(hex.uppercased())
    var pairs: [String] = []
    var index = 0
    while index < upper.count {
        let end = min(index + 2, upper.count)
        pairs.append(String(upper[index..<end]))
        index += 2
    }
    return pairs.joined(separator: ":")
}
