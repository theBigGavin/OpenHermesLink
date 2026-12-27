package cd.hermes.hermeslink

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * The last failure that a user could actually report.
 *
 * Without this, a per-frame exception is only visible in logcat — which nobody has on a phone. The
 * Settings screen shows the tail of it, so "nothing new arrives" can be diagnosed from a screenshot
 * instead of a blind rebuild.
 */
object Diagnostics {
    @Volatile var lastFrameError: String? = null
        private set
    @Volatile var lastFrameAt: Long = 0
        private set

    fun frameFailed(error: Throwable) {
        lastFrameError = "${error::class.java.simpleName}: ${error.message}"
        lastFrameAt = System.currentTimeMillis()
    }

    @Volatile var lastSilenceMs: Long = 0
        private set

    fun socketSilent(silentForMs: Long) {
        lastSilenceMs = silentForMs
    }

    /** Set by every `pong`: proof that the keepalive round trip works right now. */
    @Volatile var lastPongAt: Long = 0
        private set

    fun pong() {
        lastPongAt = System.currentTimeMillis()
    }

    /** Set by each successful catch-up poll — proves the fallback path actually runs. */
    @Volatile var lastPollAt: Long = 0
        private set

    fun pollOk() {
        lastPollAt = System.currentTimeMillis()
    }

    /**
     * 真实故障：只有这里的内容可以当成"出错了"来读。
     *
     * 曾经 pong / poll 这些"还活着"的证据也塞在同一个字符串里，而快照把它放在 `lastFailure` 下 ——
     * 于是一份完全健康的报告读起来像"最后失败：pong 15s ago"（owner 的 0.7.25/328 真机快照，
     * 2026-11-01）。健康证据和故障混在一起，报障的人先被关键词误导。
     */
    fun failures(): String? {
        val parts = mutableListOf<String>()
        lastFrameError?.let { parts += "$it (${(System.currentTimeMillis() - lastFrameAt) / 1000}s ago)" }
        return parts.takeIf { it.isNotEmpty() }?.joinToString(" · ")
    }

    /** 存活证据（pong / poll / 静默后重连）：出现即正常，不是失败。 */
    fun health(): String? {
        val parts = mutableListOf<String>()
        if (lastSilenceMs > 0) parts += "socket was silent for ${lastSilenceMs / 1000}s (reconnected)"
        if (lastPongAt > 0) parts += "pong ${(System.currentTimeMillis() - lastPongAt) / 1000}s ago"
        if (lastPollAt > 0) parts += "poll ${(System.currentTimeMillis() - lastPollAt) / 1000}s ago"
        return parts.takeIf { it.isNotEmpty() }?.joinToString(" · ")
    }

    /** Both halves, for the one-line panel the settings screen and the perf report show. */
    fun summary(): String? = listOfNotNull(failures(), health()).takeIf { it.isNotEmpty() }?.joinToString(" · ")

    // ------------------------------------------------------------------ structured snapshot

    /**
     * Bump when a consumer would break: a renamed/removed key, or a unit change.
     */
    const val SCHEMA = 1

