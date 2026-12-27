package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MarkdownTest {

    @Test
    fun headingsAndParagraphs() {
        val blocks = parseMarkdown("# 月度报告\n\n正文第一行\n第二行")
        assertEquals(MdBlock.Heading(1, "月度报告"), blocks[0])
        // Consecutive lines are one paragraph, otherwise every wrap becomes a separate block.
        assertEquals(MdBlock.Paragraph("正文第一行 第二行"), blocks[1])
    }

    @Test
    fun bulletAndNumberedLists() {
        val bullets = parseMarkdown("- 接入企业 142\n- 采集点 18,407")
        assertEquals(
            MdBlock.Bullet(listOf("接入企业 142", "采集点 18,407")),
            bullets.single(),
        )
        val numbered = parseMarkdown("1. 第一项\n2. 第二项")
        assertEquals(MdBlock.Numbered(listOf("第一项", "第二项")), numbered.single())
    }

    @Test
    fun fencedCodeKeepsItsContentVerbatim() {
        val src = "```bash\nls -la\n**not bold**\n```"
        val block = parseMarkdown(src).single()
        assertTrue(block is MdBlock.Code)
        block as MdBlock.Code
        assertEquals("bash", block.lang)
        assertEquals("ls -la\n**not bold**", block.code)
    }

    @Test
    fun markdownFenceIsParsedAsMarkdownInsideTheRenderer() {
        // The renderer unwraps ```markdown fences; the parser still returns them as Code blocks with
        // the language recorded, which is what lets the UI decide to render instead of print.
        val src = "```markdown\n## 标题\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n```"
        val block = parseMarkdown(src).single() as MdBlock.Code
        assertEquals("markdown", block.lang)
        assertTrue(block.code.contains("## 标题"))
    }

    @Test
    fun unterminatedFenceDoesNotLoseText() {
        val block = parseMarkdown("```\nline one\nline two").single()
        assertTrue(block is MdBlock.Code)
        assertEquals("line one\nline two", (block as MdBlock.Code).code)
    }

    @Test
    fun pipeTableWithDivider() {
        val src = """
            | 指标 | 值 |
            | --- | --- |
            | 企业 | 142 |
            | 吨数 | 91,253 |
        """.trimIndent()
        val table = parseMarkdown(src).single() as MdBlock.Table
        assertEquals(listOf("指标", "值"), table.header)
        assertEquals(listOf(listOf("企业", "142"), listOf("吨数", "91,253")), table.rows)
    }

    @Test
    fun pipeLinesWithoutDividerStayText() {
        // A sentence that merely contains pipes must not become a table.
        val blocks = parseMarkdown("用 a | b 表示两列")
        assertTrue(blocks.single() is MdBlock.Paragraph)
    }

    @Test
    fun quoteAndRule() {
        val blocks = parseMarkdown("> 引用一行\n> 引用二行\n\n---")
        assertEquals(MdBlock.Quote("引用一行\n引用二行"), blocks[0])
        assertEquals(MdBlock.Rule, blocks[1])
    }

    @Test
    fun unknownSyntaxFallsBackToText() {
        val blocks = parseMarkdown("!!! ??? 未识别")
        assertEquals(MdBlock.Paragraph("!!! ??? 未识别"), blocks.single())
    }

    @Test
    fun inlineBoldItalicCodeStrikeLink() {
        val spans = parseInline("普通 **粗体** *斜体* `代码` ~~删除~~ [链接](https://example.com)")
        assertEquals("普通 ", spans[0].text)
        assertTrue(spans.any { it.text == "粗体" && it.bold })
        assertTrue(spans.any { it.text == "斜体" && it.italic })
        assertTrue(spans.any { it.text == "代码" && it.code })
        assertTrue(spans.any { it.text == "删除" && it.strike })
        assertTrue(spans.any { it.text == "链接" && it.link == "https://example.com" })
    }

    @Test
    fun boldInsideCodeStaysLiteral() {
        val spans = parseInline("`**not bold**`")
        assertEquals(1, spans.size)
        assertEquals("**not bold**", spans[0].text)
        assertTrue(spans[0].code)
    }

    @Test
    fun unmatchedMarkersDoNotSwallowText() {
        val spans = parseInline("a ** b * c ` d")
        assertEquals("a ** b * c ` d", spans.joinToString("") { it.text })
    }

    @Test
    fun noTextIsLostAcrossMixedBlocks() {
        val src = """
            ## 标题
            - 一
            - 二

            | a | b |
            |---|---|
            | 1 | 2 |

            ```py
            print(1)
            ```
            尾巴
        """.trimIndent()
        val blocks = parseMarkdown(src)
        // 1 heading + 1 bullet list + 1 table + 1 code + 1 paragraph
        assertEquals(5, blocks.size)
        assertTrue(blocks[0] is MdBlock.Heading)
        assertTrue(blocks[1] is MdBlock.Bullet)
        assertTrue(blocks[2] is MdBlock.Table)
        assertTrue(blocks[3] is MdBlock.Code)
        assertEquals(MdBlock.Paragraph("尾巴"), blocks[4])
    }

    // ---- task lists and images (report P2 #15) -------------------------------------------

    @Test
    fun taskListBecomesCheckboxes() {
        val blocks = parseMarkdown("- [x] 读代码\n- [ ] 改代码\n- 普通条目")
        val task = blocks[0] as MdBlock.Task
        assertEquals(3, task.items.size)
        assertTrue(task.items[0].done)
        assertEquals("读代码", task.items[0].text)
        assertFalse(task.items[1].done)
        // A plain bullet inside a task list stays a task (unchecked) rather than being reordered
        // into a second block.
        assertFalse(task.items[2].done)
    }

    @Test
    fun plainBulletsAreNotTasks() {
        val blocks = parseMarkdown("- one\n- two")
        assertTrue(blocks[0] is MdBlock.Bullet)
    }

    @Test
    fun imageOnlyParagraphBecomesAnImage() {
        val blocks = parseMarkdown("![chart](https://gateway.example.com/m/abc)\n\nnext line")
        assertEquals(MdBlock.Image("chart", "https://gateway.example.com/m/abc"), blocks[0])
        assertTrue(blocks[1] is MdBlock.Paragraph)
    }

    @Test
    fun inlineImageKeepsItsAltTextAsText() {
        // Only a whole-paragraph image is rendered as a picture; mid-sentence images must not
        // vanish from the transcript.
        val blocks = parseMarkdown("see ![x](https://e/x.png) here")
        assertTrue(blocks[0] is MdBlock.Paragraph)
        assertTrue((blocks[0] as MdBlock.Paragraph).text.contains("see"))
    }

    @Test
    fun taskAndImageRoundTripThroughRawText() {
        val task = parseMarkdown("- [x] done\n- [ ] todo")[0]
        assertEquals("- [x] done\n- [ ] todo", task.rawText())
        val image = parseMarkdown("![a](https://e/i.png)")[0]
        assertEquals("![a](https://e/i.png)", image.rawText())
    }

    // ---- bare-URL autolink (report §13-②) --------------------------------------------

    @Test
    fun bareHttpsUrlIsALink() {
        val spans = parseInline("见 https://example.com/a_b?x=1")
        val link = spans.firstOrNull { it.link != null }
        assertTrue(link != null)
        assertEquals("https://example.com/a_b?x=1", link!!.link)
        assertEquals("https://example.com/a_b?x=1", link.text)
    }

    @Test
    fun bareWwwUrlGetsHttpsScheme() {
        val spans = parseInline("见 www.example.com 就行")
        val link = spans.firstOrNull { it.link != null }
        assertEquals("https://www.example.com", link!!.link)
        assertEquals("www.example.com", link.text)
    }

    @Test
    fun bareUrlTrailingPunctuationIsNotPartOfTheLink() {
        val spans = parseInline("见 https://example.com/path. 完")
        val link = spans.firstOrNull { it.link != null }
        assertEquals("https://example.com/path", link!!.link)
        // the full stop is kept as plain text after the link
        assertEquals(". 完", spans.last().text)
    }

    @Test
    fun bareUrlInsideCodeStaysLiteral() {
        val spans = parseInline("`https://example.com`")
        assertEquals(1, spans.size)
        assertTrue(spans[0].code)
        assertEquals(null, spans[0].link)
        assertEquals("https://example.com", spans[0].text)
    }

    @Test
    fun bareUrlFollowedByChinesePunctuation() {
        val spans = parseInline("见 https://example.com。完")
        val link = spans.firstOrNull { it.link != null }
        assertEquals("https://example.com", link!!.link)
    }

    @Test
    fun urlWithUnderscoresIsNotSplitByItalic() {
        // `_` inside a URL must not be consumed by the italic branch, which would leave a broken
        // link and a stray closing underscore.
        val spans = parseInline("https://example.com/a_b_c")
        val link = spans.single { it.link != null }
        assertEquals("https://example.com/a_b_c", link.link)
    }
}
