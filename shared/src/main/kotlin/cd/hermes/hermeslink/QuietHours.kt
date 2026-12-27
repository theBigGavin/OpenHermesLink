package cd.hermes.hermeslink

/**
 * "Do not wake me between these hours" — a window that wraps midnight.
 *
 * Kept out of the Android notification code on purpose: the interesting part is the wrap-around
 * (22:00–07:00 is one window, not two), and a rule that is only testable by waiting until 22:00 is a
 * rule nobody verifies. Here it is arithmetic over minutes of the day.
 *
 * Approvals are deliberately NOT covered: an approval is a blocked node, and silencing the one
 * message that stops all work would be the wrong kind of quiet.
 */
object QuietHours {

    /**
     * One quiet-hours ruling: [valid] says the stored window parsed, [active] says it is in force
     * right now.
     *
     * Two booleans instead of one on purpose. The notification path has to log both — "the switch
     * is off" and "the window is a typo" both mean "not quiet", and without [valid] the log cannot
     * tell them apart from "outside the window". The device gate reads that line.
     */
    data class Decision(val valid: Boolean, val active: Boolean)

    /** Minutes since midnight for an "HH:mm" string; null when it does not parse. */
    fun minuteOfDay(hhmm: String): Int? {
        val parts = hhmm.trim().split(":")
        if (parts.size != 2) return null
        val h = parts[0].toIntOrNull() ?: return null
        val m = parts[1].toIntOrNull() ?: return null
        if (h !in 0..23 || m !in 0..59) return null
        return h * 60 + m
    }

    /** "HH:mm" for a minute-of-day; the inverse of [minuteOfDay], clamped. */
    fun format(minute: Int): String {
        val m = ((minute % 1440) + 1440) % 1440
        return "%02d:%02d".format(m / 60, m % 60)
    }

    /**
     * Is [nowMinute] inside the window `[fromMinute, toMinute)`?
     *
     * * `from == to` means "no window" — one time is not a range, and treating it as "all day" would
     *   silently mute everything.
     * * `from > to` wraps midnight (22:00 → 07:00), which is the normal case for this feature.
     */
    fun active(nowMinute: Int, fromMinute: Int, toMinute: Int, enabled: Boolean = true): Boolean {
        if (!enabled) return false
        val now = ((nowMinute % 1440) + 1440) % 1440
        val from = ((fromMinute % 1440) + 1440) % 1440
        val to = ((toMinute % 1440) + 1440) % 1440
        if (from == to) return false
        return if (from < to) now >= from && now < to else now >= from || now < to
    }

    /**
     * The whole ruling for one notification: parse the stored window, then is it in force.
     *
     * This is the pure half the `device_notification_quiet` gate leans on, so it lives next to the
     * arithmetic rather than inside the Android notification code. A malformed window is not an
     * error to throw — a typo in Settings must never mute the phone forever — it is `valid = false`,
     * which the log line carries so the gate can say *why* nothing was silenced.
     */
    fun decide(enabled: Boolean, from: String, to: String, nowMinute: Int): Decision {
        val fromMinute = minuteOfDay(from) ?: return Decision(valid = false, active = false)
        val toMinute = minuteOfDay(to) ?: return Decision(valid = false, active = false)
        return Decision(valid = true, active = active(nowMinute, fromMinute, toMinute, enabled))
    }
}
