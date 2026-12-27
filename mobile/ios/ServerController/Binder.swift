import Core
import SwiftUI

// The top view on a phone, as in the desktop app: every server is a sheet
// with its tab, stacked one step apart, and the page shrinks into the
// front one. Pulling the band under the top bar down opens it. A tap on a
// sheet opens that server, whose page grows back out of its sheet. Pushing
// it back up or a tap on the page closes it. With Reduce Motion on nothing
// glides: it is just open or closed.

private let step = CGFloat(TopView.step)
private let tabHeight = CGFloat(TopView.tabHeight)
/// A back sheet: its tab, then a strip with the server's summary.
private let backHeight = step + tabHeight + 40
/// Room kept for the front sheet under the back ones.
private let frontRoom: CGFloat = 260
/// How far above the back sheets start when they drop in.
private let drop: CGFloat = 700

extension View {
    /// Puts a screen in the binder. `current` is the server the screen is
    /// of, or nil for the list of all servers.
    func binder(current: String?) -> some View {
        Binder(current: current, content: self)
    }
}

/// Where the sheets go on a screen of this size.
private struct Place {
    let width: CGFloat
    let tabWidth: CGFloat
    let left: CGFloat
    let top: CGFloat
    let frontTop: CGFloat
    /// Where the shrunk page starts: under the front sheet's tab.
    let pageTop: CGFloat
    /// The shrunk page's size against the whole screen.
    let scale: CGFloat

    init(_ size: CGSize, backs: Int) {
        width = min(CGFloat(TopView.sheet), size.width - 32)
        tabWidth = width / 3
        left = (size.width - width) / 2
        top = 32
        // More back sheets than fit scroll.
        let fits = max(1, Int((size.height - top - frontRoom) / step))
        frontTop = top + step * CGFloat(min(backs, fits))
        pageTop = frontTop + tabHeight
        scale = size.width > 0 ? width / size.width : 1
    }
}

/// One sheet's colors: its tab, the words on it, and its edge.
private struct SheetLook {
    let fill: Color
    let text: Color
    let edge: Color
}

// A View and not a ViewModifier: Core has its own `Content` type, which
// hides the one a ViewModifier's body needs.
private struct Binder<Page: View>: View {
    let current: String?
    let content: Page

    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// 0 is the page as usual, 1 the top view.
    @State private var at: CGFloat = 0
    @State private var wasOpen = false

    private var strip: [String?] {
        [nil] + model.servers.map { $0.id }
    }

    var body: some View {
        let row = model.servers.first(where: { $0.id == current })
        let palette = model.serverPalette(row?.color, colorScheme)
        let back = Array(TopView.order(strip, open: current).dropFirst())
        GeometryReader { geo in
            let place = Place(geo.size, backs: back.count)
            // All servers' tab is wider: it has an icon too.
            let frontTab = current == nil ? min(CGFloat(TopView.wideTab), place.width) : place.tabWidth
            let front = SheetShape(tabLeft: 0, tabWidth: frontTab)
            let below = geo.size.height - place.frontTop + 40
            ZStack(alignment: .topLeading) {
                LinearGradient(colors: [palette.deskCool, palette.desk, palette.deskWarm], startPoint: .top, endPoint: .bottom)
                    .ignoresSafeArea()
                if at > 0 {
                    if !back.isEmpty {
                        backSheets(back, place, palette)
                    }
                    front
                        .fill(palette.sheet)
                        .shadow(color: .black.opacity(0.25), radius: 9, y: -10)
                        .frame(width: place.width, height: below)
                        .offset(x: place.left, y: place.frontTop)
                        .opacity(Double(at))
                }
                page(palette, place, size: geo.size)
                if at > 0 {
                    front
                        .stroke(look(row).edge, lineWidth: 1.5)
                        .frame(width: place.width, height: below)
                        .offset(x: place.left, y: place.frontTop)
                        .opacity(Double(at))
                        .allowsHitTesting(false)
                    label(row, look: look(row), left: 0, width: frontTab, front: true, palette: palette)
                        .offset(x: place.left, y: place.frontTop)
                        .opacity(Double(at))
                }
            }
        }
        // The bottom bar goes while the top view is open, in the same glide.
        .toolbar(wasOpen ? .hidden : .visible, for: .tabBar)
        .toolbarBackground(palette.band, for: .navigationBar)
        .toolbarBackground(.visible, for: .navigationBar)
        .onAppear {
            // Opened from a tab: start in the sheet and grow out of it.
            if model.topViewGrow {
                model.topViewGrow = false
                at = 1
                wasOpen = true
                show(false)
            }
        }
    }

