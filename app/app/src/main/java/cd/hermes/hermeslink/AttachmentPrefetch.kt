package cd.hermes.hermeslink

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import java.util.concurrent.ConcurrentHashMap

/**
 * 一条附件下载的可见状态（#373 进度 / 失败 / #374 后台）。
 *
 * [Downloading] 里的 `received`/`total` 是**真实字节读数**（来自 [Link.openAttachment] 的进度
 * 回调），界面据此画百分比而不是无限转圈；`total<=0`（服务端没给长度）时退化成"转圈 + 已下字节"。
 */
internal sealed interface AttachmentStatus {
    /**
     * #1155：字节还没到（下载任务已起、第一次进度回调之前）。**它不显示任何终态样副标题**
     * （不是 `mime · size`，那是 Ready 的样子）——否则「下好了」和「还没下」在气泡上长得一模一样，
     * 判据 `attachment_download_lifecycle` 的读屏就会在下好之前读到那份像完成体的 `mime · size`，
     * 同一个包时红时绿。
     */
    data object Pending : AttachmentStatus
    /** 还没开始（超过自动预取上限、等用户点开）。 */
    data object Idle : AttachmentStatus
    data class Downloading(val received: Long, val total: Long) : AttachmentStatus
    data class Ready(val file: java.io.File) : AttachmentStatus
    data class Failed(val reason: String, val retryable: Boolean = true) : AttachmentStatus
}

/** 0…1 的完成比例；总量未知（[total]<=0）→ null。纯函数，JVM 单测直接钉。 */
internal fun attachmentFraction(received: Long, total: Long): Float? =
    if (total <= 0L) null else (received.toDouble() / total.toDouble()).coerceIn(0.0, 1.0).toFloat()

/**
 * M-1011（#373）：失败时气泡副标题显示的**原因**。
 *
 * [MediaResume.classify] 已经把传输层异常归类成可读原因（限流/丢包/超时/离线/身份失效…），
 * [AttachmentPrefetch] 逐字存进 [AttachmentStatus.Failed.reason]；这里只做一件事：原因可用就照抄它，
 * 拿不到（null/空白）或只有内部占位串 `download failed` 时才退回通用文案 —— 否则用户永远只看到
 * 「下载失败」，不知道为什么下不下来（#373 的原话）。
 *
 * 纯函数（不碰 Android / Context），JVM 单测直接钉。
 */
internal fun attachmentFailureText(reason: String?, generic: String): String {
    val r = reason?.trim().orEmpty()
    return if (r.isEmpty() || r == "download failed") generic else r
}

/**
 * #1155：一条**可从磁盘恢复的终态**附件状态。
 *
 * 只有 [Ready]/[Failed] 是终态 —— 进程被杀后，「下好了」和「为什么没下好」都还应该在，重进会话
 * 直接读到同一份，而不是退回到 [AttachmentStatus.Idle] 再从网络凑一遍（那正是判据
 * `attachment_download_lifecycle` 同码不同果的来源：重进时首次读屏常常读到 Idle 的 `mime · size`，
 * 而不是失败原因）。中间态（下载中）不持久化：进程没了，那次下载本来也不存在了。
 */
internal sealed interface PersistedAttachment {
    data class Ready(val path: String) : PersistedAttachment
    data class Failed(val reason: String, val retryable: Boolean) : PersistedAttachment
}

/**
 * [#PersistedAttachment] 的磁盘编解码。**纯函数**（只碰字符串），JVM 单测直接钉。
 *
 * 行格式（`\t` 分隔；url/路径/原因都不含 `\t`/换行，故无需转义）：
 * - `ready\t<url>\t<path>`
 * - `failed\t<url>\t<0|1>\t<reason>`
 * 字段不足 / 未知类型 / 空 url 一律**跳过**（宁可退回 Idle，也不许凭一行残缺文本编出假终态）。
 */
internal fun encodeAttachmentStates(entries: Map<String, PersistedAttachment>): String =
    entries.entries.joinToString("\n") { (url, st) ->
        when (st) {
            is PersistedAttachment.Ready -> "ready\t$url\t${st.path}"
            is PersistedAttachment.Failed -> "failed\t$url\t${if (st.retryable) 1 else 0}\t${st.reason}"
        }
    }.let { if (it.isEmpty()) "" else "$it\n" }

internal fun decodeAttachmentStates(text: String): Map<String, PersistedAttachment> {
    val out = LinkedHashMap<String, PersistedAttachment>()
    for (line in text.split('\n')) {
        if (line.isBlank()) continue
        val f = line.split('\t')
        when {
            f.size >= 3 && f[0] == "ready" && f[1].isNotBlank() && f[2].isNotBlank() ->
                out[f[1]] = PersistedAttachment.Ready(f[2])
            f.size >= 4 && f[0] == "failed" && f[1].isNotBlank() && f[3].isNotBlank() ->
                out[f[1]] = PersistedAttachment.Failed(f[3], retryable = f[2] != "0")
            else -> continue
        }
    }
    return out
}

