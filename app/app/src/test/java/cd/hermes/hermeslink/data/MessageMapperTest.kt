package cd.hermes.hermeslink.data

import cd.hermes.hermeslink.AttachmentRef
import cd.hermes.hermeslink.Message
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The cache row must round-trip everything the chat renders.
 *
 * This is the regression that made "reopen offline" look broken: attachments and the approval
 * `meta` used to exist only inside a WebSocket frame, so a row restored from Room had text and
 * nothing else — the picture was gone and the card had no buttons.
 */
class MessageMapperTest {

    @Test
    fun attachmentsAndOrderSurviveTheCache() {
        val original = Message(
            seq = 42,
            direction = "node",
            text = "two pics",
            replyTo = null,
            kind = "message",
            attachments = listOf(
                AttachmentRef("https://hl.example/m/a", "aa".repeat(32)),
                AttachmentRef("https://hl.example/m/b", "bb".repeat(32)),
            ),
            node = "node-1",
            profile = "ada",
            createdAtMs = 1_700_000_000_000L,
        )

        val row = MessageMapper.toEntity(original)
        val back = MessageMapper.toMessage(row)

        assertEquals(listOf("a", "b"), back.attachments.map { it.uri.substringAfterLast('/') })
        assertEquals("aa".repeat(32), back.attachments[0].sha256)
        assertEquals("node-1", back.node)
        assertEquals("ada", back.profile)
        assertEquals(1_700_000_000_000L, back.createdAtMs)
        assertEquals("two pics", back.text)
    }

    @Test
    fun approvalMetaSurvivesTheCacheIncludingResolution() {
        val meta = JSONObject()
            .put("session_key", "sk-1")
            .put("resolved_choice", "once")
        val original = Message(
            seq = 43,
            direction = "node",
            text = "run rm -rf?",
            replyTo = null,
            kind = "approval",
            meta = meta,
            node = "node-1",
            profile = "ada",
            createdAtMs = 1L,
        )

        val back = MessageMapper.toMessage(MessageMapper.toEntity(original))

        assertEquals("sk-1", back.meta?.optString("session_key"))
        assertEquals("once", back.meta?.optString("resolved_choice"))
        assertEquals("approval", back.kind)
    }

    @Test
    fun textOnlyRowHasNoJsonColumns() {
        val row = MessageMapper.toEntity(
            Message(seq = 1, direction = "app", text = "hi", replyTo = null, kind = "message")
        )
        assertNull(row.attachmentsJson)
        assertNull(row.metaJson)
        assertTrue(MessageMapper.toMessage(row).attachments.isEmpty())
    }

    @Test
    fun nullStringMediaUrlBecomesNullOnTheWayBack() {
        // optString turns a JSON null into the string "null" (not blank); a cached row stores that
        // verbatim. MessageBubble treats it as "has an image" and draws a black tile (owner: "点
        // 纯文本气泡打开黑图"). The cache boundary must normalise it, exactly like Wire.nullable
        // does on the wire.
        val nullStr = MessageEntity(
            node = "n", profile = "p", seq = 1, direction = "app", text = "hi",
            replyTo = null, kind = "message", mediaUrl = "null", createdAtMs = 0L,
        )
        assertNull(MessageMapper.toMessage(nullStr).media)
        val blank = MessageEntity(
            node = "n", profile = "p", seq = 2, direction = "app", text = "hi",
            replyTo = null, kind = "message", mediaUrl = "", createdAtMs = 0L,
        )
        assertNull(MessageMapper.toMessage(blank).media)
    }
}
