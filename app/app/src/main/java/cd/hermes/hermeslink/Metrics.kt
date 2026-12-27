package cd.hermes.hermeslink

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.SystemClock
import cd.hermes.hermeslink.data.HermesDatabase
import cd.hermes.hermeslink.data.MetricEntity

/**
 * 维护页仪表盘的采样器：**15 分钟一桶**，只写本机数据库。
 *
 * 为什么不直接读"当前值"画图：owner 的问题是"2.5 小时把电耗光""什么时候开始卡的"，
 * 这类问题只有时间轴能回答。而采样频率会变（前台密、后台疏），所以桶键是**对齐过的窗口
 * 起点**，同一窗口内多次采样只更新同一行——图形不会因为采样次数变化而变形。
 *
 * 采集口径（每一项都写清"读不到时是什么"）：
 *  * 电量：`BatteryManager` 的 sticky intent（`EXTRA_LEVEL/EXTRA_SCALE`），读不到写 null；
 *  * 充电：`EXTRA_PLUGGED != 0`；
 *  * 连通：本窗口收到过的 `op=pong` 的往返中位数；**一次都没有 = null**（热力图要能区分
 *    "没连上"与"连上但很快"，两者混成同一种颜色就把故障画成了健康）；
 *  * 重连：本窗口内链路中断的次数（不是拨号次数——拨号失败会在同一窗口里刷很多次）；
 *  * 发件箱：本窗口内积压峰值；
 *  * 小程序：采样时仍在跑的 WebView 数（收起后应为 0，这正是 owner 要能看见的那件事）；
 *  * 首屏：最近一次打开会话的 `seededAtMs`；本窗口没开过会话就是 null；
 *  * 内存：`/proc/self/statm` 的常驻页数换算成 MB。
 */
object Metrics {

    /** 一桶 15 分钟：热力图一格就是这个窗口。 */
    const val BUCKET_MS = 15 * 60_000L

    /** 只留 14 天。指标是诊断用的，不是档案。 */
    const val KEEP_MS = 14L * 24 * 60 * 60 * 1000

    private val rtts = ArrayList<Int>(32)
    private var reconnects = 0
    private var outboxPeak = 0
    private var bootElapsedBase = -1L

    /** 桶起点（向下对齐到 [BUCKET_MS]）。 */
    fun bucketOf(now: Long): Long = now / BUCKET_MS * BUCKET_MS

    /** 上一次 ping 的发出时刻（与 pong 配对成一次往返）。0 = 还没发过。 */
    @Volatile private var pingSentAtMs = 0L

    /** 发出一次 app 级 ping（网关回 `op=pong`）。 */
    fun pingSent() {
        pingSentAtMs = System.currentTimeMillis()
    }

    /**
     * 收到 pong：算出往返并记进当前窗口。
     *
     * 这一步以前根本不存在——客户端一直在发 ping、网关一直在回 pong，但没人把往返写进指标，
     * 于是维护页的「与服务连通性」永远是 null（owner："从来没有过数据"）。
     */
    fun pongReceived() {
        val sent = pingSentAtMs
        if (sent <= 0L) return
        pingSentAtMs = 0L
        noteRtt((System.currentTimeMillis() - sent).toInt())
    }

    /** 收到一次 pong：把往返时延记进当前窗口（负数/离谱值直接丢，别污染中位数）。 */
    @Synchronized
    fun noteRtt(ms: Int) {
        if (ms in 0..60_000) rtts.add(ms)
    }

    /** 链路中断一次。 */
    @Synchronized
    fun noteDisconnect() {
        reconnects++
    }

    @Synchronized
    fun noteOutbox(count: Int) {
        if (count > outboxPeak) outboxPeak = count
    }

    /**
     * 采样一次并写入该窗口。
     *
     * 幂等：同一窗口重复调用只会更新同一行（`REPLACE`）。调用方可以是前台服务的定时器，
     * 也可以是某次事件之后的补采——两者结果一致。
     */
    suspend fun sample(ctx: Context, now: Long = System.currentTimeMillis()) {
        val db = runCatching { HermesDatabase.get(ctx) }
            .onFailure { DebugLog.add("metrics", "db open failed: ${it.message}") }
            .getOrNull() ?: return
        val dao = db.metricsDao()
        val pending: Int
        val rttSnapshot: List<Int>
        val disconnects: Int
        val peak: Int
        synchronized(this) {
            pending = rtts.size
            rttSnapshot = rtts.toList()
            rtts.clear()
            disconnects = reconnects
            reconnects = 0
            peak = outboxPeak
            outboxPeak = 0
        }
        val p50 = if (rttSnapshot.isEmpty()) null else rttSnapshot.sorted()[rttSnapshot.size / 2]

        val row = MetricEntity(
            bucketMs = bucketOf(now),
            batteryPct = batteryPercent(ctx),
            charging = isCharging(ctx),
            pingP50Ms = p50,
            // 本窗口没有任何 pong 时，disconnects 才是"断"的证据；有 pong 也有断，两者都留。
            reconnects = disconnects,
            outboxPeak = peak,
            webviewsRunning = MiniAppSession.runningCount(),
            firstRowsMs = Diagnostics.coldStartSeededAtMs.takeIf { it > 0 }?.toInt(),
            rssMb = rssMb(),
        )
        runCatching { dao.put(row) }
            .onFailure { DebugLog.add("metrics", "write failed: ${it.message}") }
        runCatching { dao.prune(now - KEEP_MS) }
            .onFailure { DebugLog.add("metrics", "prune failed: ${it.message}") }
        if (pending > 0) DebugLog.add("metrics", "bucket=${bucketOf(now)} p50=${p50}ms n=$pending")
    }

    /** 采样驱动：前台服务里每 15 分钟一次（跟着链路活着，App 退到后台也还有数据）。 */
    suspend fun sampleLoop(ctx: Context) {
        while (true) {
            runCatching { sample(ctx) }
                .onFailure { DebugLog.add("metrics", "sample failed: ${it.message}") }
            kotlinx.coroutines.delay(BUCKET_MS)
        }
    }

    private fun batteryPercent(ctx: Context): Int? = runCatching {
        val intent = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            ?: return@runCatching null
        val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
        if (level < 0 || scale <= 0) null else (level * 100f / scale).toInt()
    }.onFailure { Diagnostics.note("metrics.battery", it.message ?: "read failed") }.getOrNull()

    private fun isCharging(ctx: Context): Boolean = runCatching {
        val intent = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            ?: return@runCatching false
        intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
    }.onFailure { Diagnostics.note("metrics.charging", it.message ?: "read failed") }.getOrDefault(false)

    /** 常驻页数 × 页大小。用 statm 而不是 Runtime 的堆数字：WebView 的 native 内存只在 RSS 里。 */
    private fun rssMb(): Int = runCatching {
        val pageKb = android.system.Os.sysconf(android.system.OsConstants._SC_PAGESIZE) / 1024
        val pages = java.io.File("/proc/self/statm").readText().trim().split(" ")
            .getOrNull(1)?.toLongOrNull() ?: return@runCatching 0
        ((pages * pageKb) / 1024L).toInt()
    }.onFailure { Diagnostics.note("metrics.rss", it.message ?: "statm unreadable") }.getOrDefault(0)

    /** GC/JIT 之后的第一帧常被算进"首屏"，这里给一个单调时钟，避免墙钟回拨影响。 */
    fun monotonicMs(): Long = SystemClock.elapsedRealtime()
}
