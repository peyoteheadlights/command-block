import Core
import SwiftUI

/// The agent's own username and password. The sign-in is kept on the
/// phone (in the Keychain), behind the app's unlock.
struct SignInView: View {
    private enum Field {
        case username
        case password
    }

    @Environment(AppModel.self) private var model
    @State private var username = ""
    @State private var password = ""
    @State private var working = false
    @State private var problem: String?
    @State private var confirmForget = false
    @FocusState private var focus: Field?
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @State private var shown = false

    var body: some View {
        if CompactPhone(horizontal: horizontal, vertical: vertical).on {
            phoneBody
        } else {
            wideBody
        }
    }

    /// The sheet steps aside for the lock and the app switcher.
    private var covered: Bool { model.locked || scenePhase != .active }

    /// Upright phones: a sheet over Welcome that can't be pulled away. It
    /// opens once this screen is up, after the pairing sheet has gone.
    private var phoneBody: some View {
        let palette = model.basePalette(colorScheme)
        return WelcomeHero(palette: palette)
            .allowsHitTesting(false)
            .sheet(isPresented: Binding(get: { shown && !covered }, set: { _ in })) {
                VStack(alignment: .leading, spacing: 14) {
                    PageTitle(
                        title: model.t("mobile.signin.title"),
                        sub: model.pairing.map { model.t("mobile.signin.pc", ["host": $0.host]) },
                        palette: palette
                    )
                    if let notice = model.signInNotice {
                        Text(notice)
                            .foregroundStyle(palette.danger)
                    }
                    fields
                        .textFieldStyle(.roundedBorder)
                    if let problem = problem {
                        Text(problem)
                            .foregroundStyle(palette.danger)
                    }
                    Button {
                        submit()
                    } label: {
                        Text(working ? model.t("login.signing_in") : model.t("login.sign_in"))
                    }
                    .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
                    .disabled(working || username.isEmpty || password.isEmpty)
                    Button(model.t("mobile.settings.forget_pc")) {
                        confirmForget = true
                    }
                    .font(CbType.button)
                    .foregroundStyle(palette.danger)
                    .frame(maxWidth: .infinity, minHeight: 44)
                }
                .padding(.horizontal, 20)
                .padding(.top, 28)
                .padding(.bottom, 12)
                .fitSheet(palette: palette)
                .interactiveDismissDisabled()
                .modifier(forgetAlert)
            }
            .task { shown = true }
    }

    @ViewBuilder
    private var fields: some View {
        TextField(model.t("login.username"), text: $username)
            .textContentType(.username)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled(true)
            .focused($focus, equals: .username)
            .submitLabel(.next)
            .onSubmit { focus = .password }
            .frame(minHeight: 44)
        SecureField(model.t("login.password"), text: $password)
            .textContentType(.password)
            .focused($focus, equals: .password)
            .submitLabel(.go)
            .onSubmit { submit() }
            .frame(minHeight: 44)
    }

    private var forgetAlert: ForgetAlert {
        ForgetAlert(model: model, shown: $confirmForget)
    }

    private var wideBody: some View {
        NavigationStack {
            Form {
                Section {
                    Text(model.t("mobile.signin.lead"))
                    if let host = model.pairing?.host {
                        Text(model.t("mobile.signin.pc", ["host": host]))
                            .foregroundStyle(.secondary)
                    }
                    if let notice = model.signInNotice {
                        Text(notice)
                            .foregroundStyle(.orange)
                    }
                }
                Section {
                    fields
                } footer: {
                    Text(model.t("mobile.signin.stays"))
                }
                if let problem = problem {
                    Section {
                        Text(problem)
                            .foregroundStyle(.red)
                    }
                }
                Section {
                    Button {
                        submit()
                    } label: {
                        HStack {
                            Spacer()
                            Text(working ? model.t("login.signing_in") : model.t("login.sign_in"))
                                .fontWeight(.semibold)
                            Spacer()
                        }
                        .frame(minHeight: 44)
                    }
                    .disabled(working || username.isEmpty || password.isEmpty)
                }
                Section {
                    Button(model.t("mobile.pair.start_over"), role: .destructive) {
                        confirmForget = true
                    }
                    .frame(minHeight: 44)
                }
            }
            .navigationTitle(model.t("mobile.signin.title"))
            .modifier(forgetAlert)
        }
    }

    private func submit() {
        guard !working, !username.isEmpty, !password.isEmpty else { return }
        working = true
        problem = nil
        let name = username
        let secret = password
        Task {
            do {
                try await model.signIn(username: name, password: secret)
                password = ""
            } catch {
                let failure = model.client?.translateFailure(error) ?? AgentError.unreachable
                model.note(failure)
                problem = failure.message(model.strings)
            }
            working = false
        }
    }
}

/// Asks before forgetting the paired PC.
private struct ForgetAlert: ViewModifier {
    let model: AppModel
    @Binding var shown: Bool

    func body(content: Self.Content) -> some View {
        content.alert(model.t("mobile.settings.forget_pc_title"), isPresented: $shown) {
            Button(model.t("mobile.settings.forget_pc"), role: .destructive) {
                Task { await model.forgetPC() }
            }
            Button(model.t("mobile.common.cancel"), role: .cancel) {}
        } message: {
            Text(model.t("mobile.settings.forget_pc_body"))
        }
    }
}

