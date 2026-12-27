package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Previews (chat list row, reply-quote header) are one line of plain text. They used to print the
 * markdown source verbatim — `**加粗**`, `` `code` ``, `| a | b |` — because they only had the raw
 * message text.
 */
class MarkdownPreviewTest {

    @Test
    fun inlineStylesAreFlattened() {
        assertEquals("重点 内容 代码", markdownPreview("**重点** *内容* `代码`"))
    }

    @Test
    fun linksKeepTheirLabel() {
        assertEquals("看这里", markdownPreview("[看这里](https://example.com/x)"))
    }

    @Test
    fun headingsAndQuotesLoseTheirMarkers() {
        assertEquals("标题 正文", markdownPreview("# 标题\n\n> 正文"))
    }

    @Test
    fun listsAndTablesBecomeOneLine() {
        val bullets = markdownPreview("- 一\n- 二\n- 三")
        assertFalse(bullets.contains("-"))
        assertTrue(bullets.startsWith("一"))

        val table = markdownPreview("| a | b |\n|---|---|\n| 1 | 2 |")
        assertFalse(table.contains("|"))
        assertTrue(table.contains("a"))
    }

    @Test
    fun itCollapsesWhitespaceAndTruncates() {
        val long = markdownPreview("a\n\n\nb   c" + "x".repeat(200), limit = 20)
        assertTrue(long.length <= 20)
        assertTrue(long.endsWith("…"))
        assertEquals("a b c", markdownPreview("a\n\n\nb   c"))
    }

    @Test
    fun blankStaysBlank() {
        assertEquals("", markdownPreview(null))
        assertEquals("", markdownPreview("   "))
    }
}
