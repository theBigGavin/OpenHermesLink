package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A-386: the four edges of a zoomed picture must be reachable. The old viewer used
 * `width * (scale - 1) / 2` for both axes, so a tall picture could not be dragged to its top/bottom
 * edge. These numbers are the same case as the mac `testPanReachesFourEdges`
 * (macos/Tests/HermesLinkTests/ImageMediaCacheTests.swift), so the two ends are pinned together.
 */
class ImageZoomMathTest {

    /** A wide picture fills the viewport's width, so the horizontal overflow is the pan range. */
    @Test
    fun `a wide picture can reach its left and right edges`() {
        // image 1000x500 fitted in 400x300 → fit 0.4 → content 400x200 at 1x, 800x400 at 2x.
        val b = zoomBounds(imageW = 1000f, imageH = 500f, viewW = 400f, viewH = 300f, scale = 2f)
        assertEquals(200f, b.x, 0.01f)
        assertEquals(50f, b.y, 0.01f)
    }

    /** The reported defect: a tall (portrait) picture's overflow is vertical, so Y must exceed X. */
    @Test
    fun `a tall picture can reach its top and bottom edges`() {
        // image 200x2400 fitted in 1080x2400 → fit 1 → content 200x2400 at 1x, 400x4800 at 2x.
        val b = zoomBounds(imageW = 200f, imageH = 2400f, viewW = 1080f, viewH = 2400f, scale = 2f)
        assertEquals(0f, b.x, 0.01f)        // no room to pan sideways: a horizontal drag pages (A-386)
        assertEquals(1200f, b.y, 0.01f)     // (4800 - 2400) / 2
    }

    /**
     * Reverse fixture for the reported defect: the pre-fix code computed the bound from the view
     * **width** for both axes. For this tall picture that is `viewW * (scale - 1) / 2 = 540`, which
     * cannot bring the bottom edge (which needs 1200 px) to the centre — so reverting `zoomBounds`
     * to the width-based form fails the tall-picture test above. Written as an explicit number so
     * the regression is a failing assertion, not a device eyeball.
     */
    @Test
    fun `the old width-based vertical bound cannot reach the bottom edge`() {
        val b = zoomBounds(imageW = 200f, imageH = 2400f, viewW = 1080f, viewH = 2400f, scale = 2f)
        val widthBased = 1080f * (2f - 1f) / 2f   // what the buggy code used for BOTH axes
        assertEquals(540f, widthBased, 0.01f)
        assertTrue(
            "per-axis Y bound ${b.y} must exceed the width-based $widthBased",
            b.y > widthBased,
        )
    }

    /** At 1x the picture is fitted, so nothing may be dragged off-screen. */
    @Test
    fun `at 1x nothing pans off-screen`() {
        val tall = zoomBounds(imageW = 200f, imageH = 2400f, viewW = 1080f, viewH = 2400f, scale = 1f)
        assertEquals(0f, tall.x, 0.01f)
        assertEquals(0f, tall.y, 0.01f)
        val wide = zoomBounds(imageW = 1000f, imageH = 500f, viewW = 400f, viewH = 300f, scale = 1f)
        assertEquals(0f, wide.x, 0.01f)
        assertEquals(0f, wide.y, 0.01f)
    }

    /** Before the bytes arrive the size is 0x0 — not pannable, and no divide-by-zero. */
    @Test
    fun `an unloaded picture is not pannable`() {
        val b = zoomBounds(imageW = 0f, imageH = 0f, viewW = 1080f, viewH = 2400f, scale = 2f)
        assertEquals(0f, b.x, 0.01f)
        assertEquals(0f, b.y, 0.01f)
    }
}
