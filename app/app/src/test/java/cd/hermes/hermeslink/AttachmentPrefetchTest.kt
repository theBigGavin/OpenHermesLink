package cd.hermes.hermeslink

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A-382: the storage page's "Attachments" row has to reflect what actually arrived. The only gate on
 * what gets pulled into `cacheDir/attachments` on receipt is the size cap — small/unknown files are
 * fetched (so the row is real), huge ones are left for an explicit tap (so a long video does not eat
 * the link the moment it lands).
 */
class AttachmentPrefetchTest {

    @Test
    fun `a small received attachment is prefetched`() {
        assertTrue(shouldPrefetchAttachment(1L))
        assertTrue(shouldPrefetchAttachment(3L * 1024 * 1024))
        assertTrue(shouldPrefetchAttachment(ATTACHMENT_PREFETCH_MAX_BYTES))
    }

    @Test
    fun `an unknown size counts as small, matching the old receive-time behaviour`() {
        assertTrue(shouldPrefetchAttachment(0L))
    }

    @Test
    fun `a huge attachment is left for an explicit open`() {
        assertFalse(shouldPrefetchAttachment(ATTACHMENT_PREFETCH_MAX_BYTES + 1))
        assertFalse(shouldPrefetchAttachment(2L * 1024 * 1024 * 1024))
    }

    @Test
    fun `the cap is 64 MiB`() {
        assertTrue("cap must be 64 MiB", ATTACHMENT_PREFETCH_MAX_BYTES == 64L * 1024 * 1024)
    }

    // M-457：进度必须来自真实字节读数（已下/总量），不是无限转圈。
    @Test
    fun `fraction is received over total`() {
        assertEquals(0.25f, attachmentFraction(256L, 1024L)!!, 0.0001f)
        assertEquals(1f, attachmentFraction(1024L, 1024L)!!, 0.0001f)
    }

    @Test
    fun `unknown total yields no fraction so the ui falls back to a spinner`() {
        assertNull(attachmentFraction(500L, 0L))
        assertNull(attachmentFraction(0L, 0L))
    }

    @Test
    fun `fraction is clamped to 0…1`() {
        assertEquals(1f, attachmentFraction(2_000L, 1_000L)!!, 0.0001f)
        assertEquals(0f, attachmentFraction(-5L, 1_000L)!!, 0.0001f)
    }

    // 续传时 received 已含半截长度，total 仍是服务端总量 —— 进度不会因续传从头跳。
    @Test
    fun `resume progress keeps counting from the partial size`() {
        assertEquals(0.7f, attachmentFraction(700L, 1_000L)!!, 0.0001f)
    }

    // M-1011（#373）：失败必须说明**为什么**下不下来，而不是永远一句通用文案。
    // MediaResume.classify 已经给出可读原因（限流/丢包/超时/离线…），气泡副标题必须照抄它。
    @Test
    fun `a classified failure reason is surfaced instead of the generic text`() {
        assertEquals(
            "网关限流，稍后自动重试",
            attachmentFailureText("网关限流，稍后自动重试", "Download failed — check the connection and try again"),
        )
    }

    @Test
    fun `a blank reason falls back to the generic text`() {
        val generic = "Download failed — check the connection and try again"
        assertEquals(generic, attachmentFailureText(null, generic))
        assertEquals(generic, attachmentFailureText("   ", generic))
    }

    @Test
    fun `the internal placeholder is treated as unknown and shows the generic text`() {
        val generic = "Download failed — check the connection and try again"
        assertEquals(generic, attachmentFailureText("download failed", generic))
    }

    // #1155：下载的**终态**必须落盘，进程被杀后重进会话还能拿到同一份原因/尺寸 —— 重进不许靠
    // 「再下一次」去凑出来（那样读数随链路抖动而变：同一份代码有时显示原因、有时显示未开始）。
    @Test
    fun `a failed download's reason survives a persist then restore`() {
        val url = "https://gw.example.com/m/mid-gone?exp=1&sig=abc"
        val written = encodeAttachmentStates(mapOf(url to PersistedAttachment.Failed("上传失败", retryable = true)))
        val restored = decodeAttachmentStates(written)
        assertEquals(setOf(url), restored.keys)
        val got = restored.getValue(url)
        assertTrue("a failed entry must come back as Failed", got is PersistedAttachment.Failed)
        assertEquals("上传失败", (got as PersistedAttachment.Failed).reason)
        assertTrue(got.retryable)
    }

    @Test
    fun `a completed download's file path survives a persist then restore`() {
        val url = "https://gw.example.com/m/mid-ok?exp=1&sig=def"
        val path = "/data/data/cd.hermes.hermeslink/cache/attachments/mid-ok-file.txt"
        val written = encodeAttachmentStates(mapOf(url to PersistedAttachment.Ready(path)))
        val restored = decodeAttachmentStates(written)
        assertEquals(setOf(url), restored.keys)
        assertEquals(path, (restored.getValue(url) as PersistedAttachment.Ready).path)
    }

    @Test
    fun `a mixed set round trips every entry`() {
        val a = PersistedAttachment.Failed("连不上网关（离线或通道未起）", retryable = false)
        val b = PersistedAttachment.Ready("/tmp/x")
        val restored = decodeAttachmentStates(
            encodeAttachmentStates(mapOf("u1" to a, "u2" to b)),
        )
        assertEquals(2, restored.size)
        assertEquals(a, restored["u1"])
        assertEquals(b, restored["u2"])
    }

    @Test
    fun `malformed persisted lines are dropped instead of inventing state`() {
        // 空行 / 字段不足 / 未知类型 / 空 url 一律跳过 —— 还原时宁可退回 Idle，也不许凭一行残缺
        // 文本编出一个失败或完成的假状态（那会把「没下过」读成「下过」）。
        val text = "\nready\nfailed\turl-only\nbogus\turl\tx\treason\nready\t\t/path\n"
        assertTrue(decodeAttachmentStates(text).isEmpty())
    }

    // #1180：落盘加载必须「只读一次」，且读盘体不得在调用方（主线程）同步执行 —— 否则
    // `request()`→`flowOf()`→`warmPersisted()` 这条 remember{} 路径又会卡在文件读上。
    // 单飞闸门把这两件事各自钉成可复跑的断言。
    @Test
    fun `one-shot gate runs the read exactly once under 64 concurrent callers`() = runBlocking {
        val gate = OneShotGate()
        val runs = java.util.concurrent.atomic.AtomicInteger(0)
        val scope = CoroutineScope(Dispatchers.Default)
        try {
            val callers = (0 until 64).map {
                scope.launch { gate.ensure(scope) { runs.incrementAndGet() }.await() }
            }
            callers.forEach { it.join() }
        } finally {
            scope.cancel()
        }
        assertEquals("the persisted file must be read exactly once", 1, runs.get())
    }

    @Test
    fun `one-shot gate never runs the blocking read on the calling thread`() = runBlocking {
        val gate = OneShotGate()
        val readDone = java.util.concurrent.atomic.AtomicBoolean(false)
        val scope = CoroutineScope(Dispatchers.Default)
        try {
            val job = gate.ensure(scope) {
                Thread.sleep(300)
                readDone.set(true)
            }
            assertFalse("ensure() must return before the blocking read completes", readDone.get())
            job.await()
            assertTrue(readDone.get())
        } finally {
            scope.cancel()
        }
    }
}
