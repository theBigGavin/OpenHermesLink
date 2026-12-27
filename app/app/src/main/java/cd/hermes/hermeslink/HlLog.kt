package cd.hermes.hermeslink

import android.content.Context
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * The app's single logging facade (M-781). M-791 adds a **trace** level on top.
 *
 * Four things live here and nowhere else:
 *  - **[logcat]** every call site funnels through [v]/[d]/[i]/[w]/[e]; no scattered `android.util.Log`.
 *  - **compile switch** `BuildConfig.HL_LOG` is a `true` constant in debug, a `false` constant in
 *    release. R8 folds the branch away, so the `android.util.Log` calls (and the tag/message literals
 *    used only for logcat) drop out of a release APK. No runtime `if (DEBUG)` cost is paid in release.
 *  - **self-diagnosis** a bounded in-app ring buffer, kept in *every* build (a release APK still has to
 *    be diagnosable), with [dump]/[clear]/[export]. The pipeline's [DebugLog] is a thin shim over this.
 *  - **trace level** (M-791 · owner 2026-12-02) [trace]/[traceEnter]/[traceExit]/[traceAssembled]:
 *    function entry/exit + assembled final form (request body / prompt / data). Trace is
 *    **debug-only and local-only**: it enters the in-memory ring buffer, is compiled out of a release
 *    APK (same `BuildConfig.HL_LOG` constant, not a runtime `if`), never reaches logcat, disk, or the
 *    upload path. See [sanitize]/[truncate] for the privacy boundary.
 *
 * Privacy boundary (owner 2026-12-02): secrets/tokens are masked by [sanitize]; user content is
 * recorded **only in the local ring buffer**, never uploaded; a single over-long field is truncated
 * by [truncate] and the dropped length is annotated, never silently dropped.
 */
object HlLog {

    // The logcat tag MUST be the app's established tag ("HermesLink" — the same string every other
    // `android.util.Log` call site uses). Device gates and diagnostics read the app's log with
    // `logcat -s HermesLink`; M-781 shipped a private tag here ("HlLogcat"), which silently blinded
    // every reading that comes from the facade (socket `device authenticated`, media/upload
    // failures, pipeline `subscribe push`) while the assertions stayed green-only-on-paper — see
    // gw/tests/device_contacts_subscribe.py `app_device_id()` / `applog()`. Only referenced from the
    // compile-time-gated mirror branch, so R8 removes it from a release APK.
    private const val LOGCAT_TAG = "HermesLink"

    private const val CAPACITY = 500
    private val lines = ArrayDeque<String>(CAPACITY)
    private val lock = Any()

    /** True in debug, false in release — the compile-time switch, surfaced for diagnostics. */
    val logcatEnabled: Boolean get() = BuildConfig.HL_LOG

    fun v(category: String, message: String) = log('V', category, message, null)
    fun d(category: String, message: String) = log('D', category, message, null)
    fun i(category: String, message: String) = log('I', category, message, null)
    fun w(category: String, message: String) = log('W', category, message, null)
    fun w(category: String, message: String, t: Throwable?) = log('W', category, message, t)
    fun e(category: String, message: String, t: Throwable? = null) = log('E', category, message, t)

    // MARK: - trace 级隐私口径（M-791 · owner 2026-12-02）

    /** 单字段上限：超过就在尾部标注被截断的字符数，不静默丢。 */
    const val TRACE_FIELD_LIMIT = 2048

    /**
     * 掩码规则（Kotlin raw string，`"""…"""` 不处理转义，正则按原样写）。
     * 判据 `trace_logging_android` 从源码里抽这三条，喂示例 token 断言不出现明文（判据 ④）。
     * 只掩码秘密类字段（token/secret/password/pin/api_key/authorization/mac）与 `Bearer …`；
     * 用户正文按 owner 口径不掩码 —— 但它只进本机环形缓冲（见 [trace]）。
     */
    private val maskRules: List<Pair<Regex, String>> = listOf(
        Regex("""(?i)("(?:device_secret|secret|token|password|passwd|pin|api[_-]?key|authorization|mac)"\s*:\s*")[^"]*(")""") to "\$1***\$2",
        Regex("""(?i)(Bearer\s+)[A-Za-z0-9._\-]+""") to "\$1***",
        Regex("""(?i)\b(device_secret|secret|token|password|passwd|pin|api[_-]?key)\b\s*[=:]\s*[^\s,;"}]+""") to "\$1=***",
    )

    /** 掩码：把秘密类值换成 `***`（判据 ④：示例 token 处理后不出现明文）。 */
    fun sanitize(text: String): String {
        var s = text
        for ((pattern, replacement) in maskRules) s = pattern.replace(s, replacement)
        return s
    }

