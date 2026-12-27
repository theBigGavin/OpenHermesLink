package cd.hermes.hermeslink

import android.util.Log
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/*
 * 媒体取用这一块从 Link.kt 搬出来（体量棘轮：Link.kt 只许变小）。
 *
 * 自成一体：URL 重签 → 带进度与停顿看门狗的读取 → 附件落盘。发送/接收路径都不碰它，
 * 只有取媒体（气泡图片、附件、缩略图）经这里走。搬过来的成员只读 `server` / `usingDirect`
 * / `activeEndpoint` 和应用上下文，因此能整体搬走而不改调用点（`Link.fetchMedia(...)` 等）。
 */

private const val TAG = "HermesLink"

/** How long a media download may take. A 2 MB picture on a thin uplink needs minutes, not seconds. */
/** No bytes for this long means the transfer is dead, whatever the socket timeout thinks. */
private const val MEDIA_STALL_MS = 30_000L

private const val MEDIA_READ_TIMEOUT_S = 120L
private const val MEDIA_CALL_TIMEOUT_S = 300L

/**
 * The URL to actually fetch a picture from — the endpoint this App is dialling.
 *
 * The URL in the message stays canonical (signed on the gateway's public origin, so a share link
 * keeps working); only the fetch is re-homed, so sharing is unaffected. The base is the endpoint
 * **in use** (`activeEndpoint`), not the configured `server`: the latter can itself be a direct
 * leg, in which case the public-origin URL has no configured twin and the picture silently went
 * through the tunnel (see [mediaFetchUrl]).
 */
fun Link.mediaUrl(url: String?): String? {
    val endpoint = activeEndpoint.value.ifBlank {
        appCtxOrNull()?.let { secureStore(it).server } ?: server
    }
    val out = mediaFetchUrl(url, endpoint)
    // Which origin a picture is actually fetched from — the only way to tell "the rewrite
    // happened" apart from "Coil fetched it anyway" (both looked identical on screen).
    Log.d(TAG, "media fetch endpoint=$endpoint $url -> $out")
    return out
}

/**
 * Read a media body, reporting the byte count as it arrives, and failing when it STOPS arriving.
 *
 * Measured on a poor link: a 1.8 MB picture delivered 265,793 bytes and then nothing for ten
 * minutes - no IOException, no read timeout, no cache entry, and the bubble simply stayed blank
 * forever. OkHttp's read timeout did not fire on a stalled body here, so the stall is detected by a
 * watchdog on the byte counter and turned into an ordinary failure the caller can retry.
 */
private fun Link.readWithProgress(body: okhttp3.ResponseBody?, call: okhttp3.Call): ByteArray? {
    if (body == null) return null
    val total = body.contentLength()
    val started = System.currentTimeMillis()
    val lastByteAt = java.util.concurrent.atomic.AtomicLong(System.currentTimeMillis())
    val out = java.io.ByteArrayOutputStream(if (total in 1..8_000_000) total.toInt() else 64 * 1024)
    val buf = ByteArray(32 * 1024)
    var read = 0L
    var nextMark = 256L * 1024
    val stream = body.byteStream()
    val watchdog = Thread {
        // The download's `finally` interrupts this thread, so the exit path must be an ordinary
        // return: an InterruptedException escaping a raw Thread's run() is an uncaught exception,
        // and Android turns that into a FATAL EXCEPTION that takes the whole process down
        // (measured: pid 2679 died mid-gate at Link.kt:261 the moment a picture finished, the app
        // fell back to the launcher and two image gates reported "no picture on screen").
        try {
            while (true) {
                Thread.sleep(2_000)
                if (System.currentTimeMillis() - lastByteAt.get() > MEDIA_STALL_MS) {
                    Log.w(TAG, "media stalled at $read/$total after ${MEDIA_STALL_MS}ms without bytes; cancelling the call")
                    // `Call.cancel()` is the supported way to break a blocked body read; closing the
                    // stream from another thread did nothing on this platform (measured: the read
                    // stayed blocked and the watchdog's message was the last line for minutes).
                    runCatching { call.cancel() }
                    return@Thread
                }
            }
        } catch (_: InterruptedException) {
            // Woken on purpose: the body is done (or the call was cancelled). Nothing to report.
        }
    }.apply { isDaemon = true; start() }
    try {
    stream.use { input ->
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            lastByteAt.set(System.currentTimeMillis())
            out.write(buf, 0, n)
            read += n
            if (read >= nextMark) {
                val secs = ((System.currentTimeMillis() - started) / 1000.0).coerceAtLeast(0.001)
                Log.d(TAG, "media progress $read/$total (${(read / 1024 / secs).toInt()} KB/s)")
                nextMark += 256L * 1024
            }
        }
    }
    } finally {
        watchdog.interrupt()
    }
    val secs = ((System.currentTimeMillis() - started) / 1000.0).coerceAtLeast(0.001)
    Log.d(TAG, "media bytes $read/$total in ${(secs * 1000).toInt()}ms (${(read / 1024 / secs).toInt()} KB/s)")
    return out.toByteArray()
}

