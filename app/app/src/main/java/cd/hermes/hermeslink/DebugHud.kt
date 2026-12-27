package cd.hermes.hermeslink

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.ui.unit.dp
import androidx.compose.ui.platform.LocalDensity

/**
 * The UI-debug build's panel (`-PuiDebug=true`; never present in a shipped APK).
 *
 * The first version was a `key=value` dump. It was readable to me and useless to the owner — "人读不了，
 * 看不懂，还是帮不上忙". So the panel leads with sentences a person can check (connected? which chat? how
 * old is the newest message? is the agent working?) and keeps the `key=value` line at the bottom,
 * labelled as raw data for the assistant.
 */
object UiDebug {

    val enabled: Boolean get() = BuildConfig.UI_DEBUG

    /**
     * ON by default: the owner installed the debug build precisely to get annotated screenshots, and
     * with the switch buried in the panel and off by default they saw no labels at all ("每个气泡上面
     * 的标注，我在界面上看不到"). The button now turns them OFF for the rare clean screenshot.
     */
    var annotateRows by mutableStateOf(true)
    var panelOpen by mutableStateOf(false)

    // Filled by ChatScreen on every render — the panel is global, the chat state is not.
    var chatNode by mutableStateOf("")
    var chatProfile by mutableStateOf("")
    var chatRows by mutableStateOf(0)
    var chatOutbox by mutableStateOf(0)
    var chatLastSeq by mutableStateOf<Long?>(null)
    var chatLastAtMs by mutableStateOf<Long?>(null)
    var chatTyping by mutableStateOf(false)

    /** Last five rendered rows with their sort keys, as the diagnostics dump prints them. */
    var chatTail by mutableStateOf("")

    /** The same rows in a shape a human reads: number, who, time, length. */
    var recentRows by mutableStateOf<List<RecentRow>>(emptyList())

    /** Full identity per row, including what a time-based sort hides: the key and the parent. */
    var rowDetails by mutableStateOf<List<String>>(emptyList())

    /** Measured sizes of the containers that decide spacing, keyed by a human name. */
    val nodeSizes = androidx.compose.runtime.mutableStateMapOf<String, String>()

    /** Scroll state of the chat list: what is on screen and whether following is locked. */
    var scrollFirst by mutableStateOf<Int?>(null)
    var scrollLast by mutableStateOf<Int?>(null)
    var scrollTotal by mutableStateOf(0)
    var scrollOffset by mutableStateOf(0)
    var scrolledAway by mutableStateOf(false)
    // 视口模型的三个判决输入：一个「↓ 99」的报告，没有这三行就只能靠猜
    // （2026-11-02 owner 报「实际只有几条却显示 99」，诊断里只有 first/last/total）。
    var scrollMode by mutableStateOf("-")
    var scrollSeenSeq by mutableStateOf(0L)
    var scrollNewerBelow by mutableStateOf(0)
    var scrollTailDistance by mutableStateOf(-1)

    /** Files and directories: "where does this live" is a question a debug build must answer. */
    var storage by mutableStateOf<List<Pair<String, String>>>(emptyList())

    /** Last tap in px and dp — "I tapped here and nothing happened" needs coordinates. */
    var lastTapPx by mutableStateOf<Pair<Int, Int>?>(null)
    var showBounds by mutableStateOf(false)

    fun rawSnapshot(): String = debugSnapshot(
        versionName = BuildConfig.VERSION_NAME,
        versionCode = BuildConfig.VERSION_CODE,
        linkState = Link.state.value.name,
        node = chatNode,
        clockOffsetMs = Link.serverTimeOffsetMs,
        chatProfile = chatProfile,
        rows = chatRows,
        outbox = chatOutbox,
        lastSeq = chatLastSeq,
        geometry = WindowProbe.report(),
        tail = chatTail,
    )
}

/** One row as the panel lists it: identity plus the two things a human can check. */
data class RecentRow(val seq: Long, val fromMe: Boolean, val atMs: Long, val chars: Int)

