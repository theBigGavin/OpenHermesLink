package cd.hermes.hermeslink

/**
 * A-377 —— 附件分片上传 / 断点续传 + 下载 Range 的纯逻辑。
 *
 * 放在这里（不碰 Android / OkHttp 的具体类型）是为了能在 JVM 单测里钉住口径：
 * - 续传偏移怎么算（下载带 `Range: bytes=<offset>-`，服务端 206 接着写、200 从头重来）；
 * - 上传分块怎么切（`MediaResume.nextChunk`）；
 * - 失败怎么归类成人能读懂的原因（限流/丢包/超时/离线…），而不是只写「失败」。
 *
 * 线上契约见 `gw/hermeslink_gateway/resume.py` 与 `docs/PROTOCOL.md`；两端的分类词表必须一致
 * （网关侧 `reason` 字段与本文件的 [TransferFailure.kind]）。
 */
object MediaResume {

    /** 一次 PUT 的分块大小。太大则一断损失大，太小则请求数多；4 MB 是隧道链路上的折中。 */
    const val CHUNK_BYTES = 4L * 1024 * 1024

    /**
     * 同一次上传里，连续被连接中断多少次就放弃这一轮（A-391）。
     *
     * 没有这个上限时，链路彻底断掉会让 `uploadMediaResumable` 在原地无限重发同一块（每次 IOException
     * → 查 offset 失败 → offset 不变 → 再发），而它在 `NonCancellable` 的 dispatch 里跑 —— 行永远停在
     * SENDING、既不进 FAILED 也不会被 watcher 重试。连续断到 [MAX_CONSECUTIVE_INTERRUPTS] 次就抛出去，
     * 交给 outbox 记成可重试的失败并按退避再战。
     */
    const val MAX_CONSECUTIVE_INTERRUPTS = 5

    /** 下载/上传失败的可读原因；[kind] 是稳定词（可进日志/上报），[message] 是给人看的。 */
    data class TransferFailure(val kind: String, val message: String)

    /**
     * 从已有偏移续传时要带的 Range 头；从头开始（offset=0）返回 null，不发 Range。
     *
     * 服务端对带 Range 的请求回 206 + `Content-Range`；对不带 Range 的回 200 全量。
     */
    fun rangeHeader(offset: Long): String? = if (offset > 0) "bytes=$offset-" else null

    fun isPartial(status: Int): Boolean = status == 206

    /**
     * 一个响应之后，本地半截文件应该保留多少字节。
     *
     * 206：服务端接着本地已有的写，保留 [existing]；200：服务端从头发的，必须清掉旧字节从 0 写，
     * 否则拼出来的文件前半段是新、后半段是旧（静默损坏）。这就是「206 续、200 重来」。
     */
    fun keptBytes(status: Int, existing: Long): Long = if (isPartial(status)) existing else 0L

    /** 一次要 PUT 的字节区间（半开 [start, endExclusive)）；已到末尾返回 null。 */
    fun nextChunk(offset: Long, total: Long, chunk: Long = CHUNK_BYTES): LongRange? {
        if (total <= 0 || offset >= total) return null
        val end = minOf(total, offset + maxOf(1L, chunk))
        return offset until end
    }

    /**
     * `Content-Range: bytes <start>-<end>/<total>` 的解析结果，或 null（头缺失/不合法）。
     * 下载断点续传用它核对服务端真正从哪儿接上了。
     */
    fun parseContentRange(header: String?): ContentRange? {
        val h = header?.trim().orEmpty()
        if (!h.startsWith("bytes ")) return null
        val body = h.removePrefix("bytes ").trim()
        val slash = body.indexOf('/')
        if (slash < 0) return null
        val rangePart = body.substring(0, slash)
        val totalPart = body.substring(slash + 1)
        val dash = rangePart.indexOf('-')
        if (dash < 0) return null
        val start = rangePart.substring(0, dash).trim().toLongOrNull() ?: return null
        val end = rangePart.substring(dash + 1).trim().toLongOrNull() ?: return null
        val total = totalPart.trim().toLongOrNull() ?: return null
        if (start > end || end >= total) return null
        return ContentRange(start, end, total)
    }

    data class ContentRange(val start: Long, val endInclusive: Long, val total: Long) {
        /** 半开末尾，方便和 [nextChunk] 的区间对齐。 */
        val endExclusive: Long get() = endInclusive + 1
    }

