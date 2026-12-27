package io.github.peyoteheadlights.mcsc.ui

import android.content.res.Configuration
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Backup
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Cloud
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.LocalFireDepartment
import androidx.compose.material.icons.rounded.MonitorHeart
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.ShoppingBag
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Upload
import androidx.compose.material.icons.rounded.ViewInAr
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SheetState
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.Tone
import kotlin.math.abs
import kotlin.math.roundToInt

/** The text sizes of the phone look. Headings are Archivo; the shared
 * fonts stop at Bold, so the big title uses Bold too. */
@Immutable
class CbType(archivo: FontFamily) {
    val h1 = TextStyle(fontFamily = archivo, fontWeight = FontWeight.Bold, fontSize = 28.sp, lineHeight = 34.sp)
    val h2 = TextStyle(fontFamily = archivo, fontWeight = FontWeight.Bold, fontSize = 17.sp, lineHeight = 23.sp)
    val section = TextStyle(fontFamily = archivo, fontWeight = FontWeight.Bold, fontSize = 18.sp, lineHeight = 24.sp)
    val button = TextStyle(fontFamily = archivo, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 20.sp)
    val body = TextStyle(fontSize = 15.sp, lineHeight = 21.sp)
    val small = TextStyle(fontSize = 13.sp, lineHeight = 18.sp)
    val tab = TextStyle(fontFamily = archivo, fontWeight = FontWeight.Medium, fontSize = 12.sp, lineHeight = 16.sp)
}

/** One icon per idea, the same ideas as the iPhone app and the mockups. */
object CbIcons {
    val back = Icons.AutoMirrored.Rounded.ArrowBack
    val chev = Icons.AutoMirrored.Rounded.KeyboardArrowRight
    val more = Icons.Rounded.MoreVert
    val diag = Icons.Rounded.MonitorHeart
    val servers = Icons.Rounded.Dns
    val bell = Icons.Rounded.Notifications
    val gear = Icons.Rounded.Settings
    val players = Icons.Rounded.Group
    val console = Icons.Rounded.Terminal
    val backup = Icons.Rounded.Backup
    val mods = Icons.Rounded.ViewInAr
    val clock = Icons.Rounded.Schedule
    val quest = Icons.Rounded.Flag
    val perf = Icons.Rounded.BarChart
    val store = Icons.Rounded.ShoppingBag
    val settingsPage = Icons.Rounded.Tune
    val copy = Icons.Rounded.ContentCopy
    val restart = Icons.Rounded.RestartAlt
    val fire = Icons.Rounded.LocalFireDepartment
    val ok = Icons.Rounded.Check
    val bad = Icons.Rounded.Close
    val skip = Icons.Rounded.Remove
    val plus = Icons.Rounded.Add
    val cloud = Icons.Rounded.Cloud
    val shield = Icons.Rounded.Shield
    val bulb = Icons.Rounded.Lightbulb
    val search = Icons.Rounded.Search
    val send = Icons.AutoMirrored.Rounded.Send
    val download = Icons.Rounded.Download
    val qr = Icons.Rounded.QrCodeScanner
    val play = Icons.Rounded.PlayArrow
    val upload = Icons.Rounded.Upload
    val link = Icons.Rounded.Link
    val warn = Icons.Rounded.Warning
    val folder = Icons.Rounded.Folder
    val file = Icons.Rounded.Description
    val up = Icons.Rounded.ArrowUpward
    val help = Icons.AutoMirrored.Rounded.HelpOutline
}

/** A phone held upright: the new one-column look. Tablets and phones on
 * their side keep the older layout. */
@Composable
fun compactPhone(): Boolean {
    val config = LocalConfiguration.current
    return config.screenWidthDp < 600 && config.orientation != Configuration.ORIENTATION_LANDSCAPE
}

/** A page of paper: the band with only its buttons on it, and the page's
 * big title as the first thing in [content] ([PageTitle]). */
@Composable
fun PaperPage(
    onBack: (() -> Unit)? = null,
    actions: @Composable () -> Unit = {},
    content: @Composable (PaddingValues) -> Unit,
) {
    Scaffold(containerColor = LocalColors.current.sheet, topBar = { Bar("", onBack, actions) }, content = content)
}

