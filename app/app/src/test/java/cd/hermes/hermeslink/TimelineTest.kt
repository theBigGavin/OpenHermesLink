package cd.hermes.hermeslink

import cd.hermes.hermeslink.data.OutboxEntity
import cd.hermes.hermeslink.data.OutboxState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The single-timeline rules (report §9-2).
 *
 * These are the assertions that would have caught the two shipped bugs: a message sliding below
 * the reply it prompted (seq assigned late), and a bubble jumping when it was acknowledged
 * (two slots, two keys).
 */
class TimelineTest {

    private fun msg(seq: Long, at: Long, msgId: String? = null) = Message(
        seq = seq,
        msgId = msgId,
        direction = "node",
        text = "reply $seq",
        replyTo = null,
        kind = "message",
        createdAtMs = at,
    )

    private fun outboxRow(id: String, at: Long) = OutboxEntity(
        clientMsgId = id,
        node = "n1",
        profile = "ada",
        text = "mine",
        mediaUrl = null,
        attachmentsJson = null,
        replyTo = null,
        state = OutboxState.LOCAL_PENDING,
        createdAtMs = at,
        withdrawAtMs = at + 10_000,
        sentSeq = null,
        sentDelivered = null,
        attemptCount = 0,
        lastAttemptAtMs = null,
        lastError = null,
        nextAttemptAtMs = null,
    )

    @Test
    fun streamDraftSharesTheFinalRowsKeyWhenTheIdIsKnown() {
        // 流式草稿和它最终那条消息必须是同一个 key，否则 LazyColumn 会销毁草稿、重建正式行
        // —— 图片重载、长文重排，就是 owner 说的"整个气泡重新加载"。网关从插件转发 msg_id 之后
        // 这条成立；没有 id 时退回 slot key（旧插件，行为不变）。
        val draft = TimelineRow.Stream(anchor = "user-1", text = "partial", atMs = 1_000, msgId = "n-abc123")
        val finalRow = buildTimeline(
            messages = listOf(msg(seq = 11, at = 2_000, msgId = "n-abc123")),
            outbox = emptyList(),
        ).single()
        assertEquals("m:n-abc123", draft.key)
        assertEquals(finalRow.key, draft.key)
    }

    @Test
    fun streamDraftFallsBackToItsSlotKeyWithoutAnId() {
        assertEquals("stream:user-1", TimelineRow.Stream("user-1", "x", 1).key)
        assertEquals("stream:live", TimelineRow.Stream(null, "x", 1).key)
    }

    @Test
    fun ownMessageSortsByTapTimeNotSeq() {
        // T0: user taps send (window open, no seq yet). T1: the agent answers an OLDER message and
        // arrives with a smaller seq. Display order must follow the clock, not seq.
        val timeline = buildTimeline(
            messages = listOf(msg(seq = 10, at = 2_000)),
            outbox = listOf(outboxRow("c1", at = 1_000)),
        )
        assertEquals(listOf("m:c1", "s:10"), timeline.map { it.key })
    }

    @Test
    fun confirmedRowAndItsLocalCopyShareOneKey() {
        // The handover must be a replacement, not remove+insert: same msgId -> same key.
        val confirmed = Message(
            seq = 42, msgId = "abc", direction = "app", text = "hi", replyTo = null,
            kind = "message", createdAtMs = 5_000, clientAtMs = 1_000,
        )
        val local = outboxRow("abc", at = 1_000)
        val timeline = buildTimeline(listOf(confirmed), listOf(local))
        // 同一条消息只能有一个 key，而且交接前后必须是**同一个**字符串：
        // 以前这里断言 {"m:abc","abc"} —— 等于把"气泡整块重建"写成了期望。
        assertEquals(listOf("m:abc"), timeline.map { it.key })
        // Both sort at the tap time, so the row never moves when the local copy goes away.
        assertEquals(1, timeline.map { it.sortAtMs }.distinct().size)
    }

    @Test
    fun localRowsAreShiftedIntoTheServerClock() {
        // Device clock is 5s behind the server; a reply stamped 12_000 must not sort above a tap
        // at 8_000 local (= 13_000 server).
        val timeline = buildTimeline(
            messages = listOf(msg(7, at = 12_000)),
            outbox = listOf(outboxRow("c2", at = 8_000)),
            clockOffsetMs = 5_000,
        )
        assertEquals(listOf("s:7", "m:c2"), timeline.map { it.key })
    }

