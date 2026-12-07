import CryptoKit
import Foundation
import Security

/// SHA-256 of a certificate's DER bytes, as 64 lowercase hex digits.
public func certificateFingerprint(der: Data) -> String {
    let digest = SHA256.hash(data: der)
    return digest.map { byte -> String in
        let text = String(byte, radix: 16)
        return text.count == 1 ? "0" + text : text
    }.joined()
}

/// SHA-256 of a certificate, as 64 lowercase hex digits.
public func certificateFingerprint(_ certificate: SecCertificate) -> String {
    let der = SecCertificateCopyData(certificate) as Data
    return certificateFingerprint(der: der)
}

/// What the certificate check decided for one connection.
public enum TrustDecision: Equatable, Sendable {
    /// The pinned certificate, or one the phone trusts with the normal checks.
    case accept
    /// The certificate wasn't the one the pairing code named.
    case mismatch(presented: String)
    /// No pin matched and the phone doesn't trust the certificate either.
    case notTrusted(presented: String)
    /// The pinned certificate, but past its end date (or not valid yet).
    case expired(presented: String)
}

/// How the app checks the agent's certificate. Certificate checks are never
/// switched off; a certificate passes in exactly one of two ways:
///
///  1. Its SHA-256 equals `pin`, the fingerprint from the pairing code (the
///     PC's own certificate from installer/make_certs.py, whoever issued it).
///     It is accepted for the address it was paired with even if its names
///     don't include it (a typed Tailscale IP, say).
///  2. Not `strict`, and the phone's own trust store accepts it with the
///     normal checks, including the host name (a Tailscale certificate,
///     renewed every few months).
///
/// While pairing from a code, `strict` is on: only the certificate the code
/// names is accepted, so a different one is refused even if trusted.
///
/// A code with the PC's id and `ca` (the SHA-256 of the PC's own CA) replaces
/// both: the PC sends its certificate and its CA, and only a certificate that
/// CA signed for `<id>.commandblock.invalid` is accepted, whatever address
/// was dialled. So the PC can renew its certificate without a new code.
public final class PinnedTrust: NSObject, URLSessionDelegate, @unchecked Sendable {
    public let pin: String?
    public let strict: Bool
    public let ca: String?
    private let pcName: String?

    private let lock = NSLock()
    private var presented: String?
    private var refusal: TrustDecision?

    public init(pin: String?, strict: Bool, ca: String? = nil, pcId: String? = nil) {
        self.pin = pin?.lowercased()
        self.strict = strict
        self.ca = ca?.lowercased()
        self.pcName = ca != nil && pcId != nil ? PinnedTrust.pcName(pcId!) : nil
        super.init()
    }

    /// The fingerprint of the certificate the PC last presented.
    public var lastPresented: String? {
        lock.lock()
        defer { lock.unlock() }
        return presented
    }

    /// Why the last refused connection was refused; cleared when a
    /// connection is accepted.
    public var lastRefusal: TrustDecision? {
        lock.lock()
        defer { lock.unlock() }
        return refusal
    }

    /// Forgets the last refusal, so a later failure isn't blamed on it.
    public func clearRefusal() {
        lock.lock()
        refusal = nil
        lock.unlock()
    }

    /// The rule itself, apart from the TLS plumbing. `systemTrusted` is only
    /// asked when the pin doesn't decide; `expired` only when it does (the
    /// phone's own check already includes the dates).
    public func decide(
        leafFingerprint: String,
        systemTrusted: @autoclosure () -> Bool,
        expired: @autoclosure () -> Bool = false
    ) -> TrustDecision {
        if let pin = pin, leafFingerprint == pin {
            return expired() ? .expired(presented: leafFingerprint) : .accept
        }
        if strict, pin != nil {
            return .mismatch(presented: leafFingerprint)
        }
        if systemTrusted() {
            return .accept
        }
        // Any refusal is a refusal: never fall through to accepting.
        if pin != nil {
            return .mismatch(presented: leafFingerprint)
        }
        return .notTrusted(presented: leafFingerprint)
    }

