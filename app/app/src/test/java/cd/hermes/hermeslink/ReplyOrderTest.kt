package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * A reply never renders above the question it answers.
 *
 * Measured on the owner's device: the gateway stamped "♻ Restarting gateway…" 333 ms EARLIER than
 * the `/restart` it quotes, so a time-based sort put the answer above the question. `reply_to` is
 * the authoritative order here, and it has to beat both the clock and the seq.
 */
class ReplyOrderTest {

    private fun msg(seq: Long, dir: String, id: String, at: Long, replyTo: String? = null) = Message(
        seq = seq,
        msgId = id,
        direction = dir,
        text = "t$seq",
        replyTo = replyTo,
        kind = "message",
        createdAtMs = at,
        clientAtMs = if (dir == "app") at else null,
    )

    private fun order(rows: List<TimelineRow>) = rows.map {
        (it as TimelineRow.Confirmed).msg.seq
    }

    @Test
    fun `a reply that was stamped earlier still renders below its parent`() {
        // 10 = the user's message, 11 = the reply to it; the reply's clock is 333 ms early.
        val parent = msg(10, "app", "m10", 1_000)
        val reply = msg(11, "node", "m11", 667, replyTo = "m10")
        val timeline = buildTimeline(listOf(reply, parent), emptyList())
        assertEquals(listOf(10L, 11L), order(timeline))
    }

    @Test
    fun `an unrelated pair keeps its chronological order`() {
        val a = msg(1, "node", "m1", 100)
        val b = msg(2, "node", "m2", 200)
        assertEquals(listOf(1L, 2L), order(buildTimeline(listOf(a, b), emptyList())))
    }

    @Test
    fun `a reply whose parent is not loaded is left alone`() {
        val reply = msg(5, "node", "m5", 500, replyTo = "gone")
        val other = msg(6, "node", "m6", 600)
        assertEquals(listOf(5L, 6L), order(buildTimeline(listOf(reply, other), emptyList())))
    }

    @Test
    fun `a chain of replies stays in order`() {
        val one = msg(20, "app", "m20", 1_000)
        val two = msg(21, "node", "m21", 900, replyTo = "m20")
        val three = msg(22, "node", "m22", 950, replyTo = "m21")
        assertEquals(listOf(20L, 21L, 22L), order(buildTimeline(listOf(three, two, one), emptyList())))
    }
}
