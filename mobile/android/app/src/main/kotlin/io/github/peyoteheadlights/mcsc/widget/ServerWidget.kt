package io.github.peyoteheadlights.mcsc.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.color.ColorProvider as DayNight
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import io.github.peyoteheadlights.mcsc.MainActivity
import io.github.peyoteheadlights.mcsc.R
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.ServerColors
import io.github.peyoteheadlights.mcsc.core.Strings
import io.github.peyoteheadlights.mcsc.core.Tone
import io.github.peyoteheadlights.mcsc.core.WidgetSnapshot
import io.github.peyoteheadlights.mcsc.graph
import io.github.peyoteheadlights.mcsc.ui.now

/** The home-screen widget: each server's state and players, from the last
 * background read, on the app's paper with each server's own tab color.
 * Anything not read recently shows as Unknown. */
class ServerWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val graph = context.graph
        val paired = graph.prefs.pairing != null && graph.vault.token() != null
        val snapshot = graph.widget.read()
        val strings = graph.strings
        val light = graph.shared.theme("light")
        val dark = graph.shared.theme("dark")
        // The widget follows the phone's light or dark, not the app's theme.
        fun pair(server: String?, name: String) = DayNight(
            day = color(ServerColors.binder(server, light, "light")[name]),
            night = color(ServerColors.binder(server, dark, "dark")[name]),
        )
        fun token(name: String) = DayNight(day = color(light[name]), night = color(dark[name]))
        val look = Look(
            paper = pair(null, "--paper"),
            text = token("text-primary"),
            text2 = token("text-secondary"),
            danger = token("danger"),
            tones = mapOf(
                Tone.SUCCESS to token("success"),
                Tone.WARNING to token("warning"),
                Tone.DANGER to token("danger"),
                Tone.NEUTRAL to token("text-tertiary"),
            ),
            tabs = snapshot?.servers.orEmpty().associate {
                it.id to Tab(pair(it.color, "--tab-fill"), pair(it.color, "--tab-text"), pair(it.color, "--accent-edge"))
            },
        )
        provideContent {
            Body(paired, snapshot, strings, look, now())
        }
    }
}

private fun color(hex: String?): Color =
    ServerColors.rgb(hex)?.let { Color(it[0], it[1], it[2]) } ?: Color.Unspecified

private class Tab(val fill: ColorProvider, val text: ColorProvider, val edge: ColorProvider)

private class Look(
    val paper: ColorProvider,
    val text: ColorProvider,
    val text2: ColorProvider,
    val danger: ColorProvider,
    val tones: Map<Tone, ColorProvider>,
    val tabs: Map<String, Tab>,
)

@Composable
private fun Body(paired: Boolean, snapshot: WidgetSnapshot?, strings: Strings, look: Look, now: Double) {
    val small = TextStyle(color = look.text2, fontSize = 12.sp, fontWeight = FontWeight.Medium)
    Column(
        GlanceModifier
            .fillMaxSize()
            .background(look.paper)
            .cornerRadius(24.dp)
            .padding(14.dp)
            .clickable(actionStartActivity<MainActivity>()),
    ) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Image(ImageProvider(R.drawable.ic_launcher_logo), contentDescription = null, modifier = GlanceModifier.size(20.dp))
            Spacer(GlanceModifier.width(6.dp))
            Text(
                strings.t("mobile.widget.name"),
                style = TextStyle(color = look.text, fontSize = 14.sp, fontWeight = FontWeight.Bold),
                modifier = GlanceModifier.defaultWeight(),
            )
            if (paired && snapshot != null && snapshot.reached) {
                Text(strings.t("mobile.widget.checked", "when" to Display.ago(strings, snapshot.checkedAt, now)), style = small)
            }
        }
        Spacer(GlanceModifier.height(8.dp))
        if (!paired || snapshot == null) {
            Text(strings.t("mobile.widget.not_paired"), style = small)
            return@Column
        }
        if (!snapshot.reached) {
            Text(strings.t("mobile.widget.unreachable"), style = TextStyle(color = look.danger, fontSize = 13.sp, fontWeight = FontWeight.Bold))
            Text(strings.t("mobile.widget.checked", "when" to Display.ago(strings, snapshot.checkedAt, now)), style = small)
            return@Column
        }
        val servers = snapshot.shown(now).servers
        if (servers.isEmpty()) Text(strings.t("value.unknown"), style = small)
        for (server in servers.take(4)) {
            val tab = look.tabs.getValue(server.id)
            val state = Display.state(server.label)
            val status = listOfNotNull(
                strings.t(state.key),
                Display.players(strings, server.playersOnline, server.maxPlayers).takeIf { server.state == "ONLINE" },
            ).joinToString(" · ")
            Row(
                GlanceModifier.fillMaxWidth().background(tab.fill).cornerRadius(10.dp).padding(end = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(GlanceModifier.width(4.dp).height(20.dp).background(tab.edge).cornerRadius(3.dp)) {}
                Spacer(GlanceModifier.width(8.dp))
                Text(
                    server.name,
                    style = TextStyle(color = tab.text, fontSize = 13.sp, fontWeight = FontWeight.Bold),
                    maxLines = 1,
                    modifier = GlanceModifier.defaultWeight().padding(vertical = 6.dp),
                )
                Spacer(GlanceModifier.width(8.dp))
                Box(GlanceModifier.size(8.dp).background(look.tones.getValue(state.tone)).cornerRadius(4.dp)) {}
                Spacer(GlanceModifier.width(4.dp))
                Text(status, style = TextStyle(color = tab.text, fontSize = 12.sp, fontWeight = FontWeight.Medium), maxLines = 1)
            }
            Spacer(GlanceModifier.height(6.dp))
        }
    }
}

class ServerWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ServerWidget()
}
