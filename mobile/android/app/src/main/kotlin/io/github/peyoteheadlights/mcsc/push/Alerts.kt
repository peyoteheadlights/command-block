package io.github.peyoteheadlights.mcsc.push

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.peyoteheadlights.mcsc.MainActivity
import io.github.peyoteheadlights.mcsc.R
import io.github.peyoteheadlights.mcsc.core.AgentException
import io.github.peyoteheadlights.mcsc.core.AlertSync
import io.github.peyoteheadlights.mcsc.core.AppAlert
import io.github.peyoteheadlights.mcsc.core.Community
import io.github.peyoteheadlights.mcsc.core.Display
import io.github.peyoteheadlights.mcsc.core.ServerColors
import io.github.peyoteheadlights.mcsc.graph

/** Alerts on the lock screen: read from the PC, then shown by the phone. */
object Alerts {
    private const val CHANNEL = "alerts"
    private const val MAX_SHOWN = 5

    fun createChannel(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        val strings = context.graph.strings
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, strings.t("mobile.tab.notifications"), NotificationManager.IMPORTANCE_HIGH),
        )
    }

    /**
     * Woken by a push: catch the Notifications tab up from the PC and show
     * what's new. If the PC can't be reached (this phone off Tailscale,
     * say) a plain "New alert" is shown, with no guess at what it was.
     */
    suspend fun check(context: Context) {
        val graph = context.graph
        val client = graph.client() ?: return
        if (graph.vault.token() == null) return
        val fresh: List<AppAlert> = try {
            val next = AlertSync { after, limit -> client.alerts(after, limit) }.catchUp(graph.alerts.read())
            // Saved as shown before showing: a second wake-up never repeats one.
            graph.alerts.update { current -> next.notified().keepingMarks(current) }
            next.toNotify
        } catch (e: AgentException) {
            graph.prefs.lastProblem = e.key
            show(context, 0, graph.strings.t("mobile.alerts.new"), graph.strings.t("mobile.alerts.open_to_read"), null)
            return
        }
        // Names and colors from the last server list this phone read.
        val servers = graph.widget.read()?.servers.orEmpty().associateBy { it.id }
        for (alert in fresh.takeLast(MAX_SHOWN)) {
            val startRequest = Community.answersStartRequest(alert, System.currentTimeMillis() / 1000.0, mayStart = true)
            val server = alert.serverId?.let { servers[it] }
            show(
                context,
                alert.id.toInt(),
                Display.alertTitle(graph.strings, alert, server?.name),
                Display.alertSentence(graph.strings, graph.shared.feed, alert),
                alert.serverId,
                startRequest,
                alert.page,
                server?.color,
            )
        }
    }

    /**
     * Shows an alert. A start request gets Start and Say no, which need the
     * phone unlocked first and are answered by [StartRequestReceiver] (the
     * PC says no itself to anyone who may not start that server).
     */
    @SuppressLint("MissingPermission") // checked just below
    fun show(
        context: Context,
        id: Int,
        title: String,
        body: String,
        serverId: String?,
        startRequest: Boolean = false,
        page: String? = null,
        serverColor: String? = null,
    ) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        val graph = context.graph
        val strings = graph.strings
        // The icon takes the server's color, or the app's accent. The locked
        // screen's "New alert" always takes the accent, so it names no server.
        fun color(hex: String?) = ServerColors.rgb(hex)?.let { Color.rgb(it[0], it[1], it[2]) }
        val accent = color(ServerColors.binder(null, graph.shared.theme("light"), "light")["--accent"])
        val tint = color(serverColor) ?: accent
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .apply {
                if (serverId != null) putExtra(MainActivity.EXTRA_SERVER, serverId)
                // The page the alert is about: a crash opens Activity on Crashes.
                if (page != null) putExtra(MainActivity.EXTRA_PAGE, page)
            }
        val tap = PendingIntent.getActivity(
            context,
            id,
            open,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        // On a locked screen only "New alert" shows until the phone is unlocked.
        val public = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .apply { accent?.let { setColor(it) } }
            .setContentTitle(strings.t("mobile.alerts.new"))
            .build()
        val notification = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .apply { tint?.let { setColor(it) } }
            .setContentTitle(title)
            .setContentText(body.ifBlank { null })
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(public)
            .setContentIntent(tap)
            .setAutoCancel(true)
            .apply {
                if (startRequest && serverId != null) {
                    addAction(StartRequestReceiver.action(context, id, serverId, start = true))
                    addAction(StartRequestReceiver.action(context, id, serverId, start = false))
                }
            }
            .build()
        NotificationManagerCompat.from(context).notify(id, notification)
    }
}
