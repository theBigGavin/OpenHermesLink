package cd.hermes.hermeslink

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * The pane rule, pinned at its boundaries.
 *
 * Both clients read this table now. The phone had it since the foldable work; the Mac hard-coded
 * "two columns, list 300dp" and squeezed itself whenever the window went below ~800dp, because the
 * same three numbers existed twice and only one copy was ever consulted.
 */
class LayoutTest {

    @Test
    fun `the boundaries are the boundaries`() {
        assertEquals(LayoutMode.COMPACT, layoutFor(599).mode)
        assertEquals(LayoutMode.MEDIUM, layoutFor(600).mode)
        assertEquals(LayoutMode.MEDIUM, layoutFor(839).mode)
        assertEquals(LayoutMode.EXPANDED, layoutFor(840).mode)
    }

    @Test
    fun `compact has no second pane at all`() {
        val plan = layoutFor(420)
        assertFalse(plan.twoPane)
        assertEquals(0, plan.listWidthDp, "a route, not a 0dp column")
    }

    @Test
    fun `the list column is a clamped share of the window`() {
        // 38% of 600 would be 228 — too narrow for a profile name, so it floors at 320.
        assertEquals(ADAPTIVE_LIST_MIN_DP, layoutFor(600).listWidthDp)
        // 38% of 1200 would be 456 — that starves the chat for no reason, so it caps at 360.
        assertEquals(ADAPTIVE_LIST_MAX_DP, layoutFor(1200).listWidthDp)
        // In between it really is a percentage.
        assertEquals(342, layoutFor(900).listWidthDp)
    }

    @Test
    fun `the chat column is the pane itself at every width`() {
        // No reading cap any more: 1600dp leaves a 1240dp chat and that is the point (owner, 2026-11-06).
        listOf(320, 599, 600, 840, 1200, 1600, 2400).forEach { w ->
            val plan = layoutFor(w)
            val pane = w - plan.listWidthDp
            assertEquals(pane, contentWidthDp(pane, plan), "width $w")
        }
    }

    @Test
    fun `two pane is exactly the non-compact tiers`() {
        assertTrue(layoutFor(600).twoPane)
        assertTrue(layoutFor(1400).twoPane)
    }
}