/**
 * #1180：「读一次」单飞闸门。与 [AttachmentPrefetch] 的读盘同一条思路 —— **compute 只在
 * [scope]（后台）里跑，闸门锁只护「谁先建这个任务」这一瞬**：
 * - 多个调用者共享同一份 [Deferred]，[compute] 至多执行一次（进程内只读一次文件）；
 * - [ensure] 的调用方（哪怕在主线程）**永远不等待**别人正在跑的阻塞 IO（锁在读盘之外）。
 *
 * 纯 Kotlin（不碰 Android），JVM 单测直接钉「跑一次」与「不在调用方同步执行」。
 */
internal class OneShotGate {
    private val lock = Any()
    @Volatile private var job: Deferred<Unit>? = null

    fun ensure(scope: CoroutineScope, compute: () -> Unit): Deferred<Unit> {
        job?.let { return it }
        synchronized(lock) {
            job?.let { return it }
            return scope.async { compute() }.also { job = it }
        }
    }
}

/**
 * A-382 + M-457：把**收到的**非图片附件在气泡出现时就下进 `cacheDir/attachments`。
 *
 * 与 [MediaPrefetch] 同一个理由：取数不能挂在 composition 的作用域上 —— LazyColumn 会销毁划
 * 出屏幕的行，被取消的协程什么都不报（"ensure enter" 之后一片安静，没有文件、没有错误、没有
 * 缓存项）。应用作用域让下载哪怕用户立刻划走也会落地，结果留在缓存里供下次秒开，也供存储页
 * 统计。离开聊天窗口 / 退到后台都只是"不再订阅"，任务照跑，重进拿回同一份进度（#374）。
 *
 * 去重：同一个 url 同时只下一次（`jobs` 里在飞的任务），因为气泡树每帧重建，LaunchedEffect 会重跑。
 */
internal object AttachmentPrefetch {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** url → 可见状态。后台任务更新它，界面订阅它；离开界面不销毁。 */
    private val states = ConcurrentHashMap<String, MutableStateFlow<AttachmentStatus>>()

    /** url → 在飞的下载任务。存在全局对象里、不随调用方取消 —— 这就是"跨视图存活"的机制。 */
    private val jobs = ConcurrentHashMap<String, Deferred<java.io.File?>>()
    private val lock = Any()

    /**
     * #1155：url → 落盘的**终态**。进程被杀（`am force-stop` / 冷启）后，重进会话的首次读屏必须
     * 还看到同一份「已收到尺寸 / 失败原因」，而不是退回 Idle 再从网络凑一遍。
     */
    private val persisted = ConcurrentHashMap<String, AttachmentStatus>()
    @Volatile private var persistedLoaded = false
    /** #1180：落盘加载的回填协程「只发一次」标记。原子量 ⇒ 主线程路径**不碰锁**。 */
    private val loadStarted = java.util.concurrent.atomic.AtomicBoolean(false)
    /** #1180：读盘单飞闸门（见 [OneShotGate]）。读盘体在 IO 上跑，闸门锁只护「谁先建任务」。 */
    private val persistedGate = OneShotGate()

    private fun storeFile(ctx: Context) = java.io.File(ctx.filesDir, "attachment-states.tsv")

    /**
     * 懒加载落盘终态（进程内只读一次）。Ready 的落盘文件已被清掉时丢弃该条，避免指向不存在的文件。
     *
     * #1180：**单飞 + 不在持锁期间读盘**。[persistedGate] 保证文件只读一次；读盘体 [readPersisted]
     * 在 [scope]（Dispatchers.IO）里跑，锁只在「谁先建任务」那一瞬被持有 —— 所以主线程 [warmPersisted]
     * 最多等一个瞬时判断，**永远等不到别的线程正在读的文件**（e5a5933 把读搬到了后台、却仍把
     * `loadLock` 留在读盘上的那处 UI 线程阻塞点，在这里清掉）。调用方一律 `await` 同一份结果。
     */
    private suspend fun ensurePersistedLoaded(ctx: Context) {
        if (persistedLoaded) return
        persistedGate.ensure(scope) { readPersisted(ctx) }.await()
    }

