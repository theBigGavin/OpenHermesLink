package cd.hermes.hermeslink.ui

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * M-439 ①: the long-press menu must open with its top-left at the press point, and must be pulled
 * back inside the viewport near an edge. These are the two rules the old code could not satisfy
 * (`combinedClickable` gave no coordinate and the DropdownMenu offset was hard-wired to 0).
 */
class BubbleMenuMathTest {

    @Test
    fun offsetLandsTheMenuOnThePressPoint() {
        // anchor (bubble content) bottom-left at (120, 640); finger at (300, 700).
        val delta = menuOffsetPx(MenuPoint(300f, 700f), MenuPoint(120f, 640f))
        assertEquals(180f, delta.x, 0.001f)
        assertEquals(60f, delta.y, 0.001f)
    }

    @Test
    fun offsetIsZeroWhenPressIsTheAnchorCorner() {
        val delta = menuOffsetPx(MenuPoint(120f, 640f), MenuPoint(120f, 640f))
        assertEquals(0f, delta.x, 0.001f)
        assertEquals(0f, delta.y, 0.001f)
    }

    @Test
    fun interiorPressIsNotMoved() {
        val clamped = clampMenuTopLeft(
            desired = MenuPoint(400f, 900f),
            menuWidth = 240f, menuHeight = 600f,
            viewportWidth = 1080f, viewportHeight = 2400f,
            margin = 48f,
        )
        assertEquals(400f, clamped.x, 0.001f)
        assertEquals(900f, clamped.y, 0.001f)
    }

    @Test
    fun nearRightEdgeIsClampedInsideTheViewport() {
        // press x=1030, menu 240 wide, 48 margin -> 1080 - 240 - 48 = 792.
        val clamped = clampMenuTopLeft(
            desired = MenuPoint(1030f, 500f),
            menuWidth = 240f, menuHeight = 600f,
            viewportWidth = 1080f, viewportHeight = 2400f,
            margin = 48f,
        )
        assertEquals(792f, clamped.x, 0.001f)
        assertEquals(500f, clamped.y, 0.001f)
    }

    @Test
    fun nearBottomEdgeIsClampedInsideTheViewport() {
        // press y=2380, menu 600 tall, 48 margin -> 2400 - 600 - 48 = 1752.
        val clamped = clampMenuTopLeft(
            desired = MenuPoint(500f, 2380f),
            menuWidth = 240f, menuHeight = 600f,
            viewportWidth = 1080f, viewportHeight = 2400f,
            margin = 48f,
        )
        assertEquals(500f, clamped.x, 0.001f)
        assertEquals(1752f, clamped.y, 0.001f)
    }

    @Test
    fun unmeasuredMenuClampsOnlyToTheMargin() {
        // menu size 0 (first frame): never pushed further than the margin — Material3 re-clamps
        // with the real size, so over-clamping with a stale 0 must not happen.
        val clamped = clampMenuTopLeft(
            desired = MenuPoint(5f, 5f),
            menuWidth = 0f, menuHeight = 0f,
            viewportWidth = 1080f, viewportHeight = 2400f,
            margin = 48f,
        )
        assertEquals(48f, clamped.x, 0.001f)
        assertEquals(48f, clamped.y, 0.001f)
    }

    @Test
    fun menuLargerThanTheViewportPinsToTheMarginNotOffscreen() {
        val clamped = clampMenuTopLeft(
            desired = MenuPoint(10f, 10f),
            menuWidth = 2000f, menuHeight = 3000f,
            viewportWidth = 1080f, viewportHeight = 2400f,
            margin = 48f,
        )
        assertEquals(48f, clamped.x, 0.001f)
        assertEquals(48f, clamped.y, 0.001f)
    }
}
