package cd.hermes.hermeslink

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Reply anchors (§P1-3). The owner quoted an agent message and the bubble showed no quote header:
 * agent rows usually have no `msg_id`, so the anchor was null before it ever left the app.
 */
class QuoteAnchorTest {

    private fun row(seq: Long, msgId: String? = null) = Message(
        seq = seq,
        msgId = msgId,
        direction = "node",
        text = "x",
        replyTo = null,
        kind = "message",
        meta = JSONObject(),
    )

    @Test
    fun aMessageWithAnIdUsesIt() {
        assertEquals("abc-123", quoteAnchor(row(42, "abc-123")))
    }

    @Test
    fun anAgentRowFallsBackToItsSeq() {
        assertEquals("seq:42", quoteAnchor(row(42)))
        // A blank id is the same as none.
        assertEquals("seq:42", quoteAnchor(row(42, "")))
    }

    @Test
    fun matchingAcceptsBothForms() {
        assertTrue(rowMatchesAnchor(row(42, "abc-123"), "abc-123"))
        assertTrue(rowMatchesAnchor(row(42), "seq:42"))
        assertFalse(rowMatchesAnchor(row(42), "seq:43"))
        assertFalse(rowMatchesAnchor(row(42), null))
    }
}