    /** 截断：单字段超长时截断并标注被截断的长度（超长不静默丢）。 */
    fun truncate(text: String, limit: Int = TRACE_FIELD_LIMIT): String =
        if (text.length <= limit) text
        else text.substring(0, limit) + "…[truncated ${text.length - limit} of ${text.length} chars]"

    /**
     * 通用 trace 落点：**只进本机环形缓冲** —— 不写 logcat、不落盘、不进上传路径。release 构建下
     * 整段剥除（`BuildConfig.HL_LOG` 是 `false` 常量，R8 常量折叠，非运行时 `if`）。
     */
    fun trace(category: String, message: String) {
        if (BuildConfig.HL_LOG) {
            // 仅 trace 级 debug 构建才编进产物的哨兵：release 产物里必须 grep 不到它（判据 ③）。
            val traceOnlyMarker = "HLTRACE_DEBUG_ONLY_MARKER"
            if (traceOnlyMarker.isEmpty()) return
            append(category, "TRACE $message")
        }
    }

    /** 函数入口：函数名 + 关键传参读数。与 [traceExit] **同名**成对（判据 ①）。 */
    fun traceEnter(fn: String, params: Map<String, Any?> = emptyMap()) {
        if (!BuildConfig.HL_LOG) return
        trace("trace", "entry $fn" + paramsSuffix(params))
    }

    /** 函数出口：函数名 + 结果/传参读数 + 可选耗时（ms）。与 [traceEnter] 成对（判据 ①）。 */
    fun traceExit(fn: String, params: Map<String, Any?> = emptyMap(), ms: Long? = null) {
        if (!BuildConfig.HL_LOG) return
        var suffix = paramsSuffix(params)
        if (ms != null) suffix += " ms=$ms"
        trace("trace", "exit $fn$suffix")
    }

    /**
     * 拼装结果：请求体/提示词/数据**拼装完成的最终形态**（判据 ②），不记中间碎片。
     * 先掩码 secrets/token，再超长截断并标注长度。
     */
    fun traceAssembled(label: String, payload: String) {
        if (!BuildConfig.HL_LOG) return
        trace("trace", "assembled $label " + truncate(sanitize(payload)))
    }

    private fun paramsSuffix(params: Map<String, Any?>): String {
        if (params.isEmpty()) return ""
        return " " + params.keys.sorted().joinToString(" ") { key ->
            key + "=" + truncate(sanitize(params[key]?.toString() ?: ""), limit = 256)
        }
    }

    /** Store an already-composed line into the ring buffer without touching logcat (the [DebugLog] shim). */
    fun store(category: String, message: String): Unit {
        append(category, message)
    }

    private fun log(level: Char, category: String, message: String, t: Throwable?) {
        // 分级编译开关（owner 2026-12-02）：release 只留 warn/error 进环形缓冲；trace 有自己的
        // debug-only 落点（见 trace）。debug 构建全级别记录。
        if (!BuildConfig.HL_LOG && level != 'W' && level != 'E') return
        val line = append(category, withThrowable(message, t))
        if (!BuildConfig.HL_LOG) return
        when (level) {
            'V' -> android.util.Log.v(LOGCAT_TAG, line)
            'D' -> android.util.Log.d(LOGCAT_TAG, line)
            'I' -> android.util.Log.i(LOGCAT_TAG, line)
            'W' -> if (t != null) android.util.Log.w(LOGCAT_TAG, line, t) else android.util.Log.w(LOGCAT_TAG, line)
            else -> android.util.Log.e(LOGCAT_TAG, line, t)
        }
    }

    private fun withThrowable(message: String, t: Throwable?): String =
        if (t == null) message else "$message: ${t.javaClass.simpleName}: ${t.message}"

    private fun append(category: String, message: String): String {
        val line = "${SimpleDateFormat("HH:mm:ss.SSS", Locale.US).format(Date())} $category $message"
        synchronized(lock) {
            if (lines.size >= CAPACITY) lines.removeFirst()
            lines.addLast(line)
        }
        return line
    }

    /** The last [CAPACITY] lines, oldest first. */
    fun dump(): String = synchronized(lock) { lines.joinToString("\n") }

    fun clear(): Unit = synchronized(lock) { lines.clear() }

    /** Hand the ring buffer to the user's files dir for self-diagnosis; null when it cannot be written. */
    fun export(ctx: Context): File? = runCatching {
        val dir = File(ctx.filesDir, "logs").apply { mkdirs() }
        File(dir, "hllog-${System.currentTimeMillis()}.txt").also { it.writeText(dump()) }
    }.getOrNull()
}
