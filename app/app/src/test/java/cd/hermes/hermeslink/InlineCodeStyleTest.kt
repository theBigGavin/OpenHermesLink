package cd.hermes.hermeslink

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.font.FontFamily
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M-439 ②: inline code must not paint a background fill, otherwise Compose (which draws span
 * backgrounds with the text, on top of the selection highlight) hides the highlight on exactly the
 * code spans. The measurable口径 here is "no span style specifies a background, in any state" —
 * [inlineAnnotatedString] takes no selection flag, so there is no state in which a fill appears.
 *
 * This is the off-device half of the criterion; the on-device half (a screenshot of a selection over
 * a code span) needs the emulator and is reported separately.
 */
class InlineCodeStyleTest {

    private val body = Color(0xFF202020)
    private val code = Color(0xFF7D5260)
    private val link = Color(0xFF006A60)

    private fun styles(text: String): List<SpanStyle> =
        inlineAnnotatedString(text, body, code, link).spanStyles.map { it.item }

    @Test
    fun inlineCodeCarriesNoBackgroundFill() {
        val s = styles("前 `val x = 1` 后").single { it.fontFamily == FontFamily.Monospace }
        assertEquals("代码段不得有填充底色（会盖住选区高亮）", Color.Unspecified, s.background)
    }

    @Test
    fun noSpanInAMixedLineEverFillsABackground() {
        // The defect is "an opaque span background covers the selection highlight"; assert the whole
        // line is fill-free so a future chip re-introduction is caught wherever it lands.
        val all = styles("普通 **粗体** `code` ~~删除~~ [链接](https://e/x)")
        assertTrue("任何 span 都不得有填充底色，实得 ${all.map { it.background }}",
            all.all { it.background == Color.Unspecified })
    }

    @Test
    fun codeIsStillDistinguishedByFontAndForeground() {
        // Removing the fill must not remove the distinction: code stays monospaced and takes the
        // dedicated code colour, so it still reads as code in normal state.
        val s = styles("`code`").single()
        assertEquals(FontFamily.Monospace, s.fontFamily)
        assertEquals(code, s.color)
    }

    @Test
    fun codeAndPlainTextShareTheSameBackgroundSoSelectionLooksIdentical() {
        val mixed = styles("普通 `code`")
        assertEquals("普通段与代码段的底色必须一致（选区在两者上同等可见）",
            mixed.map { it.background }.distinct(), listOf(Color.Unspecified))
    }
}
