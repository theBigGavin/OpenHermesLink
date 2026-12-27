package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The panel geometry is a product rule: a phone slides an 88% sheet over the chat, a pad keeps a
 * fixed 320dp column beside it, and a collapsed panel occupies nothing at all.
 */
class DecisionPanelMathTest {

    @Test
    fun `a 411dp phone opens an 88 percent panel`() {
        assertEquals(361, decisionPanelWidthDp(411, isExpanded = true))
    }

    @Test
    fun `a collapsed panel takes no width on any screen`() {
        listOf(320, 411, 600, 771, 1200).forEach { w ->
            assertEquals("width $w", 0, decisionPanelWidthDp(w, isExpanded = false))
        }
    }

    @Test
    fun `a 771dp pad opens a fixed 320dp column`() {
        assertEquals(320, decisionPanelWidthDp(771, isExpanded = true))
    }

    @Test
    fun `the panel docks only when the pane keeps room for the chat (A-385)`() {
        // 680 = 320 (panel) + 360 (minimum chat). Below that the panel must cover the chat instead.
        assertFalse(decisionPanelDocks(320))
        assertFalse(decisionPanelDocks(679))
        assertTrue(decisionPanelDocks(680))
        assertTrue(decisionPanelDocks(759))
    }

    // A-385: the pad design is "list + chat + panel side by side". The panel docks as a THIRD column
    // only when the pane is wide enough to keep the fixed 320dp panel AND a 360dp chat beside it
    // (320 + 360 = 680); a narrower pane falls back to covering the chat (the phone form), which is
    // the 700dp-window case (its pane is ~300dp).
    @Test
    fun `a wide pane docks the panel as a third column`() {
        listOf(680, 771, 1000, 1400).forEach { w ->
            assertEquals("pane $w", true, decisionPanelDocks(w))
        }
    }

    @Test
    fun `a narrow pane covers the chat instead of squeezing it`() {
        // 679 is one dp below the dock threshold; 300 is the 700dp two-pane window's pane.
        listOf(0, 300, 500, 679).forEach { w ->
            assertEquals("pane $w", false, decisionPanelDocks(w))
        }
    }

    @Test
    fun `docking always leaves the chat at least the minimum column`() {
        assertEquals(360, DECISION_PANEL_DOCK_MIN_CHAT_DP)
        // At the threshold, the panel (320) plus the minimum chat (360) exactly fills the pane.
        assertEquals(DECISION_PANEL_PAD_WIDTH_DP + DECISION_PANEL_DOCK_MIN_CHAT_DP, 680)
    }

    // A-419: the pad default is three columns. The panel docks on entry whenever a column fits
    // beside the chat (pane ≥ 680) on a pad (screen ≥ 600); otherwise it starts collapsed with the
    // handle as the cover-form entry. A remembered user fold always wins over the default.
    @Test
    fun `a wide pad docks the panel on entry (1280 screen, 840 pane)`() {
        // 1280 screen = 80 rail + 360 list + 840 pane.
        assertEquals("1280 screen / 840 pane", true, decisionPanelStartsDocked(840, 1280, userCollapsed = false))
    }

    @Test
    fun `a medium pad too narrow to dock starts collapsed (800 screen, 400 pane)`() {
        // 800 screen = 80 rail + 320 list + 400 pane; 400 < 680 so the panel must stay a cover.
        assertEquals("800 screen / 400 pane", false, decisionPanelStartsDocked(400, 800, userCollapsed = false))
    }

    @Test
    fun `a portrait phone never docks (1080x2340 at 440dpi ~= 392 screen)`() {
        // 1080px / (440/160) ≈ 392dp < 600: compact, one pane, the panel is the phone cover sheet.
        assertEquals("392 screen / 392 pane", false, decisionPanelStartsDocked(392, 392, userCollapsed = false))
    }

    @Test
    fun `the default docks exactly at the dock threshold`() {
        assertEquals("pane at threshold", true, decisionPanelStartsDocked(680, 771, userCollapsed = false))
        assertEquals("1dp below threshold", false, decisionPanelStartsDocked(679, 771, userCollapsed = false))
    }

    @Test
    fun `a remembered user fold beats the pad default`() {
        assertEquals("wide pad, folded", false, decisionPanelStartsDocked(840, 1280, userCollapsed = true))
    }

    @Test
    fun `a 404 load failure says the server is old, not a status code`() {
        assertEquals("这个服务端还没有决策接口（版本旧）", decisionLoadErrorText(404))
    }

    @Test
    fun `every other load failure offers a retry sentence`() {
        listOf(0, 401, 500, 503).forEach { code ->
            assertEquals("读取失败，点这里重试", decisionLoadErrorText(code))
        }
    }
}
