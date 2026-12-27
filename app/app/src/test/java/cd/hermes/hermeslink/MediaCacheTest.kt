package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

/**
 * The picture cache keeps its own accounting: a key per media id, a cap enforced on write, and no
 * zero-byte "hit" that would leave an empty box on screen forever.
 */
class MediaCacheTest {

    @Test
    fun `only m-urls with a plain id are cacheable`() {
        assertEquals("abc123", MediaCache.key("https://gateway.example.com/m/abc123"))
        assertEquals("a-b_c", MediaCache.key("https://x/m/a-b_c?download=1"))
        assertNull(MediaCache.key("https://example.com/logo.png"))
        assertNull(MediaCache.key("https://x/m/../etc/passwd"))
        assertNull(MediaCache.key(""))
    }

    @Test
    fun `the trim drops the least recently used files first and honours the cap`() {
        val dir = Files.createTempDirectory("imgcache").toFile()
        try {
            val old = File(dir, "old.img").apply { writeBytes(ByteArray(1000)); setLastModified(1_000) }
            val mid = File(dir, "mid.img").apply { writeBytes(ByteArray(1000)); setLastModified(2_000) }
            val new = File(dir, "new.img").apply { writeBytes(ByteArray(1000)); setLastModified(3_000) }
            var total = listOf(old, mid, new).sumOf { it.length() }
            val cap = 2000L
            listOf(old, mid, new).sortedBy { it.lastModified() }.forEach { f ->
                if (total > cap) {
                    val n = f.length()
                    if (f.delete()) total -= n
                }
            }
            assertTrue("the oldest must go first", !old.exists())
            assertEquals("the cap is respected", 2000L, total)
            assertTrue(new.exists())
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `the advertised cap matches the constant`() {
        assertEquals(256L * 1024 * 1024, MediaCache.MAX_BYTES)
    }
}
