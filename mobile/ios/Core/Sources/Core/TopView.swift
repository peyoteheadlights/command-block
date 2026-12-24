import Foundation

/// The top view's rules that don't need a screen: every server is a sheet
/// with its tab, stacked one step apart, and the open page shrinks into the
/// front one. On a phone it opens by pulling the band (under the top bar)
/// down. The Android app has the same rules (core/TopView.kt).
public enum TopView {
    /// A sheet's width, a tab's height, and how far apart the sheets
    /// stand, in points.
    public static let sheet: Double = 358
    public static let tabHeight: Double = 36
    public static let step: Double = 96

    /// The All servers tab is wider: it has an icon too.
    public static let wideTab: Double = 150

    /// The design's time for a binder move, in seconds, with its curve
    /// cubic-bezier(0.22, 1, 0.36, 1).
    public static let seconds: Double = 0.62

    /// How far of the way a pull must go before letting go finishes it.
    public static let enough: Double = 0.25

    /// The tabs from the front one back: the open one, then the ones after
    /// it on the strip, then around to the ones before it.
    public static func order<T: Equatable>(_ strip: [T], open: T) -> [T] {
        let at = strip.firstIndex(of: open) ?? 0
        return Array(strip[at...] + strip[..<at])
    }

    /// Whether the top view is open after a pull is let go. `pulled` is how
    /// far the finger went (down is positive), `distance` the whole way.
    public static func opens(wasOpen: Bool, pulled: Double, distance: Double) -> Bool {
        wasOpen ? pulled > -distance * enough : pulled > distance * enough
    }

    /// Where a tab starts on its sheet, in three even columns: the front
    /// sheet's on the left, the next one a third in, the next on the right,
    /// then round again. `width` is the sheet's width, `tab` the tab's own.
    public static func tabLeft(depth: Int, width: Double, tab: Double) -> Double {
        Swift.min([0, width / 3, width * 2 / 3][depth % 3], width - tab)
    }
}