private object MediaEvents : okhttp3.EventListener() {
    private val started = java.util.concurrent.ConcurrentHashMap<okhttp3.Call, Long>()

    private fun log(call: okhttp3.Call, what: String) {
        val t0 = started.getOrPut(call) { System.currentTimeMillis() }
        Log.d(TAG, "media ${System.currentTimeMillis() - t0}ms $what ${call.request().url.encodedPath}")
    }

    override fun callStart(call: okhttp3.Call) { log(call, "callStart") }
    override fun connectStart(call: okhttp3.Call, inetSocketAddress: java.net.InetSocketAddress, proxy: java.net.Proxy) = log(call, "connectStart")
    override fun secureConnectEnd(call: okhttp3.Call, handshake: okhttp3.Handshake?) = log(call, "tlsDone")
    override fun requestHeadersEnd(call: okhttp3.Call, request: okhttp3.Request) = log(call, "headersSent")
    override fun responseHeadersStart(call: okhttp3.Call) = log(call, "responseStart")
    override fun responseBodyStart(call: okhttp3.Call) = log(call, "bodyStart")
    override fun responseBodyEnd(call: okhttp3.Call, byteCount: Long) = log(call, "bodyEnd $byteCount")
    override fun callEnd(call: okhttp3.Call) { log(call, "callEnd"); started.remove(call) }
    override fun callFailed(call: okhttp3.Call, ioe: java.io.IOException) {
        Log.w(TAG, "media failed after ${System.currentTimeMillis() - (started[call] ?: System.currentTimeMillis())}ms ${call.request().url.encodedPath}: ${ioe.javaClass.simpleName}: ${ioe.message}")
        started.remove(call)
    }
}

/**
 * The HTTP client used for media: the API's pinned trust. On the direct path the media origin
 * is the IP listener with a self-signed certificate, and a stock OkHttp client refuses it —
 * which is why Coil is wired to this client too (images stopped rendering when fetches moved
 * to the direct origin, measured on the emulator).
 */
/** media id -> (signed url, expiry epoch seconds). Grants are short-lived by design. */
private val mediaGrants = java.util.concurrent.ConcurrentHashMap<String, Pair<String, Long>>()

private val mediaIdRe = Regex("/m/([A-Za-z0-9_-]{1,64})")

/**
 * Rewrite a `/m/<id>` URL with a fresh signature.
 *
 * Media links expire after 24h (a leaked one used to work forever), while the URL baked into a
 * message is the one issued at send time. Everything that loads media goes through the media
 * OkHttp client, so this is the single place that keeps them working: cache a grant until just
 * before it expires, otherwise ask the gateway for a new one.
 */
internal fun Link.freshMediaUrl(raw: String, force: Boolean = false): String {
    val id = mediaIdRe.find(raw)?.groupValues?.getOrNull(1) ?: return raw
    val now = System.currentTimeMillis() / 1000
    if (!force) {
        mediaGrants[id]?.let { (url, exp) -> if (exp - 60 > now) return url }
        // A URL a message carries is already signed (24 h TTL). Reuse that grant while it is still
        // fresh instead of asking the gateway: the media may be deliberately pointed at the staging
        // *direct* leg while the API leg (the tunnel) is unreachable, and a round-trip there would
        // stall the whole fetch (A-342). The gateway re-signs on 403 if the grant was rotated.
        if (reusableMediaGrant(raw, now)) return raw
    }
    val ctx = appCtxOrNull() ?: return raw
    val store = SecureStore(ctx)
    val direct = store.directServer.trim().removeSuffix("/")
    val pins = if (direct.isNotBlank() && store.server.trimEnd('/') == direct) directPinsOr(store) else emptyList()
    val grant = GatewayApi(store.server, store.authToken, pins = pins).mediaUrlSync(id) ?: return raw
    // Keep the host the caller asked for, borrow only the signature. The gateway signs onto
    // its PUBLIC origin, and for an APK the caller deliberately points at the direct endpoint:
    // returning the public URL sent an 18 MB download through the Cloudflare tunnel, where it
    // failed outright (measured: the tunnel answers 000 for that path while the direct host
    // serves all 18563121 bytes).
    val fresh = applyMediaGrant(raw, grant.first)
    mediaGrants[id] = fresh to grant.second
    return fresh
}

