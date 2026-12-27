package io.github.peyoteheadlights.mcsc.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.CornerSize
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Outline
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.min
import androidx.compose.ui.unit.sp
import io.github.peyoteheadlights.mcsc.core.AddServer
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.ServerColors
import io.github.peyoteheadlights.mcsc.core.ServerRow
import io.github.peyoteheadlights.mcsc.core.States
import io.github.peyoteheadlights.mcsc.core.TopView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/*
 * The top view on a phone: the binder seen from above. Every server is a
 * sheet with its tab, stacked one step apart, the open one in front.
 * Pulling the band (the top bar) down shrinks the page into the front
 * sheet while the others drop in and the bottom bar slides away. A tap on
 * a tab opens that server, whose page grows back out of its sheet.
 * Pushing it back up, a tap on the page or Back closes it.
 */

private val Glide = CubicBezierEasing(0.22f, 1f, 0.36f, 1f)
private val SheetWidth = TopView.SHEET.dp
private val TabHeight = TopView.TAB_HEIGHT.dp
private val Step = TopView.STEP.dp

/** How tall a back sheet is: its step, its tab and the room under its summary. */
private val BackHeight = Step + TabHeight + 40.dp

/** How far the back sheets start above the screen before they drop in. */
private val Drop = 700.dp

/** The least room the front sheet keeps for its page. */
private val FrontRoom = 260.dp

/** What the binders of all screens share with the app around them. */
class TopViewLink(val openServer: (String?) -> Unit, val addServer: () -> Unit) {
    /** The binder that last opened, so the bottom bar can slide away with it. */
    var binder by mutableStateOf<BinderState?>(null)

    /** Set when a tab opens another screen: its page starts in its sheet and grows. */
    var grow = false
}

val LocalTopView = staticCompositionLocalOf<TopViewLink?> { null }

/** The binder a screen is in, for its [Bar]. Null on screens without one. */
val LocalBinder = staticCompositionLocalOf<BinderState?> { null }

/** How far the top view is open: 0 is the page as usual, 1 the top view. */
class BinderState(private val scope: CoroutineScope, private val reduceMotion: Boolean, startOpen: Boolean) {
    val at = Animatable(if (startOpen) 1f else 0f)

    /** How far the page moves down when the top view is open, in pixels. */
    var distance = 1f
    private var wasOpen = false
    private var pulled = 0f

    fun pullStarted() {
        wasOpen = at.targetValue > 0.5f
        pulled = 0f
    }

    /** The page follows the finger. With "Remove animations" on it waits
     * until the finger lets go. */
    fun pullBy(delta: Float) {
        pulled += delta
        if (reduceMotion) return
        val to = ((if (wasOpen) 1f else 0f) + pulled / distance).coerceIn(0f, 1f)
        scope.launch { at.snapTo(to) }
    }

    fun pullEnded() = show(TopView.opens(wasOpen, pulled, distance))

    fun show(open: Boolean) {
        val to = if (open) 1f else 0f
        scope.launch {
            if (reduceMotion) at.snapTo(to) else at.animateTo(to, tween(TopView.MILLIS, easing = Glide))
        }
    }
}

/** A pull down on this opens the top view, a push up closes it. */
fun Modifier.pulls(binder: BinderState): Modifier = composed {
    draggable(
        state = rememberDraggableState { delta -> binder.pullBy(delta) },
        orientation = Orientation.Vertical,
        onDragStarted = { binder.pullStarted() },
        onDragStopped = { binder.pullEnded() },
    )
}

/**
 * A sheet and its tab as one outline: no line under the tab, and no
 * rounded corner where the tab sits on the sheet's edge.
 */
