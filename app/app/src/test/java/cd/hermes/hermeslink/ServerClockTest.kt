package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The clock offset that keeps a phone's own bubbles in order (§9-2).
 *
 * Own messages sort by "device time + offset", so the offset has to be the server's clock minus the
 * device's. A stale or absurd value shows up as an ordering bug the user sees: their own message
 * rendered above the reply that answered it.
 */
class ServerClockTest {

    @Test
    fun `a reading shifts the offset by the difference`() {
        val before = Link.serverTimeOffsetMs
        Link.learnServerTime(System.currentTimeMillis() + 30_000)
        val learned = Link.serverTimeOffsetMs
        assertTrue("offset should be about +30s, got $learned", learned in 29_000..31_000)
        Link.learnServerTime(before + System.currentTimeMillis())
    }

    @Test
    fun `a zero reading is ignored`() {
        Link.learnServerTime(System.currentTimeMillis() + 5_000)
        val kept = Link.serverTimeOffsetMs
        Link.learnServerTime(0)
        assertEquals(kept, Link.serverTimeOffsetMs)
    }

    @Test
    fun `an absurd reading cannot poison ordering`() {
        Link.learnServerTime(System.currentTimeMillis() + 2_000)
        val kept = Link.serverTimeOffsetMs
        // Ten days apart is not a clock offset, it is a captive portal or a factory-reset wall clock.
        Link.learnServerTime(System.currentTimeMillis() + 10L * 24 * 3600 * 1000)
        assertEquals(kept, Link.serverTimeOffsetMs)
    }
}