    /**
     * `diagnostics v1` — everything a report needs, in ONE versioned object.
     *
     * The reason this exists instead of more rows on the debug panel: three separate complaints each
     * made me add two or three bespoke readings (insets, clock skew, element sizes, storage, tap
     * coordinates) that only lived inside a debug build. That is patching, and it left the shipped
     * app unable to explain itself. Now the readings are collected ALWAYS, embedded in every
     * diagnostics message (release builds included), and the debug panel renders the same object so
     * the two can never disagree.
     *
     * Numbers only: no message text, no tokens, no file contents.
     */
    fun snapshot(ctx: Context?): JSONObject {
        val o = JSONObject()
        o.put("v", SCHEMA)

        o.put("build", JSONObject().apply {
            put("name", BuildConfig.VERSION_NAME)
            put("code", BuildConfig.VERSION_CODE)
            put("uiDebug", BuildConfig.UI_DEBUG)
        })

        o.put("link", JSONObject().apply {
            put("state", Link.state.value.name)
            put("node", UiDebug.chatNode)
            put("clockOffsetMs", Link.serverTimeOffsetMs)
            put("contacts", Link.contacts.size)
            put("typing", UiDebug.chatTyping)
            failures()?.let { put("lastFailure", it) }
            health()?.let { put("health", it) }
        })

        o.put("chat", JSONObject().apply {
            put("node", UiDebug.chatNode)
            put("profile", UiDebug.chatProfile)
            put("rows", UiDebug.chatRows)
            put("outbox", UiDebug.chatOutbox)
            put("lastSeq", UiDebug.chatLastSeq ?: JSONObject.NULL)
            put("lastAtMs", UiDebug.chatLastAtMs ?: JSONObject.NULL)
            put("coldStart", coldStart())
            // M-1315：七个交互环节的耗时读数（list_load…send_to_deliver，见 UiPerf 的口径表）。
            put("uiPerf", UiPerf.snapshot())
            val trace = JSONArray()
            traceLines().forEach { trace.put(it) }
            put("trace", trace)
            put("scroll", JSONObject().apply {
                put("first", UiDebug.scrollFirst ?: -1)
                put("last", UiDebug.scrollLast ?: -1)
                put("total", UiDebug.scrollTotal)
                put("offsetPx", UiDebug.scrollOffset)
                put("followLocked", UiDebug.scrolledAway)
                // 视口模型：mode=TAIL/FREE、seen=已看过的 seq、newer=「↓ N」的 N、tailPx=离底距离
                put("mode", UiDebug.scrollMode)
                put("seenSeq", UiDebug.scrollSeenSeq)
                put("newerBelow", UiDebug.scrollNewerBelow)
                put("tailPx", UiDebug.scrollTailDistance)
            })
        })

        // Row identities: a seq and a sort key are what an ordering report is actually about.
        val rows = JSONArray()
        UiDebug.rowDetails.forEach { rows.put(it) }
        o.put("rows", rows)

        o.put("window", JSONObject().apply {
            put("probe", WindowProbe.report())
            put("quick", WindowProbe.quick())
        })

        // Layout is measured only in a debug build, so an empty array means "not measured", never
        // "nothing on screen".
        val layout = JSONArray()
        UiDebug.nodeSizes.forEach { (name, size) -> layout.put(JSONObject().put(name, size)) }
        o.put("layout", layout)

        val storage = JSONArray()
        if (ctx != null) {
            storageFacts(ctx).forEach { (name, value) -> storage.put(JSONObject().put(name, value)) }
        }
        o.put("storage", storage)

        UiDebug.lastTapPx?.let { (x, y) ->
            o.put("gesture", JSONObject().put("lastTapPx", JSONArray().put(x).put(y)))
        }

        // Feature-level outcomes. A feature that never reported shows as a gap rather than a blank.
        o.put("features", JSONObject().apply {
            put("miniApps", Link.miniApps.size)
            // 有多少个小程序 WebView 真的在跑：收起 ≠ 停止，这是"后台还有没有东西在耗电"的直接读数
            // （2026-10-31 owner：电池 2.5 小时耗尽，而界面上看不出后台留着什么）。
            put("miniWebViews", JSONObject().apply {
                put("open", MiniAppSession.entries.size)
                put("running", MiniAppSession.runningCount())
            })
            put("unread", Link.unreadTotal)
            // 气泡重组读数：`unchanged` 就是"内容没变却被重画一次"（owner 的"气泡反复刷新"）。
            BubbleRenderProbe.digest()?.let { put("bubbleRenders", it) }
            val reported = JSONObject()
            opsSnapshot().forEach { (k, v) -> reported.put(k, v) }
            put("lastOps", reported)
            // M-465: the attachment upload is a SEQUENCE (start → chunks → result), and a report
            // has to show progress, the retry count and — when it fails — the gateway's own
            // reason, not a client-side paraphrase. Structured (not a note string) so the fields
            // are machine-readable.
            uploadSnapshot()?.let { put("mediaUpload", it) }
            val missing = JSONArray()
            knownGaps.forEach { missing.put(it) }
            put("notInstrumented", missing)
        })
        return o
    }

    // ------------------------------------------------------------------ render trace

    /**
     * The last N renders of the chat screen: elapsed ms since the chat opened, and what the list
     * actually contained.
     *
     * A point-in-time snapshot cannot show "one bubble painted, then 200 arrived" — that is a
     * sequence, and it is exactly the shape of the owner's report ("打开聊天先显示我最后发的气泡，然后
     * 才刷屏加载完整对话"). Bounded on purpose: 40 entries is a few seconds of history, not a log.
     */
    private val renderTrace = java.util.concurrent.ConcurrentLinkedDeque<String>()
    private const val TRACE_LIMIT = 40

    @Volatile private var chatEnteredAtMs: Long = 0
    @Volatile var coldStartFirstRows: Int = -1
        private set
    @Volatile var coldStartSeededAtMs: Long = 0
        private set