/**
 * The raw snapshot — kept for the diagnostics dump and the unit test. The panel shows it last, small
 * and grey, because it is written for me, not for the person reading the screen.
 */
internal fun debugSnapshot(
    versionName: String,
    versionCode: Int,
    linkState: String,
    node: String,
    clockOffsetMs: Long,
    chatProfile: String,
    rows: Int,
    outbox: Int,
    lastSeq: Long?,
    geometry: String,
    tail: String,
): String = buildString {
    appendLine("HL $versionName ($versionCode) · uiDebug")
    appendLine("link=$linkState node=$node clockOffset=${clockOffsetMs}ms")
    appendLine("chat=$chatProfile rows=$rows outbox=$outbox lastSeq=${lastSeq ?: "null"}")
    appendLine(geometry)
    if (tail.isNotBlank()) appendLine("tail=$tail")
}

/** "13:53" from epoch ms, or "--:--" when unknown. */
internal fun clockLabel(atMs: Long?): String {
    if (atMs == null || atMs <= 0) return "--:--"
    val cal = java.util.Calendar.getInstance()
    cal.timeInMillis = atMs
    return String.format(
        "%02d:%02d",
        cal.get(java.util.Calendar.HOUR_OF_DAY),
        cal.get(java.util.Calendar.MINUTE),
    )
}

/** Coarse age as facts, so the panel can say it in the user's language. */
internal data class AgeFacts(val unit: String, val value: Long)

internal fun ageFacts(nowMs: Long, atMs: Long?): AgeFacts? {
    if (atMs == null || atMs <= 0) return null
    val mins = ((nowMs - atMs) / 60_000L).coerceAtLeast(0L)
    return when {
        mins < 1 -> AgeFacts("now", 0)
        mins < 60 -> AgeFacts("minutes", mins)
        else -> AgeFacts("hours", mins / 60)
    }
}

/** The geometry line reduced to the four things a person can act on. */
internal data class GeoFacts(val size: String, val statusPx: String, val density: String, val split: Boolean)

internal fun geoFacts(raw: String): GeoFacts {
    val density = Regex("density=([0-9.]+)").find(raw)?.groupValues?.get(1) ?: "?"
    val status = Regex("statusTop=(-?[0-9]+)").find(raw)?.groupValues?.get(1) ?: "?"
    val bounds = Regex("window=\\[(-?[0-9]+),(-?[0-9]+)\\]\\[(-?[0-9]+),(-?[0-9]+)\\]")
        .find(raw)?.groupValues?.drop(1)?.map { it.toIntOrNull() ?: 0 }
    val size = if (bounds != null && bounds.size == 4) "${bounds[2]}×${bounds[3]}" else "?"
    return GeoFacts(size, status, density, raw.contains("multiWindow=true"))
}

