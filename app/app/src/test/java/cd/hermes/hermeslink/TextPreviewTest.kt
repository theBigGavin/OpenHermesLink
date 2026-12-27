package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Text attachment preview: which viewer a file gets, how it is split, how it is tokenised.
 *
 * These are the parts that decide "does the user see readable text" — the Compose layer is just
 * painting. The classification table is the bit that used to be missing entirely: a `.md`
 * attachment reported as `application/octet-stream` went to "no app can open this kind of file".
 */
class TextPreviewTest {

    @Test
    fun `known text extensions map to a viewer`() {
        assertEquals(TextKind.MARKDOWN, textKindOf("HANDOFF.md", "application/octet-stream"))
        assertEquals(TextKind.MARKDOWN, textKindOf("notes.markdown", null))
        assertEquals(TextKind.CSV, textKindOf("nodes.csv", null))
        assertEquals(TextKind.CSV, textKindOf("nodes.tsv", "text/plain"))
        assertEquals(TextKind.CODE, textKindOf("protocol.json", null))
        assertEquals(TextKind.CODE, textKindOf("config.yaml", "application/octet-stream"))
        assertEquals(TextKind.CODE, textKindOf("app.ini", null))
        assertEquals(TextKind.CODE, textKindOf("Link.kt", null))
        assertEquals(TextKind.CODE, textKindOf("Dockerfile", null))
        assertEquals(TextKind.PLAIN, textKindOf("run.log", null))
        assertEquals(TextKind.PLAIN, textKindOf("README", null))
    }

    @Test
    fun `binary and unknown files stay out of the in-app viewer`() {
        assertNull(textKindOf("photo.png", "image/png"))
        assertNull(textKindOf("manual.pdf", "application/pdf"))
        assertNull(textKindOf("release.apk", "application/vnd.android.package-archive"))
        assertNull(textKindOf("blob", "application/octet-stream"))
        // No name, but the transport said text/plain: still readable.
        assertEquals(TextKind.PLAIN, textKindOf(null, "text/plain"))
        // Markdown wins over text/plain from the transport, by name.
        assertEquals(TextKind.MARKDOWN, textKindOf("notes.md", "text/plain"))
    }

    @Test
    fun `language comes from the file name`() {
        assertEquals("clike", codeLanguageOf("Link.kt"))
        assertEquals("python", codeLanguageOf("probe.py"))
        assertEquals("yaml", codeLanguageOf("config.yml"))
        assertEquals("json", codeLanguageOf("protocol.json"))
        assertEquals("ini", codeLanguageOf("app.properties"))
        assertEquals("markdown", codeLanguageOf("notes.md"))
        assertNull(codeLanguageOf("run.log"))
    }

    @Test
    fun `json keys and string values are distinguished`() {
        val line = """  "node": "node-3","""
        val tokens = tokenizeLine(line, "json")
        assertEquals(TokenType.PROPERTY, tokens.first().type)
        assertEquals("\"node\"", line.substring(tokens.first().start, tokens.first().end))
        assertTrue(tokens.any { it.type == TokenType.STRING && line.substring(it.start, it.end) == "\"node-3\"" })
    }

    @Test
    fun `comments win over everything to their right`() {
        val py = "def claim():  # 认领一次"
        val tokens = tokenizeLine(py, "python")
        assertEquals(TokenType.KEYWORD, tokens.first().type)
        assertEquals("def", py.substring(tokens.first().start, tokens.first().end))
        val comment = tokens.first { it.type == TokenType.COMMENT }
        assertEquals("注释吃掉整行剩余", py.length.toLong(), comment.end.toLong())
        assertTrue(py.substring(comment.start, comment.end).contains("认领"))

        val sh = "# 整行注释"
        assertEquals(1, tokenizeLine(sh, "shell").size)
        assertEquals(TokenType.COMMENT, tokenizeLine(sh, "shell").first().type)
    }

    @Test
    fun `numbers and ini keys are highlighted`() {
        val ini = "count = 12"
        val tokens = tokenizeLine(ini, "ini")
        assertEquals(TokenType.PROPERTY, tokens.first().type)
        assertTrue(tokens.any { it.type == TokenType.NUMBER && ini.substring(it.start, it.end) == "12" })
    }

    @Test
    fun `strings survive escaped quotes`() {
        val js = "const s = \"a\\\"b\";"
        val tokens = tokenizeLine(js, "js")
        assertTrue(tokens.any { it.type == TokenType.STRING && it.end == js.indexOf(';') })
    }

    @Test
    fun `windows line endings do not create a trailing blank line`() {
        assertEquals(listOf("a", "b", "c"), splitLines("a\r\nb\r\nc"))
        assertEquals(3, splitLines("a\nb\nc").size)
    }

    @Test
    fun `csv keeps quoted commas and doubled quotes`() {
        val text = "node,note\nnode-3,\"a,b\"\nm1,\"say \"\"hi\"\"\"\n"
        val rows = parseCsv(text)
        assertEquals(3, rows.size)
        assertEquals(listOf("node", "note"), rows[0])
        assertEquals(listOf("node-3", "a,b"), rows[1])
        assertEquals(listOf("m1", "say \"hi\""), rows[2])
    }

    @Test
    fun `tsv splits on tabs`() {
        val rows = parseCsv("a\tb\n1\t2\n", '\t')
        assertEquals(listOf("a", "b"), rows[0])
        assertEquals(listOf("1", "2"), rows[1])
    }

    @Test
    fun `binary bytes are refused and utf8 text decodes`() {
        assertNull(decodeTextAttachment(byteArrayOf(0x50, 0x4B, 0x00, 0x04)))
        assertEquals("交接完成", decodeTextAttachment("交接完成".toByteArray()))
        // Size cap: only the first bytes are decoded, and the caller learns it was truncated.
        val big = "a".repeat(64).toByteArray()
        assertEquals(16, decodeTextAttachment(big, maxBytes = 16)?.length)
    }
}