    fun chatEntered(profile: String) {
        chatEnteredAtMs = System.currentTimeMillis()
        UiPerf.chatEntered()
        coldStartFirstRows = -1
        coldStartSeededAtMs = 0
        renderTrace.clear()
        renderTrace.addLast("0ms enter $profile")
    }

    fun rendered(rows: Int, outbox: Int, timeline: Int, lastSeq: Long?) {
        if (chatEnteredAtMs <= 0) return
        val elapsed = System.currentTimeMillis() - chatEnteredAtMs
        if (coldStartFirstRows < 0) coldStartFirstRows = timeline
        val line = "${elapsed}ms rows=$rows outbox=$outbox timeline=$timeline lastSeq=${lastSeq ?: "-"}"
        renderTrace.addLast(line)
        while (renderTrace.size > TRACE_LIMIT) renderTrace.pollFirst()
        if (coldStartSeededAtMs == 0L && rows > 0) coldStartSeededAtMs = elapsed
    }

    internal fun traceLines(): List<String> = renderTrace.toList()

    /** The cold start as three numbers: first paint, when the first page landed, and the gap. */
    fun coldStart(): org.json.JSONObject = org.json.JSONObject().apply {
        put("firstRows", coldStartFirstRows)
        put("seededAtMs", coldStartSeededAtMs)
        put("entries", renderTrace.size)
    }

    /**
     * Per-feature "last operation" notes, so a report can say what the feature actually did.
     *
     * This is the extension point the coverage rule needs: a feature that wants to be debuggable
     * registers its outcome here (`Diagnostics.note("media.upload", "ok 240 KB 1.2s")`) instead of
     * adding bespoke fields to the panel. Features that have never called it show up as gaps.
     */
    private val ops = java.util.concurrent.ConcurrentHashMap<String, String>()

    fun note(feature: String, detail: String) {
        ops[feature] = detail
    }

    // ------------------------------------------------------------------ media.upload (M-465)

    /**
     * The last attachment-upload event: start / bytes / result / reason, in ONE versioned shape.
     *
     * `media.upload` used to be a blind spot — a failed picture upload surfaced as a bare
     * "连接反复中断（5 次）" with no progress, no chunk size and no failure attribution, so a
     * client-side problem could not be self-diagnosed from the diagnostics message. The numbers
     * are always collected (release builds included) once an upload runs.
     */
    @Volatile private var lastUpload: JSONObject? = null

    fun mediaUpload(e: MediaResume.UploadEvent) {
        lastUpload = JSONObject().apply {
            put("phase", e.phase)
            put("bytes", e.bytesSent)
            put("total", e.total)
            put("chunks", e.chunks)
            put("retries", e.retries)
            put("result", e.result)
            put("mediaId", e.mediaId ?: JSONObject.NULL)
            // The gateway's word when it gave one (rate_limited / too_large / integrity …); a
            // classified transport kind otherwise. Never a client-side paraphrase.
            put("reason", e.reason ?: JSONObject.NULL)
            put("atMs", System.currentTimeMillis())
        }
        // Human line for the one-line panel, same numbers as the structured block.
        ops["media.upload"] = buildString {
            append(e.phase).append(' ').append(e.bytesSent).append('/').append(e.total).append("B")
            append(" chunks=").append(e.chunks).append(" retries=").append(e.retries)
            append(' ').append(e.result)
            if (!e.reason.isNullOrBlank()) append(" reason=").append(e.reason)
            if (!e.mediaId.isNullOrBlank()) append(" id=").append(e.mediaId)
        }
        // The hook has landed: a report must no longer claim this area is blind.
        gaps.remove("media.upload")
    }

    fun uploadSnapshot(): JSONObject? = lastUpload

    /** Areas that are still blind: named so a report cannot pretend to be complete. */
    // Seeded with the areas the coverage audit found blind: a report that omits an area must say so
    // instead of looking complete. Remove an entry when its hook lands (see the coverage reference).
    // `media.upload` was removed in M-465 when its hook landed.
    private val gaps = java.util.concurrent.CopyOnWriteArraySet(
        listOf("media.viewer", "cards", "notifications", "ssh.command", "miniapps.publish")
    )

    fun gap(feature: String) {
        gaps += feature
    }

    fun opsSnapshot(): Map<String, String> = ops.toSortedMap()

    val knownGaps: List<String> get() = gaps.sorted()

    /** The block that goes into the diagnostics message, with a header a human can scan. */
    fun render(ctx: Context?): String = runCatching {
        "-- snapshot v$SCHEMA --\n" + snapshot(ctx).toString(2)
    }.getOrElse { "-- snapshot v$SCHEMA --\n(unavailable: ${it.javaClass.simpleName})" }
}
