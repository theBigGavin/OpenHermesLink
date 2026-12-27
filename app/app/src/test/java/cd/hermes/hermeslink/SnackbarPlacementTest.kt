package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #70 regression: the withdraw/undo snackbar used to float over the composer, hiding the input
 * row while it showed. The fix anchors the snackbar inside the messages box (bottom-aligned),
 * whose bottom edge is exactly the composer's top edge. These assertions encode that geometry as
 * pure numbers, so the overlap rule is checked without a device.
 */
class SnackbarPlacementTest {

    @Test
    fun topEdgeLandsExactlyAboveTheInputBar() {
        // scaffold 1000, composer 120, snackbar 48 → top = 1000 - 120 - 48 = 832.
        assertEquals(832, snackbarTopEdgeY(scaffoldHeightPx = 1000, inputBarHeightPx = 120, snackbarHeightPx = 48))
    }

    @Test
    fun snackbarNeverOverlapsTheInputBar() {
        val scaffolds = listOf(600, 800, 1200, 2400)
        val inputBars = listOf(56, 120, 200, 400)
        val snacks = listOf(40, 48, 96, 160)
        for (scaffold in scaffolds) {
            for (input in inputBars) {
                for (snack in snacks) {
                    assertEquals(
                        "scaffold=$scaffold input=$input snack=$snack",
                        0,
                        snackbarInputOverlapPx(scaffold, input, snack),
                    )
                }
            }
        }
    }

    @Test
    fun theOldScaffoldBottomAnchoringWouldHaveCoveredTheInputBar() {
        // Contrast against the bug: hosting the snackbar in the Scaffold's own snackbarHost slot
        // anchored its bottom to the Scaffold's bottom (scaffoldHeight), so it covered the input
        // bar by exactly the input bar's height. This documents what a revert re-introduces.
        val scaffold = 1000
        val input = 120
        val oldSnackbarBottom = scaffold
        val composerTop = scaffold - input
        val oldOverlap = (oldSnackbarBottom - composerTop).coerceAtLeast(0)
        assertTrue("the old placement must overlap the input bar", oldOverlap > 0)
        assertEquals(input, oldOverlap)
    }
}