    /// The page, shrunk into the front sheet as the top view opens.
    private func page(_ palette: Palette, _ place: Place, size: CGSize) -> some View {
        content
            .safeAreaInset(edge: .top, spacing: 0) {
                band(palette, distance: place.pageTop)
            }
            .frame(width: size.width, height: size.height)
            .overlay {
                if at > 0 {
                    // While it is in its sheet the page is only a way back.
                    Color.clear
                        .contentShape(Rectangle())
                        .onTapGesture { show(false) }
                        .gesture(pull(distance: place.pageTop))
                        .accessibilityLabel(model.t("mobile.common.close"))
                        .accessibilityAddTraits(.isButton)
                }
            }
            .clipShape(UnevenRoundedRectangle(topTrailingRadius: 14 / place.scale * at))
            .scaleEffect(1 - (1 - place.scale) * at, anchor: .topLeading)
            .offset(x: place.left * at, y: place.pageTop * at)
    }

    /// The band under the top bar, with the top edge of the sheet lying on
    /// it. Pulling it down opens the top view.
    private func band(_ palette: Palette, distance: CGFloat) -> some View {
        VStack(spacing: 0) {
            Capsule()
                .fill(palette.bandText.opacity(0.35))
                .frame(width: 36, height: 5)
                .padding(.vertical, 6)
            UnevenRoundedRectangle(topLeadingRadius: 14, topTrailingRadius: 14)
                .fill(palette.sheet)
                .frame(height: 14)
        }
        .frame(maxWidth: .infinity)
        .background(palette.band)
        .contentShape(Rectangle())
        .gesture(pull(distance: distance))
        // For VoiceOver, which can't pull: the top view as a button.
        .accessibilityElement()
        .accessibilityLabel(model.t(at < 0.5 ? "mobile.top.show" : "mobile.common.close"))
        .accessibilityAddTraits(.isButton)
        .accessibilityAction { show(at < 0.5) }
    }

