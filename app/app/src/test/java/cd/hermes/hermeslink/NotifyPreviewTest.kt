package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Notification body shaping (report P0-1).
 *
 * A collapsed notification is one line: a newline in the preview renders as a stray blank row,
 * and an agent answer can be 4 KB of Markdown. This is the only part of the notification stack
 * that can be tested without a device, so it is kept pure on purpose.
 */
class NotifyPreviewTest {

    @Test
    fun collapsesNewlinesAndRepeatedSpaces() {
        assertEquals("first second third", Notify.previewOf("first\n\nsecond   third"))
    }

    @Test
    fun keepsShortMessagesIntact() {
        assertEquals("短回复", Notify.previewOf("短回复"))
    }

    @Test
    fun truncatesWithAnEllipsis() {
        val out = Notify.previewOf("a".repeat(300), limit = 20)
        assertEquals(20, out.length)
        assertEquals("…", out.takeLast(1))
    }

    @Test
    fun blankInputStaysBlank() {
        assertEquals("", Notify.previewOf("   \n "))
    }
}
