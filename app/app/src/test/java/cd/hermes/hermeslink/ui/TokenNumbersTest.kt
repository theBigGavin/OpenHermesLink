package cd.hermes.hermeslink.ui

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The design system lives in `hermeslink-v0.2-UI设计系统-20261022.md` §1. These assertions hold the code
 * to it: if a token changes here it must change in the spec first, and a reviewer sees the diff either way.
 */
class TokenNumbersTest {

    @Test
    fun `brand colours match the spec`() {
        assertEquals(0xFF3E6B35L, Tokens.PRIMARY_LIGHT)   // 苔绿
        assertEquals(0xFFA6D38FL, Tokens.PRIMARY_DARK)
        assertEquals(0xFFB35C00L, Tokens.ATTENTION_LIGHT) // 待决：橙，不是红
        assertEquals(0xFFB3261EL, Tokens.DANGER_LIGHT)
        assertEquals(0xFF2E6B5EL, Tokens.LIVE_LIGHT)
    }

    @Test
    fun `surfaces match the spec`() {
        assertEquals(0xFFFFFFFFL, Tokens.SURFACE_LIGHT)
        assertEquals(0xFF111311L, Tokens.SURFACE_DARK)
        assertEquals(0xFFF4F6F3L, Tokens.SURFACE_CONTAINER_LIGHT)
        assertEquals(0xFF1B1E1BL, Tokens.SURFACE_CONTAINER_DARK)
        assertEquals(0xFFDDE3DBL, Tokens.OUTLINE_VARIANT_LIGHT)
    }

    @Test
    fun `the type scale matches the spec`() {
        assertEquals(28f, Tokens.DISPLAY_SP)
        assertEquals(34f, Tokens.DISPLAY_LINE)
        assertEquals(15f, Tokens.BODY_SP)
        assertEquals(22f, Tokens.BODY_LINE)
        assertEquals(13f, Tokens.BODY_SM_SP)
        assertEquals(18f, Tokens.BODY_SM_LINE)
        assertEquals(12f, Tokens.LABEL_SP)
        // Chinese line height is 1.45x in the spec; body 15 * 1.45 = 21.75, rounded to 22 in the scale.
        assertEquals(Tokens.BODY_SP * Tokens.CJK_LINE_FACTOR, Tokens.BODY_LINE, 0.5f)
    }

    @Test
    fun `geometry is on a 4dp scale`() {
        assertEquals(4, Tokens.SPACE_2XS)
        assertEquals(8, Tokens.SPACE_XS)
        assertEquals(12, Tokens.SPACE_SM)
        assertEquals(16, Tokens.SPACE_MD)
        assertEquals(24, Tokens.SPACE_LG)
        assertEquals(32, Tokens.SPACE_XL)
        listOf(Tokens.SPACE_2XS, Tokens.SPACE_XS, Tokens.SPACE_SM, Tokens.SPACE_MD, Tokens.SPACE_LG, Tokens.SPACE_XL)
            .forEach { assertEquals("$it must be a multiple of 4", 0, it % 4) }
    }

    @Test
    fun `list rows are 4dp-aligned and settings rows are the compact one`() {
        assertEquals(64, Tokens.ROW_MIN)
        assertEquals(48, Tokens.ROW_COMPACT)
        assert(Tokens.ROW_COMPACT < Tokens.ROW_MIN) { "设置行必须比列表行更紧" }
        assertEquals(0, Tokens.ROW_COMPACT % 4)
    }

    @Test
    fun `radii match the spec`() {
        assertEquals(4, Tokens.RADIUS_CONTROL)
        assertEquals(8, Tokens.RADIUS_FIELD)
        assertEquals(12, Tokens.RADIUS_CARD)
        assertEquals(16, Tokens.RADIUS_SHEET)
    }
}