    /** 真正的读盘体：**只在 [scope] 上跑、不持任何锁**（否则又成 UI 线程阻塞点）。 */
    private fun readPersisted(ctx: Context) {
        runCatching {
            val f = storeFile(ctx)
            if (f.isFile) {
                decodeAttachmentStates(f.readText()).forEach { (url, p) ->
                    when (p) {
                        is PersistedAttachment.Ready ->
                            persisted[url] = AttachmentStatus.Ready(java.io.File(p.path))
                        is PersistedAttachment.Failed ->
                            persisted[url] = AttachmentStatus.Failed(p.reason, p.retryable)
                    }
                }
            }
        }
        persistedLoaded = true
    }

    /**
     * #1180：把落盘终态的加载**甩到后台**，主线程只 compareAndSet 一个一次性标记（**不碰锁**）。
     * 加载完成后，把终态补给已建好、还停在 [AttachmentStatus.Idle] 的 flow（#1155：重进会话首次
     * 读屏仍看到同一份「已收到尺寸 / 失败原因」，而不是等下一次网络往返）。
     *
     * 只读一次：回填协程只发一次（[loadStarted]），真正的文件读由 [persistedGate] 单飞（见
     * [ensurePersistedLoaded]）—— 无论多少条附件行同时来，都只读一次文件。
     */
    private fun warmPersisted(ctx: Context) {
        if (persistedLoaded) return
        if (!loadStarted.compareAndSet(false, true)) return
        scope.launch {
            ensurePersistedLoaded(ctx)
            for ((u, flow) in states) {
                // 有在飞任务的说明 [start] 正在处理它（先等同一份加载、再判终态），别在这里抢改。
                if (flow.value == AttachmentStatus.Idle && jobs[u] == null) {
                    persisted[u]?.let { flow.value = it }
                }
            }
        }
    }

    /**
     * 把终态写盘（在 [scope]（IO）上，`force-stop` 前一定落定）。中间态不写。
     *
     * #1180：本方法只许在 [scope] 的协程里调（[start] 的 async 就是），**绝不在 UI 线程**；写盘前
     * `await` 同一份落盘加载（[ensurePersistedLoaded]），不阻塞主线程。
     */
    private suspend fun persist(ctx: Context, url: String, status: AttachmentStatus) {
        // #1180：写盘前先把旧终态并进来（只读一次）；否则「加载还没跑完就写」会把别的附件终态一并抹掉。
        ensurePersistedLoaded(ctx)
        when (status) {
            is AttachmentStatus.Ready -> if (status.file.isFile) persisted[url] = status
            is AttachmentStatus.Failed -> persisted[url] = status
            else -> return
        }
        val snapshot: Map<String, PersistedAttachment> = persisted.entries.mapNotNull { (u, st) ->
            when (st) {
                is AttachmentStatus.Ready ->
                    PersistedAttachment.Ready(st.file.absolutePath).takeIf { st.file.isFile }?.let { u to it }
                is AttachmentStatus.Failed -> u to PersistedAttachment.Failed(st.reason, st.retryable)
                else -> null
            }
        }.toMap()
        runCatching { storeFile(ctx).writeText(encodeAttachmentStates(snapshot)) }
    }

    /**
     * M-1195：**纯观察** —— 只取/建这条 url 的状态流，不读盘、不持锁、不起下载。
     *
     * 供 composable 在 `remember{}`（组合期）里调用。滚动时 LazyColumn 会销毁并重建划出屏幕的行，
     * `remember{}` 随之重跑，所以这个函数必须是「主线程上的瞬间内存操作」。以前组合期直接调
     * [request]（→ [flowOf] 读盘 + [start] 抢 `synchronized(lock)`），滚动每帧都在组合期里重复请求
     * 并竞争那把全局锁 —— 这正是 M-1195 量到的 scroll jank 热点。
     */
    fun observe(ctx: Context, url: String): StateFlow<AttachmentStatus> =
        states.getOrPut(url) { MutableStateFlow(persisted[url] ?: AttachmentStatus.Idle) }

    /**
     * M-1195：**副作用入口** —— 起下载 / 懒加载落盘终态。**只能在 `LaunchedEffect` 或事件回调里调**，
     * 不许在组合期调；幂等（已有在飞任务 / 已是终态时 [start] 走无锁快路径直接返回）。
     */
    fun prefetch(ctx: Context, url: String, name: String, mime: String?, size: Long) {
        // flowOf 建流并触发懒加载（warmPersisted 单飞且读盘在 IO）；这里只为建流，不取返回值。
        flowOf(ctx, url)
        // 超过上限的大附件不自动下（避免一收到大视频就吃满流量），等用户点开时 [ensure] 再下。
        if (shouldPrefetchAttachment(size)) start(ctx, url, name, mime)
    }

