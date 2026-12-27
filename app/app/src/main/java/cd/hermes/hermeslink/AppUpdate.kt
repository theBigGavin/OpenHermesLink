package cd.hermes.hermeslink

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.File
import java.security.MessageDigest

/**
 * 升级包的下载中心。
 *
 * 为什么要有它：原来下载写在「关于」页的 `rememberCoroutineScope()` 里 —— 那个 scope 跟着
 * 页面走，一离开关于页协程就被取消，22MB 下了一半的 APK 留在 `cacheDir` 里，下次还得重下。
 * 用户看到的现象是「点一下开始下，退出去回来又从头」。
 *
 * 现在的规则：
 *  1. 下载跑在应用级 scope 上，与任何页面无关；退出页面、切后台都不打断。
 *  2. 文件落在 `filesDir/updates/hermeslink-<versionCode>.apk`（不是 cacheDir：缓存会被系统清掉）。
 *  3. 已有文件且 sha256 == 发布清单里的 sha256 → 不再下载，直接可安装。
 *     半截文件（sha 不符）会被删掉重下，不会拿一个坏包去装。
 *  4. 同一时刻只有一个下载任务；发现更新的版本时，旧任务让位。
 */
object AppUpdate {

    enum class Status { IDLE, DOWNLOADING, READY, FAILED }

    data class State(
        val versionCode: Int = 0,
        val versionName: String = "",
        val status: Status = Status.IDLE,
        val progress: Int = 0,
        val bytes: Long = 0,
        val total: Long = 0,
        /// 实际在用的下载源：直连 / 隧道（owner 要看得见在走哪条路）。
        val source: String? = null,
        /// 失败重试计数（1…maxAttempts），与 mac 端同一口径。
        val attempts: Int = 0,
        val error: String? = null,
        val apk: File? = null,
    ) {
        /** 状态机的文案只在这一处定义，界面不再各写一套。 */
        val label: String
            get() = when (status) {
                Status.IDLE -> if (versionName.isBlank()) "" else versionName
                Status.DOWNLOADING -> detail(this)
                Status.READY -> "安装 $versionName"
                Status.FAILED -> detail(this)
            }
    }

    /** 失败最多重试 3 次（与 mac 端 `Updater.maxAttempts` 同一口径）。 */
    const val maxAttempts = 3

    /** 四态文案的唯一出处：`62% · 12.4/20.1 MB · 直连` / `重试 2/3` / `已下载 · 20.1 MB`。
     *  纯函数，单测直接断言 —— 两端措辞不一致时，用户会以为它们是两件事。 */
    fun detail(s: State): String = when (s.status) {
        Status.DOWNLOADING -> {
            val total = if (s.total > 0) mb(s.total) else "?"
            val retry = if (s.attempts > 1) " · 第${s.attempts}次" else ""
            "${s.progress}% · ${mb(s.bytes)}/$total · ${s.source ?: "直连"}$retry"
        }
        Status.FAILED -> "重试 ${s.attempts.coerceAtLeast(1)}/$maxAttempts"
        Status.READY -> if (s.bytes > 0) "已下载 · ${mb(s.bytes)}" else "安装 ${s.versionName}"
        Status.IDLE -> s.versionName
    }

    private fun mb(b: Long): String = when {
        b >= 1_048_576 -> String.format("%.1f MB", b / 1_048_576.0)
        b >= 1024 -> String.format("%.0f KB", b / 1024.0)
        else -> "$b B"
    }

