package cd.hermes.hermeslink

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M-465 —— 附件上传埋点：diagnostics 必须能自采「开始/字节/结果/原因」，失败原因照抄网关回执。
 *
 * 修前 `media.upload` 只在 `features.notInstrumented` 里（盲区），上传链路零埋点，失败只给一句
 * 「连接反复中断（5 次）」—— 本判据修前红（快照里没有 `mediaUpload` 块、字段也不全），修后绿。
 *
 * 本体用 [MediaResume.uploadLoop] 的纯控制流驱动，不碰网络/Android，故可离线跑、可判红。
 */
class MediaUploadInstrumentedTest {

    private fun features(): JSONObject = Diagnostics.snapshot(null).getJSONObject("features")
    private fun uploadBlock(): JSONObject = features().getJSONObject("mediaUpload")

    @Test
    fun `a finished upload reports start bytes result and no fabricated reason`() = runBlocking {
        val total = 8L * 1024 * 1024
        val mid = MediaResume.uploadLoop(
            startOffset = 0L,
            total = total,
            readChunk = { _, len -> ByteArray(len) },
            send = { offset, buf ->
                if (offset + buf.size >= total) MediaResume.ChunkOutcome.Done("mid-465")
                else MediaResume.ChunkOutcome.Progress(offset + buf.size)
            },
            onEvent = { Diagnostics.mediaUpload(it) },
        )
        assertEquals("mid-465", mid)
        val ev = uploadBlock()
        // 开始/字节/结果三个字段必须齐 —— 截图或上报都要能读出读数。
        assertTrue("phase 字段缺失", ev.has("phase"))
        assertEquals("done", ev.getString("phase"))
        assertEquals(total, ev.getLong("total"))
        assertEquals(total, ev.getLong("bytes"))
        assertEquals("ok", ev.getString("result"))
        assertEquals("mid-465", ev.getString("mediaId"))
        // 成功没有失败原因：空，而不是编一句。
        assertTrue("成功不应带 reason", ev.isNull("reason"))
    }

    @Test
    fun `a gateway failure reason is copied verbatim and the area is no longer a gap`() = runBlocking {
        val total = 8L * 1024 * 1024
        val ex = runCatching {
            MediaResume.uploadLoop(
                startOffset = 0L,
                total = total,
                readChunk = { _, len -> ByteArray(len) },
                // 网关回执 reason=rate_limited：重试到上限仍失败。
                send = { _, _ -> MediaResume.ChunkOutcome.Interrupted(null, reason = "rate_limited") },
                onEvent = { Diagnostics.mediaUpload(it) },
            )
        }
        assertTrue("断链必须有界失败，不能空转", ex.isFailure)
        val ev = uploadBlock()
        assertEquals("failed", ev.getString("phase"))
        assertEquals("failed", ev.getString("result"))
        // 原因非空，且 == 网关回执（不是自编的「连接反复中断」）。
        assertFalse("失败必须带非空原因", ev.isNull("reason"))
        assertEquals("rate_limited", ev.getString("reason"))
        assertTrue("重试次数要进读数", ev.getInt("retries") >= MediaResume.MAX_CONSECUTIVE_INTERRUPTS)
        // 埋点已落地：不得再把它列成盲区。
        val missing = features().getJSONArray("notInstrumented")
        val names = (0 until missing.length()).map { missing.getString(it) }
        assertFalse("media.upload 已埋点，不得仍在 notInstrumented: $names", names.contains("media.upload"))
    }

    @Test
    fun `the classified reason agrees with the gateway receipt vocabulary`() {
        // 与网关 resume.py 的 reason 词表同口径（M-464）：网关给的 reason 直接落到 kind。
        assertEquals("rate_limited", MediaResume.classifyWithReason(429, "rate_limited", null).kind)
        assertEquals("too_large", MediaResume.classifyWithReason(413, "too_large", null).kind)
        assertEquals("integrity", MediaResume.classifyWithReason(409, "integrity", null).kind)
        // M-464 新增的两个网关 reason 必须被照抄（不是退回泛化 kind），文案逐字对齐网关。
        val chain = MediaResume.classifyWithReason(500, "chain_superseded", null)
        assertEquals("chain_superseded", chain.kind)
        assertEquals("链路被新连接顶替，已从断点续传", chain.message)
        val proxy = MediaResume.classifyWithReason(502, "proxy_interrupted", null)
        assertEquals("proxy_interrupted", proxy.kind)
        assertEquals("网关到节点的代理中断，将从断点续传", proxy.message)
        // 终局文案不再自编「连接反复中断」。
        assertFalse(MediaResume.terminalMessage("packet_loss").contains("连接反复中断"))
    }
}
