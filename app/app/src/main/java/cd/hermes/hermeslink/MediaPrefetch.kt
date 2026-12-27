package cd.hermes.hermeslink

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import java.io.File
import java.util.concurrent.ConcurrentHashMap

/** What the caller can draw: nothing yet, the bytes, or "it failed - you can try again". */
internal sealed interface MediaStatus {
    data object Loading : MediaStatus
    data class Ready(val file: File) : MediaStatus
    data object Failed : MediaStatus
}

/**
 * Fetches pictures on a scope that is NOT the composition's.
 *
 * Why this exists: the download was started from `LaunchedEffect(remember(url))` inside the bubble, and a
 * 1.8 MB picture over the tunnel takes minutes. A LazyColumn disposes items that scroll out of view, and
 * a cancelled coroutine reports nothing — so the log showed `ensure enter`, `ensure target`, and then
 * silence: no error, no file, no cache entry. Fetching on an application scope means the picture finishes
 * even if the user scrolls away or the row is recomposed, and the result lands in the cache for the next
 * open.
 */
internal object MediaPrefetch {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val states = ConcurrentHashMap<String, MutableStateFlow<MediaStatus>>()
    private val running = ConcurrentHashMap<String, Boolean>()

    /**
     * M-1195：**纯观察** —— 只取/建状态流，不读盘、不查缓存、不起下载。
     *
     * 供 composable 在 `remember{}`（组合期）里调用：滚动时行会被反复重建/组合，组合期里
     * `MediaCache.lookup` 会 `stat`＋`setLastModified`（写盘元数据），正是图片密集会话滚动掉帧的热点。
     * 首帧先给 [MediaStatus.Loading]，缓存命中由 [prefetch] 在 IO 上翻成 [MediaStatus.Ready]。
     */
    fun observe(url: String): StateFlow<MediaStatus> = flowOf(url)

    private fun flowOf(url: String): MutableStateFlow<MediaStatus> =
        states.getOrPut(url) { MutableStateFlow(MediaStatus.Loading) }

    /**
     * M-1195：**副作用入口** —— 查缓存 / 起下载。只在 `LaunchedEffect` 或回调里调，且整段跑在
     * [scope]（Dispatchers.IO）上：查缓存与取字节都不许落在组合期或主线程。
     */
    fun prefetch(ctx: Context, url: String) {
        val state = flowOf(url)
        if (state.value is MediaStatus.Ready) return
        if (running.putIfAbsent(url, true) != null) return
        val appCtx = ctx.applicationContext
        scope.launch {
            try {
                // 缓存命中：把首帧的 Loading 直接翻成 Ready（读盘在 IO 上，不在组合期/主线程）。
                val hit = MediaCache.lookup(appCtx, url)
                if (hit != null) {
                    state.value = MediaStatus.Ready(hit)
                    return@launch
                }
                val file = MediaCache.ensure(appCtx, url)
                // A failed fetch must be visible as a failure, not as an eternal placeholder: a
                // link that stalls mid-body (measured: 528 KB of 1.8 MB, then silence) otherwise
                // looks exactly like "still loading" until the app restarts.
                state.value = file?.let { MediaStatus.Ready(it) } ?: MediaStatus.Failed
                Diagnostics.note(
                    "media.image",
                    if (file == null) "failed ${url.takeLast(12)}" else "cached ${file.length()} B",
                )
            } finally {
                running.remove(url)
            }
        }
    }

    /** The picture for [url], now or when it arrives. Never blocks the caller. */
    fun request(ctx: Context, url: String): StateFlow<MediaStatus> {
        val state = observe(url)
        prefetch(ctx, url)
        return state
    }

    /** Try again after a failure, keeping the memoised entry for urls that already worked. */
    fun retry(ctx: Context, url: String) {
        states.remove(url)?.let { old -> if (old.value is MediaStatus.Ready) states[url] = old }
        running.remove(url)
        prefetch(ctx, url)
    }

    /** Drop the memoised result so a cleared cache is re-fetched on the next view. */
    fun forget() {
        states.clear()
        running.clear()
    }
}