    private func pull(distance: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 8)
            .onChanged { drag in
                if drag.translation == .zero || reduceMotion { return }
                let from: CGFloat = wasOpen ? 1 : 0
                at = min(1, max(0, from + drag.translation.height / distance))
            }
            .onEnded { drag in
                show(TopView.opens(wasOpen: wasOpen, pulled: Double(drag.translation.height), distance: Double(distance)))
            }
    }

    private func show(_ open: Bool) {
        let to: CGFloat = open ? 1 : 0
        if reduceMotion {
            wasOpen = open
            at = to
        } else {
            withAnimation(.timingCurve(0.22, 1, 0.36, 1, duration: TopView.seconds)) {
                wasOpen = open
                at = to
            }
        }
    }

    /// A tap on a sheet: this screen's closes the top view, another's
    /// opens that screen, which grows out of its own sheet.
    private func pick(_ id: String?) {
        if id == current {
            show(false)
            return
        }
        model.topViewGrow = true
        var quiet = Transaction()
        quiet.disablesAnimations = true
        withTransaction(quiet) {
            at = 0
            wasOpen = false
            if let id = id {
                model.openServer(id)
            } else {
                model.serversPath = []
            }
        }
    }

    /// The sheets behind the front one, the furthest at the top. They drop
    /// in from above as the top view opens.
    private func backSheets(_ back: [String?], _ place: Place, _ palette: Palette) -> some View {
        ScrollView(showsIndicators: false) {
            ZStack(alignment: .topLeading) {
                ForEach(Array(back.reversed().enumerated()), id: \.offset) { index, id in
                    sheet(id, depth: back.count - index, place: place, palette: palette)
                        .offset(y: step * CGFloat(index))
                }
            }
            .frame(width: place.width, height: step * CGFloat(back.count - 1) + backHeight, alignment: .topLeading)
        }
        .defaultScrollAnchor(.bottom)
        .frame(width: place.width, height: place.frontTop - place.top + backHeight - step)
        .offset(x: place.left, y: place.top - (1 - at) * drop)
    }

    /// One back sheet: its tab and its summary. A tap anywhere on it opens it.
    private func sheet(_ id: String?, depth: Int, place: Place, palette: Palette) -> some View {
        let row = model.servers.first(where: { $0.id == id })
        let look = look(row)
        let tab = id == nil ? CGFloat(TopView.wideTab) : place.tabWidth
        let left = CGFloat(TopView.tabLeft(depth: depth, width: Double(place.width), tab: Double(tab)))
        let shape = SheetShape(tabLeft: left, tabWidth: tab)
        return ZStack(alignment: .topLeading) {
            label(row, look: look, left: left, width: tab, front: false, palette: palette)
            summary(row, look: look, palette: palette)
                .frame(height: 40)
                .padding(.horizontal, 10)
                .padding(.top, 44)
        }
        .frame(width: place.width, height: backHeight, alignment: .topLeading)
        .background {
            shape
                .fill(look.fill)
                .shadow(color: .black.opacity(0.18), radius: 6, y: -6)
        }
        .overlay { shape.stroke(look.edge, lineWidth: 1.5) }
        .contentShape(shape)
        .onTapGesture { pick(id) }
    }

    /// A tab's label: VoiceOver reads the server's name and its status.
    private func label(_ row: ServerRow?, look: SheetLook, left: CGFloat, width: CGFloat, front: Bool, palette: Palette) -> some View {
        let name = row?.name ?? model.t("page.servers")
        let status = row.map { model.t(Display.state(shownLabel($0)).key) }
        return Button {
            pick(row?.id)
        } label: {
            HStack(spacing: 7) {
                if row == nil {
                    Image(systemName: CbIcon.servers)
                        .font(.system(size: 15))
                        .foregroundStyle(look.text)
                }
                if let row = row, running(row) {
                    // The green dot of a running server, as on the desktop app's tabs.
                    Circle()
                        .fill(palette.success)
                        .frame(width: 8, height: 8)
                }
                Text(name)
                    .font(.heading(.subheadline))
                    .fontWeight(front ? .heavy : .semibold)
                    .foregroundStyle(front ? palette.textPrimary : look.text)
                    .lineLimit(1)
            }
            .padding(.horizontal, 14)
            .frame(width: width, height: tabHeight, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .offset(x: left)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel([name, status].compactMap { $0 }.joined(separator: ", "))
        .accessibilityAddTraits(front ? [.isButton, .isSelected] : .isButton)
    }

    /// The strip on a back sheet. A server's: status, heads of online
    /// players, player count, version and the next schedule if its screen
    /// already read it. All servers': colour pips, how many are online and
    /// New server.
    private func summary(_ row: ServerRow?, look: SheetLook, palette: Palette) -> some View {
        HStack(spacing: 10) {
            if let row = row {
                serverFacts(row, palette: palette)
            } else {
                // Simple mode hides Test servers, as the All servers screen does.
                let list = model.servers.filter { model.technical || !$0.test }
                HStack(spacing: 10) {
                    HStack(spacing: 4) {
                        ForEach(list) { server in
                            let pip = self.look(server)
                            RoundedRectangle(cornerRadius: 3)
                                .fill(pip.fill)
                                .overlay(RoundedRectangle(cornerRadius: 3).strokeBorder(pip.edge, lineWidth: 1.5))
                                .frame(width: 10, height: 10)
                        }
                    }
                    // Online is left out while the list can't be read.
                    let count = model.serversFresh
                        ? model.strings.tn("mobile.top.count", count: list.count, [
                            "n": list.count, "online": list.filter { $0.state == States.ONLINE }.count,
                        ])
                        : model.strings.tn("mobile.top.count_only", count: list.count, ["n": list.count])
                    fact(count)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .accessibilityElement(children: .combine)
                if AddServer.allowed(model.me) {
                    Button {
                        show(false)
                        model.serversPath = [.add]
                    } label: {
                        Image(systemName: CbIcon.plus)
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                            .frame(width: 28, height: 28)
                            .background(palette.sheet, in: RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(palette.neutral, lineWidth: 1.5))
                            // A full-size touch target around the small square.
                            .frame(width: 44, height: 44)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(model.t("add.way_new"))
                }
            }
        }
        .padding(.horizontal, 12)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(palette.sheet.opacity(0.62), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(look.edge.opacity(0.35), lineWidth: 1))
    }

    /// A server's summary, read as one element.
    private func serverFacts(_ row: ServerRow, palette: Palette) -> some View {
        let players = running(row) ? row.playersOnline : nil
        let facts = [
            players.map { model.strings.tn("head.players", count: $0) },
            row.test ? model.t("test.badge") : nil,
            [row.typeName, row.minecraftVersion].compactMap { $0 }.joined(separator: " "),
        ].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        // Only what the server's own screen already read; nothing is fetched for a glance.
        let next = model.loadedPages(row.id)?.world.schedules.value?.schedules
            .filter { $0.enabled && $0.nextRun != nil }
            .min { ($0.nextRun ?? 0) < ($1.nextRun ?? 0) }
        return HStack(spacing: 10) {
            StatusMark(label: shownLabel(row), strings: model.strings, palette: model.serverPalette(row.color, colorScheme))
            if let players = players, players > 0 {
                HStack(spacing: 2) {
                    ForEach(0..<min(players, 3), id: \.self) { _ in
                        Face(palette: palette, side: 22)
                    }
                }
            }
            fact(facts)
                .frame(maxWidth: .infinity, alignment: .leading)
            if let next = next {
                Image(systemName: CbIcon.clock)
                    .font(.system(size: 12))
                    .foregroundStyle(palette.textSecondary)
                fact("\(next.name) \(Display.dateTime(model.strings, next.nextRun))")
                    .frame(maxWidth: 140, alignment: .leading)
            }
        }
        .accessibilityElement(children: .combine)
    }

    private func fact(_ text: String) -> some View {
        Text(text)
            .font(CbType.small)
            .fontWeight(.medium)
            .foregroundStyle(model.basePalette(colorScheme).textSecondary)
            .lineLimit(1)
    }

    private func look(_ row: ServerRow?) -> SheetLook {
        let p = model.serverPalette(row?.color, colorScheme)
        return SheetLook(fill: p.tabFill, text: p.tabText, edge: row == nil ? p.neutral : p.accentEdge)
    }

    /// A server's state as the list shows it: unknown while the list can't be read.
    private func shownLabel(_ row: ServerRow) -> String {
        model.serversFresh ? row.label : "unknown"
    }

    /// Read before the last failed attempt is not current, so no green dot.
    private func running(_ row: ServerRow) -> Bool {
        model.serversFresh && row.state == States.ONLINE
    }
}

/// A sheet and its tab as one outline: no line under the tab, and no
/// rounded corner where the tab sits on the sheet's edge.
private struct SheetShape: Shape {
    let tabLeft: CGFloat
    let tabWidth: CGFloat

    func path(in rect: CGRect) -> Path {
        let w = rect.width
        let h = rect.height
        let tx = tabLeft
        let x1 = tabLeft + tabWidth
        let th = tabHeight
        let rt: CGFloat = 11
        let r: CGFloat = 14
        let rb: CGFloat = 18
        var p = Path()
        p.move(to: CGPoint(x: 0, y: h - rb))
        // Within a point of the edge counts as on it.
        if tx <= 0.5 {
            p.addLine(to: CGPoint(x: 0, y: rt))
            p.addQuadCurve(to: CGPoint(x: rt, y: 0), control: .zero)
        } else {
            p.addLine(to: CGPoint(x: 0, y: th + r))
            p.addQuadCurve(to: CGPoint(x: r, y: th), control: CGPoint(x: 0, y: th))
            p.addLine(to: CGPoint(x: tx, y: th))
            p.addLine(to: CGPoint(x: tx, y: rt))
            p.addQuadCurve(to: CGPoint(x: tx + rt, y: 0), control: CGPoint(x: tx, y: 0))
        }
        if x1 >= w - 1 {
            p.addLine(to: CGPoint(x: w - rt, y: 0))
            p.addQuadCurve(to: CGPoint(x: w, y: rt), control: CGPoint(x: w, y: 0))
        } else {
            p.addLine(to: CGPoint(x: x1 - rt, y: 0))
            p.addQuadCurve(to: CGPoint(x: x1, y: rt), control: CGPoint(x: x1, y: 0))
            p.addLine(to: CGPoint(x: x1, y: th))
            p.addLine(to: CGPoint(x: w - r, y: th))
            p.addQuadCurve(to: CGPoint(x: w, y: th + r), control: CGPoint(x: w, y: th))
        }
        p.addLine(to: CGPoint(x: w, y: h - rb))
        p.addQuadCurve(to: CGPoint(x: w - rb, y: h), control: CGPoint(x: w, y: h))
        p.addLine(to: CGPoint(x: rb, y: h))
        p.addQuadCurve(to: CGPoint(x: 0, y: h - rb), control: CGPoint(x: 0, y: h))
        p.closeSubpath()
        return p
    }
}
