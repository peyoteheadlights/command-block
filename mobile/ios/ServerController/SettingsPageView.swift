import Core
import SwiftUI

/// The upright phone's one Settings page: Server settings, then Game
/// settings, then Duplicate and Remove at the bottom. Opened for the game
/// part, it scrolls down to Game settings once both have loaded.
struct SettingsPageView: View {
    let serverId: String
    let toGame: Bool

    @Environment(AppModel.self) private var model
    @State private var asking: SetupAsk?
    @State private var restarting = false
    @State private var scrolled = false
    @State private var duplicating = false

    private var pages: ServerPages { model.pages(serverId) }

    var body: some View {
        let setup = pages.setup
        let content = pages.content
        let showServer = ServerForm.visible(model.me)
        let ready = (!showServer || setup.settings.value != nil || setup.settings.problem != nil)
            && (content.game.value != nil || content.game.problem != nil)
        // The title names the page for the back button on Files; the bar itself stays empty.
        ServerFrame(serverId: serverId, title: model.t("desktop.page.settings")) { palette in
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        PageTitle(title: model.t("desktop.page.settings"), palette: palette)
                        if showServer {
                            SectionHeading(text: model.t("page.server_settings"), palette: palette)
                            ServerSettingsSection(serverId: serverId, setup: setup, compact: true, palette: palette) { asking = $0 }
                        }
                        SectionHeading(text: model.t("page.game_settings"), palette: palette)
                            .id("game")
                            .padding(.top, 8)
                        GameSettingsSection(content: content, compact: true, palette: palette) { restarting = true }
                        bottomButtons(setup, palette)
                    }
                    .padding(16)
                }
                .task(id: ready) {
                    if toGame && !scrolled && ready {
                        proxy.scrollTo("game", anchor: .top)
                        scrolled = true
                    }
                }
            }
            .refreshable {
                if showServer { await ServerSettingsView.reload(setup) }
                await GameSettingsView.load(content)
            }
            .modifier(ServerSettingsAsks(serverId: serverId, setup: setup, asking: $asking))
            .modifier(GameRestartAsk(content: content, restarting: $restarting))
            .toolbar { ToolbarItem(placement: .principal) { Text(verbatim: "") } }
        }
        // Keyed on showServer too: the owner check can come in after the page opens.
        .task(id: "\(serverId):\(showServer)") {
            setup.said = nil
            content.said = nil
            if showServer {
                await ServerSettingsView.load(setup, copies: Duplicate.allowed(model.me))
            } else if Duplicate.allowed(model.me) {
                await setup.loadCopyOptions()
            }
            await GameSettingsView.load(content)
        }
    }

    /// Duplicate this server (its form opens under the button) and Remove
    /// from list, which asks first.
    @ViewBuilder
    private func bottomButtons(_ setup: SetupPages, _ palette: Palette) -> some View {
        if Duplicate.allowed(model.me) {
            Button {
                duplicating.toggle()
            } label: {
                Label(model.t("dup.title"), systemImage: CbIcon.copy)
            }
            .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
            .padding(.top, 20)
            if duplicating {
                CardBox(palette: palette) { DuplicateCardView(setup: setup, serverId: serverId, palette: palette) }
            }
        }
        if RemoveServer.allowed(model.me) {
            let blocked = RemoveServer.blocked(model.strings, serverCount: model.servers.count)
            Button(model.t("serverset.remove"), role: .destructive) { asking = .remove }
                .buttonStyle(CbButtonStyle(kind: .danger, palette: palette, big: true))
                .disabled(blocked != nil || setup.busy != nil)
            if let blocked {
                Hint(text: blocked, palette: palette)
            }
        }
    }
}
