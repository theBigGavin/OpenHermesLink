package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

class PreviewTest {

    @Test
    fun newlinesCollapseToSingleSpaces() {
        // This is the case that made a contact row flip between two lines and one line: the same
        // message reached the list once with its newline intact and once without.
        assertEquals("contract-probe app-e2e-222531", previewOf("contract-probe\napp-e2e-222531"))
        assertEquals("a b c", previewOf("a\n\n\nb\r\nc"))
    }

    @Test
    fun ideographicSpaceAndTabsCollapse() {
        assertEquals("中文 空格", previewOf("中文\u3000\t空格"))
    }

    @Test
    fun leadingAndTrailingWhitespaceIsDropped() {
        assertEquals("hello", previewOf("  \n hello \t "))
    }

    @Test
    fun emptyAndNullBecomeEmptyString() {
        assertEquals("", previewOf(null))
        assertEquals("", previewOf(""))
        assertEquals("", previewOf("   \n\t "))
    }

    @Test
    fun limitIsAppliedAfterCollapsing() {
        // Collapsing happens first, so the limit counts the spaces too.
        assertEquals("a a a", previewOf("a\n\na\na\na\na", limit = 5))
        assertEquals(120, previewOf("x".repeat(500)).length)
    }

    @Test
    fun longMultiLineAgentAnswerStaysOneParagraph() {
        val text = "⏳ Working — 3 min\n\niteration 1/150\n⚠️ provider unavailable"
        val preview = previewOf(text)
        assertEquals(false, preview.contains('\n'))
        assertEquals("⏳ Working — 3 min iteration 1/150 ⚠️ provider unavailable", preview)
    }
}
