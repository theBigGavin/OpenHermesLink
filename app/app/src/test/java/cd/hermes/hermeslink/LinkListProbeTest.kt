package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 列表重载探针的判据。
 *
 * 这三条断言钉的是"什么样的合并值得被单独标出来"：大量旧行重灌、条目变少、以及平凡追加
 * 不该刷屏。owner 报的"聊着聊着整段重载气泡刷屏"只能靠这条日志定位到具体路径。
 */
class LinkListProbeTest {

    private fun msg(seq: Long) = Message(
        seq = seq,
        direction = "node",
        text = "t$seq",
        replyTo = null,
        kind = "message",
        node = "n",
        profile = "default",
    )

    private fun drain(): String = DebugLog.dump()

    @Test
    fun `reloading history with many older rows is flagged`() {
        val incoming = (1L..30L).map { msg(it) }
        val before = drain().length
        logListMerge("default", before = 40, after = 70, added = 30, older = 30, incoming = incoming)
        val line = drain().substring(before)
        assertTrue("expected a reload line, got: $line", line.contains("reload"))
        assertTrue(line.contains("added=30"))
    }

    @Test
    fun `a merge that shrinks the list is flagged`() {
        val before = drain().length
        logListMerge("default", before = 50, after = 40, added = 0, older = 0, incoming = listOf(msg(9)))
        val line = drain().substring(before)
        assertTrue("expected a reload line, got: $line", line.contains("reload"))
    }

    @Test
    fun `a plain live append is not flagged as reload`() {
        val before = drain().length
        logListMerge("default", before = 49, after = 50, added = 1, older = 0, incoming = listOf(msg(100)))
        val line = drain().substring(before)
        assertFalse("a single new message must not read as a reload: $line", line.contains("reload"))
        assertTrue(line.contains("trigger=merge"))
    }
}