@Composable
fun DebugHud() {
    if (!UiDebug.enabled) return
    val geometry = remember { WindowProbe.report() }
    val appCtx = LocalContext.current.applicationContext
    // Filesystem facts are computed when the panel opens (not per frame): walking directories on
    // every recomposition would make the debug build itself the thing that janks.
    LaunchedEffect(UiDebug.panelOpen) {
        if (UiDebug.panelOpen) UiDebug.storage = storageFacts(appCtx)
    }
    Column(Modifier.fillMaxWidth().padding(6.dp), horizontalAlignment = Alignment.Start) {
        Surface(
            onClick = { UiDebug.panelOpen = !UiDebug.panelOpen },
            shape = RoundedCornerShape(12.dp),
            color = Color(0xCC111318),
            contentColor = Color(0xFFE6E8EE),
        ) {
            Text(
                stringResource(
                    if (UiDebug.panelOpen) R.string.dbg_chip_open else R.string.dbg_chip_closed
                ),
                style = MaterialTheme.typography.labelSmall,
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            )
        }
        if (!UiDebug.panelOpen) return@Column
        Spacer(Modifier.height(Ux.space2xs))
        Surface(
            shape = RoundedCornerShape(12.dp),
            color = Color(0xF0111318),
            contentColor = Color(0xFFE6E8EE),
            modifier = Modifier.widthIn(max = 520.dp).heightIn(max = 520.dp),
        ) {
            Column(
                Modifier.padding(Ux.spaceSm).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(stringResource(R.string.dbg_title), style = MaterialTheme.typography.titleSmall)
                Text(
                    stringResource(R.string.dbg_what_for),
                    style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFFB9C0CC),
                )
                HorizontalDivider(color = Color(0xFF2A2F38))

                Text(
                    stringResource(R.string.dbg_state_header),
                    style = MaterialTheme.typography.labelMedium,
                    color = Color(0xFF8FB4FF),
                )
                PanelLine(
                    stringResource(R.string.dbg_channel),
                    stringResource(
                        R.string.dbg_channel_value,
                        BuildConfig.VERSION_NAME,
                        BuildConfig.VERSION_CODE,
                    ),
                )
                PanelLine(stringResource(R.string.dbg_link), linkSentence())
                PanelLine(
                    stringResource(R.string.dbg_chat),
                    stringResource(
                        R.string.dbg_chat_value,
                        UiDebug.chatProfile,
                        UiDebug.chatRows,
                        UiDebug.chatLastSeq?.let { "s$it" } ?: "-",
                    ),
                )
                PanelLine(
                    stringResource(R.string.dbg_agent_working),
                    stringResource(
                        if (UiDebug.chatTyping) R.string.dbg_working else R.string.dbg_idle
                    ),
                )
                PanelLine(
                    stringResource(R.string.dbg_newest),
                    ageSentence(System.currentTimeMillis(), UiDebug.chatLastAtMs),
                )
                PanelLine(stringResource(R.string.dbg_window), geometrySentence(geometry))

                UiDebug.lastTapPx?.let { (x, y) ->
                    val d = LocalDensity.current.density
                    PanelLine(
                        stringResource(R.string.dbg_last_tap),
                        "$x,$y px / ${(x / d).toInt()},${(y / d).toInt()} dp",
                    )
                }

                // ---- measured sizes: what spacing and margins actually are -----------------
                if (UiDebug.nodeSizes.isNotEmpty()) {
                    HorizontalDivider(color = Color(0xFF2A2F38))
                    Text(
                        stringResource(R.string.dbg_sizes_header),
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFF8FB4FF),
                    )
                    UiDebug.nodeSizes.forEach { (name, size) ->
                        Text(
                            "$name  $size",
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }

                // ---- scrolling: "cannot reach the bottom" is a scroll state, not an opinion ----
                if (UiDebug.scrollTotal > 0) {
                    HorizontalDivider(color = Color(0xFF2A2F38))
                    Text(
                        stringResource(R.string.dbg_scroll_header),
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFF8FB4FF),
                    )
                    Text(
                        stringResource(
                            R.string.dbg_scroll_line,
                            UiDebug.scrollFirst ?: -1,
                            UiDebug.scrollLast ?: -1,
                            UiDebug.scrollTotal,
                            UiDebug.scrollOffset,
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        fontFamily = FontFamily.Monospace,
                    )
                    Text(
                        stringResource(
                            if (UiDebug.scrolledAway) R.string.dbg_scroll_locked
                            else R.string.dbg_scroll_following
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = if (UiDebug.scrolledAway) Color(0xFFFFB74D) else Color(0xFF9AA3B2),
                    )
                }

                // ---- storage: where things live on the device -----------------------------
                if (UiDebug.storage.isNotEmpty()) {
                    HorizontalDivider(color = Color(0xFF2A2F38))
                    Text(
                        stringResource(R.string.dbg_storage_header),
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFF8FB4FF),
                    )
                    UiDebug.storage.forEach { (name, value) ->
                        Text(
                            "$name  $value",
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }

                // ---- row identities with the fields a time sort cannot show ---------------
                if (UiDebug.rowDetails.isNotEmpty()) {
                    HorizontalDivider(color = Color(0xFF2A2F38))
                    Text(
                        stringResource(R.string.dbg_rows_header),
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFF8FB4FF),
                    )
                    UiDebug.rowDetails.forEach { line ->
                        Text(
                            line,
                            style = MaterialTheme.typography.labelSmall,
                            fontFamily = FontFamily.Monospace,
                            color = Color(0xFFC9D1DE),
                        )
                    }
                }

                if (UiDebug.recentRows.isNotEmpty()) {
                    HorizontalDivider(color = Color(0xFF2A2F38))
                    Text(
                        stringResource(R.string.dbg_recent_header),
                        style = MaterialTheme.typography.labelMedium,
                        color = Color(0xFF8FB4FF),
                    )
                    UiDebug.recentRows.forEach { row ->
                        Text(
                            stringResource(
                                R.string.dbg_row_line,
                                row.seq,
                                stringResource(
                                    if (row.fromMe) R.string.dbg_me else R.string.dbg_agent
                                ),
                                clockLabel(row.atMs),
                                row.chars,
                            ),
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }

                HorizontalDivider(color = Color(0xFF2A2F38))
                Row(horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
                    Surface(
                        onClick = { UiDebug.annotateRows = !UiDebug.annotateRows },
                        shape = RoundedCornerShape(8.dp),
                        color = if (UiDebug.annotateRows) Color(0xFF2E7D32) else Color(0xFF333842),
                    ) {
                        Text(
                            stringResource(
                                if (UiDebug.annotateRows) R.string.dbg_label_on
                                else R.string.dbg_label_off
                            ),
                            style = MaterialTheme.typography.labelSmall,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                        )
                    }
                    Surface(
                        // No clipboard plumbing: this puts the snapshot into the diagnostics dump the
                        // owner already knows how to send.
                        onClick = { DebugLog.add("uiDebug", UiDebug.rawSnapshot().trimEnd()) },
                        shape = RoundedCornerShape(8.dp),
                        color = Color(0xFF333842),
                    ) {
                        Text(
                            stringResource(R.string.dbg_store),
                            style = MaterialTheme.typography.labelSmall,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                        )
                    }
                }
                Text(
                    stringResource(R.string.dbg_label_hint),
                    style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFF9AA3B2),
                )
                Text(
                    stringResource(R.string.dbg_raw),
                    style = MaterialTheme.typography.labelSmall,
                    color = Color(0xFF8A93A2),
                )
                Text(
                    // The same object the diagnostics message carries — one collector, two renderings,
                    // so the panel and a report can never disagree.
                    Diagnostics.render(appCtx).trimEnd(),
                    style = MaterialTheme.typography.labelSmall,
                    fontFamily = FontFamily.Monospace,
                    color = Color(0xFF8A93A2),
                )
            }
        }
    }
}

@Composable
private fun PanelLine(label: String, value: String) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Ux.spaceXs)) {
        Text(
            label,
            style = MaterialTheme.typography.bodySmall,
            color = Color(0xFF9AA3B2),
            modifier = Modifier.widthIn(min = 72.dp),
        )
        Text(value, style = MaterialTheme.typography.bodySmall)
    }
}