    /**
     * 失败归类。优先级：传输层异常（能区分超时/离线/丢包）> HTTP 码；都没有则 unknown。
     *
     * 与网关 `resume.classify_failure` 用同一套 kind，客户端拿到的 `reason` 直接落到这里。
     */
    fun classify(status: Int, io: Throwable?): TransferFailure {
        when (io) {
            is java.net.SocketTimeoutException -> return TransferFailure("timeout", "传输超时，将从断点续传")
            is java.net.UnknownHostException -> return TransferFailure("offline", "连不上网关（离线或通道未起）")
            is java.net.ConnectException -> return TransferFailure("offline", "连不上网关（离线或通道未起）")
            is java.net.SocketException -> return TransferFailure("packet_loss", "连接中断（丢包/拥塞），将从断点续传")
            is java.io.EOFException -> return TransferFailure("packet_loss", "连接中断（丢包/拥塞），将从断点续传")
            is java.io.InterruptedIOException -> return TransferFailure("timeout", "传输超时，将从断点续传")
        }
        return when {
            status == 0 -> TransferFailure("offline", "连不上网关（离线或通道未起）")
            status == 429 -> TransferFailure("rate_limited", "网关限流，稍后自动重试")
            status == 413 -> TransferFailure("too_large", "文件超过网关上限")
            status == 409 -> TransferFailure("offset_conflict", "续传位置不一致，已按服务端位置重试")
            status == 401 || status == 403 -> TransferFailure("unauthorized", "身份失效，需要重新配对")
            status in 500..599 -> TransferFailure("server_error", "网关内部错误")
            else -> TransferFailure("unknown", "上传失败")
        }
    }

    /** 服务端在错误体里给了 `reason` 时优先用它（网关是唯一权威），否则退回 [classify]。 */
    fun classifyWithReason(status: Int, reason: String?, io: Throwable?): TransferFailure {
        val base = classify(status, io)
        if (reason.isNullOrBlank()) return base
        // 与网关 `resume.UPLOAD_REASONS` 同词表（M-464 新增 chain_superseded / proxy_interrupted）。
        val known = setOf(
            "rate_limited", "packet_loss", "timeout", "offline", "too_large",
            "chain_superseded", "proxy_interrupted",
            "offset_conflict", "unauthorized", "server_error", "integrity", "unknown",
        )
        if (reason !in known) return base
        return TransferFailure(reason, messageFor(reason))
    }

    private fun messageFor(kind: String): String = when (kind) {
        "rate_limited" -> "网关限流，稍后自动重试"
        "packet_loss" -> "连接中断（丢包/拥塞），将从断点续传"
        "timeout" -> "传输超时，将从断点续传"
        "offline" -> "连不上网关（离线或通道未起）"
        "too_large" -> "文件超过网关上限"
        // M-464 网关 `_REASONS` 的原句，逐字对齐（客户端只照抄，不改写）。
        "chain_superseded" -> "链路被新连接顶替，已从断点续传"
        "proxy_interrupted" -> "网关到节点的代理中断，将从断点续传"
        "offset_conflict" -> "续传位置不一致，已按服务端位置重试"
        "unauthorized" -> "身份失效，需要重新配对"
        "server_error" -> "网关内部错误"
        "integrity" -> "内容校验失败，需重新上传"
        else -> "上传失败"
    }

    /**
     * 一次分块 PUT 之后，控制流需要知道的事（A-391）。
     *
     * 把「发哪一块 / 从哪儿接着发」从 OkHttp 的具体调用里抽出来，是为了让断点续传的**控制流**
     * 能在 JVM 单测里被钉住：中断后必须从服务端报的 offset 接着发，绝不回 0、也绝不重发已入网关的字节。
     */
    sealed interface ChunkOutcome {
        /** 服务端收齐并落库，返回 media_id（唯一成功出口）。 */
        data class Done(val mediaId: String) : ChunkOutcome
        /** 这一块进了网关，服务端给的下一字节位置。 */
        data class Progress(val offset: Long) : ChunkOutcome
        /** 服务端位置与本地不一致，按服务端给的 offset 重发（不整包重来）。 */
        data class Conflict(val offset: Long) : ChunkOutcome
        /**
         * 连接断掉：[serverOffset] 是查到的服务端位置；null = 查不到，原地重发本块。
         * [reason] 是这次中断的归类（网关 `reason` 或 [classify] 的 kind），供埋点照抄，
         * 不再让 UI 只看到一句「连接反复中断」（M-465）。
         */
        data class Interrupted(val serverOffset: Long?, val reason: String? = null) : ChunkOutcome
    }

    /**
     * 一次上传的可观测事件（M-465）。纯数字 + 网关原因串，不携带内容/文件名 —— 直接进
     * diagnostics 快照，让客户端问题可自采诊断（进度/结果/原因）。
     *
     * phase：`start` / `chunk` / `retry` / `done` / `failed`。result：`in_progress` / `ok` / `failed`。
     */
    data class UploadEvent(
        val phase: String,
        val bytesSent: Long,
        val total: Long,
        val chunks: Int,
        val retries: Int,
        val result: String,
        val mediaId: String? = null,
        val reason: String? = null,
    )

