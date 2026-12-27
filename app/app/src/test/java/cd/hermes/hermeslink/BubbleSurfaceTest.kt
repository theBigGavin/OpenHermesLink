package cd.hermes.hermeslink

import cd.hermes.hermeslink.ui.Tokens
import cd.hermes.hermeslink.ui.bubbleSurface
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

/**
 * A bubble has to be visible. Pinned because it silently stopped being so.
 *
 * The owner's report was「你的气泡没颜色」: the chat passed `fill = colorScheme.surface` for every
 * agent message, so the bubble was painted the exact colour of the pane behind it (measured
 * #FFFFFF on #FFFFFF) and the conversation read as one wall of text. The fill now comes from the
 * tokens, and this test keeps it from drifting back to the background colour.
 */
class BubbleSurfaceTest {

    @Test
    fun mineIsTheBrandContainer() {
        assertEquals(Tokens.PRIMARY_CONTAINER_LIGHT, bubbleSurface(fromMe = true, dark = false).first)
        assertEquals(Tokens.PRIMARY_CONTAINER_DARK, bubbleSurface(fromMe = true, dark = true).first)
    }

    @Test
    fun agentIsNotTheSurfaceColour() {
        assertNotEquals(Tokens.SURFACE_LIGHT, bubbleSurface(fromMe = false, dark = false).first)
        assertNotEquals(Tokens.SURFACE_DARK, bubbleSurface(fromMe = false, dark = true).first)
    }

    @Test
    fun theTwoSidesAreDistinguishable() {
        val mine = bubbleSurface(fromMe = true, dark = false).first
        val agent = bubbleSurface(fromMe = false, dark = false).first
        assertNotEquals(mine, agent)
        val mineDark = bubbleSurface(fromMe = true, dark = true).first
        val agentDark = bubbleSurface(fromMe = false, dark = true).first
        assertNotEquals(mineDark, agentDark)
    }

    /** The agent fill is a real tint, not a rounding error away from white. */
    @Test
    fun agentFillHasEnoughSeparationFromThePane() {
        val agent = bubbleSurface(fromMe = false, dark = false).first
        val r = ((agent shr 16) and 0xFF)
        val g = ((agent shr 8) and 0xFF)
        val b = (agent and 0xFF)
        val luminance = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
        // Pure white is 1.0; the old surface-container sat at 0.96 (a 1.06:1 difference, invisible).
        assert(luminance < 0.93) { "agent bubble luminance $luminance is too close to the pane" }
    }
}
