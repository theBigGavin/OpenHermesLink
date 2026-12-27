package cd.hermes.hermeslink

import cd.hermes.hermeslink.ui.ChatGrouping
import cd.hermes.hermeslink.ui.ChatRowInput
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId
import java.util.Locale

/**
 * v0.4 UI-1.1 / UI-1.2 的门禁单元测试：日期头与"组末时间戳"的规则。
 *
 * 规则拍板于 2026-10-27（原型方案 A）：跨天画日期头，时间戳只在组末。这里断言的是**规则**，
 * 不是像素；像素由 device_chat_dates 在真机上读 a11y 树。
 */
class ChatGroupingTest {

    private val zone: ZoneId = ZoneId.of("Asia/Shanghai")
    private val today: LocalDate = LocalDate.of(2026, 10, 27)
    private val locale: Locale = Locale.SIMPLIFIED_CHINESE

    private fun at(date: LocalDate, hour: Int, minute: Int): Long =
        date.atTime(hour, minute).atZone(zone).toInstant().toEpochMilli()

    private fun decorate(rows: List<ChatRowInput>) = ChatGrouping.decorate(
        rows = rows,
        zone = zone,
        locale = locale,
        today = today,
        todayLabel = "今天",
        yesterdayLabel = "昨天",
    )

    @Test
    fun `first row of the day carries a day header`() {
        val d = decorate(listOf(ChatRowInput(at(today, 9, 0), "node")))
        assertEquals("今天", d[0].dayLabel)
    }

    @Test
    fun `same day same sender shows the timestamp once, at the end of the run`() {
        val rows = listOf(
            ChatRowInput(at(today, 9, 0), "node"),
            ChatRowInput(at(today, 9, 1), "node"),
            ChatRowInput(at(today, 9, 2), "node"),
        )
        val d = decorate(rows)
        assertEquals(listOf(false, false, true), d.map { it.showStamp })
        assertEquals("今天", d[0].dayLabel)
        assertNull(d[1].dayLabel)
        assertNull(d[2].dayLabel)
    }

    @Test
    fun `a change of sender closes the group`() {
        val rows = listOf(
            ChatRowInput(at(today, 9, 0), "node"),
            ChatRowInput(at(today, 9, 1), "app"),
            ChatRowInput(at(today, 9, 2), "app"),
        )
        val d = decorate(rows)
        assertEquals(listOf(true, false, true), d.map { it.showStamp })
    }

    @Test
    fun `crossing midnight draws a new day header and closes the group`() {
        val yesterday = today.minusDays(1)
        val rows = listOf(
            ChatRowInput(at(yesterday, 23, 58), "node"),
            ChatRowInput(at(today, 0, 1), "node"),
        )
        val d = decorate(rows)
        assertEquals("昨天", d[0].dayLabel)
        assertEquals("今天", d[1].dayLabel)
        assertTrue(d[0].showStamp)
        assertTrue(d[1].showStamp)
    }

    @Test
    fun `older days read as weekday plus localized date`() {
        val older = LocalDate.of(2026, 10, 22)
        val label = decorate(listOf(ChatRowInput(at(older, 12, 0), "node")))[0].dayLabel
        assertEquals("星期四 · 10月22日", label)
    }

    @Test
    fun `a date in another year carries the year`() {
        val older = LocalDate.of(2025, 12, 30)
        val label = decorate(listOf(ChatRowInput(at(older, 12, 0), "node")))[0].dayLabel
        assertEquals("星期二 · 2025年12月30日", label)
    }

    @Test
    fun `empty timeline decorates to empty`() {
        assertTrue(decorate(emptyList()).isEmpty())
    }

    @Test
    fun `the last row always keeps its timestamp`() {
        // A sender change also closes a group, so the middle row keeps its stamp; only the first
        // (still mid-run) hides it. The earlier version of this test asserted the opposite and was
        // wrong about the rule, not about the code.
        val d = decorate(
            listOf(
                ChatRowInput(at(today, 9, 0), "node"),
                ChatRowInput(at(today, 9, 1), "node"),
                ChatRowInput(at(today, 9, 2), "app"),
            )
        )
        assertEquals(listOf(false, true, true), d.map { it.showStamp })
        assertTrue(d.last().showStamp)
    }

    @Test
    fun `clock only is used under a day divider`() {
        // 23:09 on a previous day must read "23:09", not "昨天 23:09" under a divider saying 昨天.
        assertEquals("23:09", cd.hermes.hermeslink.messageClock("2026-10-26T15:09:00+00:00"))
        assertNull(cd.hermes.hermeslink.messageClock(null))
    }
}