/** "已连接 · 时钟正常" — the clock line matters because a skew is what reorders rows. */
@Composable
private fun linkSentence(): String {
    val state = when (Link.state.value) {
        LinkState.LINKED -> stringResource(R.string.dbg_link_up)
        LinkState.CONNECTING -> stringResource(R.string.dbg_link_connecting)
        LinkState.OFFLINE -> stringResource(R.string.dbg_link_down)
        else -> stringResource(R.string.dbg_link_unconfigured)
    }
    val offset = Link.serverTimeOffsetMs
    val skew = Math.abs(offset) / 1000.0
    val clock = if (skew < 0.5) {
        stringResource(R.string.dbg_clock_ok)
    } else {
        stringResource(
            if (offset > 0) R.string.dbg_clock_ahead else R.string.dbg_clock_behind,
            String.format("%.1f", skew),
        )
    }
    return state + " · " + clock
}

/** The geometry line without the fields a human cannot act on. */
internal fun shortGeometry(raw: String): String {
    val multi = raw.contains("multiWindow=true")
    val density = Regex("density=([0-9.]+)").find(raw)?.groupValues?.get(1) ?: "?"
    val status = Regex("statusTop=(-?[0-9]+)").find(raw)?.groupValues?.get(1) ?: "?"
    val bounds = Regex("window=\\[(-?[0-9]+),(-?[0-9]+)\\]\\[(-?[0-9]+),(-?[0-9]+)\\]")
        .find(raw)?.groupValues?.drop(1)?.map { it.toIntOrNull() ?: 0 }
    val size = if (bounds != null && bounds.size == 4) "${bounds[2]}×${bounds[3]}" else "?"
    return "尺寸 $size · 状态栏 ${status}px · 密度 $density · 多窗口 ${if (multi) "是" else "否"}"
}