fun Link.mediaClient(): okhttp3.OkHttpClient {
    // A picture fetched from the direct origin must not stay invisible when that origin is the one
    // that is broken (a dead listener, a certificate the pin no longer matches): the same bytes are
    // one hop away on the public origin. Measured failure mode: the app rewrote the URL to the
    // direct listener, the fetch produced nothing, and the bubble showed an empty box with no error
    // anywhere. The fallback is an interceptor, so it also covers file downloads that share it.
    val signer = okhttp3.Interceptor { chain ->
        val request = chain.request()
        if (!request.url.encodedPath.startsWith("/m/")) return@Interceptor chain.proceed(request)
        val signed = freshMediaUrl(request.url.toString())
        val response = chain.proceed(request.newBuilder().url(signed).build())
        if (response.code != 403) return@Interceptor response
        // Expired between issue and fetch (or the key rotated): re-sign once, then give up.
        response.close()
        val retried = freshMediaUrl(request.url.toString(), force = true)
        if (retried == signed) return@Interceptor response
        chain.proceed(request.newBuilder().url(retried).build())
    }
    val fallback = okhttp3.Interceptor { chain ->
        val request = chain.request()
        try {
            chain.proceed(request)
        } catch (io: java.io.IOException) {
            val publicBase = appCtxOrNull()?.let { secureStore(it).server } ?: server
            val alt = publicOriginUrl(request.url.toString(), publicBase)
            if (alt == null) {
                Log.w(TAG, "media fetch failed and has no public twin: ${request.url} (${io.message})")
                throw io
            }
            // Both attempts and the reason, so a report can tell "direct failed, public worked"
            // apart from "nothing worked" without guessing from an empty bubble.
            Log.w(TAG, "media fetch direct failed (${io.javaClass.simpleName}: ${io.message}); retrying $alt")
            try {
                chain.proceed(request.newBuilder().url(alt).build())
            } catch (second: java.io.IOException) {
                Log.e(TAG, "media fetch failed on both origins for $alt (${second.message})")
                throw second
            }
        }
    }
    // Composite trust, and the pin comes from the store rather than from `activePin`: the image
    // loader is built during Application.onCreate, before any connection attempt has decided
    // which endpoint wins (that ordering is what made the first attempt render nothing).
    val ctx = appCtxOrNull()
    val pins = ctx?.let { directPinsOr(secureStore(it)) } ?: listOf(PinnedTls.DEFAULT_PIN)
    // A 2048x2048 screenshot is 1.8 MB; over a slow tunnel that outlives the 30 s read timeout the
    // REST client uses, and the picture then fails with `SocketTimeoutException: timeout` while the
    // API stays perfectly healthy (measured on the owner's logo: the box was laid out, no pixels).
    // Downloads therefore get their own, much longer ceiling.
    return PinnedTls.compositeClient(Http.rest(), pins).newBuilder()
        .readTimeout(MEDIA_READ_TIMEOUT_S, java.util.concurrent.TimeUnit.SECONDS)
        .writeTimeout(MEDIA_READ_TIMEOUT_S, java.util.concurrent.TimeUnit.SECONDS)
        .callTimeout(MEDIA_CALL_TIMEOUT_S, java.util.concurrent.TimeUnit.SECONDS)
        // HTTP/1.1 for media on purpose. The phase trail showed a 1.8 MB body open at 3.5 s and then
        // never finish (no bytes counted, no timeout, minutes later) on HTTP/2, while the same URL
        // answers in 0.3 s from the server itself - a stalled h2 flow-control window looks exactly
        // like that. Media is one request per file; there is nothing to gain from multiplexing.
        .protocols(listOf(okhttp3.Protocol.HTTP_1_1))
        // Signer first: it rewrites /m/ URLs to a fresh signed grant, so the fallback below
        // (and the server) always see a URL that can actually be served.
        .addInterceptor(signer)
        .addInterceptor(fallback)
        // Phase-level trail for media requests: a stalled body is invisible otherwise (measured:
        // a 1.8 MB picture neither completed nor timed out for six minutes, with no IOException
        // anywhere). One line per phase is cheap and answers "where did it stop".
        .eventListener(MediaEvents)
        .build()
}