    @Test
    fun rowsWithoutTimestampsSortFirstAndNeverStealTheTail() {
        // They used to sort LAST, which parked them at the bottom of the chat and pushed the newest
        // bubble above them (owner-reported "my bubble is shoved up by two of your messages that
        // have no time"). Unknown timestamps now fall into the history area instead.
        val timeline = buildTimeline(
            messages = listOf(msg(2, at = 0), msg(3, at = 0), msg(1, at = 9_000)),
            outbox = emptyList(),
        )
        assertEquals(listOf("s:2", "s:3", "s:1"), timeline.map { it.key })
    }

    @Test
    fun streamDraftSitsAtTheTailAndTheFinalRowTakesItsSlot() {
        // §13-④: the typewriter bubble is the last row while it grows (its chunks are "now"),
        // and when the draft goes away the real answer occupies the same tail — no jump.
        val draft = TimelineRow.Stream(anchor = "q1", text = "partial answ", atMs = 9_500)
        val growing = buildTimeline(
            messages = listOf(msg(10, at = 9_000, msgId = "q1")),
            outbox = emptyList(),
            live = draft,
        )
        assertEquals(listOf("m:q1", "stream:q1"), growing.map { it.key })
        // The same draft one flush later: same key (the row is updated in place, never moved).
        val grown = buildTimeline(
            messages = listOf(msg(10, at = 9_000, msgId = "q1")),
            outbox = emptyList(),
            live = draft.copy(text = "partial answer"),
        )
        assertEquals(growing.map { it.key }, grown.map { it.key })
        // Final arrives: the draft is gone and the message row is the tail.
        val final = buildTimeline(
            messages = listOf(msg(10, at = 9_000, msgId = "q1"), msg(11, at = 9_800)),
            outbox = emptyList(),
        )
        assertEquals(listOf("m:q1", "s:11"), final.map { it.key })
    }
}

/** A node running protocol v1 sends `media`, not `attachments`; the bubble must draw the picture. */
class LegacyMediaAttachmentTest {

    private fun ref(uri: String) = AttachmentRef(uri = uri, sha256 = "abc", mime = "image/png")

    @Test
    fun `a media-only message becomes one image attachment`() {
        val drawn = drawnAttachments(emptyList(), "https://gateway.example.com/m/abc")
        assertEquals(1, drawn.size)
        assertEquals("https://gateway.example.com/m/abc", drawn.first().uri)
        assertTrue("must be typed as an image, not a file", drawn.first().mime.orEmpty().startsWith("image/"))
    }

    @Test
    fun `a suffix in the url is respected`() {
        assertEquals("image/jpeg", drawnAttachments(emptyList(), "https://x/m/abc.JPG").first().mime)
    }

    @Test
    fun `real attachments win over the legacy field`() {
        val drawn = drawnAttachments(listOf(ref("https://x/one"), ref("https://x/two")), "https://x/legacy")
        assertEquals(listOf("https://x/one", "https://x/two"), drawn.map { it.uri })
    }

    @Test
    fun `no media and no attachments draws nothing`() {
        assertTrue(drawnAttachments(emptyList(), null).isEmpty())
        assertTrue(drawnAttachments(emptyList(), "   ").isEmpty())
    }
}

/** "当前版本和服务器版本一致，还提示安装" — the channel row must not offer the build you are holding. */
class DebugChannelInstallableTest {

    @Test
    fun `a debug build does not offer itself`() {
        assertFalse(debugChannelInstallable(uiDebug = true, runningCode = 194, channelCode = 194))
    }

    @Test
    fun `a debug build offers a newer debug build`() {
        assertTrue(debugChannelInstallable(uiDebug = true, runningCode = 194, channelCode = 195))
    }

    @Test
    fun `a release build offers the same-code debug switch`() {
        assertTrue(debugChannelInstallable(uiDebug = false, runningCode = 194, channelCode = 194))
    }

    @Test
    fun `an older debug build is not offered over a newer release`() {
        assertFalse(debugChannelInstallable(uiDebug = false, runningCode = 194, channelCode = 190))
    }

    @Test
    fun `nothing published means nothing to offer`() {
        assertFalse(debugChannelInstallable(uiDebug = false, runningCode = 194, channelCode = 0))
        assertFalse(debugChannelInstallable(uiDebug = true, runningCode = 194, channelCode = 0))
    }
}