/** One label per bubble: `#9451 助手 13:53` — the row identity a screenshot otherwise lacks. */
@Composable
internal fun DebugRowTag(tag: String, seq: Long?, atMs: Long, direction: String) {
    if (!UiDebug.enabled || !UiDebug.annotateRows) return
    Text(
        stringResource(
            R.string.dbg_row_tag,
            seq ?: 0L,
            stringResource(if (direction == "app") R.string.dbg_me else R.string.dbg_agent),
            clockLabel(atMs),
            tag,
        ),
        style = MaterialTheme.typography.labelSmall,
        color = Color(0xFF7FB6FF),
        modifier = Modifier
            .background(Color(0x22000000), RoundedCornerShape(4.dp))
            .padding(horizontal = Ux.space2xs),
    )
}

@Composable
private fun ageSentence(nowMs: Long, atMs: Long?): String {
    val facts = ageFacts(nowMs, atMs)
        ?: return stringResource(R.string.dbg_age_unknown)
    return when (facts.unit) {
        "now" -> stringResource(R.string.dbg_age_now)
        "minutes" -> stringResource(R.string.dbg_age_minutes, facts.value)
        else -> stringResource(R.string.dbg_age_hours, facts.value)
    }
}

@Composable
private fun geometrySentence(raw: String): String {
    val f = geoFacts(raw)
    return stringResource(
        R.string.dbg_geo_line,
        f.size,
        f.statusPx,
        f.density,
        stringResource(if (f.split) R.string.dbg_yes else R.string.dbg_no),
    )
}

/** "1.4 MB" — a person comparing directories does not want byte counts. */
internal fun humanBytes(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> String.format("%.0f KB", bytes / 1024.0)
    bytes < 1024L * 1024 * 1024 -> String.format("%.1f MB", bytes / (1024.0 * 1024))
    else -> String.format("%.2f GB", bytes / (1024.0 * 1024 * 1024))
}

/** Total bytes under a directory, bounded so a huge tree cannot stall the UI thread. */
internal fun dirBytes(dir: java.io.File, limit: Int = 4000): Long {
    if (!dir.exists()) return 0
    var total = 0L
    var seen = 0
    dir.walkTopDown().forEach { f ->
        if (seen++ < limit && f.isFile) total += f.length()
    }
    return total
}

/**
 * Where the app keeps things, with sizes.
 *
 * The owner asked directly: "存储位置等不需要吗". It is the difference between "the picture is gone" and
 * "the cache was swept, the file lives here, this big".
 */
