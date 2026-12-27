package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #T-3 — every transient tip (withdraw undo, handoff, send failure, …) is anchored to the chat's
 * status overlay, not to the top of the screen and not above the composer.
 *
 * The geometry is pure numbers so the three hard constraints can be checked without a device:
 *
 *  1. tip.top == overlay.bottom + 8dp (±1dp);
 *  2. tip does not intersect the newest bubble;
 *  3. tip does not intersect the composer.
 *
 * The own fallback matters too: with no overlay the tip lands 8dp from the top — never at
 * `overlayBottom + 8` with a negative/absent overlay, which would put it off-screen.
 */
class TipPlacementTest {

    private fun tipRect(top: Float, height: Float, width: Float = 411f): LayoutBox = LayoutBox(
        left = TIP_SIDE_INSET_DP,
        top = top,
        right = width - TIP_SIDE_INSET_DP,
        bottom = top + height,
    )

    @Test
    fun `tip top edge is the overlay bottom plus eight dp`() {
        val overlayBottom = 30f
        val tipHeight = 28f
        val top = tipTopEdgeY(
            viewportHeightDp = 800f,
            overlayBottomDp = overlayBottom,
            latestBubble = LayoutBox(12f, 500f, 399f, 580f),
            composerTopDp = 700f,
            tipHeightDp = tipHeight,
        )
        assertEquals(overlayBottom + TIP_ANCHOR_GAP_DP, top, 1f)
    }

    @Test
    fun `tip does not intersect the newest bubble or the composer`() {
        val tipHeight = 28f
        val top = tipTopEdgeY(
            viewportHeightDp = 800f,
            overlayBottomDp = 30f,
            latestBubble = LayoutBox(200f, 500f, 399f, 580f),
            composerTopDp = 700f,
            tipHeightDp = tipHeight,
        )
        val tip = tipRect(top, tipHeight)
        val newestBubble = LayoutBox(200f, 500f, 399f, 580f)
        val composer = LayoutBox(0f, 700f, 411f, 760f)
        assertFalse("tip must not cover the newest bubble: $tip vs $newestBubble", tip.intersects(newestBubble))
        assertFalse("tip must not cover the composer: $tip vs $composer", tip.intersects(composer))
        assertTrue("tip must stay inside the viewport", tip.bottom <= 800f)
    }

    @Test
    fun `without an overlay the tip falls back to eight dp from the top`() {
        val top = tipTopEdgeY(
            viewportHeightDp = 800f,
            overlayBottomDp = null,
            latestBubble = LayoutBox(12f, 500f, 399f, 580f),
            composerTopDp = 700f,
            tipHeightDp = 28f,
        )
        assertEquals(TIP_ANCHOR_GAP_DP, top, 0.001f)
        assertTrue("the fallback must never be negative", top >= 0f)
    }

    @Test
    fun `a negative measured overlay is treated as absent, not as an off-screen anchor`() {
        val top = tipTopEdgeY(
            viewportHeightDp = 800f,
            overlayBottomDp = -40f,
            latestBubble = null,
            composerTopDp = 700f,
            tipHeightDp = 28f,
        )
        assertEquals(TIP_ANCHOR_GAP_DP, top, 0.001f)
    }

    @Test
    fun `every phone-sized combination keeps all three constraints`() {
        val viewports = listOf(600f, 800f, 1200f)
        val overlayBottoms = listOf(30f, 44f, 60f)
        val tipHeights = listOf(40f, 48f, 96f)
        for (viewport in viewports) {
            for (overlayBottom in overlayBottoms) {
                for (tipHeight in tipHeights) {
                    val composerTop = viewport - 120f
                    val bubble = LayoutBox(12f, composerTop - 96f, 399f, composerTop - 16f)
                    val top = tipTopEdgeY(
                        viewportHeightDp = viewport,
                        overlayBottomDp = overlayBottom,
                        latestBubble = bubble,
                        composerTopDp = composerTop,
                        tipHeightDp = tipHeight,
                    )
                    val tip = tipRect(top, tipHeight)
                    val label = "viewport=$viewport overlay=$overlayBottom tip=$tipHeight"
                    assertEquals(
                        "$label: anchor",
                        overlayBottom + TIP_ANCHOR_GAP_DP,
                        top,
                        1f,
                    )
                    assertFalse("$label: bubble overlap", tip.intersects(bubble))
                    assertFalse(
                        "$label: composer overlap",
                        tip.intersects(LayoutBox(0f, composerTop, 411f, viewport)),
                    )
                }
            }
        }
    }

    @Test
    fun `the side inset is twelve dp so the tip width stays inside the content area`() {
        assertEquals(12f, TIP_SIDE_INSET_DP, 0.001f)
    }
}
