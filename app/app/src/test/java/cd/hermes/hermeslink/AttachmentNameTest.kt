package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Attachment names come from the sending side, so they are untrusted input for
 * `File(cacheDir/"attachments", name)` — a `../` in a filename would otherwise write outside the
 * cache directory we expose through the FileProvider.
 */
class AttachmentNameTest {

    @Test
    fun keepsAnOrdinaryName() {
        assertEquals("audit-report.pdf", sanitizeAttachmentName("audit-report.pdf"))
        assertEquals("验收报告 2026.md", sanitizeAttachmentName("验收报告 2026.md"))
    }

    @Test
    fun dropsDirectories() {
        assertEquals("passwd", sanitizeAttachmentName("../../etc/passwd"))
        assertEquals("x.pdf", sanitizeAttachmentName("C:\\Users\\gavin\\x.pdf"))
        assertEquals("attachment", sanitizeAttachmentName("..."))
    }

    @Test
    fun removesIllegalCharacters() {
        val name = sanitizeAttachmentName("a:b*c?.pdf")
        assertFalse(name.contains(":"))
        assertFalse(name.contains("*"))
        assertTrue(name.endsWith(".pdf"))
    }

    @Test
    fun truncatesBeforeTheExtension() {
        val long = "x".repeat(200) + ".pdf"
        val name = sanitizeAttachmentName(long)
        assertTrue(name.length <= 96)
        assertTrue(name.endsWith(".pdf"))
    }
}