    /** 终局原因的短标签：照抄 kind，绝不退回「连接反复中断」这类自编句子（M-465）。 */
    fun terminalMessage(kind: String?): String = when (kind) {
        "rate_limited" -> "网关限流，稍后自动重试"
        "packet_loss" -> "连接中断（丢包/拥塞），已暂停，稍后自动重试"
        "chain_superseded" -> "链路被新连接顶替，已暂停，稍后自动重试"
        "proxy_interrupted" -> "网关到节点的代理中断，已暂停，稍后自动重试"
        "timeout" -> "传输超时，已暂停，稍后自动重试"
        "offline" -> "连不上网关，已暂停，稍后自动重试"
        "too_large" -> "文件超过网关上限"
        "integrity" -> "内容校验失败，需重新上传"
        "unauthorized" -> "身份失效，需要重新配对"
        "server_error" -> "网关内部错误，稍后自动重试"
        else -> "上传失败，稍后自动重试"
    }

    /**
     * 断点续传的**控制流**（A-391 d/e）：从 [startOffset] 起逐块 [send]，直到 [send] 回 [ChunkOutcome.Done]。
     *
     * - [startOffset] 是服务端**已经**持有的字节数（`begin`/`status` 给的 offset）—— 所以重启/取消后
     *   从断点续，而不是回 0；
     * - [ChunkOutcome.Interrupted] 按服务端位置续；取不到就原地重发同一块（幂等，服务端 accept 重叠块）；
     * - 只有 [ChunkOutcome.Done] 才返回 —— 保证同一条消息只产生一个 media_id（不产生重复副本）。
     *
     * 纯控制流：不碰文件/网络/Android 类型，单测直接喂假 send 驱动。
     */
    suspend fun uploadLoop(
        startOffset: Long,
        total: Long,
        readChunk: (offset: Long, len: Int) -> ByteArray,
        send: suspend (offset: Long, data: ByteArray) -> ChunkOutcome,
        onEvent: (UploadEvent) -> Unit = {},
    ): String {
        var offset = startOffset.coerceIn(0L, total)
        var iterations = 0
        var consecutiveInterrupts = 0
        var chunks = 0
        var lastReason: String? = null
        onEvent(UploadEvent("start", offset, total, 0, 0, "in_progress"))
        // `iterations == 0` 让「服务端已收齐、只差落库」时也发一个 0 字节的收尾块去触发 finalize。
        while (offset < total || iterations == 0) {
            iterations++
            val end = minOf(total, offset + CHUNK_BYTES)
            val len = (end - offset).toInt().coerceAtLeast(0)
            val buf = if (len > 0) readChunk(offset, len) else ByteArray(0)
            when (val out = send(offset, buf)) {
                is ChunkOutcome.Done -> {
                    onEvent(UploadEvent("done", total, total, chunks + 1, consecutiveInterrupts, "ok", out.mediaId))
                    return out.mediaId
                }
                is ChunkOutcome.Progress -> {
                    offset = out.offset
                    consecutiveInterrupts = 0
                    chunks++
                    onEvent(UploadEvent("chunk", offset, total, chunks, 0, "in_progress"))
                }
                is ChunkOutcome.Conflict -> {
                    offset = out.offset
                    consecutiveInterrupts = 0
                    chunks++
                    onEvent(UploadEvent("chunk", offset, total, chunks, 0, "in_progress"))
                }
                is ChunkOutcome.Interrupted -> {
                    // 链路反复断：原地重发本块（幂等），但连断到上限就抛出去，别在 NonCancellable
                    // 的 dispatch 里永不返回（A-391）。
                    consecutiveInterrupts++
                    if (out.reason != null) lastReason = out.reason
                    if (consecutiveInterrupts >= MAX_CONSECUTIVE_INTERRUPTS) {
                        onEvent(
                            UploadEvent(
                                "failed", offset, total, chunks, consecutiveInterrupts, "failed",
                                reason = lastReason,
                            ),
                        )
                        // 照抄归类（网关 reason / 传输 kind），不再自编「连接反复中断」（M-465）。
                        throw GatewayException(terminalMessage(lastReason), 0, lastReason)
                    }
                    onEvent(
                        UploadEvent("retry", offset, total, chunks, consecutiveInterrupts, "in_progress", reason = out.reason),
                    )
                    offset = out.serverOffset ?: offset
                }
            }
        }
        onEvent(UploadEvent("failed", offset, total, chunks, consecutiveInterrupts, "failed", reason = lastReason))
        throw GatewayException(terminalMessage(lastReason), 0, lastReason)
    }
}
