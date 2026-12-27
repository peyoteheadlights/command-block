import Core
import SwiftUI

/// Connecting the phone to a PC: Tailscale first, then the pairing code (or
/// a typed address), checking it, and the error screens.
struct PairingFlowView: View {
    private enum Phase: Equatable {
        case welcome
        case connect
        case typing
        case checking
        case confirm(Pairing, String)
        case mismatch
        case failed(message: String, detail: String?, retry: Pairing?)
    }

    @Environment(AppModel.self) private var model
    @Environment(\.openURL) private var openURL
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @State private var phase: Phase = .welcome
    /// What the sheet shows; kept while it slides away so it doesn't change.
    @State private var sheetPhase: Phase = .typing
    /// True until the scanner has fully closed, so the sheet waits for it.
    @State private var coverUp = false
    @State private var scanning = false
    @State private var address = ""
    @State private var addressProblem: String?

    var body: some View {
        if CompactPhone(horizontal: horizontal, vertical: vertical).on {
            phoneBody
        } else {
            wideBody
        }
    }

    // MARK: - Upright phone

    /// Welcome, with the short steps as sheets over it. Tailscale is left to
    /// App settings here.
    private var phoneBody: some View {
        let palette = model.basePalette(colorScheme)
        return Group {
            if case .failed(let message, let detail, let retry) = phase {
                cantReach(message, detail, retry, palette)
            } else {
                WelcomeHero(
                    palette: palette,
                    onScan: {
                        coverUp = true
                        scanning = true
                    },
                    onType: {
                        addressProblem = nil
                        phase = .typing
                    },
                    onPaste: pasteInvite
                )
            }
        }
        .sheet(isPresented: sheetShown) {
            VStack(alignment: .leading, spacing: 14) {
                phoneSheet(palette)
            }
            .padding(.horizontal, 20)
            .padding(.top, 28)
            .padding(.bottom, 12)
            .fitSheet(palette: palette)
            .interactiveDismissDisabled(phase == .checking)
        }
        .onChange(of: phase) { _, now in
            if inSheet { sheetPhase = now }
        }
        .fullScreenCover(isPresented: $scanning, onDismiss: { coverUp = false }) {
            ScannerSheet(onPairing: { pairing in
                scanning = false
                check(pairing)
            }, onType: {
                scanning = false
                addressProblem = nil
                phase = .typing
            })
        }
    }

    private var inSheet: Bool {
        switch phase {
        case .typing, .checking, .confirm, .mismatch: return true
        default: return false
        }
    }

    /// Pulling the sheet down goes back to Welcome. The sheet steps aside
    /// for the scanner, the lock and the app switcher.
    private var sheetShown: Binding<Bool> {
        let covered = coverUp || model.locked || scenePhase != .active
        return Binding(get: { inSheet && !covered }, set: { if !$0 && inSheet && !covered { phase = .welcome } })
    }

