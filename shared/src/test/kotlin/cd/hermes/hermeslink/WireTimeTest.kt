package cd.hermes.hermeslink

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * One parser, two wire shapes — and the reason it lives here.
 *
 * The phone normalised `str(datetime)`'s space into a `T` years ago; the desktop had its own copy and
 * did not, so the same field rendered as no time at all on the Mac while the phone was fine. A shared
 * parser is not tidiness: it is the only version where a fix lands on both clients at once.
 */
class WireTimeTest {

    @Test
    fun `ISO with a T parses`() {
        val instant = Wire.instant("2026-10-26T04:14:02.117813+00:00")
        assertEquals("2026-10-26T04:14:02.117813Z", instant?.toString())
        assertEquals(
            java.time.OffsetDateTime.parse("2026-10-26T04:14:02.117813+00:00").toInstant().toEpochMilli(),
            Wire.millis("2026-10-26T04:14:02.117813+00:00"),
        )
    }

    @Test
    fun `the space shape parses to the same instant`() {
        assertEquals(
            Wire.instant("2026-10-26T04:14:02.117813+00:00"),
            Wire.instant("2026-10-26 04:14:02.117813+00:00"),
        )
    }

    @Test
    fun `null, empty and the literal null words are absent, not year zero`() {
        assertNull(Wire.instant(null))
        assertNull(Wire.instant(""))
        assertNull(Wire.instant("null"))
        assertNull(Wire.instant("None"))
        assertNull(Wire.millis("not a date"))
    }

    @Test
    fun `a naive timestamp is read in the local zone rather than dropped`() {
        val local = java.time.LocalDateTime.of(2026, 10, 26, 12, 14, 2)
        assertEquals(
            local.atZone(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli(),
            Wire.millis("2026-10-26T12:14:02"),
        )
    }
}