    public func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust else {
            // Client certificates and passwords: this app never answers them.
            completionHandler(.performDefaultHandling, nil)
            return
        }
        guard let trust = challenge.protectionSpace.serverTrust,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first
        else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        let fingerprint = certificateFingerprint(leaf)
        let host = challenge.protectionSpace.host
        let decision: TrustDecision
        if let ca = ca, let pcName = pcName {
            decision = PinnedTrust.fromCa(chain: chain, ca: ca, pcName: pcName)
        } else {
            decision = decide(
                leafFingerprint: fingerprint,
                systemTrusted: PinnedTrust.systemTrusts(trust, host: host),
                expired: PinnedTrust.outsideItsDates(leaf)
            )
        }
        record(presented: fingerprint, decision: decision)
        if decision == .accept {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.cancelAuthenticationChallenge, nil)
        }
    }

    /// The name the PC's certificate carries, from agent/meetingpoint.py.
    public static func pcName(_ pcId: String) -> String { "\(pcId).commandblock.invalid" }

    /// CA mode: the chain must hold the CA whose SHA-256 is `ca`, that CA is
    /// the only anchor, and the leaf must be made for `pcName` (checked here,
    /// so a wrong name is a wrong certificate like any other).
    static func fromCa(chain: [SecCertificate], ca: String, pcName: String, at date: Date = Date()) -> TrustDecision {
        guard let leaf = chain.first else { return .notTrusted(presented: "") }
        let presented = certificateFingerprint(leaf)
        guard let root = chain.dropFirst().first(where: { certificateFingerprint($0) == ca }) else {
            return .mismatch(presented: presented)
        }
        var made: SecTrust?
        guard SecTrustCreateWithCertificates(chain as CFArray, SecPolicyCreateSSL(true, pcName as CFString), &made) == errSecSuccess,
              let trust = made
        else { return .mismatch(presented: presented) }
        SecTrustSetAnchorCertificates(trust, [root] as CFArray)
        SecTrustSetAnchorCertificatesOnly(trust, true)
        SecTrustSetVerifyDate(trust, date as CFDate)
        var error: CFError?
        if SecTrustEvaluateWithError(trust, &error) { return .accept }
        return outsideItsDates(leaf, at: date) ? .expired(presented: presented) : .mismatch(presented: presented)
    }

    private func record(presented fingerprint: String, decision: TrustDecision) {
        lock.lock()
        presented = fingerprint
        refusal = decision == .accept ? nil : decision
        lock.unlock()
    }

    /// Whether `certificate` is past its end date or not valid yet at `date`:
    /// Apple's own check, with the certificate as its only anchor, so no host
    /// name or other issuer is asked about. Any other failure is not a date
    /// problem and leaves the pin to decide, as before.
    static func outsideItsDates(_ certificate: SecCertificate, at date: Date = Date()) -> Bool {
        var made: SecTrust?
        guard SecTrustCreateWithCertificates(certificate, SecPolicyCreateBasicX509(), &made) == errSecSuccess,
              let trust = made
        else { return false }
        SecTrustSetAnchorCertificates(trust, [certificate] as CFArray)
        SecTrustSetAnchorCertificatesOnly(trust, true)
        SecTrustSetVerifyDate(trust, date as CFDate)
        var error: CFError?
        if SecTrustEvaluateWithError(trust, &error) { return false }
        guard let error = error else { return false }
        return DATE_ERRORS.contains(CFErrorGetCode(error))
    }

    /// errSecCertificateExpired and errSecCertificateNotValidYet, and the
    /// older CSSM codes for the same two.
    private static let DATE_ERRORS: Set<Int> = [
        Int(errSecCertificateExpired), Int(errSecCertificateNotValidYet), -2_147_409_654, -2_147_409_653,
    ]

    /// The phone's own trust store, with the normal TLS checks for `host`.
    static func systemTrusts(_ trust: SecTrust, host: String) -> Bool {
        let policy = SecPolicyCreateSSL(true, host as CFString)
        guard SecTrustSetPolicies(trust, policy) == errSecSuccess else { return false }
        var error: CFError?
        return SecTrustEvaluateWithError(trust, &error)
    }
}
