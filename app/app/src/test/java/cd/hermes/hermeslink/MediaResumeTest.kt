package cd.hermes.hermeslink

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.ConnectException
import java.net.SocketException
import java.net.SocketTimeoutException

/**
 * A-377 —— 附件分片/断点续传的纯逻辑判据（先红后绿）。
 *
 * 修前没有 [MediaResume] 这些类型（下载直吃整包、失败只写「失败」）→ 编译即红；下面每条钉住一种口径：
 * Range 头、206 续/200 重来、分块边界、失败归类与网关 `reason` 一致。
 */
class MediaResumeTest {

    @Test
    fun no_range_from_zero_but_range_from_offset() {
        assertNull(MediaResume.rangeHeader(0))
        assertEquals("bytes=1048576-", MediaResume.rangeHeader(1_048_576))
    }

    @Test
    fun partial_response_keeps_local_bytes_full_response_restarts() {
        assertTrue(MediaResume.isPartial(206))
        assertEquals(500L, MediaResume.keptBytes(206, 500L))
        assertEquals(0L, MediaResume.keptBytes(200, 500L))
    }

    @Test
    fun chunks_cover_the_file_without_gaps_or_overlap() {
        val total = 10L * 1024 * 1024
        var offset = 0L
        val seen = ArrayList<LongRange>()
        while (true) {
            val r = MediaResume.nextChunk(offset, total)
            if (r == null) break
            assertEquals(offset, r.first)
            seen.add(r)
            offset = r.last + 1
        }
        assertEquals(total, offset)
        assertEquals(3, seen.size)
        assertEquals(4L * 1024 * 1024, seen[0].last + 1)
    }

    @Test
    fun next_chunk_is_null_when_done() {
        assertNull(MediaResume.nextChunk(10, 10))
        assertNull(MediaResume.nextChunk(11, 10))
        assertNull(MediaResume.nextChunk(0, 0))
    }

    @Test
    fun parse_content_range_reads_the_resume_window() {
        val cr = MediaResume.parseContentRange("bytes 100-199/1000")!!
        assertEquals(100L, cr.start)
        assertEquals(200L, cr.endExclusive)
        assertEquals(1000L, cr.total)
        assertNull(MediaResume.parseContentRange("bytes */1000"))
        assertNull(MediaResume.parseContentRange("items 0-1/10"))
    }

    @Test
    fun transport_failures_get_distinct_readable_reasons() {
        assertEquals("timeout", MediaResume.classify(0, SocketTimeoutException("t")).kind)
        assertEquals("offline", MediaResume.classify(0, ConnectException("refused")).kind)
        assertEquals("offline", MediaResume.classify(0, java.net.UnknownHostException("dns")).kind)
        assertEquals("packet_loss", MediaResume.classify(0, SocketException("reset")).kind)
    }

    @Test
    fun http_codes_map_to_actionable_kinds() {
        assertEquals("rate_limited", MediaResume.classify(429, null).kind)
        assertEquals("too_large", MediaResume.classify(413, null).kind)
        assertEquals("offset_conflict", MediaResume.classify(409, null).kind)
        assertEquals("unauthorized", MediaResume.classify(401, null).kind)
        assertEquals("server_error", MediaResume.classify(503, null).kind)
        assertEquals("unknown", MediaResume.classify(418, null).kind)
        assertTrue(MediaResume.classify(0, null).message != "上传失败" || MediaResume.classify(0, null).kind == "offline")
    }

    @Test
    fun gateway_reason_wins_when_recognised_but_not_when_bogus() {
        val r = MediaResume.classifyWithReason(400, "integrity", null)
        assertEquals("integrity", r.kind)
        // 未知 reason 不接受，退回按状态码归类
        assertEquals("unknown", MediaResume.classifyWithReason(400, "made-up", null).kind)
        // null reason 与不传等价
        assertEquals("rate_limited", MediaResume.classifyWithReason(429, null, null).kind)
    }

