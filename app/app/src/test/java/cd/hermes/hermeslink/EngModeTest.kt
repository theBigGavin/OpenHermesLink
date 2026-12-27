package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The hidden engineering mode's unlock rule.
 *
 * Seven taps inside three seconds, and a slow tapper must never unlock it by accident — the point of
 * hiding it is that a curious user cannot find it, while the owner can.
 */
class EngModeTest {

    @Test
    fun `seven quick taps unlock it`() {
        assertTrue(engModeReached(7, 1200))
        assertTrue(engModeReached(9, 2500))
    }

    @Test
    fun `six taps do not`() {
        assertFalse(engModeReached(6, 500))
    }

    @Test
    fun `seven taps spread over more than three seconds do not`() {
        assertFalse(engModeReached(7, 3_001))
        assertFalse(engModeReached(20, 30_000))
    }
}