    @ViewBuilder
    private func phoneSheet(_ palette: Palette) -> some View {
        switch sheetPhase {
        case .typing:
            PageTitle(title: model.t("mobile.type.title"), palette: palette)
            TextField(model.t("mobile.type.label"), text: $address)
                .font(.system(.body, design: .monospaced))
                .textFieldStyle(.roundedBorder)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled(true)
                .submitLabel(.go)
                .onSubmit { submitAddress() }
                .frame(minHeight: 44)
            if let problem = addressProblem {
                Text(problem)
                    .font(.callout)
                    .foregroundStyle(palette.danger)
            }
            Button {
                submitAddress()
            } label: {
                Text(model.t("mobile.type.go"))
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
        case .confirm(let pairing, let fingerprint):
            backButton(palette)
            PageTitle(title: model.t("mobile.pair.confirm_title"), palette: palette)
            HStack(spacing: 14) {
                Image(systemName: "desktopcomputer")
                    .font(.title2)
                    .foregroundStyle(palette.textSecondary)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(pairing.host).font(CbType.h2).foregroundStyle(palette.textPrimary)
                    Text(String(pairing.port)).font(CbType.small).foregroundStyle(palette.textSecondary)
                }
            }
            .accessibilityElement(children: .combine)
            VStack(alignment: .leading, spacing: 6) {
                Text(model.t("pair.fingerprint"))
                    .font(CbType.small)
                    .foregroundStyle(palette.textSecondary)
                Text(formatFingerprint(fingerprint))
                    .font(.system(.callout, design: .monospaced))
                    .foregroundStyle(palette.textPrimary)
                    .textSelection(.enabled)
                    .multilineTextAlignment(.center)
                    .padding(14)
                    .frame(maxWidth: .infinity)
                    .background(palette.sunken, in: RoundedRectangle(cornerRadius: 12))
            }
            .accessibilityElement(children: .combine)
            Button {
                confirmed(pairing, fingerprint)
            } label: {
                Label(model.t("mobile.pair.confirm_yes"), systemImage: "checkmark")
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            Button {
                phase = .mismatch
            } label: {
                Label(model.t("mobile.pair.confirm_no"), systemImage: "xmark")
            }
            .buttonStyle(CbButtonStyle(kind: .danger, palette: palette, big: true))
        case .mismatch:
            PageTitle(title: model.t("mobile.pair.confirm_title"), palette: palette)
            Text(model.t("mobile.pair.confirm_no_body"))
                .foregroundStyle(palette.danger)
            Button {
                phase = .welcome
            } label: {
                Text(model.t("mobile.pair.start_over"))
            }
            .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
        case .checking:
            HStack(spacing: 16) {
                ProgressView()
                    .controlSize(.large)
                Text(model.t("mobile.pair.checking"))
                    .foregroundStyle(palette.textSecondary)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 12)
            .accessibilityElement(children: .combine)
        case .welcome, .connect, .failed:
            EmptyView()
        }
    }

    private func backButton(_ palette: Palette) -> some View {
        Button {
            phase = .welcome
        } label: {
            Image(systemName: CbIcon.back)
                .font(.system(size: 20, weight: .semibold))
                .foregroundStyle(palette.accentInk)
                .frame(width: 44, height: 44, alignment: .leading)
        }
        .accessibilityLabel(model.t("mobile.common.close"))
    }

    private func cantReach(_ message: String, _ detail: String?, _ retry: Pairing?, _ palette: Palette) -> some View {
        Hero(title: message, palette: palette) {
            Image(systemName: "desktopcomputer")
                .font(.system(size: 48))
                .foregroundStyle(palette.danger)
                .frame(width: 112, height: 112)
                .background(palette.color("--danger-soft", palette.sunken), in: RoundedRectangle(cornerRadius: 32, style: .continuous))
                .accessibilityHidden(true)
        } under: {
            if let retry = retry {
                Text(retry.host)
                    .font(CbType.small)
                    .foregroundStyle(palette.textSecondary)
            }
            if let detail = detail {
                Text(detail)
                    .font(.system(.footnote, design: .monospaced))
                    .foregroundStyle(palette.textSecondary)
                    .multilineTextAlignment(.center)
                    .textSelection(.enabled)
            }
        } buttons: {
            if let retry = retry {
                Button {
                    check(retry)
                } label: {
                    Label(model.t("mobile.pair.try_again"), systemImage: "arrow.clockwise")
                }
                .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            }
            Button {
                phase = .welcome
            } label: {
                Text(model.t("mobile.pair.start_over"))
            }
            .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
        }
    }

    // MARK: - Tablets and phones on their side

    private var wideBody: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    content
                }
                .padding(20)
                .frame(maxWidth: 560, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    if showsStartOver {
                        Button(model.t("mobile.pair.start_over")) {
                            phase = .welcome
                        }
                    }
                }
            }
        }
        .sheet(isPresented: $scanning) {
            ScannerSheet { pairing in
                scanning = false
                check(pairing)
            }
        }
    }

    private var title: String {
        switch phase {
        case .typing: return model.t("mobile.type.title")
        case .confirm: return model.t("mobile.pair.confirm_title")
        default: return model.t("mobile.app_name")
        }
    }

    private var showsStartOver: Bool {
        switch phase {
        case .welcome, .connect, .checking: return false
        default: return true
        }
    }

    @ViewBuilder
    private var content: some View {
        switch phase {
        case .welcome:
            welcome
        case .connect:
            connect
        case .typing:
            typing
        case .checking:
            checking
        case .confirm(let pairing, let fingerprint):
            confirm(pairing, fingerprint)
        case .mismatch:
            mismatch
        case .failed(let message, let detail, let retry):
            failed(message, detail, retry)
        }
    }

    // MARK: - Screens

    private var welcome: some View {
        VStack(alignment: .leading, spacing: 20) {
            Image(systemName: "server.rack")
                .font(.system(size: 48))
                .foregroundStyle(.tint)
                .accessibilityHidden(true)
            Text(model.t("mobile.welcome.title"))
                .font(.heading(.largeTitle))
            Text(model.t("mobile.welcome.lead"))
                .font(.body)
            Text(model.t("mobile.welcome.need_tailscale"))
                .font(.body)
                .foregroundStyle(.secondary)
            Button {
                if let url = URL(string: Links.tailscaleAppStore) {
                    openURL(url)
                }
            } label: {
                Label(model.t("mobile.welcome.get_tailscale"), systemImage: "arrow.down.app")
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered)
            Button {
                phase = .connect
            } label: {
                Text(model.t("mobile.welcome.have_tailscale"))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.borderedProminent)
        }
    }

    private var connect: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text(model.t("mobile.welcome.scan"))
                .font(.heading(.title))
            Text(model.t("mobile.welcome.scan_hint"))
                .font(.body)
                .foregroundStyle(.secondary)
            Button {
                scanning = true
            } label: {
                Label(model.t("mobile.welcome.scan"), systemImage: "qrcode.viewfinder")
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.borderedProminent)
            Button {
                addressProblem = nil
                phase = .typing
            } label: {
                Text(model.t("mobile.welcome.type"))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered)
            Button {
                pasteInvite()
            } label: {
                Text(model.t("mobile.welcome.paste"))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered)
            Text(model.t("mobile.welcome.paste_hint"))
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private var typing: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(model.t("mobile.type.label"))
                .font(.headline)
            TextField(model.t("mobile.type.label"), text: $address)
                .textFieldStyle(.roundedBorder)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled(true)
                .submitLabel(.go)
                .onSubmit { submitAddress() }
                .frame(minHeight: 44)
            Text(model.t("mobile.type.hint"))
                .font(.footnote)
                .foregroundStyle(.secondary)
            if let problem = addressProblem {
                Text(problem)
                    .font(.callout)
                    .foregroundStyle(.red)
            }
            Button {
                submitAddress()
            } label: {
                Text(model.t("mobile.type.go"))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.borderedProminent)
            .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
        }
    }

    private var checking: some View {
        VStack(spacing: 16) {
            ProgressView()
                .controlSize(.large)
            Text(model.t("mobile.pair.checking"))
                .font(.body)
        }
        .frame(maxWidth: .infinity, minHeight: 240)
        .accessibilityElement(children: .combine)
    }

    private func confirm(_ pairing: Pairing, _ fingerprint: String) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            Text(model.t("mobile.pair.confirm_lead"))
                .font(.body)
            Text(pairing.host)
                .font(.headline)
            Text(formatFingerprint(fingerprint))
                .font(.system(.callout, design: .monospaced))
                .textSelection(.enabled)
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(uiColor: .secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10))
            Button {
                confirmed(pairing, fingerprint)
            } label: {
                Text(model.t("mobile.pair.confirm_yes"))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.borderedProminent)
            Button(role: .destructive) {
                phase = .mismatch
            } label: {
                Text(model.t("mobile.pair.confirm_no"))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered)
        }
    }

    private var mismatch: some View {
        VStack(alignment: .leading, spacing: 20) {
            Image(systemName: "exclamationmark.shield")
                .font(.system(size: 44))
                .foregroundStyle(.red)
                .accessibilityHidden(true)
            Text(model.t("mobile.pair.confirm_no_body"))
                .font(.body)
            startOverButton
        }
    }

    private func failed(_ message: String, _ detail: String?, _ retry: Pairing?) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            Image(systemName: "exclamationmark.triangle")
                .font(.system(size: 44))
                .foregroundStyle(.orange)
                .accessibilityHidden(true)
            Text(message)
                .font(.body)
            if let detail = detail {
                Text(detail)
                    .font(.system(.footnote, design: .monospaced))
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            if let retry = retry {
                Button {
                    check(retry)
                } label: {
                    Text(model.t("mobile.pair.try_again"))
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
                .buttonStyle(.borderedProminent)
            }
            startOverButton
        }
    }

    private var startOverButton: some View {
        Button {
            phase = .welcome
        } label: {
            Text(model.t("mobile.pair.start_over"))
                .frame(maxWidth: .infinity, minHeight: 44)
        }
        .buttonStyle(.bordered)
    }

    // MARK: - Actions

    /// "Paste invite link": the copied message, with the link somewhere in it.
    private func pasteInvite() {
        let text = UIPasteboard.general.string ?? ""
        guard InviteLink.parse(text) != nil, let link = InviteLink.url(text), let pairing = try? PairingLink.parse(link) else {
            phase = .failed(message: model.t("mobile.invite.paste_empty"), detail: nil, retry: nil)
            return
        }
        model.pendingInvite = InviteLink.parse(text)
        check(pairing)
    }

    private func submitAddress() {
        model.pendingInvite = InviteLink.parse(address)
        do {
            let pairing = try PairingLink.parse(model.pendingInvite != nil ? InviteLink.url(address) ?? address : address)
            addressProblem = nil
            check(pairing)
        } catch let error as PairingParseError {
            addressProblem = model.t(error.problem.key)
        } catch {
            addressProblem = model.t(PairingProblem.notAnAddress.key)
        }
    }

    private func check(_ pairing: Pairing) {
        phase = .checking
        let pairer = model.makePairer()
        Task {
            let result = await pairer.check(pairing)
            handle(result, pairing)
        }
    }

    private func confirmed(_ pairing: Pairing, _ fingerprint: String) {
        phase = .checking
        let pairer = model.makePairer()
        Task {
            let result = await pairer.confirm(pairing, fingerprint: fingerprint)
            handle(result, pairing)
        }
    }

    private func handle(_ result: PairResult, _ tried: Pairing) {
        switch result {
        case .paired(let pairing, _):
            model.paired(pairing)
        case .confirmFingerprint(let pairing, let fingerprint):
            phase = .confirm(pairing, fingerprint)
        case .refused(let problem):
            var detail: String? = nil
            if model.technical, case .certificateChanged(let presented) = problem, let presented = presented {
                // Technical mode names the certificate the PC showed.
                detail = formatFingerprint(presented)
            }
            phase = .failed(message: problem.message(model.strings), detail: detail, retry: tried)
        case .incompatible(let fit):
            let key = fit.key ?? "mobile.pair.too_new"
            phase = .failed(message: model.t(key), detail: nil, retry: tried)
        }
    }
}

/// Addresses the app opens. Other companies' sites and GitHub open in
/// Safari's in-app view; the sign-in token never goes to any web page.
enum Links {
    static let tailscaleAppStore = "https://apps.apple.com/app/tailscale/id1470499037"
    static let repository = "https://github.com/peyoteheadlights/command-block"
    static let releases = "https://github.com/peyoteheadlights/command-block/releases"
    /// Where an invited moderator gets the app: Google Play and the App Store once they exist.
    static let appDownload = releases
    static let tailscaleSharing = "https://tailscale.com/kb/1084/sharing"
    static let privacy = "https://github.com/peyoteheadlights/command-block/blob/main/PRIVACY.md"
    static let report = "https://github.com/peyoteheadlights/command-block/issues/new?template=bug_report.yml"
    static let suggest = "https://github.com/peyoteheadlights/command-block/issues/new?template=feature_request.yml"
    // Placeholders until the accounts exist; shared/links.json has the same.
    static let sponsors = "https://github.com/sponsors/peyoteheadlights"
    static let kofi = "https://ko-fi.com/peyoteheadlights"
}
