import Core
import LocalAuthentication
import SwiftUI

@main
struct ServerControllerApp: App {
    @UIApplicationDelegateAdaptor(PushDelegate.self) private var push
    @State private var model = AppModel()

    init() {
        _ = Bundled.fonts  // Archivo, before the first heading is drawn
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .preferredColorScheme(model.theme.colorScheme)
                // Section headings keep their sentence case, never ALL CAPS.
                .textCase(nil)
        }
    }
}

/// Pairing, then signing in, then the app; locked behind the phone's own
/// unlock, and covered while the app switcher takes its picture.
struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        ZStack {
            content
            if model.locked {
                LockView()
                    .zIndex(1)
            }
            if scenePhase != .active {
                PrivacyCover()
                    .zIndex(2)
            }
        }
        .tint(model.basePalette(colorScheme).accentInk)
        .onChange(of: scenePhase) { _, phase in
            model.scenePhaseChanged(phase)
        }
        .onOpenURL { url in
            model.open(url)
        }
    }

    @ViewBuilder
    private var content: some View {
        if model.pairing == nil {
            PairingFlowView()
        } else if model.pendingInvite != nil, !model.signedIn || model.inviteOverSignIn {
            InviteAccountView()
        } else if !model.signedIn {
            SignInView()
        } else {
            MainTabView()
        }
    }
}

/// What the app switcher shows instead of the screen.
struct PrivacyCover: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        ZStack {
            Color(uiColor: .systemBackground)
                .ignoresSafeArea()
            VStack(spacing: 12) {
                Image(systemName: "server.rack")
                    .font(.system(size: 48))
                    .foregroundStyle(.secondary)
                    .accessibilityHidden(true)
                Text(model.t("mobile.app_name"))
                    .font(.heading(.title2))
            }
        }
    }
}

/// Asks for Face ID, Touch ID or the passcode before anything is shown.
struct LockView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.colorScheme) private var colorScheme
    @State private var asking = false

    var body: some View {
        Group {
            if CompactPhone(horizontal: horizontal, vertical: vertical).on {
                phoneBody
            } else {
                wideBody
            }
        }
        .task {
            ask()
        }
    }

    private var phoneBody: some View {
        let palette = model.basePalette(colorScheme)
        return Hero(title: model.t("mobile.lock.title"), palette: palette) {
            AppLogo()
        } under: {
            if let icon = biometryIcon {
                Image(systemName: icon)
                    .font(.system(size: 30))
                    .foregroundStyle(palette.accentInk)
                    .frame(width: 64, height: 64)
                    .background(palette.accentSoft, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                    .padding(.top, 30)
                    .accessibilityHidden(true)
            }
        } buttons: {
            Button {
                ask()
            } label: {
                Label(model.t("mobile.lock.unlock"), systemImage: "lock.fill")
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            .disabled(asking)
        }
    }

    /// Face ID, Touch ID or Optic ID, whichever this phone has set up.
    private var biometryIcon: String? {
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else { return nil }
        switch context.biometryType {
        case .faceID: return "faceid"
        case .touchID: return "touchid"
        case .opticID: return "opticid"
        default: return nil
        }
    }

    private var wideBody: some View {
        ZStack {
            Color(uiColor: .systemBackground)
                .ignoresSafeArea()
            VStack(spacing: 20) {
                Image(systemName: "lock.fill")
                    .font(.system(size: 44))
                    .foregroundStyle(.secondary)
                    .accessibilityHidden(true)
                Text(model.t("mobile.lock.title"))
                    .font(.heading(.title2))
                    .multilineTextAlignment(.center)
                Button {
                    ask()
                } label: {
                    Text(model.t("mobile.lock.unlock"))
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
                .buttonStyle(.borderedProminent)
                .disabled(asking)
                .padding(.horizontal, 32)
            }
            .padding()
        }
    }

    private func ask() {
        guard !asking else { return }
        asking = true
        Task {
            await model.unlock()
            asking = false
        }
    }
}