internal fun storageFacts(ctx: android.content.Context): List<Pair<String, String>> {
    val out = mutableListOf<Pair<String, String>>()
    fun add(name: String, dir: java.io.File, withPath: Boolean = true) {
        val size = dirBytes(dir)
        val count = runCatching { dir.listFiles()?.size ?: 0 }.getOrDefault(0)
        out += name to if (withPath) "${dir.absolutePath} · ${humanBytes(size)} · $count 项"
        else "${humanBytes(size)} · $count 项"
    }
    add("数据目录", ctx.filesDir)
    // 数据目录里到底是哪几项：owner 的机器上这里是 **277.2 MB · 6 项**，而"6 项"回答不了任何问题
    // （2026-10-31）。只列 ≥1 MB 的最大几项，名字 + 大小，清理页不会碰这里所以必须能看见。
    // 已经作为桶（updates / miniapp-icons / perf）或独立行（diag）出现过的目录不再重复列。
    val handled = CleanBucket.entries.map { it.subdir }.toSet() + diagDir(ctx).name
    runCatching {
        ctx.filesDir.listFiles()?.filter { it.name !in handled }?.map { it to dirBytes(it) }
            ?.sortedByDescending { it.second }?.take(6)?.forEach { (f, size) ->
                if (size >= 1024L * 1024L) out += "  ├ ${f.name}" to humanBytes(size)
            }
    }.onFailure { Diagnostics.note("storage.files_dir", it.message ?: "enumeration failed") }
    add("诊断文件", diagDir(ctx))
    add("缓存", ctx.cacheDir)
    // 桶的路径和名字只能有一个来源：存储页读 `CleanBucket`，快照这里曾经自己写死
    // `cacheDir/updates`（还配了一串没进词表的硬编码中文），于是"已下载的安装包"在快照里永远
    // 0 B，而真实占用在 filesDir/updates —— 正是 256.9 MB 那次同款错误，只是换了个地方复发
    // （owner 的 0.7.25/328 真机快照，2026-11-01）。改成同一份枚举后，路径与词表都不会再漂。
    CleanBucket.entries.forEach { bucket -> add(ctx.getString(bucket.labelRes), bucket.dir(ctx)) }
    val reclaimable = CleanBucket.entries.sumOf { dirBytes(it.dir(ctx)) } + dirBytes(diagDir(ctx))
    out += "可清理合计" to "${humanBytes(reclaimable)} （清理不会动数据库）"
    // getDatabasePath 只是拼路径，不会抛；以前套一层"取空值"的写法反而把失败藏起来。
    val db = ctx.getDatabasePath("hermeslink.db")
    out += "数据库" to "${db.absolutePath} · ${humanBytes(if (db.exists()) db.length() else 0)}"
    return out
}

/**
 * Register a container's measured size under a human name (`顶栏`, `气泡#9478`, `输入区`).
 *
 * Spacing questions ("边距/间距不对") are questions about numbers nobody can read off a screenshot, so
 * the debug build measures its own layouts and lists them. No layout change when the flag is off —
 * the modifier is a no-op branch.
 */
@Composable
fun Modifier.debugSize(name: String): Modifier {
    if (!UiDebug.enabled) return this
    val density = LocalDensity.current.density
    return this.onGloballyPositioned { coords ->
        val w = coords.size.width
        val h = coords.size.height
        UiDebug.nodeSizes[name] = "$w×$h px / ${(w / density).toInt()}×${(h / density).toInt()} dp"
    }
}

/**
 * Record where the last tap landed, WITHOUT taking the event.
 *
 * An earlier version put this on a full-size overlay above the app and the entire UI stopped
 * responding (owner: "除了 dbg 气泡主界面全都不能交互"). Two rules learned from that:
 *   * attach the probe to the container that also holds the content, never to an overlay above it;
 *   * read in [androidx.compose.ui.input.pointer.PointerEventPass.Final] and never consume, so the
 *     event has already been delivered to the widgets before it is recorded.
 */
fun Modifier.debugTapProbe(): Modifier =
    if (!UiDebug.enabled) this
    else this.pointerInput(Unit) {
        awaitPointerEventScope {
            while (true) {
                val event = awaitPointerEvent(androidx.compose.ui.input.pointer.PointerEventPass.Final)
                event.changes.firstOrNull()?.let { change ->
                    if (change.pressed) {
                        UiDebug.lastTapPx = change.position.x.toInt() to change.position.y.toInt()
                    }
                }
            }
        }
    }