/**
 * A scope for the blocking half of a media fetch.
 *
 * The fetch must be boundable *from the outside*: `call.cancel()` cannot interrupt every place
 * `call.execute()` can block (a stalled TLS handshake, or the signer interceptor's own gateway
 * call), so a watchdog that only cancels the call leaves the coroutine blocked well past the
 * place the user can see (measured A-342: the 30 s cancel was logged, then no `media bytes failed`
 * and no failure label within the gate's 60 s window). Running the blocking work on its own scope
 * lets [fetchMedia] give up on time regardless of where it is stuck.
 */
private val mediaFetchScope = kotlinx.coroutines.CoroutineScope(
    kotlinx.coroutines.SupervisorJob() + Dispatchers.IO
)

/** Bytes of a media file over the same client (and pin) the API uses. */
suspend fun Link.fetchMedia(url: String?): ByteArray? = withContext(Dispatchers.IO) {
    val resolved = mediaUrl(url) ?: return@withContext null
    val started = System.currentTimeMillis()
    // A fetch that never answers must fail, not hang: otherwise the bubble sits in its placeholder
    // forever with no failure state (measured A-342 through the tunnel — neither a response nor an
    // error, so the user could only stare). OkHttp's read timeout does not fire reliably on this
    // platform (that is why `readWithProgress` exists for a stalled body), so the bound is enforced
    // actively. Only the wait for a *response* is bounded: a transfer that is producing bytes is
    // `readWithProgress`'s job, so a slow-but-alive 2 MB picture is not cut off.
    val responseSeen = java.util.concurrent.atomic.AtomicBoolean(false)
    val currentCall = java.util.concurrent.atomic.AtomicReference<okhttp3.Call?>(null)
    val fetch = mediaFetchScope.async { runFetchMedia(resolved, started, responseSeen, currentCall) }
    withTimeoutOrNull(MEDIA_STALL_MS) {
        while (!responseSeen.get() && !fetch.isCompleted) delay(100)
    }
    if (!responseSeen.get() && !fetch.isCompleted) {
        // Both a stalled transfer and a blocked signer land here; either is "no response within the
        // bound", which the caller must render as the ordinary failure state (retryable), not as an
        // eternal placeholder.
        Log.w(TAG, "media fetch produced no response in ${MEDIA_STALL_MS}ms; failing $resolved")
        runCatching { currentCall.get()?.cancel() }
        fetch.cancel()
        return@withContext null
    }
    fetch.await()
}

/** The blocking fetch, on [mediaFetchScope]; sets [responseSeen] the moment response headers arrive. */
private fun Link.runFetchMedia(
    resolved: String,
    started: Long,
    responseSeen: java.util.concurrent.atomic.AtomicBoolean,
    currentCall: java.util.concurrent.atomic.AtomicReference<okhttp3.Call?>,
): ByteArray? = runCatching {
    val call = mediaClient().newCall(okhttp3.Request.Builder().url(resolved).build())
    currentCall.set(call)
    call.execute().use { resp ->
        responseSeen.set(true)
        // Stream with progress instead of `body.bytes()`: a stalled read is indistinguishable from
        // a slow one without a byte count, and this also stops a 2 MB picture from allocating two
        // full buffers.
        val body = if (resp.isSuccessful) readWithProgress(resp.body, call) else null
        Log.d(
            TAG,
            "media bytes ${resp.code} ${body?.size ?: 0}B in ${System.currentTimeMillis() - started}ms $resolved",
        )
        body
    }
}.onFailure { Log.w(TAG, "media bytes failed for $resolved: ${it.javaClass.simpleName}: ${it.message}") }
    .getOrNull()

