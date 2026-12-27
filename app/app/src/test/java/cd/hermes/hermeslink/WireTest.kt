package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * Wire sanitising + timeline key uniqueness (crashed the chat screen on the emulator, 2026-10-22).
 *
 * `JSONObject.optString("msg_id")` returns the string "null" for a JSON null, which `ifBlank`
 * does not catch; the resulting key `m:null` collided with the next such row and LazyColumn threw
 * "Key was already used".
 */
class WireTest {

    @Test
    fun jsonNullPlaceholdersAreAbsentIds() {
        assertNull(Wire.id("null"))
        assertNull(Wire.id("NULL"))
        assertNull(Wire.id("undefined"))
        assertNull(Wire.id(""))
        assertNull(Wire.id(null))
        assertEquals("card-42", Wire.id("card-42"))
        assertEquals("sk-1", Wire.id("  sk-1  "))
    }

    private fun msg(seq: Long, msgId: String?) = Message(
        seq = seq, msgId = msgId, direction = "node", text = "t$seq",
        replyTo = null, kind = "message", createdAtMs = seq * 1000,
    )

    @Test
    fun duplicateIdsFallBackToSeqKeys() {
        val rows = buildTimeline(
            messages = listOf(msg(1, "dup"), msg(2, "dup"), msg(3, "unique")),
            outbox = emptyList(),
        )
        val keys = rows.map { it.key }
        assertEquals(keys.size, keys.distinct().size)
        assertEquals("s:1", keys[0])
        assertEquals("s:2", keys[1])
        assertEquals("m:unique", keys[2])
    }

    @Test
    fun singleIdKeepsTheHandoverKey() {
        // The local outbox row and its confirmed row must still share one key, or the bubble
        // jumps on acknowledge (report §9-2).
        val rows = buildTimeline(messages = listOf(msg(7, "abc")), outbox = emptyList())
        assertEquals("m:abc", rows[0].key)
    }
}