/** A settings page: paper with its big title on an upright phone
 * ([PageTitle] goes first in [content]), a titled bar everywhere else. */
@Composable
fun SettingsPage(title: String, onBack: () -> Unit, content: @Composable (PaddingValues) -> Unit) {
    if (compactPhone()) PaperPage(onBack, content = content)
    else Scaffold(containerColor = LocalColors.current.sheet, topBar = { Bar(title, onBack) }, content = content)
}

/** The page's big title and the small line under it. */
@Composable
fun PageTitle(title: String, sub: String? = null) {
    val colors = LocalColors.current
    val binder = LocalBinder.current
    val servers = t("mobile.top.show")
    Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 4.dp, bottom = 8.dp)) {
        Text(
            title,
            style = LocalType.current.h1,
            color = colors.text,
            modifier = Modifier.semantics {
                heading()
                // For TalkBack, which can't pull the band: the top view as an action.
                if (binder != null) {
                    customActions = listOf(CustomAccessibilityAction(servers) { binder.show(true); true })
                }
            },
        )
        if (sub != null) Text(sub, style = LocalType.current.small, color = colors.text2)
    }
}

/** A heading over a group, with an optional link at its end. */
@Composable
fun SectionHeading(text: String, link: String? = null, onLink: () -> Unit = {}) {
    val colors = LocalColors.current
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 16.dp, bottom = 4.dp),
    ) {
        Text(text, style = LocalType.current.section, color = colors.text, modifier = Modifier.weight(1f).semantics { heading() })
        if (link != null) {
            TextButton(onClick = onLink) { Text(link, color = colors.accentInk, style = LocalType.current.button) }
        }
    }
}

/** Rows in one rounded box, with a thin line between them. */
@Composable
fun ListGroup(modifier: Modifier = Modifier, rows: List<@Composable () -> Unit>) {
    val colors = LocalColors.current
    Surface(
        color = colors.surface,
        shape = RoundedCornerShape(14.dp),
        border = BorderStroke(1.dp, colors.edge),
        modifier = modifier.fillMaxWidth().padding(horizontal = 16.dp),
    ) {
        Column {
            rows.forEachIndexed { i, row ->
                if (i > 0) HorizontalDivider(color = colors.edge, modifier = Modifier.padding(start = 16.dp))
                row()
            }
        }
    }
}

/** A row in a [ListGroup]. Android rows have no arrow at their end. */
@Composable
fun ListRow(
    title: String,
    subtitle: String? = null,
    onClick: (() -> Unit)? = null,
    leading: (@Composable () -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
    titleColor: Color = LocalColors.current.text,
    bold: Boolean = false,
) = Item(title, subtitle = subtitle, onClick = onClick, leading = leading, trailing = trailing, chevron = false, titleColor = titleColor, bold = bold)

enum class ButtonKind { PRIMARY, TONAL, PLAIN, DANGER }

/** A [ListRow] with a switch at its end; the whole row flips it, and
 * TalkBack reads it as one switch. */
@Composable
fun SwitchRow(title: String, checked: Boolean, enabled: Boolean = true, subtitle: String? = null, onChange: (Boolean) -> Unit) {
    Box(
        Modifier
            .toggleable(value = checked, enabled = enabled, role = Role.Switch, onValueChange = onChange)
            .clearAndSetSemantics { contentDescription = listOfNotNull(title, subtitle).joinToString(", ") },
    ) {
        ListRow(title, subtitle, trailing = { Switch(checked = checked, onCheckedChange = null, enabled = enabled) })
    }
}

/** The app's button: filled in the server's color, pale, plain or red. */
@Composable
fun CbButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    kind: ButtonKind = ButtonKind.PRIMARY,
    icon: ImageVector? = null,
    big: Boolean = false,
    enabled: Boolean = true,
) {
    val colors = LocalColors.current
    val (fill, ink) = when (kind) {
        ButtonKind.PRIMARY -> colors.accent to colors.accentText
        ButtonKind.TONAL -> colors.accentSoft to colors.accentInk
        ButtonKind.PLAIN -> colors.surface to colors.accentInk
        ButtonKind.DANGER -> colors.danger to colors.onDanger
    }
    Button(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(if (big) 14.dp else 12.dp),
        colors = ButtonDefaults.buttonColors(containerColor = fill, contentColor = ink),
        border = if (kind == ButtonKind.PLAIN) BorderStroke(1.dp, colors.edgeStrong) else null,
        contentPadding = PaddingValues(horizontal = 16.dp),
        modifier = modifier.heightIn(min = if (big) 52.dp else 40.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
        }
        Text(text, style = LocalType.current.button)
    }
}