/**
 * 同一 URL 的附件下载串行化（#374 家族）：气泡一出现后台预取、用户随即点「打开/另存为」会同时落到
 * 这里。两个调用各写同一个 `<target>.part` 会把文件拼坏，也会把同一份文件下两遍。锁住之后第二个
 * 调用等第一个落地，直接命中缓存（不再走网络）。与 [MediaCache] 的 per-url 锁同一个理由。
 */
private val attachmentLocks = java.util.concurrent.ConcurrentHashMap<String, kotlinx.coroutines.sync.Mutex>()

/**
 * Download an attachment into our cache so another app can open it (report §9-3).
 *
 * The bubble used to fire `ACTION_VIEW` at `https://…/m/<id>` with the file's mime type. No
 * viewer accepts a remote https URI for `application/pdf`, the resolution threw
 * `ActivityNotFoundException`, and that exception was swallowed — so a tap did nothing at all
 * (measured on the owner's phone: "点了文件气泡，文件打不开"). A file has to be local and
 * handed over as a `content://` URI with a read grant.
 *
 * M-457：[onProgress] 从**实际读到的字节数**回调（`received` 已含续传起点，`total` 为 0 表示
 * 服务端没给长度）—— 气泡的进度圈/百分比取的就是这里，不是无限转圈。
 */
suspend fun Link.openAttachment(
    url: String,
    name: String,
    mime: String?,
    onProgress: ((received: Long, total: Long) -> Unit)? = null,
): Result<java.io.File> =
    withContext(Dispatchers.IO) {
        val mutex = attachmentLocks.getOrPut(url) { kotlinx.coroutines.sync.Mutex() }
        mutex.withLock {
            runCatching {
                val ctx = appCtxOrNull() ?: error("no app context")
                val dir = java.io.File(ctx.cacheDir, "attachments").apply { mkdirs() }
                // 用 media id 做前缀：同名不同附件不会互相覆盖，已下过的不再走网络。
                // 原来每次点都 fetchMedia + 覆盖写，同一份 10MB 文件点三次就下三次。
                val id = MediaCache.key(url)
                val file = java.io.File(
                    dir,
                    (id?.let { "$it-" } ?: "") + sanitizeAttachmentName(name),
                )
                if (file.isFile && file.length() > 0) {
                    Diagnostics.note("attachment.cache_hit", "$name ${file.length()} B")
                    // 命中也要报一次"满进度"：切回会话时进度圈立刻收成成品，不会停在 0%。
                    onProgress?.invoke(file.length(), file.length())
                    return@runCatching file
                }
                downloadToFileWithResume(url, file, onProgress)
                Diagnostics.note("attachment.downloaded", "$name ${file.length()} B")
                file
            }
        }
    }

/**
 * A-382：收到的附件最多多大仍被自动拉进缓存。超过它只保留"点开时再下"，避免一条大视频在收
 * 到的那一刻就吃满流量；0（服务端没给 size）按"小"处理，等于旧行为（收到就下）。
 */
internal const val ATTACHMENT_PREFETCH_MAX_BYTES = 64L * 1024 * 1024

/** 该附件是否值得在收到时就下进 cacheDir/attachments（判据的可单测部分）。 */
internal fun shouldPrefetchAttachment(size: Long): Boolean =
    size <= 0L || size <= ATTACHMENT_PREFETCH_MAX_BYTES

/**
 * A-382：把**收到的**附件拉进 [openAttachment] 用的同一个 `cacheDir/attachments`（存储页的
 * "附件缓存"行量的正是它），使"收到 N 个附件"在存储页上变成真实的 N 字节，而不是恒为 0。
 *
 * 由来：以前的附件字节只有当用户在气泡上点"打开/另存为"时才落到这里，正常浏览收件箱
 * （尤其视频/文档）从不落盘 —— 所以 owner 收到很多视频/图片，存储页的附件行一直是 0。图片
 * 走的是另一条（[MediaCache] / `cacheDir/image_cache`，早已在收）；这里补的是非图片附件。
 *
 * 幂等：复用 [openAttachment] 的 `<media id>-<名>` 命名与缓存命中判断，重复调用不再走网络。
 * 返回落盘字节数（0=跳过/失败，不抛）。
 */
