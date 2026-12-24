package io.github.peyoteheadlights.mcsc.core

/**
 * The top view's rules that don't need a screen: every server is a sheet
 * with its tab, stacked one step apart, and the open page shrinks into the
 * front one. On a phone it opens by pulling the band (the top bar) down.
 */
object TopView {
    /** A sheet's width, a tab's height, and how far apart the sheets
     * stand, in dp (points on iPhone). */
    const val SHEET = 358f
    const val TAB_HEIGHT = 36f
    const val STEP = 96f

    /** The All servers tab is wider: it has an icon too. */
    const val WIDE_TAB = 150f

    /** The design's time for a binder move, with its curve cubic-bezier(0.22, 1, 0.36, 1). */
    const val MILLIS = 620

    /** How far of the way a pull must go before letting go finishes it. */
    const val ENOUGH = 0.25f

    /** The tabs from the front one back: the open one, then the ones after
     * it on the strip, then around to the ones before it. */
    fun <T> order(strip: List<T>, open: T): List<T> {
        val at = strip.indexOf(open).coerceAtLeast(0)
        return strip.drop(at) + strip.take(at)
    }

    /** Whether the top view is open after a pull is let go. [pulled] is how
     * far the finger went (down is positive), [distance] the whole way. */
    fun opens(wasOpen: Boolean, pulled: Float, distance: Float): Boolean =
        if (wasOpen) pulled > -distance * ENOUGH else pulled > distance * ENOUGH

    /** Where a tab starts on its sheet, in three even columns: the front
     * sheet's on the left, the next one a third in, the next on the right,
     * then round again. [width] is the sheet's width, [tab] the tab's own. */
    fun tabLeft(depth: Int, width: Float, tab: Float): Float =
        minOf(listOf(0f, width / 3, width * 2 / 3)[depth % 3], width - tab)
}
