package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Node re-delivery folding (story HO-10).
 *
 * Why this exists: the gateway keeps every insert and only suffixes a colliding id
 * (`<base>:nxxxxxx`), so one sentence can sit in the history N times with N different msg_ids.
 * Both clients must draw it once — and must NOT fold two different messages that merely look
 * alike (an agent can legitimately answer "ok" twice, and two pictures can both have no caption).
 */
class DedupeRedeliveredTest {

    private fun msg(
        seq: Long,
        msgId: String,
        text: String = "同一个句子",
        direction: String = "node",
        attachments: List<AttachmentRef> = emptyList(),
        media: String? = null,
    ) = Message(
        seq = seq,
        msgId = msgId,
        direction = direction,
        text = text,
        replyTo = null,
        kind = "message",
        media = media,
        attachments = attachments,
        createdAtMs = seq * 1000,
    )

    @Test
    fun sameBaseIdAndSameTextFolds() {
        val rows = listOf(
            msg(10, "abc:n1a"),
            msg(12, "abc:n2b"),
            msg(14, "abc:n3c"),
        )
        assertEquals(1, dedupeRedelivered(rows).size)
    }

    @Test
    fun earliestSeqWins() {
        val rows = listOf(msg(14, "abc:n3c"), msg(10, "abc:n1a"))
        assertEquals(10L, dedupeRedelivered(rows).single().seq)
    }

    @Test
    fun differentBaseIdsWithIdenticalTextAreTwoMessages() {
        val rows = listOf(msg(10, "aaa"), msg(11, "bbb"))
        assertEquals(2, dedupeRedelivered(rows).size)
    }

    @Test
    fun differentDirectionIsNotADuplicate() {
        val rows = listOf(msg(10, "abc:n1a", direction = "node"), msg(11, "abc:n2b", direction = "app"))
        assertEquals(2, dedupeRedelivered(rows).size)
    }

    @Test
    fun blankTextWithDifferentPicturesIsNotAFold() {
        val a = msg(10, "pic:n1a", text = "", attachments = listOf(AttachmentRef("m1", "sha1")))
        val b = msg(11, "pic:n2b", text = "", attachments = listOf(AttachmentRef("m2", "sha2")))
        assertEquals(2, dedupeRedelivered(listOf(a, b)).size)
    }

    @Test
    fun blankTextWithTheSamePictureFolds() {
        val a = msg(10, "pic:n1a", text = "", attachments = listOf(AttachmentRef("m1", "sha1")))
        val b = msg(11, "pic:n2b", text = "", attachments = listOf(AttachmentRef("m1", "sha1")))
        assertEquals(1, dedupeRedelivered(listOf(a, b)).size)
    }

    @Test
    fun rowWithoutMsgIdIsNeverFolded() {
        val rows = listOf(msg(10, "", text = "no id"), msg(11, "", text = "no id"))
        assertEquals(2, dedupeRedelivered(rows).size)
    }

    /** The timeline itself is what the chat draws — the fold has to happen there, not only in a helper. */
    @Test
    fun buildTimelineDrawsOneBubbleForARedeliveredSentence() {
        val timeline = buildTimeline(
            messages = listOf(msg(10, "abc:n1a"), msg(12, "abc:n2b")),
            outbox = emptyList(),
        )
        assertEquals(1, timeline.size)
    }
}