suspend fun Link.prefetchAttachment(url: String, name: String, mime: String?, size: Long): Long {
    if (!shouldPrefetchAttachment(size)) return 0L
    return openAttachment(url, name, mime).getOrNull()?.length() ?: 0L
}

/** 附件下载最多重试几次（每次从已落地的半截文件续传，不是从 0）。 */
private const val MEDIA_RESUME_ATTEMPTS = 4

/**
 * 下载附件到 [target]，带断点续传（A-377）。
 *
 * 半截文件落 `<target>.part`：连接断在 70% 时保留，重试带 `Range: bytes=<len>-` 从断点接上
 * （服务端 206 接着写、200 从头重来——[MediaResume.keptBytes]）。全部尝试都失败时抛
 * [GatewayException]，其 message 是 [MediaResume] 归好类的可读原因（限流/丢包/超时/离线），
 * 而不是「下载失败」四个字。
 */
internal fun Link.downloadToFileWithResume(
    url: String,
    target: java.io.File,
    onProgress: ((received: Long, total: Long) -> Unit)? = null,
): java.io.File {
    val resolved = mediaUrl(url) ?: error("no media url")
    val partial = java.io.File(target.parentFile, target.name + ".part")
    var last: MediaResume.TransferFailure? = null
    for (attempt in 0 until MEDIA_RESUME_ATTEMPTS) {
        val startAt = if (partial.isFile && partial.length() > 0) partial.length() else 0L
        val rb = okhttp3.Request.Builder().url(resolved)
        MediaResume.rangeHeader(startAt)?.let { rb.header("Range", it) }
        try {
            mediaClient().newCall(rb.build()).execute().use { resp ->
                if (resp.code == 416) {
                    // 本地半截比服务端还长（服务端换过文件/被截断）：丢掉重来。
                    Log.w(TAG, "attachment resume rejected (416) at ${partial.length()}B; restarting")
                    partial.delete()
                } else if (!resp.isSuccessful) {
                    val reason = resp.body?.string().orEmpty()
                    val f = MediaResume.classifyWithReason(resp.code, errorReason(reason), null)
                    last = f
                    if (!f.kind.let { it == "rate_limited" || it == "packet_loss" || it == "timeout" || it == "offline" || it == "server_error" }) {
                        throw GatewayException(f.message, resp.code)
                    }
                } else {
                    val append = MediaResume.isPartial(resp.code)
                    val body = resp.body
                    if (body == null) {
                        last = MediaResume.classify(0, java.io.EOFException("empty body"))
                    } else {
                        // 逐块写而不是 `copyTo`：进度要的是真实读到的字节数（#373）。续传时
                        // `startAt` 是已落地的半截长度，`total` 是它在服务端总量里的位置。
                        val startAt = if (append && partial.isFile) partial.length() else 0L
                        val clen = body.contentLength()
                        val total = if (clen > 0) startAt + clen else 0L
                        java.io.FileOutputStream(partial, append).use { out ->
                            body.byteStream().use { input ->
                                val buf = ByteArray(32 * 1024)
                                var done = startAt
                                while (true) {
                                    val n = input.read(buf)
                                    if (n < 0) break
                                    out.write(buf, 0, n)
                                    done += n
                                    onProgress?.invoke(done, total)
                                }
                            }
                        }
                        if (!partial.renameTo(target)) {
                            partial.copyTo(target, overwrite = true)
                            partial.delete()
                        }
                        Diagnostics.note(
                            "attachment.downloaded",
                            "${target.name} ${target.length()} B try=$attempt partial=$append",
                        )
                        return target
                    }
                }
            }
        } catch (io: java.io.IOException) {
            val f = MediaResume.classify(0, io)
            last = f
            Log.w(TAG, "attachment download failed (${f.kind}): ${io.message}; will resume at ${partial.length()}")
        }
        // 间隔一下再续传，给拥塞链路一个喘息窗口（丢包往往是瞬时的）。
        if (attempt + 1 < MEDIA_RESUME_ATTEMPTS) runCatching { Thread.sleep(300L * (attempt + 1)) }
    }
    throw GatewayException(last?.message ?: "下载失败", 0)
}

/** 网关错误体里的 `reason` 字段（若有）；没有就 null，交给 [MediaResume.classify] 按码归类。 */
private fun errorReason(body: String): String? = runCatching {
    org.json.JSONObject(body).optString("reason").ifBlank { null }
}.getOrNull()
