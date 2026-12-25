package io.github.peyoteheadlights.mcsc.core

/** How a state reads: the same words and tones in every app. */
enum class Tone { SUCCESS, WARNING, DANGER, NEUTRAL }

data class StateWords(val key: String, val tone: Tone, val busy: Boolean = false)

/** What the server screen offers, and which need a second tap. */
data class QuickAction(val action: String, val labelKey: String, val confirm: Boolean, val danger: Boolean = false)

/**
 * Turning what the agent said into words, with the shared rules:
 * a value the agent didn't measure reads "Unknown", never 0 or a guess, and
 * nothing is shown as current when it came from an earlier read.
 */
object Display {
    /** Keyed by the agent's label (agent/minecraft/state.py `controls`). */
    private val STATES = mapOf(
        "online" to StateWords("state.online", Tone.SUCCESS),
        "not_answering" to StateWords("state.not_answering", Tone.DANGER),
        "offline" to StateWords("state.offline", Tone.NEUTRAL),
        "starting" to StateWords("state.starting", Tone.WARNING, busy = true),
        "stopping" to StateWords("state.stopping", Tone.WARNING, busy = true),
        "restarting" to StateWords("state.restarting", Tone.WARNING, busy = true),
        "crashed" to StateWords("state.crashed", Tone.DANGER),
        "unknown" to StateWords("state.unknown", Tone.NEUTRAL),
    )

    /** Rented servers send the panel's state (ONLINE), not a label: same words. */
    fun state(label: String?): StateWords = STATES[label?.lowercase()] ?: STATES.getValue("unknown")

    /** "3d 4h", "2h 10m", "5m", "40s": duration in desktop/ui.py. */
    fun duration(strings: Strings, seconds: Double): String {
        val s = maxOf(0L, kotlin.math.floor(seconds).toLong())
        val d = s / 86400
        val h = (s % 86400) / 3600
        val m = (s % 3600) / 60
        return when {
            d > 0 -> strings.t("time.days_hours", "d" to d, "h" to h)
            h > 0 -> strings.t("time.hours_minutes", "h" to h, "m" to m)
            m > 0 -> strings.t("time.minutes", "m" to m)
            else -> strings.t("time.seconds", "s" to s)
        }
    }

    /** "5m ago", or "Never" when there is no time. */
    fun ago(strings: Strings, ts: Double?, now: Double): String =
        if (ts == null || ts <= 0) strings.t("time.never")
        else strings.t("time.ago", "duration" to duration(strings, now - ts))

    /** "3 of 20", "3", or Unknown when the player list wasn't read. */
    fun players(strings: Strings, online: Int?, max: Int?): String = when {
        online == null -> strings.t("value.unknown")
        max != null -> strings.t("servers.players_of", "n" to online, "max" to max)
        else -> online.toString()
    }

    /** "Up for 2h 10m" while online; nothing for other states. */
    fun uptime(strings: Strings, state: String?, uptime: Double?): String? =
        if (state == States.ONLINE && uptime != null) strings.t("hero.up_for", "duration" to duration(strings, uptime))
        else null

    /** "Online now (3 of 20)"; without "of" when the maximum isn't known,
     * and "Players not known" until the agent has established the list
     * (never the length of a list that may be old). */
    fun onlineNow(strings: Strings, count: Int?, max: Int?): String = when {
        count == null -> strings.t("overview.players_unknown")
        max == null -> strings.t("mobile.players.online_count", "count" to count)
        else -> strings.t("players.online", "count" to count, "max" to max)
    }

    /** How long someone has been playing; Unknown when the join wasn't
     * seen (the agent then says 0, which wasn't measured). */
    fun playingFor(strings: Strings, player: OnlinePlayer): String {
        val seconds = player.sessionSeconds
        return if (player.sessionStarted == null || seconds == null) strings.t("value.unknown") else duration(strings, seconds)
    }

    /** A crash's exit code, or Unknown (never "null"). */
    fun exitCode(strings: Strings, code: Int?): String = code?.toString() ?: strings.t("value.unknown")

    /** The likely cause in words; the analyzer's own name in Technical
     * words or when the app has no words for it (causeText in crashes.js). */
    fun cause(strings: Strings, category: String?): String {
        if (category.isNullOrBlank() || category == "Unknown") return strings.t("crashes.cause_unknown")
        val key = "cause.$category"
        if (strings.technical || !strings.has(key)) return category
        return strings.t(key).replaceFirstChar { it.uppercaseChar() }
    }