private class SheetShape(private val tabLeft: Dp, private val tabWidth: Dp) : Shape {
    override fun createOutline(size: Size, layoutDirection: LayoutDirection, density: Density): Outline = with(density) {
        val w = size.width
        val h = size.height
        val tx = tabLeft.toPx()
        val x1 = tx + tabWidth.toPx()
        val th = TabHeight.toPx()
        val rt = 11.dp.toPx()
        val r = 14.dp.toPx()
        val rb = 18.dp.toPx()
        val path = Path().apply {
            moveTo(0f, h - rb)
            // Within a pixel of the edge counts as on it.
            if (tx <= 0.5f) {
                lineTo(0f, rt)
                quadraticTo(0f, 0f, rt, 0f)
            } else {
                lineTo(0f, th + r)
                quadraticTo(0f, th, r, th)
                lineTo(tx, th)
                lineTo(tx, rt)
                quadraticTo(tx, 0f, tx + rt, 0f)
            }
            if (x1 >= w - 1f) {
                lineTo(w - rt, 0f)
                quadraticTo(w, 0f, w, rt)
            } else {
                lineTo(x1 - rt, 0f)
                quadraticTo(x1, 0f, x1, rt)
                lineTo(x1, th)
                lineTo(w - r, th)
                quadraticTo(w, th, w, th + r)
            }
            lineTo(w, h - rb)
            quadraticTo(w, h, w - rb, h)
            lineTo(rb, h)
            quadraticTo(0f, h, 0f, h - rb)
            close()
        }
        Outline.Generic(path)
    }
}

/** One sheet's colors: its tab, the words on it, and its edge. */
private class SheetLook(val fill: Color, val text: Color, val edge: Color)

/**
 * Puts a screen in the binder. [current] is the server the screen is of,
 * or null for the list of all servers.
 */
@Composable
fun Binder(vm: AppViewModel, current: String?, content: @Composable () -> Unit) {
    val scope = rememberCoroutineScope()
    val reduceMotion = LocalReduceMotion.current
    val link = LocalTopView.current
    val binder = remember(reduceMotion) {
        val grow = link?.grow == true
        link?.grow = false
        BinderState(scope, reduceMotion, startOpen = grow)
    }
    // A page opened from a tab grows out of its sheet.
    LaunchedEffect(binder) { if (binder.at.value > 0f) binder.show(false) }
    val colors = LocalColors.current
    val density = LocalDensity.current
    val rows = vm.servers.list
    val strip: List<String?> = listOf<String?>(null) + rows.map { it.id }
    // Front first: the open one, then the ones after it, then around.
    val order = TopView.order(strip, current)
    // Only "is it showing at all" redraws this; the moves are read where they are drawn.
    val showing by remember(binder) { derivedStateOf { binder.at.value > 0f } }
    if (showing) SideEffect { link?.binder = binder }
    DisposableEffect(binder) { onDispose { if (link?.binder === binder) link.binder = null } }

    val theme = themeName(vm.theme)
    val tokens = remember(vm.shared, theme) { vm.shared.theme(theme) }
    fun look(row: ServerRow?): SheetLook {
        val look = ServerColors.binder(row?.color, tokens, theme)
        return SheetLook(
            fill = hexColor(look["--tab-fill"]) ?: colors.neutral,
            text = hexColor(look["--tab-text"]) ?: colors.text,
            // All servers has no color of its own: a plain grey edge.
            edge = if (row == null) colors.neutral else hexColor(look["--accent-edge"]) ?: colors.edgeStrong,
        )
    }
    fun pick(id: String?) {
        if (id == current) {
            binder.show(false)
        } else if (link != null) {
            link.grow = true
            link.openServer(id)
        }
    }

    BackHandler(enabled = binder.at.targetValue > 0f) { binder.show(false) }
    CompositionLocalProvider(LocalBinder provides binder) {
        BoxWithConstraints(
            Modifier
                .fillMaxSize()
                .background(Brush.verticalGradient(listOf(colors.deskCool, colors.desk, colors.deskWarm)))
                .clipToBounds(),
        ) {
            val width = min(SheetWidth, maxWidth - 32.dp)
            val tabWidth = width / 3
            // All servers' tab is wider: it has an icon too.
            val frontTab = if (current == null) min(TopView.WIDE_TAB.dp, width) else tabWidth
            val left = (maxWidth - width) / 2
            val top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding() + 32.dp
            val back = order.drop(1)
            // As many back sheets as fit above the front one; the rest scroll.
            val fits = ((maxHeight - top - FrontRoom) / Step).toInt().coerceAtLeast(1)
            val frontTop = top + Step * minOf(back.size, fits)
            val frontLook = look(rows.firstOrNull { it.id == current })
            val scale = width / maxWidth
            val pageTop = with(density) { (frontTop + TabHeight).toPx() }
            val pageLeft = with(density) { left.toPx() }
            val corner = with(density) { 14.dp.toPx() } / scale
            binder.distance = pageTop

            if (showing) {
                // The back sheets, the furthest at the top; they drop in from above.
                Box(
                    Modifier
                        .offset(x = left, y = top)
                        .width(width)
                        .height(frontTop - top + BackHeight - Step)
                        .graphicsLayer { translationY = -(1f - binder.at.value) * Drop.toPx() }
                        .verticalScroll(rememberScrollState(), reverseScrolling = true),
                ) {
                    Box(Modifier.fillMaxWidth().height(Step * (back.size - 1) + BackHeight)) {
                        for ((index, id) in back.asReversed().withIndex()) {
                            val depth = back.size - index
                            val row = rows.firstOrNull { it.id == id }
                            val tabLeft = TopView.tabLeft(depth, width.value, if (id == null) TopView.WIDE_TAB else tabWidth.value).dp
                            Sheet(
                                vm,
                                row,
                                ::look,
                                tabLeft,
                                if (id == null) min(TopView.WIDE_TAB.dp, width) else tabWidth,
                                Modifier.offset(y = Step * index).fillMaxWidth().height(BackHeight),
                                onPick = { pick(id) },
                            )
                        }
                    }
                }
                // The front sheet, which the page shrinks into.
                Box(
                    Modifier
                        .offset(x = left, y = frontTop)
                        .width(width)
                        .height(maxHeight - frontTop + 40.dp)
                        .graphicsLayer { alpha = binder.at.value }
                        .shadow(10.dp, SheetShape(0.dp, frontTab))
                        .background(colors.sheet, SheetShape(0.dp, frontTab)),
                )
            }
            Box(
                Modifier.fillMaxSize().graphicsLayer {
                    val at = binder.at.value
                    val s = 1f - (1f - scale) * at
                    transformOrigin = TransformOrigin(0f, 0f)
                    scaleX = s
                    scaleY = s
                    translationX = pageLeft * at
                    translationY = pageTop * at
                    clip = at > 0f
                    shape = RoundedCornerShape(CornerSize(0f), CornerSize(corner * at), CornerSize(0f), CornerSize(0f))
                },
            ) {
                content()
                if (showing) {
                    // While it is in the top view the page is only a way back.
                    Box(
                        Modifier
                            .fillMaxSize()
                            .pulls(binder)
                            .clickable(
                                interactionSource = remember { MutableInteractionSource() },
                                indication = null,
                                onClickLabel = t("mobile.common.close"),
                            ) { binder.show(false) },
                    )
                }
            }
            if (showing) {
                // The front sheet's edge and tab, over the page.
                Box(
                    Modifier
                        .offset(x = left, y = frontTop)
                        .width(width)
                        .height(maxHeight - frontTop + 40.dp)
                        .graphicsLayer { alpha = binder.at.value }
                        .border(Edge, frontLook.edge, SheetShape(0.dp, frontTab)),
                ) {
                    Label(vm, rows.firstOrNull { it.id == current }, frontLook, 0.dp, frontTab, front = true) { pick(current) }
                }
            }
        }
    }
}

