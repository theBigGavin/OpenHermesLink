package cd.hermes.hermeslink

import cd.hermes.hermeslink.data.OutboxEntity
import cd.hermes.hermeslink.data.OutboxState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Which local outbox rows still get their own bubble (chat dedupe).
 *
 * The bug these lock down (owner report 2026-10-23, "只发图片，不带文字，只有图片的气泡会重复出现"):
 * the dedupe required the server copy to carry text, so an image-only message — blank text, the
 * picture in attachments — never retired its local bubble and the picture rendered twice.
 *
 * The reason the text guard existed is kept as its own case: a partial server row must not retire
 * a bubble it could not replace, or the message vanishes into nothing.
 */
class OutboxDedupeTest {

    private fun row(
        id: String,
        state: String = OutboxState.LOCAL_PENDING,
        sentSeq: Long? = null,
        createdAtMs: Long = 1_000_000L,
        lastAttemptAtMs: Long? = null,
    ) = OutboxEntity(
        clientMsgId = id,
        node = "n",
        profile = "p",
        text = "",
        mediaUrl = null,
        replyTo = null,
        state = state,
        createdAtMs = createdAtMs,
        withdrawAtMs = null,
        sentSeq = sentSeq,
        sentDelivered = null,
        attemptCount = 1,
        lastAttemptAtMs = lastAttemptAtMs,
        lastError = null,
        nextAttemptAtMs = null,
    )

    private fun imageOnlyCopy(id: String, seq: Long) = Message(
        seq = seq,
        msgId = id,
        direction = "app",
        text = "",
        replyTo = null,
        kind = "message",
        attachments = listOf(
            AttachmentRef(uri = "https://x/m/m1", sha256 = "sha", name = "a.png", mime = "image/png"),
        ),
    )

    private fun mediaUrlOnlyCopy(id: String, seq: Long) = Message(
        seq = seq,
        msgId = id,
        direction = "app",
        text = "",
        replyTo = null,
        kind = "message",
        media = "https://x/m/m2",
    )

    private fun partialCopy(id: String, seq: Long) = Message(
        seq = seq,
        msgId = id,
        direction = "app",
        text = "",
        replyTo = null,
        kind = "message",
    )

    @Test
    fun imageOnlyServerCopyRetiresTheLocalBubble() {
        val kept = visibleOutboxRows(
            activeOutbox = listOf(row("c1")),
            serverAppRows = listOf(imageOnlyCopy("c1", 7)),
            nowMs = 1_001_000L,
        )
        assertEquals("an image-only copy is renderable — the local bubble must go", 0, kept.size)
    }

    @Test
    fun legacyMediaUrlCopyAlsoRetiresTheLocalBubble() {
        val kept = visibleOutboxRows(
            activeOutbox = listOf(row("c1")),
            serverAppRows = listOf(mediaUrlOnlyCopy("c1", 8)),
            nowMs = 1_001_000L,
        )
        assertEquals(0, kept.size)
    }

    @Test
    fun textCopyStillRetiresTheLocalBubble() {
        val textCopy = Message(
            seq = 9, msgId = "c1", direction = "app", text = "hello",
            replyTo = null, kind = "message",
        )
        val kept = visibleOutboxRows(listOf(row("c1")), listOf(textCopy), 1_001_000L)
        assertEquals(0, kept.size)
    }

    @Test
    fun aPartialCopyDoesNotRetireAnything() {
        val kept = visibleOutboxRows(
            activeOutbox = listOf(row("c1")),
            serverAppRows = listOf(partialCopy("c1", 10)),
            nowMs = 1_001_000L,
        )
        assertEquals("nothing renderable in the server copy — keep the bubble", 1, kept.size)
    }

    @Test
    fun theSeqHandshakeAlsoRetiresAnImageOnlyCopy() {
        val kept = visibleOutboxRows(
            activeOutbox = listOf(row("c1", state = OutboxState.SENT, sentSeq = 11)),
            // The echo may arrive without our client id; the seq is the second witness.
            serverAppRows = listOf(
                imageOnlyCopy("server-assigned", 11),
            ),
            nowMs = 1_001_000L,
        )
        assertEquals(0, kept.size)
    }

    @Test
    fun aStaleSentRowDoesNotResurrectAfterHardDelete() {
        val kept = visibleOutboxRows(
            activeOutbox = listOf(
                row("c1", state = OutboxState.SENT, sentSeq = 12, lastAttemptAtMs = 1_000_000L),
            ),
            serverAppRows = emptyList(),
            nowMs = 1_000_000L + 61_000L,
        )
        assertEquals(0, kept.size)
    }

    @Test
    fun aFreshSentRowKeepsItsBubbleWhileTheEchoIsInFlight() {
        val fresh = row("c1", state = OutboxState.SENT, sentSeq = 13, lastAttemptAtMs = 1_000_000L)
        assertTrue(visibleOutboxRows(listOf(fresh), emptyList(), 1_000_000L + 5_000L).isNotEmpty())
        assertFalse(fresh.clientMsgId.isEmpty())
    }
}
