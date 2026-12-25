import Core
import SwiftUI

/// Appearance, Unlock, lock-screen alerts, This PC, and Help and About.
struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @State private var confirmSignOut = false
    @State private var confirmForget = false
    @State private var working = false
    @State private var scanning = false
    /// A scanned code for another PC, waiting for "Switch".
    @State private var otherPc: Pairing?
    @State private var rescanProblem: String?
    @State private var streamerOn = StreamerMode.on
    @State private var shownAgain: String?
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    /// Upright phones drop the lines that only explain a row.
    private var compact: Bool { CompactPhone(horizontal: horizontal, vertical: vertical).on }

    var body: some View {
        NavigationStack {
            Form {
                people
                appearance
                streamer
                showAll
                unlock
                lockScreenAlerts
                deviceAlerts
                thisPC
                Section {
                    NavigationLink {
                        HelpAboutView()
                    } label: {
                        if compact {
                            Label(model.t("mobile.settings.help"), systemImage: "questionmark.circle")
                        } else {
                            Text(model.t("mobile.settings.help"))
                        }
                    }
                    .frame(minHeight: 44)
                }
            }
            .navigationTitle(model.t("mobile.settings.title"))
            .task { await model.loadDeviceAlerts() }
            .alert(model.t("mobile.settings.sign_out_title"), isPresented: $confirmSignOut) {
                Button(model.t("mobile.settings.sign_out"), role: .destructive) {
                    working = true
                    Task {
                        await model.signOut()
                        working = false
                    }
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) {}
            } message: {
                Text(model.t("mobile.settings.sign_out_body"))
            }
            .alert(model.t("mobile.settings.forget_pc_title"), isPresented: $confirmForget) {
                Button(model.t("mobile.settings.forget_pc"), role: .destructive) {
                    working = true
                    Task {
                        await model.forgetPC()
                        working = false
                    }
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) {}
            } message: {
                Text(model.t("mobile.settings.forget_pc_body"))
            }
            .alert(
                model.t("mobile.rescan.other_title"),
                isPresented: Binding(get: { otherPc != nil }, set: { if !$0 { otherPc = nil } }),
                presenting: otherPc
            ) { next in
                Button(model.t("mobile.rescan.switch"), role: .destructive) {
                    check(next)
                }
                Button(model.t("mobile.common.cancel"), role: .cancel) {}
            } message: { next in
                Text(model.t("mobile.rescan.other_body", [
                    "address": "\(next.host):\(next.port)",
                    "current": model.pairing.map { "\($0.host):\($0.port)" } ?? model.t("value.unknown"),
                ]))
            }
            .sheet(isPresented: $scanning) {
                ScannerSheet { next in
                    scanning = false
                    scanned(next)
                }
            }
        }
    }

    // MARK: - Scan the code again

    /// The same address and port keeps the sign-in (a renewed certificate);
    /// another PC is asked about first, and signs this phone out.
    private func scanned(_ next: Pairing) {
        if let current = model.pairing, !current.samePc(next) {
            otherPc = next
        } else {
            check(next)
        }
    }

    private func check(_ next: Pairing) {
        working = true
        rescanProblem = nil
        let pairer = model.makePairer()
        Task {
            let result = await pairer.check(next)
            switch result {
            case .paired(let pairing, _):
                await model.rescanned(pairing)
            case .confirmFingerprint:
                // A scanned code always names the certificate; this one didn't match.
                rescanProblem = AgentError.certificateNotTrusted(presented: nil).message(model.strings)
            case .refused(let problem):
                rescanProblem = problem.message(model.strings)
            case .incompatible(let fit):
                rescanProblem = model.t(fit.key ?? "mobile.pair.too_new")
            }
            working = false
        }
    }

    private var people: some View {
        Section(model.t("mobile.settings.people")) {
            // The owner's password is reset on the PC, and their devices are in PC settings.
            // Shown until the PC says who this is, so a moderator can always reach it.
            if model.me?.isOwner != true {
                NavigationLink {
                    AccountView()
                } label: {
                    LabeledContent(model.t("account.title"), value: model.me?.user ?? "")
                }
                .frame(minHeight: 44)
            }
            if model.me?.isOwner == true {
                NavigationLink(model.t("mobile.mod.title")) {
                    ModeratorsView()
                }
                .frame(minHeight: 44)
                NavigationLink {
                    PcSettingsScreen()
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.t("page.app_settings"))
                        // A new version shows here too, so the owner sees it without opening PC settings.
                        if let update = model.pcSettings.update, update.available, let version = update.latest?.version {
                            Text(model.t("update.available", ["version": version])).font(.footnote).foregroundStyle(.secondary)
                        } else if !compact {
                            Text(model.t("mobile.pc.hint")).font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                }
                .frame(minHeight: 44)
                NavigationLink {
                    DiscordView()
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.t("discord.title"))
                        if !compact {
                            Text(model.t("mobile.discord.hint")).font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                }
                .frame(minHeight: 44)
                if compact {
                    NavigationLink(model.t("desktop.pcs.title")) {
                        YourPcsView()
                    }
                    .frame(minHeight: 44)
                }
            }
        }
        .task(id: model.me?.isOwner == true) {
            if model.me?.isOwner == true { await model.pcSettings.loadUpdate() }
        }
    }

    private var appearance: some View {
        Section(model.t("mobile.settings.appearance")) {
            Picker(model.t("mobile.settings.theme"), selection: Binding(
                get: { model.theme },
                set: { model.setTheme($0) }
            )) {
                ForEach(ThemeChoice.allCases) { choice in
                    Text(model.t(choice.labelKey)).tag(choice)
                }
            }
            .frame(minHeight: 44)
            let words = Picker(model.t("mobile.settings.words"), selection: Binding(
                get: { model.technical },
                set: { model.setTechnical($0) }
            )) {
                Text(model.t("mode.simple")).tag(false)
                Text(model.t("mode.technical")).tag(true)
            }
            if compact {
                words.pickerStyle(.segmented).frame(minHeight: 44)
            } else {
                words.frame(minHeight: 44)
            }
        }
    }

    /// Streamer mode, kept on this phone (StreamerText.swift).
    private var streamer: some View {
        Section {
            Toggle(model.t("streamer.switch"), isOn: Binding(
                get: { streamerOn },
                set: { on in
                    StreamerMode.on = on
                    streamerOn = on
                }
            ))
            .frame(minHeight: 44)
        } header: {
            Text(model.t("streamer.title"))
        } footer: {
            if !compact { Text(model.t("streamer.hint")) }
        }
    }

    /// "Show all warnings again": every "Don't show again" is undone.
    private var showAll: some View {
        Section {
            Button(model.t("tips.show_all")) {
                Task {
                    let ok = await model.showAllAgain()
                    shownAgain = model.t(ok ? "tips.show_all_done" : "tips.show_all_failed")
                }
            }
            .frame(minHeight: 44)
        } footer: {
            if let shownAgain {
                Text(shownAgain)
            } else if !compact {
                Text(model.t("tips.show_all_hint"))
            }
        }
    }

    private var unlock: some View {
        Section {
            Toggle(model.t("mobile.settings.unlock_on"), isOn: Binding(
                get: { model.unlockEnabled },
                set: { model.setUnlock($0) }
            ))
            .frame(minHeight: 44)
        } header: {
            Text(model.t("mobile.settings.unlock"))
        } footer: {
            if AppModel.deviceLockAvailable() {
                if !compact { Text(model.t("mobile.settings.unlock_hint")) }
            } else {
                Text(model.t("mobile.lock.unavailable"))
            }
        }
    }

    private var lockScreenAlerts: some View {
        Section {
            Toggle(model.t("mobile.settings.lock_alerts_on"), isOn: Binding(
                get: { model.lockScreenAlerts },
                set: { on in Task { await model.chooseLockScreenAlerts(on) } }
            ))
            .frame(minHeight: 44)
            .disabled(model.phoneBusy)
            if let problem = model.phoneProblem {
                Label(problem, systemImage: "exclamationmark.triangle")
                    .foregroundStyle(.red)
            }
        } header: {
            Text(model.t("mobile.settings.lock_alerts"))
        } footer: {
            if !compact { Text(model.t("mobile.settings.lock_alerts_hint_ios")) }
        }
    }

    /// The shared list from PC settings, or this iPhone's own choice of
    /// alerts (kept with this sign-in on the PC).
    @ViewBuilder
    private var deviceAlerts: some View {
        if let chosen = model.deviceAlerts {
            Section {
                Toggle(isOn: Binding(
                    get: { chosen.own },
                    set: { own in Task { await model.chooseDeviceAlerts(own: own, events: chosen.chosen) } }
                )) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.t("desktop.device_alerts.own"))
                        if !compact {
                            Text(model.t("desktop.device_alerts.own_hint"))
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                .frame(minHeight: 44)
                if chosen.own {
                    ForEach(chosen.events.keys.sorted(), id: \.self) { event in
                        Toggle(model.t("alert_event.\(event)"), isOn: Binding(
                            get: { chosen.events[event] == true },
                            set: { on in
                                let events = on ? chosen.chosen + [event] : chosen.chosen.filter { $0 != event }
                                Task { await model.chooseDeviceAlerts(own: true, events: events) }
                            }
                        ))
                        .frame(minHeight: 44)
                    }
                }
            } header: {
                Text(model.t("desktop.device_alerts.title"))
            }
            .disabled(model.phoneBusy)
        }
    }

    private var thisPC: some View {
        Section {
            if let pairing = model.pairing {
                LabeledContent(model.t("mobile.settings.pc_address"), value: "\(pairing.host):\(pairing.port)")
                    .textSelection(.enabled)
                if model.technical, let fingerprint = pairing.fingerprint {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(model.t("mobile.settings.pc_fingerprint"))
                        Text(formatFingerprint(fingerprint))
                            .font(.system(.caption, design: .monospaced))
                            .foregroundStyle(.secondary)
                            .textSelection(.enabled)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            LabeledContent(model.t("mobile.settings.pc_version"), value: model.agentVersion ?? model.t("value.unknown"))
            LabeledContent(model.t("mobile.settings.signed_in_as"), value: model.me?.user ?? model.t("value.unknown"))
            Button {
                scanning = true
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.t("mobile.settings.rescan"))
                    if !compact {
                        Text(model.t("mobile.settings.rescan_hint"))
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .frame(minHeight: 44)
            .disabled(working)
            if working {
                ProgressView()
            }
            if let problem = rescanProblem {
                Label(problem, systemImage: "exclamationmark.triangle")
                    .foregroundStyle(.red)
            }
            Button(model.t("mobile.settings.sign_out")) {
                confirmSignOut = true
            }
            .frame(minHeight: 44)
            .disabled(working)
            Button(model.t("mobile.settings.forget_pc"), role: .destructive) {
                confirmForget = true
            }
            .frame(minHeight: 44)
            .disabled(working)
        } header: {
            Text(model.t("mobile.settings.this_pc"))
        }
    }
}
