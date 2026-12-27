package cd.hermes.hermeslink.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The v0.2 primitives are colour-mapped by rule, and the rules are the spec's: attention is orange (a
 * blocked turn is normal operation), danger is only for failure, and the two bubble kinds must not be the
 * same colour or a screenshot cannot tell who said what.
 */
class ComponentsTest {

    @Test
    fun `a bubble from me and one from the agent are different surfaces`() {
        val mine = bubbleSurface(fromMe = true, dark = false)
        val theirs = bubbleSurface(fromMe = false, dark = false)
        assertNotEquals(mine.first, theirs.first)
        assertTrue("my bubble is on the brand colour", mine.second)
    }

    @Test
    fun `attention is not danger`() {
        val (attentionBg, _) = chipColors(ChipTone.Attention, dark = false)
        val (dangerBg, _) = chipColors(ChipTone.Danger, dark = false)
        assertNotEquals("pending must not borrow the failure colour", attentionBg, dangerBg)
        assertEquals(Tokens.ATTENTION_LIGHT, attentionBg)
        assertEquals(Tokens.DANGER_LIGHT, dangerBg)
    }

    @Test
    fun `every tone has a legible pair in both themes`() {
        ChipTone.entries.forEach { tone ->
            listOf(false, true).forEach { dark ->
                val (bg, fg) = chipColors(tone, dark)
                assertNotEquals("$tone/$dark has no contrast", bg, fg)
            }
        }
    }

    @Test
    fun `the bubble cap is 82 percent of the window minus the timeline gutter`() {
        // R4 step 3: the chat bubble and the pending bubble used to carry this formula each. It is
        // one function now, so the number is pinned here instead of in two screens.
        assertEquals(411 * 0.82f - 24, bubbleMaxWidthDp(411), 0.001f)
        assertTrue("the cap must leave the gutter unused", bubbleMaxWidthDp(411) < 411f)
        assertTrue(
            "a wider window must not produce a narrower cap",
            bubbleMaxWidthDp(1080) > bubbleMaxWidthDp(411),
        )
    }

    @Test
    fun `live uses the streaming colour, not the brand colour`() {
        val (bg, _) = chipColors(ChipTone.Live, dark = false)
        assertEquals(Tokens.LIVE_LIGHT, bg)
        assertNotEquals(Tokens.PRIMARY_LIGHT, bg)
    }
}
