package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * `docs/CHAT-SCROLL.md` 第三节的每条不变量，一条测试。
 *
 * 这些是纯逻辑，不需要模拟器：曾经每一个"在设备上才看出来"的滚动 bug，都是因为规则只在真机
 * 手势下才被走一遍，而规则的组合空间比手势大得多。
 */
class ChatScrollModelTest {

    // I1 — FREE 下新行不移动视口（owner 2026-11-02：流式回答时自己从底跳到顶）
    @Test
    fun `rows arriving while reading history never scroll`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 20, anchorAtTail = false)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)

        val intent = m.onRowsArrived(newestSeq = 101, totalItems = 61)
        assertEquals(ScrollIntent.None, intent)
        // ... 再来十条也一样
        repeat(10) {
            assertEquals(ScrollIntent.None, m.onRowsArrived(newestSeq = 102, totalItems = 62))
        }
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    @Test
    fun `draft growth while reading history never scrolls`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 20, anchorAtTail = false)
        repeat(30) {
            assertEquals(ScrollIntent.None, m.onDraftGrowth(newestSeq = 101, totalItems = 62))
        }
    }

    // I1' — 空列表永远不产生"滚到第 0 行"
    @Test
    fun `an empty list never produces a scroll`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 0, anchorSeq = null, anchorAtTail = true)
        assertEquals(ScrollIntent.None, m.onRowsArrived(newestSeq = 0, totalItems = 0))
        assertEquals(ScrollIntent.None, m.onDraftGrowth(newestSeq = 0, totalItems = 0))
    }

    // I1'' — TAIL 下新行与草稿都跟着走
    @Test
    fun `following the tail keeps following on rows and drafts`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
        assertTrue(m.onRowsArrived(101, 62) is ScrollIntent.ToTail)
        assertTrue(m.onDraftGrowth(101, 62) is ScrollIntent.ToTail)
        assertEquals(101L, m.lastSeenSeq)
    }

    // T-7：回执确认（本地行 → 确认行，同 key 同位置，行数不变）不是新内容。
    // seq 前进只更新基线，**不动视口** —— 否则发送后的第二次跳动会把刚发的气泡滚出屏幕。
    @Test
    fun `confirming a pending row advances the baseline without scrolling at the tail`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)

        val intent = m.onRowConfirmed(newestSeq = 101)
        assertEquals(ScrollIntent.None, intent)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
        assertEquals(101L, m.lastSeenSeq)
    }

    @Test
    fun `confirming a pending row never scrolls and never clears unseen while reading history`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 20, anchorAtTail = false)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
        // 用户在历史里，回执只是把本地行换成确认行 —— 不动视口，也不该把"没看到的别人消息"抹掉。
        assertEquals(ScrollIntent.None, m.onRowConfirmed(newestSeq = 101))
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
        assertEquals(100L, m.lastSeenSeq)
    }

    @Test
    fun `a zero baseline is bootstrapped by a confirmation too`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 0, anchorSeq = null, anchorAtTail = true)
        m.onRowConfirmed(newestSeq = 5001)
        assertEquals(5001L, m.lastSeenSeq)
        assertFalse(m.hasUnseen(5001))
    }

    // I3 — 拖拽是唯一能改状态的用户动作
    @Test
    fun `drag away leaves the tail and drag back returns to it`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)

        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 900)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)

        // 用户在历史里时，到达的行不许把他拽回去
        assertEquals(ScrollIntent.None, m.onRowsArrived(105, 66))

        m.onUserDragEnd(newestSeq = 105, tailDistancePx = 0)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
        assertEquals(105L, m.lastSeenSeq)
        // 回到尾部之后又一次到达 -> 继续跟随
        assertTrue(m.onRowsArrived(106, 67) is ScrollIntent.ToTail)
    }

    @Test
    fun `a few pixels of rounding does not count as leaving the tail`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 3)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 400)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    // I4 — 「↓ N」的出现条件
    @Test
    fun `the unseen count only exists while reading history`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        assertFalse("贴在尾部时不该有 ↓", m.hasUnseen(100))

        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 800)
        assertFalse("离开了但还没有新行，↓ 没有数字可显示", m.hasUnseen(100))

        m.onRowsArrived(newestSeq = 103, totalItems = 70)
        assertTrue("离开后有 3 条没看过", m.hasUnseen(103))
    }

    @Test
    fun `jumping to the tail clears the pill`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 800)
        m.onRowsArrived(newestSeq = 104, totalItems = 70)
        assertTrue(m.hasUnseen(104))

        assertTrue(m.onJumpToTail(104, "fab") is ScrollIntent.ToTail)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
        assertFalse(m.hasUnseen(104))
    }

    // I3' — 发送与点「↓」是同一件事：视口归用户自己管，跳到尾部
    @Test
    fun `sending a message always goes back to the tail`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 30, anchorAtTail = false)
        val intent = m.onJumpToTail(100, "send")
        assertTrue(intent is ScrollIntent.ToTail)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
    }

    @Test
    fun `opening at an anchor does not count the history as unseen`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 42, anchorAtTail = false)
        assertFalse("刚打开不该显示 ↓ N", m.hasUnseen(100))
        m.onRowsArrived(newestSeq = 101, totalItems = 62)
        assertTrue("打开之后到的那一条才算没看过", m.hasUnseen(101))
    }

    // owner 2026-11-02：一进会话就弹出「↓ 99」，而实际只有几条新的。
    // 根因是冷启时列表还空、lastSeenSeq 只能记 0，之后整段历史涌进来被当成"没看过"。
    @Test
    fun `opening on an empty list does not count the whole history as unseen`() {
        val m = ChatScrollModel()
        // 冷启：会话打开时还没有任何行
        m.onOpened(newestSeq = 0, anchorSeq = 42, anchorAtTail = false)
        // 历史落进来（161 行），用户在 FREE
        assertEquals(ScrollIntent.None, m.onRowsArrived(newestSeq = 161, totalItems = 161))
        assertFalse("整段历史不该算成未读", m.hasUnseen(161))
        // 之后真的来了一条
        assertEquals(ScrollIntent.None, m.onRowsArrived(newestSeq = 162, totalItems = 162))
        assertTrue("真正新到的这一条才算", m.hasUnseen(162))
    }

    // owner 2026-11-03 的诊断：mode=TAIL / seenSeq=0 / newerBelow=448 —— 首帧 layoutInfo 还是 0，
    // 基线被"空列表"守卫挡掉了，于是整段历史都算未读。
    @Test
    fun `the baseline is set even when the list has not been laid out yet`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 0, anchorSeq = null, anchorAtTail = true)
        // 数据到了，但组合期 totalItems 还是 0（还没布局）
        m.onRowsArrived(newestSeq = 47228, totalItems = 0)
        assertEquals(47228L, m.lastSeenSeq)
        assertFalse(m.hasUnseen(47228))
        // 贴着尾部时到达的行是看得到的（跟随），不算未读
        m.onRowsArrived(newestSeq = 47229, totalItems = 448)
        assertFalse(m.hasUnseen(47229))
        // 用户离开尾部之后再到的那一条才算
        m.onUserDragEnd(newestSeq = 47229, tailDistancePx = 900)
        m.onRowsArrived(newestSeq = 47230, totalItems = 449)
        assertTrue(m.hasUnseen(47230))
    }

    // 打开：锚点优先于尾部
    @Test
    fun `opening at an anchor stays free until the user returns to the tail`() {
        val m = ChatScrollModel()
        val intent = m.onOpened(newestSeq = 100, anchorSeq = 42, anchorAtTail = false)
        assertEquals(ScrollIntent.ToIndex(42, 0), intent)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    @Test
    fun `opening with nothing remembered lands on the tail`() {
        val m = ChatScrollModel()
        val intent = m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = false)
        assertTrue(intent is ScrollIntent.ToTail)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
    }

    // IME：尾部重新贴底、读历史时保住"最后一条可见消息"（反序布局的符号见实现注释）
    @Test
    fun `the keyboard re-pins the tail in TAIL and keeps the last visible row in FREE`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        assertTrue(m.onViewportResize(700) is ScrollIntent.ToTail)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)

        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 700)
        // 反序布局：视口从底部变矮，补偿必须是负方向（把内容往"更新"那头推）。
        assertEquals(ScrollIntent.ByPx(-700), m.onViewportResize(700))
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)

        assertEquals(ScrollIntent.None, m.onViewportResize(0))
    }

    // 「加载更多」= 显式走进历史。加载完那一刻若有流式新行到达，TAIL 会把他拽回底部
    // （owner 2026-11-03：点完停在最老的消息，还得自己往下找）。
    @Test
    fun `loading older messages hands the viewport to the user`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 5000, anchorSeq = null, anchorAtTail = true)
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)

        assertEquals(ScrollIntent.None, m.onLoadOlder())
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)

        // 新行到达也不许动：用户正在看刚加载出来的 4000–4499。
        assertEquals(ScrollIntent.None, m.onRowsArrived(newestSeq = 5001, totalItems = 700))
        assertEquals(ScrollIntent.None, m.onDraftGrowth(newestSeq = 5001, totalItems = 700))
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    // 自己发的消息不进「↓ N」。发送本身就意味着"我在最新位置"；服务端回执那条 seq 更大，
    // 若不分方向就会被算成"没看到的新消息"（owner 2026-11-03 报的浮动按钮闪现）。
    @Test
    fun `own messages never count as unseen`() {
        val m = ChatScrollModel()
        val rows = listOf(99L to "node", 100L to "app", 101L to "node")
        assertEquals(2, m.unseenIncoming(rows, seenSeq = 98))
        assertEquals(0, m.unseenIncoming(listOf(100L to "app"), seenSeq = 98))
        assertEquals(0, m.unseenIncoming(rows, seenSeq = 101))
    }

    // 加载更多不会清掉「↓ N」的判断依据：加载完仍在 FREE，N 由 lastSeenSeq 决定。
    @Test
    fun `loading older does not invent an unread count`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 5000, anchorSeq = null, anchorAtTail = true)
        m.onLoadOlder()
        assertFalse(m.hasUnseen(5000))
        assertTrue(m.hasUnseen(5001))
    }

    private fun row(key: String, vararg ids: String) = ArrivalRow(key, setOf("k:$key", *ids))
    private fun seed() = row("m:seed-12", "m:seed-12", "s:100")

    // #135 / T-7（a）：本地待发行 → 确认行，key 变了（确认行 fallback 成 s:<seq>），
    // 但条数不变、身份相同 → Confirmed，不产生 ToTail。
    @Test
    fun `a local row turning into its confirmed row is not new content`() {
        val local = row("m:pending-1", "m:pending-1", "s:101")
        val confirmed = row("s:101", "m:pending-1", "s:101")
        assertEquals(Arrival.Confirmed, classifyArrival(listOf(local), listOf(confirmed), 101))
        val m = ChatScrollModel()
        m.onOpened(100, null, true)
        assertEquals(ScrollIntent.None, m.onRowConfirmed(101))
        assertEquals(101L, m.lastSeenSeq)
    }

    // #135 / T-7（b）：本地行与确认行短暂并存（条数 +1），但新行是同一 msgId → 仍是确认。
    @Test
    fun `a confirmed row appearing beside its local row is still a confirmation`() {
        val local = row("m:pending-1", "m:pending-1")
        val confirmed = row("m:pending-1:server", "m:pending-1", "s:101")
        val seen = listOf(seed(), local)
        assertEquals(Arrival.Confirmed, classifyArrival(seen, seen + confirmed, 101))
        val m = ChatScrollModel()
        m.onOpened(100, null, true)
        assertEquals(ScrollIntent.None, m.onRowConfirmed(101))
    }

    // 真正的新内容：key 与身份都是第一次出现 → NewContent，TAIL 下必须继续跟随。
    @Test
    fun `a genuinely new incoming row is new content and keeps following`() {
        val seen = listOf(seed())
        val incoming = row("m:agent-1", "m:agent-1", "s:101")
        assertEquals(Arrival.NewContent, classifyArrival(seen, seen + incoming, 101))
        val m = ChatScrollModel()
        m.onOpened(100, null, true)
        assertTrue(m.onRowsArrived(101, 13) is ScrollIntent.ToTail)
    }

    // #135：本地行先被移除、确认行下一帧才出现（行数先减后增）；认「累计见过的身份」才对。
    @Test
    fun `a confirmation arriving one frame after the local row vanished is still a confirmation`() {
        val seen = listOf(seed(), row("m:pending-1", "m:pending-1", "s:101"))
        assertEquals(Arrival.Confirmed, classifyArrival(seen, listOf(seed()), 100))
        assertEquals(Arrival.Confirmed, classifyArrival(seen, seen + row("s:101", "m:pending-1", "s:101"), 101))
    }

    // 对账/补拉把历史补进来：多条全新 key 是 NewContent，但用户在 FREE，onRowsArrived 一动不动。
    @Test
    fun `reconciled history is new content but never moves a free viewport`() {
        val seen = listOf(seed())
        val backfill = listOf(21L, 22L, 23L).map { row("s:$it", "m:old-$it", "s:$it") }
        assertEquals(Arrival.NewContent, classifyArrival(seen, seen + backfill, 100))
        val m = ChatScrollModel()
        m.onOpened(100, 42, false)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
        assertEquals(ScrollIntent.None, m.onRowsArrived(100, 15))
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    // #135（a）：视口变高/变矮后，同一 offset 被重新量成更大的 tailDistance —— 不是用户读历史。
    @Test
    fun `a viewport height change does not count as leaving the tail`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        m.onViewportHeightChanged(2000)
        m.onViewportHeightChanged(1600)   // IME 收起：视口高了 400px，位置没动
        assertEquals(ScrollIntent.None, m.onUserDragEnd(newestSeq = 100, tailDistancePx = 400))
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
    }

    // #135（b）：真实拖拽（用户位移）仍然把 TAIL 翻成 FREE。
    @Test
    fun `a real drag away from the tail still leaves it`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = null, anchorAtTail = true)
        m.onUserDragStart()
        m.onUserDragEnd(newestSeq = 100, tailDistancePx = 900)
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    // #135（c）：FREE 不会因为视口变化被“重新测量”回 TAIL。
    @Test
    fun `a viewport height change never returns a free viewport to the tail`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 20, anchorAtTail = false)
        m.onViewportHeightChanged(2000)
        m.onViewportHeightChanged(1400)
        assertEquals(ScrollIntent.None, m.onScrollSettled(newestSeq = 100, tailDistancePx = 0))
        assertEquals(ChatScrollModel.Mode.FREE, m.mode)
    }

    // #135（d）：显式跳转后的粘性 —— 紧跟的「滚动结束」不许把 TAIL 翻成 FREE。
    @Test
    fun `a scroll settle right after sending keeps the tail`() {
        val m = ChatScrollModel()
        m.onOpened(newestSeq = 100, anchorSeq = 20, anchorAtTail = false)
        assertTrue(m.onJumpToTail(100, "send") is ScrollIntent.ToTail)
        assertEquals(ScrollIntent.None, m.onScrollSettled(newestSeq = 100, tailDistancePx = 900))
        assertEquals(ChatScrollModel.Mode.TAIL, m.mode)
    }
}
