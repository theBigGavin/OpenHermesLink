package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Rendering classifies an attachment by what it IS, not by the URL it happens to have
 * (report §9-3). Before the gateway sent `mime`, every attachment was drawn as a picture, so a
 * PDF arrived as a broken image tile.
 */
class AttachmentKindTest {

    private fun att(uri: String, mime: String? = null, name: String? = null) =
        AttachmentRef(uri = uri, sha256 = "", mime = mime, name = name)

    @Test
    fun imageMimeWins() {
        assertTrue(isImageAttachment(att("https://x/m/abc", mime = "image/png")))
        assertTrue(isImageAttachment(att("https://x/m/abc", mime = "image/jpeg")))
    }

    @Test
    fun nonImageMimeIsAFile() {
        assertFalse(isImageAttachment(att("https://x/m/abc", mime = "application/pdf")))
        assertFalse(isImageAttachment(att("https://x/m/abc.png", mime = "application/pdf")))
        assertFalse(isImageAttachment(att("https://x/m/abc", mime = "text/markdown")))
    }

    @Test
    fun blankMimeFallsBackToTheSuffix() {
        assertTrue(isImageAttachment(att("https://x/m/abc.png")))
        assertTrue(isImageAttachment(att("https://x/m/abc.JPEG")))
        assertTrue(isImageAttachment(att("https://x/m/abc.webp?token=1")))
        assertFalse(isImageAttachment(att("https://x/m/abc.pdf")))
        assertFalse(isImageAttachment(att("https://x/m/abc")))
    }
}