/** A back sheet: its outline, its tab and the summary strip on it. */
@Composable
private fun Sheet(
    vm: AppViewModel,
    row: ServerRow?,
    looks: (ServerRow?) -> SheetLook,
    tabLeft: Dp,
    tabWidth: Dp,
    modifier: Modifier,
    onPick: () -> Unit,
) {
    val shape = SheetShape(tabLeft, tabWidth)
    val look = looks(row)
    Box(
        modifier
            .shadow(6.dp, shape)
            .background(look.fill, shape)
            .border(Edge, look.edge, shape)
            // A tap anywhere on the sheet opens it too, not only on its tab.
            .pointerInput(row?.id) { detectTapGestures { onPick() } },
    ) {
        Label(vm, row, look, tabLeft, tabWidth, front = false, onPick)
        Summary(vm, row, looks, Modifier.padding(start = 10.dp, end = 10.dp, top = 44.dp).fillMaxWidth().height(40.dp))
    }
}

/** A tab's label: TalkBack reads the server's name and its status. */
@Composable
private fun Label(vm: AppViewModel, row: ServerRow?, look: SheetLook, left: Dp, width: Dp, front: Boolean, onPick: () -> Unit) {
    val colors = LocalColors.current
    val name = row?.name ?: t("page.servers")
    val status = row?.let { t(Display.state(shownLabel(vm, it)).key) }
    val said = listOfNotNull(name, status).joinToString(", ")
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(7.dp),
        modifier = Modifier
            .offset(x = left)
            .width(width)
            .height(TabHeight)
            .clickable(onClick = onPick)
            .clearAndSetSemantics {
                contentDescription = said
                role = Role.Tab
                selected = front
            }
            .padding(horizontal = 14.dp),
    ) {
        if (row == null) Icon(CbIcons.servers, contentDescription = null, tint = look.text, modifier = Modifier.size(17.dp))
        // The green dot of a running server, as on the desktop app's tabs.
        if (row != null && running(vm, row)) Box(Modifier.size(8.dp).background(colors.success, CircleShape))
        Text(
            name,
            color = if (front) colors.text else look.text,
            style = LocalType.current.button.copy(fontSize = 14.sp),
            fontWeight = if (front) FontWeight.ExtraBold else FontWeight.SemiBold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** The strip on a back sheet. A server's: status, heads of online players,
 * player count, version and the next schedule if its screen already read
 * it. All servers': colour pips, how many are online and New server. */
@Composable
private fun Summary(vm: AppViewModel, row: ServerRow?, looks: (ServerRow?) -> SheetLook, modifier: Modifier) {
    val colors = LocalColors.current
    val strings = vm.strings
    val look = looks(row)
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        modifier = modifier
            .background(colors.sheet.copy(alpha = 0.62f), RoundedCornerShape(12.dp))
            .border(1.dp, look.edge.copy(alpha = 0.35f), RoundedCornerShape(12.dp))
            .padding(horizontal = 12.dp)
            .semantics(mergeDescendants = true) {},
    ) {
        if (row == null) {
            // Simple mode hides Test servers, as the All servers screen does.
            val list = vm.servers.list.filter { vm.technical || !it.test }
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                for (server in list) {
                    val pip = looks(server)
                    val shape = RoundedCornerShape(3.dp)
                    Box(Modifier.size(10.dp).background(pip.fill, shape).border(1.5.dp, pip.edge, shape))
                }
            }
            // Online is left out while the list can't be read.
            val count = if (vm.servers.problem == null) {
                strings.tn("mobile.top.count", list.size, "n" to list.size, "online" to list.count { it.state == States.ONLINE })
            } else {
                strings.tn("mobile.top.count_only", list.size, "n" to list.size)
            }
            Fact(count, Modifier.weight(1f))
            val link = LocalTopView.current
            if (link != null && AddServer.allowed(vm.me)) {
                val shape = RoundedCornerShape(8.dp)
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .size(28.dp)
                        .background(colors.sheet, shape)
                        .border(Edge, colors.neutral, shape)
                        .clickable(role = Role.Button) { link.addServer() },
                ) {
                    Icon(CbIcons.plus, contentDescription = t("add.way_new"), tint = colors.text, modifier = Modifier.size(16.dp))
                }
            }
            return@Row
        }
        val label = shownLabel(vm, row)
        StatusMark(label)
        val on = running(vm, row)
        val players = row.playersOnline?.takeIf { on }
        if (players != null && players > 0) {
            Row(horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                repeat(minOf(players, 3)) { Face(22.dp) }
            }
        }
        val facts = listOfNotNull(
            players?.let { strings.tn("head.players", it) },
            if (row.test) t("test.badge") else null,
            listOfNotNull(row.typeName, row.minecraftVersion).joinToString(" ").ifBlank { null },
        ).joinToString(" · ")
        Fact(facts, Modifier.weight(1f))
        // Only what the server's own screen already read; nothing is fetched for a glance.
        val next = vm.loadedPages(row.id)?.world?.schedules?.value?.schedules
            ?.filter { it.enabled && it.nextRun != null }?.minByOrNull { it.nextRun ?: 0.0 }
        if (next != null) {
            Icon(CbIcons.clock, contentDescription = null, tint = colors.text2, modifier = Modifier.size(14.dp))
            Fact("${next.name} ${Display.dateTime(strings, next.nextRun)}", Modifier.widthIn(max = 140.dp))
        }
    }
}

@Composable
private fun Fact(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        color = LocalColors.current.text2,
        style = LocalType.current.small,
        fontWeight = FontWeight.Medium,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = modifier,
    )
}

/** A server's state as the list shows it: unknown while the list can't be read. */
private fun shownLabel(vm: AppViewModel, row: ServerRow): String? =
    if (vm.servers.problem != null) "unknown" else row.label

/** Read before the last failed attempt is not current, so no green dot. */
private fun running(vm: AppViewModel, row: ServerRow): Boolean =
    vm.servers.problem == null && row.state == States.ONLINE