    /** 状态迁移的统一出口：写 _state 的同时留一条 `update.state` 轨迹，
     *  与 mac 端的 `update state=` 同一口径，出事时两端日志能对账。 */
    private fun setState(s: State, why: String) {
        _state.value = s
        Diagnostics.note(
            "update.state",
            "${s.status} why=$why build=${s.versionCode} p=${s.progress}% "
                + "bytes=${s.bytes}/${s.total} source=${s.source ?: "-"} attempt=${s.attempts}",
        )
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mutex = Mutex()
    private var job: Job? = null
    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state

    fun dir(ctx: Context): File = File(ctx.filesDir, "updates").apply { mkdirs() }

    /**
     * 清掉历史安装包，只留最新一个。
     *
     * 为什么必须做：`files/updates` 不属于 cache、也不在任何可清桶里，历次增量包与整包会一直
     * 堆着 —— owner 手机上实测 **256.9 MB**（诊断 2026-10-31），而存储页显示"更新包 0 B"
     * （那行看的是 cacheDir/updates，看错了目录）。
     *
     * 10 分钟内的文件一律跳过：它可能正在被 PackageInstaller 读取，删掉会让安装失败。
     */
    fun pruneOld(ctx: Context, keep: Int = 1, nowMs: Long = System.currentTimeMillis()) {
        val files = dir(ctx).listFiles()?.filter { it.isFile } ?: return
        files.sortedByDescending { it.lastModified() }
            .drop(keep)
            .filter { nowMs - it.lastModified() > 10 * 60_000L }
            .forEach { f ->
                val freed = f.length()
                if (f.delete()) DebugLog.add("update", "pruned ${f.name} (${freed / 1024} KB)")
            }
    }

    fun target(ctx: Context, versionCode: Int): File = File(dir(ctx), "hermeslink-$versionCode.apk")

    /**
     * 确保这个版本最终落盘（幂等）。已经在下载同一个版本时什么都不做；
     * 本地已有同 hash 的包时立即进入 READY，不发任何请求。
     */
    fun ensure(ctx: Context, version: AppVersion, directUrl: String? = null) {
        if (version.versionCode <= 0) return
        val cur = _state.value
        if (cur.versionCode == version.versionCode &&
            (cur.status == Status.DOWNLOADING || cur.status == Status.READY)
        ) return
        job?.cancel()
        job = scope.launch { run(ctx.applicationContext, version, directUrl) }
    }

    /** 用户点了「重试」：清掉失败状态，重新走一遍（已有同 hash 的包仍然直接复用）。 */
    fun retry(ctx: Context, version: AppVersion, directUrl: String? = null) {
        if (_state.value.status == Status.FAILED) _state.value = State(version.versionCode, version.versionName)
        ensure(ctx, version, directUrl)
    }

    /** 可安装的包：只有 READY 且文件还在时才返回。 */
    fun readyApk(): File? = _state.value.apk?.takeIf { it.isFile }

    private suspend fun run(ctx: Context, version: AppVersion, directUrl: String?) = mutex.withLock {
        val target = target(ctx, version.versionCode)
        val expected = version.sha256.trim().lowercase()

        // 1) 本地已有同一份包：不下载。sha256 不符（半截/旧包）就删掉重来。
        if (target.isFile && target.length() > 0) {
            if (expected.isBlank() || sha256(target) == expected) {
                _state.value = State(version.versionCode, version.versionName, Status.READY, 100,
                    target.length(), apk = target)
                Diagnostics.note("update.reuse", "${target.name} ${target.length()} B（hash 一致，未重新下载）")
                return@withLock
            }
            Diagnostics.note("update.stale", "${target.name} sha256 不符，删除重下")
            target.delete()
        }

        // 2) 增量补丁：本机装的旧包与生成补丁时的旧包逐字节一致，才有资格走这条路。
        //    22.5MB 的整包在这套链路上要 5–8 分钟，而实测补丁只有 2.2MB。
        val patched = tryDelta(ctx, version, target)
        if (patched != null) {
            _state.value = State(version.versionCode, version.versionName, Status.READY, 100,
                patched.length(), apk = patched)
            return@withLock
        }

        val part = File(target.parentFile, target.name + ".part")
        part.delete()
        val sources = listOfNotNull(directUrl?.takeIf { it.isNotBlank() },
                                    version.url.takeIf { it.isNotBlank() })

        var attempts = 0
        var lastError: Throwable? = null
        while (attempts < maxAttempts) {
            attempts++
            for ((idx, src) in sources.withIndex()) {
                // 与 mac 端同一口径：第一个候选是直连端点，第二个是隧道。
                val label = if (idx == 0) "直连" else "隧道"
                try {
                    setState(State(version.versionCode, version.versionName, Status.DOWNLOADING,
                        progress = 0, bytes = 0, total = 0, source = label, attempts = attempts),
                        "download $label #$attempts")
                    val startedAt = System.currentTimeMillis()
                    Link.downloadUpdate(src, dest = part) { done, total ->
                        val pct = if (total > 0) ((done * 100) / total).toInt() else 0
                        _state.value = _state.value.copy(status = Status.DOWNLOADING, progress = pct,
                            bytes = done, total = total, source = label, attempts = attempts)
                    }
                    // 先校验再改名：坏包绝不留成可安装状态。
                    val actual = sha256(part)
                    if (expected.isNotBlank() && actual != expected) {
                        part.delete()
                        throw GatewayException("sha256 不符（期望 ${expected.take(12)}…，实际 ${actual.take(12)}…）")
                    }
                    if (!part.renameTo(target)) {
                        part.copyTo(target, overwrite = true); part.delete()
                    }
                    setState(State(version.versionCode, version.versionName, Status.READY, 100,
                        bytes = target.length(), total = target.length(), source = label,
                        attempts = attempts, apk = target), "ready")
                    // 记下这台的实测吞吐：用户说"下载慢"时，用它和服务器侧的 rt 对账，
                    // 才知道慢在 WiFi、在隧道、还是在服务器上行。
                    val secs = (System.currentTimeMillis() - startedAt) / 1000.0
                    val kbps = if (secs > 0) (target.length() / 1024.0 / secs).toInt() else 0
                    Diagnostics.note(
                        "update.ready",
                        "${target.name} ${target.length()} B in ${"%.1f".format(secs)}s (${kbps} KB/s) 源=$label",
                    )
                    return@withLock
                } catch (t: Throwable) {
                    if (t is kotlinx.coroutines.CancellationException) throw t
                    lastError = t
                    part.delete()
                    Diagnostics.note("update.source_failed", "$label ${src.take(40)}: ${t.message}")
                }
            }
            if (attempts < maxAttempts) delay(400)
        }
        setState(State(version.versionCode, version.versionName, Status.FAILED,
            attempts = maxAttempts, error = lastError?.message ?: "下载失败"), "failed")
    }


    /**
     * 尝试用增量补丁重建新包。成功返回可安装的文件；任何一步不成立都返回 null，
     * 由调用方退回整包下载（补丁是优化，不能成为新的失败点）。
     */
    private suspend fun tryDelta(ctx: Context, version: AppVersion, target: File): File? {
        val patch = version.patch ?: return null
        if (patch.url.isBlank() || patch.sha256.isBlank()) return null
        val installed = File(ctx.applicationInfo.sourceDir)
        if (!installed.isFile) {
            Diagnostics.note("update.delta_skip", "读不到本机 APK")
            return null
        }
        val installedSha = sha256(installed)
        if (installedSha != patch.baseSha256.trim().lowercase()) {
            // 本机的包不是生成补丁时的那一份（换过渠道、装过调试版）—— 只能用整包。
            Diagnostics.note("update.delta_skip", "本机包 ${installedSha.take(12)}… ≠ base ${patch.baseSha256.take(12)}…")
            return null
        }
        val part = File(target.parentFile, "${target.name}.patch")
        part.delete()
        val startedAt = System.currentTimeMillis()
        return try {
            Link.downloadUpdate(patch.url, dest = part) { done, total ->
                val pct = if (total > 0) ((done * 100) / total).toInt() else 0
                _state.value = _state.value.copy(status = Status.DOWNLOADING, progress = pct, bytes = done)
            }
            if (patch.sha256.isNotBlank() && sha256(part) != patch.sha256.trim().lowercase()) {
                throw GatewayException("补丁 sha256 不符")
            }
            val rebuilt = File(target.parentFile, "${target.name}.delta")
            BsPatch.apply(installed, part, rebuilt)
            val got = sha256(rebuilt)
            if (version.sha256.isNotBlank() && got != version.sha256.trim().lowercase()) {
                rebuilt.delete()
                throw GatewayException("补丁重建后 sha256 不符")
            }
            if (rebuilt.length() <= 0) throw GatewayException("补丁重建结果为空")
            rebuilt.copyTo(target, overwrite = true)
            rebuilt.delete()
            val secs = (System.currentTimeMillis() - startedAt) / 1000.0
            val kbps = if (secs > 0) (part.length() / 1024.0 / secs).toInt() else 0
            Diagnostics.note(
                "update.delta_ok",
                "补丁 ${part.length() / 1024} KB in ${"%.1f".format(secs)}s (${kbps} KB/s) → ${target.name}",
            )
            target
        } catch (t: Throwable) {
            if (t is kotlinx.coroutines.CancellationException) throw t
            Diagnostics.note("update.delta_failed", t.message ?: t::class.java.simpleName)
            target.delete()
            null
        } finally {
            part.delete()
        }
    }

    internal fun sha256(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}
