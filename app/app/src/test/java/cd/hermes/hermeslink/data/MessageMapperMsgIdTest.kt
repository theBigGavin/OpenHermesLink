package cd.hermes.hermeslink.data

import cd.hermes.hermeslink.Message
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The cache must not lose a row's reply identity.
 *
 * It did: `MessageMapper.toMessage` hard-coded `msgId = null`, so any message restored from Room
 * came back without one. Reply anchors are msg_ids, so quoting a cached message resolved to nothing
 * and rendered 「原文未加载」 — reported as "出现的也太高频了".
 */
class MessageMapperMsgIdTest {

    private fun message(msgId: String?) = Message(
        seq = 42,
        msgId = msgId,
        direction = "node",
        text = "hello",
        replyTo = "seq:41",
        kind = "message",
        node = "n1",
        profile = "ada",
        createdAtMs = 1_700_000_000_000,
    )

    @Test
    fun theIdSurvivesTheCache() {
        val entity = MessageMapper.toEntity(message("abc-123"))
        assertEquals("abc-123", entity.msgId)
        assertEquals("abc-123", MessageMapper.toMessage(entity).msgId)
    }

    @Test
    fun aRowWithoutAnIdStaysWithoutOne() {
        val entity = MessageMapper.toEntity(message(null))
        assertNull(entity.msgId)
        assertNull(MessageMapper.toMessage(entity).msgId)
    }

    @Test
    fun theAnchorSurvivesToo() {
        val restored = MessageMapper.toMessage(MessageMapper.toEntity(message("abc-123")))
        assertEquals("seq:41", restored.replyTo)
    }
}
