package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import cd.hermes.hermeslink.ui.bubbleMaxWidthDp

/**
 * The breakpoints are a product rule, not a device fact, so they are pinned here: a phone must stay
 * single-column, a folded inner screen must be two-pane, and the chat column is the window minus the
 * list at every width — there is no 840dp ceiling to centre around (owner, 2026-11-06).
 */
class AdaptiveLayoutTest {

    @Test
    fun `a phone stays single column and pays no list width`() {
        listOf(320, 360, 411, 480, 599).forEach { w ->
            val plan = layoutFor(w)
            assertEquals("width $w", LayoutMode.COMPACT, plan.mode)
            assertFalse("width $w must not reserve a list column", plan.twoPane)
            assertEquals(0, plan.listWidthDp)
        }
    }

    @Test
    fun `the first two-pane width is exactly 600dp`() {
        assertEquals(LayoutMode.COMPACT, layoutFor(599).mode)
        assertEquals(LayoutMode.MEDIUM, layoutFor(600).mode)
        assertTrue(layoutFor(600).twoPane)
    }

    @Test
    fun `the list column stays inside 320 to 360dp at every two-pane width`() {
        (600..2000 step 7).forEach { w ->
            val plan = layoutFor(w)
            assertTrue(
                "width $w gave a ${plan.listWidthDp}dp list",
                plan.listWidthDp in ADAPTIVE_LIST_MIN_DP..ADAPTIVE_LIST_MAX_DP,
            )
        }
    }

    @Test
    fun `a 600dp window still leaves a usable chat next to the list`() {
        val plan = layoutFor(600)
        val chat = contentWidthDp(600 - plan.listWidthDp, plan)
        assertTrue("chat pane was ${chat}dp", chat >= 280)
    }

    @Test
    fun `the chat column is the window minus the list with no cap`() {
        listOf(840, 1000, 1200, 1600, 2400).forEach { w ->
            val plan = layoutFor(w)
            assertEquals("width $w", LayoutMode.EXPANDED, plan.mode)
            val pane = w - plan.listWidthDp
            assertEquals("width $w must give the chat the whole pane", pane, contentWidthDp(pane, plan))
        }
        // Three tiers with exact expectations: list caps at 360, so the chat keeps growing.
        assertEquals(840, contentWidthDp(1200 - layoutFor(1200).listWidthDp, layoutFor(1200)))
        assertEquals(1240, contentWidthDp(1600 - layoutFor(1600).listWidthDp, layoutFor(1600)))
        assertEquals(2040, contentWidthDp(2400 - layoutFor(2400).listWidthDp, layoutFor(2400)))
    }

    @Test
    fun `contentWidthDp never shrinks its pane argument`() {
        (0..2400 step 37).forEach { pane ->
            assertEquals("pane $pane", pane, contentWidthDp(pane, layoutFor(1600)))
            assertEquals("pane $pane at 600", pane, contentWidthDp(pane, layoutFor(600)))
        }
    }

    @Test
    fun `a bubble is 82 percent of the column, never of the tablet`() {
        val plan = layoutFor(1200)
        val column = contentWidthDp(1200 - plan.listWidthDp, plan)
        assertEquals(840, column)
        val bubble = bubbleMaxWidthDp(column)
        assertEquals(840 * 0.82f - 24, bubble, 0.001f)
        // What the old screen-relative rule produced for that same window — the column-based cap
        // must be far smaller, which is the whole reason the input changed from screen to column.
        assertTrue(
            "column-based cap ($bubble) must be well under the screen-based one",
            bubble < bubbleMaxWidthDp(1200) - 100,
        )
        assertTrue("bubble must stay inside its column", bubble <= column * 0.82f)
    }

    @Test
    fun `width for a list never exceeds the window it is drawn in`() {
        (600..1200 step 11).forEach { w ->
            assertTrue("width $w", listWidthFor(w) < w)
        }
    }
}
