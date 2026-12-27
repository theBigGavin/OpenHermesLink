package cd.hermes.hermeslink

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The window arithmetic, including the case that only shows up in production: the window that wraps
 * midnight. Getting that wrong silences notifications all day (or none of the night) and nobody
 * notices until a message is missed.
 */
class QuietHoursTest {

    private val from = 22 * 60  // 22:00
    private val to = 7 * 60     // 07:00

    @Test
    fun `a window that wraps midnight covers both sides of it`() {
        assertTrue(QuietHours.active(23 * 60, from, to), "23:00 is inside")
        assertTrue(QuietHours.active(0, from, to), "midnight is inside")
        assertTrue(QuietHours.active(6 * 60 + 59, from, to), "06:59 is inside")
        assertFalse(QuietHours.active(7 * 60, from, to), "the end is exclusive")
        assertFalse(QuietHours.active(12 * 60, from, to), "noon is outside")
        assertFalse(QuietHours.active(21 * 60 + 59, from, to), "21:59 is outside")
        assertTrue(QuietHours.active(22 * 60, from, to), "the start is inclusive")
    }

    @Test
    fun `a plain daytime window works the same way`() {
        assertTrue(QuietHours.active(13 * 60, 9 * 60, 18 * 60))
        assertFalse(QuietHours.active(8 * 60, 9 * 60, 18 * 60))
        assertFalse(QuietHours.active(18 * 60, 9 * 60, 18 * 60))
    }

    @Test
    fun `equal ends mean no window, not all day`() {
        assertFalse(QuietHours.active(12 * 60, 8 * 60, 8 * 60), "one time is not a range")
    }

    @Test
    fun `disabled means never, whatever the times say`() {
        assertFalse(QuietHours.active(23 * 60, from, to, enabled = false))
    }

    @Test
    fun `times parse and format symmetrically, and nonsense is rejected`() {
        assertEquals(22 * 60, QuietHours.minuteOfDay("22:00"))
        assertEquals(7 * 60 + 5, QuietHours.minuteOfDay(" 07:05 "))
        assertNull(QuietHours.minuteOfDay("24:00"))
        assertNull(QuietHours.minuteOfDay("7"))
        assertNull(QuietHours.minuteOfDay("aa:bb"))
        assertEquals("07:05", QuietHours.format(7 * 60 + 5))
        assertEquals("00:00", QuietHours.format(0))
    }

    // --- decide(): the pair the notification log line is built from (see Notify.quietNow) ------

    @Test
    fun `decide keeps a valid window valid even when the switch is off`() {
        // The gate reads `valid=true active=false` as "the rule ran and chose not to silence".
        // Collapsing that into a single false is what made the off direction unverifiable.
        val d = QuietHours.decide(enabled = false, from = "22:00", to = "07:00", nowMinute = 23 * 60)
        assertTrue(d.valid, "22:00-07:00 parses, so valid stays true")
        assertFalse(d.active, "the switch is off, so nothing is silenced")
    }

    @Test
    fun `decide treats a malformed window as nothing at all`() {
        val bad = QuietHours.decide(enabled = true, from = "aa:bb", to = "07:00", nowMinute = 23 * 60)
        assertFalse(bad.valid, "a typo is not a window")
        assertFalse(bad.active, "and it must never mute the phone")
        val halfTyped = QuietHours.decide(enabled = true, from = "22:00", to = "7", nowMinute = 23 * 60)
        assertFalse(halfTyped.valid)
        assertFalse(halfTyped.active)
    }

    @Test
    fun `decide does not read equal ends as all day`() {
        val d = QuietHours.decide(enabled = true, from = "08:00", to = "08:00", nowMinute = 8 * 60)
        assertTrue(d.valid, "both ends parse")
        assertFalse(d.active, "one time is not a range, so it is not all day")
    }

    @Test
    fun `decide includes the start minute and excludes the end minute`() {
        // A daytime window, so both edges are reachable without wrapping.
        val start = QuietHours.decide(enabled = true, from = "09:00", to = "18:00", nowMinute = 9 * 60)
        assertTrue(start.active, "09:00 is the first minute inside")
        val oneBeforeStart = QuietHours.decide(enabled = true, from = "09:00", to = "18:00", nowMinute = 9 * 60 - 1)
        assertFalse(oneBeforeStart.active, "08:59 is outside")
        val oneBeforeEnd = QuietHours.decide(enabled = true, from = "09:00", to = "18:00", nowMinute = 18 * 60 - 1)
        assertTrue(oneBeforeEnd.active, "17:59 is the last minute inside")
        val end = QuietHours.decide(enabled = true, from = "09:00", to = "18:00", nowMinute = 18 * 60)
        assertFalse(end.active, "18:00 is the end, exclusive")
        // Same edges on the midnight-wrapping window, where the arithmetic differs.
        assertTrue(QuietHours.decide(true, "22:00", "07:00", 22 * 60).active, "22:00 is inside")
        assertFalse(QuietHours.decide(true, "22:00", "07:00", 7 * 60).active, "07:00 is outside")
        assertTrue(QuietHours.decide(true, "22:00", "07:00", 6 * 60 + 59).active, "06:59 is inside")
    }
}