    @Test
    fun every_kind_has_a_non_bare_message() {
        val kinds = listOf(0 to null, 429 to null, 413 to null, 409 to null, 401 to null, 503 to null, 200 to null)
        kinds.forEach { (status, io) ->
            val f = MediaResume.classify(status, io)
            assertTrue("message for ${f.kind}", f.message.isNotBlank() && f.message != "失败")
        }
    }

    // -------------------------------------------------------------------------------------------
    // A-391 d/e —— 断点续传控制流：重启/取消后从断点续（不回 0），且只成一次（不产生重复副本）。
    // -------------------------------------------------------------------------------------------

    /** 服务端已经有 3MB 时，第一块必须从 3MB 发，绝不能从 0 重来。 */
    @Test
    fun resume_starts_at_the_server_offset_never_at_zero() = runBlocking {
        val total = 8L * 1024 * 1024
        val start = 3L * 1024 * 1024
        val offsets = ArrayList<Long>()
        val mid = MediaResume.uploadLoop(
            startOffset = start,
            total = total,
            readChunk = { _, len -> ByteArray(len) },
            send = { offset, buf ->
                offsets += offset
                if (offset + buf.size >= total) MediaResume.ChunkOutcome.Done("mid-1")
                else MediaResume.ChunkOutcome.Progress(offset + buf.size)
            },
        )
        assertEquals("mid-1", mid)
        assertEquals("第一个分块必须落在服务端已有的字节之后", start, offsets.first())
        assertTrue("绝不允许出现从 0 重发的分块", offsets.none { it == 0L })
        assertEquals(listOf(start, start + MediaResume.CHUNK_BYTES), offsets)
    }

    /** 中途断线：下一块从服务端报的 offset 接着发，而不是回 0；且只返回一次 media_id。 */
    @Test
    fun a_drop_resumes_at_the_server_offset_and_finishes_once() = runBlocking {
        val total = 8L * 1024 * 1024
        val calls = ArrayList<Long>()
        val mid = MediaResume.uploadLoop(
            startOffset = 0L,
            total = total,
            readChunk = { _, len -> ByteArray(len) },
            send = { offset, _ ->
                calls += offset
                // 第一块连接断掉，但服务端其实已收到 4MB：续传必须从 4MB 起。
                if (offset == 0L) MediaResume.ChunkOutcome.Interrupted(MediaResume.CHUNK_BYTES)
                else MediaResume.ChunkOutcome.Done("mid-2")
            },
        )
        assertEquals("mid-2", mid)
        assertEquals("断线后必须从服务端 offset 续，不回 0", listOf(0L, MediaResume.CHUNK_BYTES), calls)
    }

    /** 链路彻底断掉时连断到上限就抛错（交给 outbox 退避重试），绝不在 NonCancellable 里空转。 */
    @Test
    fun repeated_interrupts_fail_instead_of_looping_forever() = runBlocking {
        var calls = 0
        val ex = try {
            MediaResume.uploadLoop(
                startOffset = 0L,
                total = 8L * 1024 * 1024,
                readChunk = { _, len -> ByteArray(len) },
                send = { _, _ -> calls++; MediaResume.ChunkOutcome.Interrupted(null) },
            )
            null
        } catch (e: GatewayException) {
            e
        }
        assertTrue("断链必须有界，不能无限重发同一块", ex != null)
        assertEquals(MediaResume.MAX_CONSECUTIVE_INTERRUPTS, calls)
    }

    /** 服务端已收齐全部字节（offset==total）时，仍要发一个 0 字节收尾块触发落库，而不是卡住。 */
    @Test
    fun server_already_holds_every_byte_still_finalizes_with_one_empty_chunk() = runBlocking {
        val total = 4L * 1024 * 1024
        val sizes = ArrayList<Int>()
        val mid = MediaResume.uploadLoop(
            startOffset = total,
            total = total,
            readChunk = { _, len -> ByteArray(len) },
            send = { _, buf -> sizes += buf.size; MediaResume.ChunkOutcome.Done("mid-3") },
        )
        assertEquals("mid-3", mid)
        assertEquals(listOf(0), sizes)
    }
}