    private val CONFIDENCE = mapOf(
        "confirmed" to StateWords("crashes.conf_confirmed", Tone.DANGER),
        "likely" to StateWords("crashes.conf_likely", Tone.WARNING),
        "possible" to StateWords("crashes.conf_possible", Tone.NEUTRAL),
    )

    fun confidence(name: String?): StateWords = CONFIDENCE[name] ?: StateWords("crashes.conf_unknown", Tone.NEUTRAL)

    private val ACTION_STATES = mapOf(
        PlayerActions.SENT to StateWords("players.state_sent", Tone.WARNING, busy = true),
        PlayerActions.DONE to StateWords("players.state_done", Tone.SUCCESS),
        PlayerActions.UNCHANGED to StateWords("players.state_unchanged", Tone.NEUTRAL),
        PlayerActions.FAILED to StateWords("players.state_failed", Tone.DANGER),
        PlayerActions.NO_ANSWER to StateWords("players.state_no_answer", Tone.WARNING),
    )

    /** What became of a player button. "Sent, not confirmed" is said as
     * such; an unknown state reads Unknown, never "Done". */
    fun actionState(state: String?): StateWords = ACTION_STATES[state] ?: StateWords("value.unknown", Tone.NEUTRAL)

    /** An alert in the desktop's words for that kind of event (shared/feed.json).
     * A sentence that needs a player's name or a time keeps the PC's own words,
     * since an alert doesn't carry those details. */
    fun alertSentence(strings: Strings, feed: Map<String, String>, alert: AppAlert): String {
        val words = feed[alert.event]?.let { strings.t(it) }?.takeUnless { '{' in it }
        return words ?: alert.body.ifBlank { alert.title }
    }

    /** The name an alert goes under: its server's, or the PC's for one about
     * the whole PC. A server this phone hasn't seen keeps the PC's title. */
    fun alertTitle(strings: Strings, alert: AppAlert, serverName: String?): String = when {
        alert.serverId == null -> strings.t("mobile.alerts.pc")
        else -> serverName ?: alert.title
    }

    /** The picture an alert row shows for its kind of event. */
    enum class AlertKind { CRASH, PLAYERS, BACKUP, MODS, LOCK, WARN, NEWS }

    private val CRASHES = setOf("server_crashed", "crash_loop", "start_failed", "server_not_answering")
    private val PLAYER_ASKS = setOf("start_request", "quest_claim", "event_attendance", "whitelist_form")
    private val LOCKS = setOf(
        "auth_failure", "certificate_expiring", "certificate_problem", "ops_changed",
        "owner_password_changed", "owner_password_reset", "records_tampered", "database_shared",
        "join_protection_off",
    )

    fun alertKind(event: String, level: String?): AlertKind = when {
        event in CRASHES -> AlertKind.CRASH
        event.startsWith("player_") || event in PLAYER_ASKS -> AlertKind.PLAYERS
        "backup" in event -> AlertKind.BACKUP
        event.startsWith("mod_") || event.startsWith("modpack") || event.startsWith("jar_") -> AlertKind.MODS
        event in LOCKS -> AlertKind.LOCK
        level == "error" || level == "warn" -> AlertKind.WARN
        else -> AlertKind.NEWS
    }

    fun eventTone(level: String?): Tone = when (level) {
        "error" -> Tone.DANGER
        "warn" -> Tone.WARNING
        "success" -> Tone.SUCCESS
        else -> Tone.NEUTRAL
    }

    /** Events Simple words leave out */
    private val INTERNAL = setOf(
        "state", "console", "metrics", "job", "chat", "plain", "text",
        "server_start_requested", "server_stop_requested",
        "backup_started", "restore_stopping", "backup_retention",
        "tps_detection_started", "tps_command_detected", "tps_detection_failed",
        "server_changed", "data_folder_moved", "data_folder_not_moved",
    )

    fun worthShowing(type: String, technical: Boolean): Boolean = technical || type !in INTERNAL

    /** "512 MB", "1.4 GB" (fmt.bytes); Unknown when it wasn't measured. */
    fun bytes(strings: Strings, n: Long?): String {
        if (n == null) return strings.t("value.unknown")
        val units = listOf("B", "KB", "MB", "GB", "TB")
        var value = n.toDouble()
        var i = 0
        while (value >= 1024 && i < units.size - 1) {
            value /= 1024
            i++
        }
        return "${fixed(value, if (value >= 100 || i == 0) 0 else 1)} ${units[i]}"
    }

    /** "12.3 GB", or Unknown. */
    fun gb(strings: Strings, n: Double?): String = if (n == null) strings.t("value.unknown") else "${fixed(n, 1)} GB"