/// An invite opened: the name the owner chose is filled in; the moderator
/// chooses the password, and the phone signs in as them.
struct InviteAccountView: View {
    @Environment(AppModel.self) private var model
    @State private var password = ""
    @State private var repeated = ""
    @State private var checked = false
    @State private var working = false
    @State private var problem: String?
    /// The invite can't be used (used, cancelled, run out): only starting over helps.
    @State private var ended = false
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @State private var shown = false

    var body: some View {
        Group {
            if CompactPhone(horizontal: horizontal, vertical: vertical).on {
                phoneBody
            } else {
                wideBody
            }
        }
        .task { await check() }
    }

    /// The sheet steps aside for the lock and the app switcher.
    private var covered: Bool { model.locked || scenePhase != .active }

    /// Upright phones: a sheet over Welcome that can't be pulled away. It
    /// opens once this screen is up, after the pairing sheet has gone.
    private var phoneBody: some View {
        let palette = model.basePalette(colorScheme)
        return WelcomeHero(palette: palette)
            .allowsHitTesting(false)
            .sheet(isPresented: Binding(get: { shown && !covered }, set: { _ in })) {
                VStack(alignment: .leading, spacing: 14) {
                    PageTitle(
                        title: model.t("mobile.invite.title"),
                        sub: model.pairing.map { model.t("mobile.signin.pc", ["host": $0.host]) },
                        palette: palette
                    )
                    if let problem = problem {
                        Text(problem).foregroundStyle(palette.danger)
                    }
                    if !checked && !ended {
                        ProgressView(model.t("mobile.invite.checking"))
                    } else if !ended {
                        LabeledContent(model.t("mobile.invite.name"), value: model.pendingInvite?.username ?? "")
                        passwords(palette.danger)
                            .textFieldStyle(.roundedBorder)
                        Button {
                            submit()
                        } label: {
                            Text(model.t(working ? "mobile.invite.going" : "mobile.invite.go"))
                        }
                        .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
                        .disabled(working || password.count < Moderators.minPassword || password != repeated)
                    }
                    leave
                        .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
                }
                .padding(.horizontal, 20)
                .padding(.top, 28)
                .padding(.bottom, 12)
                .fitSheet(palette: palette)
                .interactiveDismissDisabled()
            }
            .task { shown = true }
    }

    @ViewBuilder
    private func passwords(_ danger: Color) -> some View {
        SecureField(model.t("mobile.invite.password"), text: $password)
            .textContentType(.newPassword)
            .frame(minHeight: 44)
        if !password.isEmpty && password.count < Moderators.minPassword {
            Text(model.t("mobile.invite.too_short")).foregroundStyle(danger)
        }
        SecureField(model.t("mobile.invite.repeat"), text: $repeated)
            .textContentType(.newPassword)
            .frame(minHeight: 44)
        if !repeated.isEmpty && repeated != password {
            Text(model.t("mobile.invite.mismatch")).foregroundStyle(danger)
        }
    }

    /// Back to the sign-in when the invite came over it, otherwise start over.
    @ViewBuilder
    private var leave: some View {
        if model.inviteOverSignIn {
            Button(model.t("mobile.common.cancel")) { model.cancelInvite() }
                .frame(minHeight: 44)
        } else {
            Button(model.t("mobile.pair.start_over"), role: .destructive) {
                Task { await model.forgetPC() }
            }
            .frame(minHeight: 44)
        }
    }

    private var wideBody: some View {
        NavigationStack {
            Form {
                Section {
                    Text(model.t("mobile.invite.lead"))
                    if let host = model.pairing?.host {
                        Text(model.t("mobile.signin.pc", ["host": host]))
                            .foregroundStyle(.secondary)
                    }
                }
                if let problem = problem {
                    Section {
                        Text(problem).foregroundStyle(.red)
                    }
                }
                if !checked && !ended {
                    Section {
                        ProgressView(model.t("mobile.invite.checking"))
                    }
                } else if !ended {
                    Section {
                        LabeledContent(model.t("mobile.invite.name"), value: model.pendingInvite?.username ?? "")
                        passwords(.red)
                    } footer: {
                        Text(model.t("mobile.invite.hint"))
                    }
                    Section {
                        Button {
                            submit()
                        } label: {
                            Text(model.t(working ? "mobile.invite.going" : "mobile.invite.go"))
                                .fontWeight(.semibold)
                                .frame(maxWidth: .infinity, minHeight: 44)
                        }
                        .disabled(working || password.count < Moderators.minPassword || password != repeated)
                    } footer: {
                        Text(model.t("mobile.signin.stays"))
                    }
                }
                Section {
                    leave
                }
            }
            .navigationTitle(model.t("mobile.invite.title"))
        }
    }

    /// Asks the PC who the invite is for; a used, cancelled or run-out one says so.
    private func check() async {
        guard let client = model.client, let invite = model.pendingInvite else { return }
        client.invite = invite.token
        do {
            _ = try await client.checkInvite(token: invite.token)
            checked = true
        } catch {
            let failure = client.translateFailure(error)
            model.note(failure)
            problem = failure.message(model.strings)
            ended = true
        }
    }

    private func submit() {
        guard !working, password.count >= Moderators.minPassword, password == repeated else { return }
        working = true
        problem = nil
        let secret = password
        Task {
            do {
                try await model.acceptInvite(password: secret)
            } catch {
                let failure = model.client?.translateFailure(error) ?? AgentError.unreachable
                model.note(failure)
                problem = failure.message(model.strings)
            }
            working = false
        }
    }
}