    /**
     * 兼容旧调用方：取流 + 起下载（会读盘/持锁）。**不要**在组合期调 —— 组合期用 [observe]（取流）
     * + `LaunchedEffect` 里的 [prefetch]（副作用）。
     */
    fun request(ctx: Context, url: String, name: String, mime: String?, size: Long): StateFlow<AttachmentStatus> {
        val flow = flowOf(ctx, url)
        // 超过上限的大附件不自动下（避免一收到大视频就吃满流量），等用户点开时 [ensure] 再下。
        if (shouldPrefetchAttachment(size)) start(ctx, url, name, mime)
        return flow
    }

    /**
     * 用户在气泡上点「打开/另存为」：确保这份附件落到本地（后台已在飞就合并到同一份），
     * 完成后返回文件；失败返回 null（界面据此显示可重试的失败态）。
     */
    suspend fun ensure(ctx: Context, url: String, name: String, mime: String?): java.io.File? {
        (flowOf(ctx, url).value as? AttachmentStatus.Ready)?.let { return it.file }
        start(ctx, url, name, mime)
        val file = jobs[url]?.await()
        // #1180：加载是异步的，await 可能落在「终态已补进 flow、但 job 已自清」的窗口里 —— 以 flow 为准。
        return file ?: (flowOf(ctx, url).value as? AttachmentStatus.Ready)?.file
    }

    /** 失败后重试：清掉失败态，重新起一次后台下载。 */
    fun retry(ctx: Context, url: String, name: String, mime: String?) {
        synchronized(lock) {
            if (jobs[url]?.isActive == true) return
            jobs.remove(url)
            // 显式重试 = 放弃那条落盘终态；否则 [start] 里「终态已落盘就不重下」会把它挡回去。
            persisted.remove(url)
        }
        states[url]?.value = AttachmentStatus.Idle
        start(ctx, url, name, mime)
    }

    private fun flowOf(ctx: Context, url: String): MutableStateFlow<AttachmentStatus> {
        // #1180：这里**只**读内存、绝不读磁盘 —— `request()` 在 `remember{}` 里跑在主线程，
        // 同步读文件正是 0.7.110 进聊天/滚动第一帧卡顿的热点。落盘加载甩给 [warmPersisted]。
        val flow = states.getOrPut(url) {
            MutableStateFlow(persisted[url] ?: AttachmentStatus.Idle)
        }
        warmPersisted(ctx)
        return flow
    }

    private fun start(ctx: Context, url: String, name: String, mime: String?) {
        if (url.isBlank()) return
        val flow = flowOf(ctx, url)
        // M-1195：**无锁快路径** —— 已是终态、或已有在飞任务时直接返回，绝不进 synchronized。
        // 滚动会把可见行反复重建/组合，[start] 会被每帧重复调用；每次都抢一把全局锁既没必要，又会
        // 与后台下载路径争锁（「滚动不重复请求不过 synchronized」要消掉的正是这条）。
        if (flow.value is AttachmentStatus.Ready || flow.value is AttachmentStatus.Failed) return
        if (jobs[url]?.isActive == true) return
        synchronized(lock) {
            if (jobs[url]?.isActive == true) return
            val job = scope.async {
                try {
                    // #1180：落盘终态只在**后台线程**读（且只读一次）。#1155：先把终态补给这条
                    // flow；已落盘终态 → 不自动重下（重进只订阅那份；重来必须用户显式 [retry]，
                    // 它已把 persisted[url] 清掉，所以这里不会把重试挡回去）。
                    ensurePersistedLoaded(ctx)
                    if (flow.value == AttachmentStatus.Idle) persisted[url]?.let { flow.value = it }
                    if (flow.value is AttachmentStatus.Ready || flow.value is AttachmentStatus.Failed) {
                        return@async (flow.value as? AttachmentStatus.Ready)?.file
                    }
                    // #1155：先落到 [Pending]（无终态样副标题），首个进度回调再变 Downloading。这样
                    // 「等字节」与「已收到尺寸」在界面上可分辨，读屏不会把未完成当成完成。
                    flow.value = AttachmentStatus.Pending
                    val result = Link.openAttachment(url, name, mime) { received, total ->
                        flow.value = AttachmentStatus.Downloading(received, total)
                    }
                    val file = result.getOrNull()
                    if (file != null) {
                        flow.value = AttachmentStatus.Ready(file)
                        persist(ctx, url, AttachmentStatus.Ready(file))
                        Diagnostics.note("attachment.prefetch", "${name.take(60)} ${file.length()} B")
                        file
                    } else {
                        val failed = AttachmentStatus.Failed(result.exceptionOrNull()?.message ?: "download failed")
                        flow.value = failed
                        persist(ctx, url, failed)
                        null
                    }
                } catch (t: Throwable) {
                    val failed = AttachmentStatus.Failed(t.message ?: "download failed")
                    flow.value = failed
                    persist(ctx, url, failed)
                    null
                } finally {
                    jobs.remove(url)
                }
            }
            jobs[url] = job
        }
    }
}