/** The status mark: a dot in the state's color and its word. The color
 * fades to the new state, unless animations are off. */
@Composable
fun StatusMark(label: String?) {
    val words = Display.state(label)
    val color by animateColorAsState(
        LocalColors.current.tone(words.tone),
        if (LocalReduceMotion.current) snap() else tween(300),
        label = "status",
    )
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).background(color, CircleShape))
        Spacer(Modifier.width(6.dp))
        Text(t(words.key), color = color, style = LocalType.current.body, fontWeight = FontWeight.Medium)
    }
}

/** What the last Save did. A good one has a tick, and the two pulse once
 * (1 → 1.06 → 1), unless animations are off. Screen readers hear it too. */
@Composable
fun SavedPulse(said: Said?) {
    if (said == null) return
    val colors = LocalColors.current
    val still = LocalReduceMotion.current
    val scale = remember { Animatable(1f) }
    // Each Save makes a new Said, even with the same words, so each one pulses.
    LaunchedEffect(System.identityHashCode(said)) {
        if (said.good && !still) {
            scale.animateTo(1.06f, tween(200))
            scale.animateTo(1f, tween(200))
        }
    }
    val tone = if (said.good) colors.success else colors.danger
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .padding(horizontal = 20.dp, vertical = 6.dp)
            .graphicsLayer {
                scaleX = scale.value
                scaleY = scale.value
            }
            .semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Polite },
    ) {
        if (said.good) {
            Icon(CbIcons.ok, contentDescription = null, tint = tone, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
        }
        Text(said.text, color = tone, style = LocalType.current.body)
    }
}

/** A small pill with a word on it, pale in its tone's color. */
@Composable
fun Tag(text: String, tone: Tone = Tone.NEUTRAL) {
    val colors = LocalColors.current
    Text(
        text,
        color = if (tone == Tone.NEUTRAL) colors.text2 else colors.tone(tone),
        style = LocalType.current.small,
        fontWeight = FontWeight.Medium,
        modifier = Modifier.background(colors.soft(tone), CircleShape).padding(horizontal = 8.dp, vertical = 2.dp),
    )
}

/**
 * A slider that stops only at [marks]. It sits on the mark nearest [value];
 * [onChange] gets a mark only when the person moves it, so a value between
 * marks stays as it is until then. [label] and [say] are what TalkBack reads.
 */
@Composable
fun SnapSlider(
    value: Int,
    marks: List<Int>,
    label: String,
    say: (Int) -> String,
    onChange: (Int) -> Unit,
    enabled: Boolean = true,
    modifier: Modifier = Modifier,
) {
    if (marks.size < 2) return
    val at = marks.indices.minBy { abs(marks[it] - value) }
    Slider(
        value = at.toFloat(),
        onValueChange = { i -> marks[i.roundToInt().coerceIn(marks.indices)].let { if (it != value) onChange(it) } },
        valueRange = 0f..(marks.size - 1).toFloat(),
        steps = marks.size - 2,
        enabled = enabled,
        modifier = modifier.fillMaxWidth().semantics {
            contentDescription = label
            stateDescription = say(value)
        },
    )
}

/** A sheet that slides up from the bottom, on the page's paper. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CbBottomSheet(
    onDismiss: () -> Unit,
    state: SheetState = rememberModalBottomSheetState(),
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = LocalColors.current
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = state,
        containerColor = colors.sheet,
        contentColor = colors.text,
        shape = RoundedCornerShape(topStart = SheetCorner, topEnd = SheetCorner),
        content = content,
    )
}

