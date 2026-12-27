package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The debug snapshot a user pastes into a report.
 *
 * Everything in it exists because a report without it cost a round trip: which build, which chat,
 * which cursor, which window geometry, and the sort keys of the last rows on screen.
 */
class DebugSnapshotTest {

    private fun snap(tail: String = "s10/a@1000; s11/n@999") = debugSnapshot(
        versionName = "0.1.131",
        versionCode = 134,
        linkState = "LINKED",
        node = "node-1",
        clockOffsetMs = -42,
        chatProfile = "default",
        rows = 205,
        outbox = 1,
        lastSeq = 9429,
        geometry = "window=[0,0][1116,2484] multiWindow=false statusTop=126",
        tail = tail,
    )

    @Test
    fun `the snapshot names the build and the chat`() {
        val text = snap()
        assertTrue(text.contains("HL 0.1.131 (134)"))
        assertTrue(text.contains("chat=default rows=205 outbox=1 lastSeq=9429"))
        assertTrue(text.contains("node=node-1"))
    }

    @Test
    fun `the clock offset and the geometry travel with it`() {
        val text = snap()
        assertTrue(text.contains("clockOffset=-42ms"))
        assertTrue(text.contains("statusTop=126"))
    }

    @Test
    fun `the sort keys of the last rows are included`() {
        assertTrue(snap().contains("tail=s10/a@1000; s11/n@999"))
    }

    @Test
    fun `an unknown cursor is not printed as zero`() {
        val text = debugSnapshot(
            versionName = "0.1.131", versionCode = 134, linkState = "CONNECTING", node = "",
            clockOffsetMs = 0, chatProfile = "", rows = 0, outbox = 0, lastSeq = null,
            geometry = "window=(no activity)", tail = "",
        )
        assertTrue(text.contains("lastSeq=null"))
        assertFalse("an empty tail must not print a dangling key", text.contains("tail="))
    }
}

/**
 * The human-facing bits of the panel: a person has to be able to check "how old is the newest
 * message" and "is this window split" without decoding key=value. The helpers return FACTS (unit +
 * number) so the panel can say them in the user's language — an English UI showed a Chinese
 * "尺寸 … · 多窗口 否" line before.
 */
class DebugPanelLabelsTest {

    private val now = 1_700_000_000_000L

    @Test
    fun `a fresh message is not a number of minutes`() {
        assertEquals(AgeFacts("now", 0), ageFacts(now, now - 20_000))
        assertEquals(AgeFacts("minutes", 3), ageFacts(now, now - 3 * 60_000))
        assertEquals(AgeFacts("hours", 2), ageFacts(now, now - 2 * 3600_000))
    }

    @Test
    fun `an unknown time has no age at all`() {
        assertEquals(null, ageFacts(now, null))
        assertEquals(null, ageFacts(now, 0))
    }

    @Test
    fun `the geometry summary reduces to size, status bar, density and split state`() {
        val raw = "window=[0,0][1116,1457] decorY=0 visTop=126 multiWindow=true density=2.7625 " +
            "statusTop=126 statusVisible=true cutoutTop=0 navBottom=0 bar: rootY=0"
        val facts = geoFacts(raw)
        assertEquals("1116×1457", facts.size)
        assertEquals("126", facts.statusPx)
        assertEquals("2.7625", facts.density)
        assertTrue("split screen must be reported as such", facts.split)
    }

    @Test
    fun `a full-screen window is not reported as split`() {
        val raw = "window=[0,0][1116,2484] multiWindow=false density=2.76 statusTop=126"
        assertEquals(false, geoFacts(raw).split)
        assertEquals("1116×2484", geoFacts(raw).size)
    }
}
