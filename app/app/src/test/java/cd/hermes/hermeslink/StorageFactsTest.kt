package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Sizes in the debug panel are for a human comparing directories ("存储位置等不需要吗"), so they are
 * formatted, not raw byte counts.
 */
class StorageFactsTest {

    @Test
    fun `bytes are shown in the unit a person would use`() {
        assertEquals("512 B", humanBytes(512))
        assertEquals("1 KB", humanBytes(1024))
        assertEquals("1.5 MB", humanBytes((1.5 * 1024 * 1024).toLong()))
        assertEquals("2.00 GB", humanBytes(2L * 1024 * 1024 * 1024))
    }

    @Test
    fun `a directory that does not exist is zero, not an error`() {
        assertEquals(0L, dirBytes(java.io.File("/definitely/not/here")))
    }

    @Test
    fun `a directory of small files adds up`() {
        val dir = java.nio.file.Files.createTempDirectory("dbg").toFile()
        try {
            java.io.File(dir, "a.bin").writeBytes(ByteArray(1000))
            java.io.File(dir, "b.bin").writeBytes(ByteArray(24))
            assertEquals(1024L, dirBytes(dir))
            assertTrue(humanBytes(dirBytes(dir)) == "1 KB")
        } finally {
            dir.deleteRecursively()
        }
    }
}