    /** "42%", or Unknown. */
    fun pct(strings: Strings, n: Double?): String = if (n == null) strings.t("value.unknown") else "${fixed(n, 0)}%"

    /** "800 MB" or "2.5 GB"; null when it wasn't measured (fmt.memory). */
    fun memory(mb: Double?): String? = when {
        mb == null -> null
        mb >= 1024 -> "${fixed(mb / 1024, 1)} GB"
        else -> "${fixed(mb, 0)} MB"
    }

    /** A number with [places] decimals, the same in every language (like
     * JavaScript's toFixed). */
    fun fixed(value: Double, places: Int): String = String.format(java.util.Locale.ROOT, "%.${places}f", value)

    /** "Oct 10, 2026, 2:05 PM" in the phone's language and time zone
     * (fmt.time); "Never" when there is no time. */
    fun dateTime(
        strings: Strings,
        ts: Double?,
        zone: java.time.ZoneId = java.time.ZoneId.systemDefault(),
        locale: java.util.Locale = java.util.Locale.getDefault(),
    ): String {
        if (ts == null || ts <= 0) return strings.t("time.never")
        val format = java.time.format.DateTimeFormatter
            .ofLocalizedDateTime(java.time.format.FormatStyle.MEDIUM, java.time.format.FormatStyle.SHORT)
            .withLocale(locale)
        return java.time.Instant.ofEpochMilli((ts * 1000).toLong()).atZone(zone).format(format)
    }

    /** 24-hour "14:05:09" in the phone's time zone (fmt.clock). */
    fun clock(ts: Double, zone: java.time.ZoneId = java.time.ZoneId.systemDefault()): String =
        java.time.Instant.ofEpochMilli((ts * 1000).toLong()).atZone(zone).toLocalTime()
            .format(java.time.format.DateTimeFormatter.ofPattern("HH:mm:ss"))

    /** The heading a day's events sit under (desktop/activity.py
     * day_label): Today, Yesterday, the weekday within a week, else the date. */
    fun day(
        strings: Strings,
        ts: Double,
        now: Double,
        zone: java.time.ZoneId = java.time.ZoneId.systemDefault(),
        locale: java.util.Locale = java.util.Locale.getDefault(),
    ): String {
        fun date(t: Double) = java.time.Instant.ofEpochMilli((t * 1000).toLong()).atZone(zone).toLocalDate()
        val day = date(ts)
        val days = java.time.temporal.ChronoUnit.DAYS.between(day, date(now))
        val pattern = if (days < 7) "EEEE" else "dd MMM yyyy"
        return when {
            days <= 0 -> strings.t("feed.today")
            days == 1L -> strings.t("feed.yesterday")
            else -> day.format(java.time.format.DateTimeFormatter.ofPattern(pattern, locale))
        }
    }

    private val ACTIONS = listOf(
        QuickAction("restart", "action.restart", confirm = true),
        QuickAction("stop", "action.stop", confirm = true, danger = true),
        // A server left running by a crashed agent: no console to save with.
        QuickAction("force_stop", "action.force_stop", confirm = true, danger = true),
        QuickAction("start", "action.start", confirm = false),
    )

    /**
     * The note about changes waiting for a restart, and the one button it
     * offers: "Restart when nobody's on", or Cancel once that is set. Null
     * when nothing waits or the account can't control the server.
     */
    fun restartWaiting(strings: Strings, status: ServerStatus?, canControl: Boolean): Pair<String, QuickAction?>? {
        if (status == null) return null
        if (status.restartWhenEmpty) {
            val cancel = QuickAction("cancel-restart-when-empty", "action.cancel", confirm = false)
            return strings.t("restart.when_empty_set") to cancel.takeIf { canControl }
        }
        if (status.restartWaiting.isEmpty()) return null
        val what = status.restartWaiting.joinToString(", ") { strings.t("restart.what.$it") }
        val later = QuickAction("restart-when-empty", "action.restart_when_empty", confirm = false)
        return strings.t("restart.waiting", "what" to what) to later.takeIf { canControl }
    }

    /**
     * The buttons the server page shows: the ones the agent says it takes
     * now ([can]), never worked out here. Starting asks nothing; stopping
     * and restarting ask first, because players are thrown off. Nothing is
     * offered to an account that may not control the server.
     */
    fun actions(can: List<String>, canControl: Boolean): List<QuickAction> =
        if (!canControl) emptyList() else ACTIONS.filter { it.action in can }
}
