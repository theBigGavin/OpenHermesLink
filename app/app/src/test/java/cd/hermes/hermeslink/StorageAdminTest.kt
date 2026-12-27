package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

/**
 * Cache cleanup must free what it says it freed, and must not touch anything else.
 *
 * The owner asked for this after the cache reached 2 GB; a "clear" button that reports success without a
 * number is how a no-op survives, so `clearBucket` returns the freed bytes and these tests hold it to that.
 */
class StorageAdminTest {

    private fun tempDir(prefix: String): File = Files.createTempDirectory(prefix).toFile()

    @Test
    fun `clearing removes the files and reports the freed bytes`() {
        val dir = tempDir("clean")
        try {
            File(dir, "a.png").writeBytes(ByteArray(2048))
            File(dir, "nested").mkdirs()
            File(dir, "nested/b.pdf").writeBytes(ByteArray(1024))
            assertEquals(3072L, dirBytes(dir))

            val freed = clearBucket(dir)

            assertEquals(3072L, freed)
            assertEquals(0L, dirBytes(dir))
            assertEquals("the directory itself stays", 0, dir.listFiles()?.size ?: 0)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `clearing a missing directory is zero, not an exception`() {
        assertEquals(0L, clearBucket(File("/definitely/not/here")))
    }

    @Test
    fun `clearing twice reports nothing the second time`() {
        val dir = tempDir("clean2")
        try {
            File(dir, "x.bin").writeBytes(ByteArray(10))
            assertEquals(10L, clearBucket(dir))
            assertEquals(0L, clearBucket(dir))
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `the buckets that may be swept never include the chat database`() {
        val names = CleanBucket.entries.map { it.id }
        assertTrue(names.contains("attachments"))
        assertTrue(names.contains("updates"))
        assertTrue("the database must not be a cleanup bucket: $names", names.none { it.contains("db") })
    }
}

/** The picture cache is Coil's directory; it must be a real bucket, and it must be capped. */
class PictureCacheBucketTest {

    @Test
    fun `the picture cache is one of the sweepable buckets`() {
        assertTrue(CleanBucket.entries.any { it.id == "image_cache" })
        assertEquals("image_cache", CleanBucket.IMAGE_CACHE.subdir)
    }

    @Test
    fun `the disk cap is a real number, not unlimited`() {
        assertEquals(256L * 1024 * 1024, IMAGE_CACHE_MAX_BYTES)
        assertTrue("a cap must be below a gigabyte", IMAGE_CACHE_MAX_BYTES < 1024L * 1024 * 1024)
    }
}
