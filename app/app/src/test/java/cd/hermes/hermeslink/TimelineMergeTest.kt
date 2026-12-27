package cd.hermes.hermeslink

import cd.hermes.hermeslink.data.OutboxEntity
import cd.hermes.hermeslink.data.OutboxState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #135：回执到达后，刚发的那条必须**恰好一条**留在时间线上。
 *
 * 设备实测（m1 / API 34，`device_send_follow` 7/8）：seq 回来前本地气泡在底部；seq 回来后
 * 整个无障碍树里再也找不到那句话。不是视口跳动，而是「本地行被删 + 确认行没顶上来」。
 *
 * 这里只测纯合并：本地 outbox 行与服务端确认行用什么身份配对、配对后是否原地替换。
 */
class TimelineMergeTest {

    private fun outbox(
        clientMsgId: String,
        state: String = OutboxState.LOCAL_PENDING,
        sentSeq: Long? = null,
        text: String = "hello",
        createdAtMs: Long = 1_000_000L,
    ) = OutboxEntity(
        clientMsgId = clientMsgId,
        node = "n",
        profile = "p",
        text = text,
        mediaUrl = null,
        replyTo = null,
        state = state,
        createdAtMs = createdAtMs,
        withdrawAtMs = null,
        sentSeq = sentSeq,
        sentDelivered = null,
        attemptCount = 1,
        lastAttemptAtMs = null,
        lastError = null,
        nextAttemptAtMs = null,
    )

    private fun message(
        seq: Long,
        msgId: String?,
        text: String = "hello",
        direction: String = "app",
        createdAtMs: Long = 1_000_000L,
        deleted: Boolean = false,
    ) = Message(
        seq = seq,
        msgId = msgId,
        direction = direction,
        text = text,
        replyTo = null,
        kind = "message",
        createdAtMs = createdAtMs,
        clientAtMs = createdAtMs,
        meta = if (deleted) org.json.JSONObject().put("deleted", true) else null,
    )

    // 本地待发行 + 确认行（同一 clientMsgId）—— 现状就该是 1 条，锁住不回归。
    @Test
    fun `a pending row and its confirmed row merge to exactly one`() {
        val local = outbox("x", state = OutboxState.LOCAL_PENDING)
        val confirmed = message(seq = 42, msgId = "x", text = "hello")
        val timeline = buildTimeline(listOf(confirmed), listOf(local))
        assertEquals(1, timeline.size)
        val row = timeline.single()
        assertTrue(row is TimelineRow.Confirmed)
        assertEquals(42L, (row as TimelineRow.Confirmed).msg.seq)
        assertEquals("m:x", row.key)
    }

    // 确认行带的是服务端 msg_id（可能与 client_msg_id 不同），本地已拿到 seq。
    // 旧实现只按 msgId==clientMsgId 配对 → 两条都留着（重复）。
    @Test
    fun `a confirmed row with a different server id still replaces its local row by seq`() {
        val local = outbox("x", state = OutboxState.SENT, sentSeq = 42)
        val confirmed = message(seq = 42, msgId = "server-42", text = "hello")
        val timeline = buildTimeline(listOf(confirmed), listOf(local))
        assertEquals("the local row and its confirmation are one message", 1, timeline.size)
        val row = timeline.single() as TimelineRow.Confirmed
        assertEquals(42L, row.msg.seq)
        // 稳定 key：LazyColumn 必须认为"同一行内容变了"，否则删旧插新会让新行落在视口外。
        assertEquals("m:x", row.key)
    }

    // 跨帧：本地行与确认行短暂并存（同一个 buildTimeline 输入里两份都在）。
    @Test
    fun `a local row and its confirmation passed together still render once`() {
        val local = outbox("x", state = OutboxState.SENT, sentSeq = 42, createdAtMs = 1_000_000L)
        val confirmed = message(seq = 42, msgId = "server-42", text = "hello", createdAtMs = 1_000_000L)
        val timeline = buildTimeline(listOf(confirmed), listOf(local))
        assertEquals(1, timeline.size)
        assertEquals(42L, (timeline.single() as TimelineRow.Confirmed).msg.seq)
    }

    // 服务端先回来的是**不能画的行**（空文本、无附件）：不能出现"两边都不在"。
    // 修法是确认行从本地行补上文本后接位，所以仍是 1 条、文本仍是用户打的那句。
    @Test
    fun `a partial server copy never retires the local row`() {
        val local = outbox("x", state = OutboxState.SENT, sentSeq = 42, text = "hello")
        val partial = message(seq = 42, msgId = "server-42", text = "")
        val timeline = buildTimeline(listOf(partial), listOf(local))
        assertEquals("the bubble must not vanish into a copy that cannot be drawn", 1, timeline.size)
        val row = timeline.single()
        assertTrue("the empty copy is lifted by the local text", row is TimelineRow.Confirmed)
        assertEquals("hello", (row as TimelineRow.Confirmed).msg.text)
    }

    // #135 收口（a）：确认行回来了，但它的 text 是空串（部分行 / 缓存/解析缺字段）。
    // 它只能补 seq/msgId/state/time，绝不能把本地行已有的非空文本覆盖成空 —— 那会让气泡
    // 还在、句子没了（设备实测：右对齐可点气泡，text=''）。
    @Test
    fun `a confirmed copy with no text never blanks the local text`() {
        val local = outbox("x", state = OutboxState.SENT, sentSeq = 42, text = "hello")
        val blank = message(seq = 42, msgId = "x", text = "")
        val timeline = buildTimeline(listOf(blank), listOf(local))
        assertEquals("local + confirmation is still one message", 1, timeline.size)
        // 回执必须真正接位（确认行带 seq/state/time），而不是把确认行藏起来、留着本地行。
        val row = timeline.single() as TimelineRow.Confirmed
        assertEquals("the bubble must keep the sentence the user sent", "hello", row.msg.text)
    }

    // #135 收口（b）：确认行自带文本 —— 服务端权威，以它为准。
    @Test
    fun `a confirmed copy with its own text wins`() {
        val local = outbox("x", state = OutboxState.SENT, sentSeq = 42, text = "hello")
        val confirmed = message(seq = 42, msgId = "x", text = "hello from the server")
        val timeline = buildTimeline(listOf(confirmed), listOf(local))
        assertEquals(1, timeline.size)
        assertEquals("hello from the server", (timeline.single() as TimelineRow.Confirmed).msg.text)
    }

    // #135 收口（c）：服务端明确软删除（deleted）→ 占位/灰显，但**不许**把本地文本
    // 静默清成空泡：删除行仍要带占位语义，且不能出现一条 text='' 的普通气泡。
    @Test
    fun `a deleted confirmation shows a placeholder instead of a blank bubble`() {
        val local = outbox("x", state = OutboxState.SENT, sentSeq = 42, text = "hello")
        val deleted = message(seq = 42, msgId = "x", text = "", deleted = true)
        val timeline = buildTimeline(listOf(deleted), listOf(local))
        assertEquals("a delete is terminal: exactly one row", 1, timeline.size)
        val row = timeline.single() as TimelineRow.Confirmed
        assertTrue("it must render the delete placeholder", row.msg.deleted)
        assertEquals("the local text is kept, not silently emptied", "hello", row.msg.text)
    }
}
