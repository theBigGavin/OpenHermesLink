package cd.hermes.hermeslink

import coil.size.Size
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * A-445: the full-screen viewer must ask Coil for the ORIGINAL pixels.
 *
 * The reported defect: the preview was a blurry, cached, screen-sized decode and only "Save image"
 * (which fetches the original bytes) looked sharp. The gate is arithmetic on the request the viewer
 * builds — revert [viewerImageSpec] to hand Coil a screen-sized box (the old default) and the first
 * assertion goes red, without a device.
 */
class ViewerImageRequestTest {

    /** The defect itself: we must request the original size, not a bounded/downsampled one. */
    @Test
    fun `the viewer requests the original pixels`() {
        val spec = viewerImageSpec("https://gw.test/m/abc", localFile = null, original = true, fallbackDimension = 2160)
        assertEquals(Size.ORIGINAL, spec.size)
        assertEquals("https://gw.test/m/abc", spec.model)
    }

    /** Already-downloaded original: draw the local file, still at original size (no re-fetch). */
    @Test
    fun `a downloaded picture is drawn from the local original file`() {
        val file = File("/data/cache/image_cache/abc.img")
        val spec = viewerImageSpec("https://gw.test/m/abc", localFile = file, original = true, fallbackDimension = 2160)
        assertSame(file, spec.model)
        assertEquals(Size.ORIGINAL, spec.size)
        assertFalse(spec.model is String)
    }

    /**
     * Reverse fixture: the pre-fix code gave Coil no size, which resolves to the composable's
     * screen-sized bounds — exactly the downscale that made the preview blurry. That value must
     * never equal [Size.ORIGINAL], and the viewer must never ask for it.
     */
    @Test
    fun `the old screen-sized default decode is not what the viewer asks for`() {
        val screenSized = Size(1080, 2400) // Coil's default from the composable bounds (the bug)
        assertFalse(screenSized == Size.ORIGINAL)
        val spec = viewerImageSpec("https://gw.test/m/abc", localFile = null, original = true, fallbackDimension = 2160)
        assertFalse(spec.size == screenSized)
    }

    /** The out-of-memory safety valve: a huge picture is re-decoded into a bounded box. */
    @Test
    fun `an over-large picture falls back to a bounded decode to avoid OOM`() {
        val spec = viewerImageSpec("https://gw.test/m/huge", localFile = null, original = false, fallbackDimension = 4096)
        assertFalse(spec.size == Size.ORIGINAL)
        assertEquals(Size(4096, 4096), spec.size)
    }

    /** The fallback box is derived from the heap and stays inside sane bounds. */
    @Test
    fun `the fallback box tracks the allowed heap`() {
        assertTrue(fallbackDecodeDimension(512L * 1024 * 1024) in 1080..4096)
        // A tiny/unknown heap must not collapse the box to nothing.
        assertTrue(fallbackDecodeDimension(0L) >= 1080)
        // A bottomless heap must still cap the bitmap (no multi-hundred-MB decode).
        assertTrue(fallbackDecodeDimension(Long.MAX_VALUE) <= 4096)
    }

    /** OOM is recognised even when the decoder wraps it. */
    @Test
    fun `out-of-memory is recognised through the cause chain`() {
        assertTrue(causedByOutOfMemory(OutOfMemoryError("boom")))
        assertTrue(causedByOutOfMemory(RuntimeException("decode failed", OutOfMemoryError())))
        assertFalse(causedByOutOfMemory(RuntimeException("i/o")))
        assertFalse(causedByOutOfMemory(null))
    }
}
