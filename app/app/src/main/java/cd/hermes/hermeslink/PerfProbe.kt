package cd.hermes.hermeslink

import android.content.Context
import cd.hermes.hermeslink.data.HermesDatabase
import cd.hermes.hermeslink.ui.ChatGrouping
import cd.hermes.hermeslink.ui.ChatRowInput
import java.io.File
import java.time.Instant
import java.time.format.DateTimeFormatter

/**
 * 设置 → 维护 → **性能测试**：用本机真实数据量一遍热路径，把结果写进文件。
 *
 * 为什么要有它：mac 端曾整个 App 转圈，追了一整轮才定位到"每行 new 一个日期格式化器"。
 * 那次的教训是 —— 卡顿必须能用读数回答，不能靠现象描述猜。点一下按钮就得到
 * 「这台设备、这个会话规模下，各段耗时是多少」，把文件发给维护者即可。
 *
 * 只读：不写消息、不改游标、不触发同步。
 */
object PerfProbe {

    data class Result(val lines: List<String>, val path: String) {
        val summary: String get() = lines.joinToString("\n")
    }

    suspend fun run(ctx: Context): Result {
        val out = mutableListOf<String>()
        val started = System.currentTimeMillis()
        out += "HermesLink 性能测试  ${DateTimeFormatter.ISO_INSTANT.format(Instant.now())}"
        out += "版本 ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})" +
            "  Android ${android.os.Build.VERSION.RELEASE} · ${android.os.Build.MODEL}"

        val dao = HermesDatabase.get(ctx).messageDao()
        val convs = Link.contacts.toList()

        // ---- 1. 规模：所有耗时都跟它相关，先写最前面 ----
        var totalRows = 0
        var largestNode = convs.firstOrNull()?.node
        var largestProfile = convs.firstOrNull()?.profile
        var largestCount = 0
        for (c in convs) {
            // 只 COUNT：以前用 listByConversation(...).size 统计规模，等于把每个会话的整段消息
            // 都读进内存，光这一项就能占掉几十毫秒，还把"规模"这一段的读数搞成了"读盘速度"。
            val rows = runCatching { dao.countByConversation(c.node, c.profile) }.getOrDefault(0)
            totalRows += rows
            if (rows > largestCount) {
                largestCount = rows
                largestNode = c.node
                largestProfile = c.profile
            }
        }
        val dbPath = ctx.getDatabasePath("hermeslink.db")
        out += ""
        out += "[规模]"
        out += "  会话 ${convs.size} 个，库内消息 $totalRows 条，库文件 ${dbPath.length()} 字节"
        if (largestNode != null && largestProfile != null) {
            out += "  最大会话 $largestNode/$largestProfile：$largestCount 条"
        }

        // ---- 统一指标（0.6.2）：两端同一组字段名，可直接并排看 ----
        // 只写"我们真的量了"的项；平台特有项在下面的段落里单独标明。
        var groupingMs = 0.0
        var storeMs = 0.0
        var firstPaintMs = 0.0

        // ---- 2. 分组（纯函数，每帧都在算） ----
        if (largestNode != null && largestProfile != null) {
            val node = largestNode
            val profile = largestProfile
            val entities = runCatching { dao.listByConversation(node, profile) }.getOrDefault(emptyList())
            val inputs = entities.map { ChatRowInput(atMs = 0L, direction = it.direction) }
            val times = (0 until 5).map {
                val t0 = System.nanoTime()
                ChatGrouping.decorate(inputs)
                (System.nanoTime() - t0) / 1_000_000.0
            }
            out += ""
            out += "[分组 decorate]  ${inputs.size} 行 × 5 次"
            out += "  " + times.joinToString(" / ") { String.format("%.1fms", it) }
            groupingMs = times.min()

            // ---- 3. DB 读整段（首屏/翻页都走它） ----
            val dbTimes = (0 until 5).map {
                val t0 = System.nanoTime()
                dao.listByConversation(node, profile)
                (System.nanoTime() - t0) / 1_000_000.0
            }
            out += ""
            out += "[DB 读整段]  $largestCount 条 × 5 次"
            out += "  " + dbTimes.joinToString(" / ") { String.format("%.1fms", it) }

            // store_ms：打开会话读一屏（200 条）。与 mac 的"缓存解码 200 条"同一语义。
            val firstScreen = runCatching { dao.recentByConversation(node, profile, 200) }
                .getOrDefault(emptyList())
            storeMs = (0 until 5).minOf {
                val t = System.nanoTime()
                runCatching { dao.recentByConversation(node, profile, 200) }
                (System.nanoTime() - t) / 1_000_000.0
            }
            // firstpaint_ms：首屏模型就绪（取一屏 + 装饰），不含 GPU 绘制 —— 两端同一条定义。
            firstPaintMs = (0 until 5).minOf {
                val t = System.nanoTime()
                ChatGrouping.decorate(firstScreen.map { ChatRowInput(atMs = 0L, direction = it.direction) })
                (System.nanoTime() - t) / 1_000_000.0
            }
        }

        // ---- 4. 时间解析（历史事故：每次新建格式化器） ----
        val stamp = "2026-10-30T09:03:00.123456Z"
        val tParse = System.nanoTime()
        repeat(2000) { runCatching { Instant.parse(stamp) } }
        val timeParseMs = (System.nanoTime() - tParse) / 1_000_000.0
        out += ""
        out += "[时间解析]  2000 次 ${String.format("%.1fms", timeParseMs)}"

        // ---- 5. 链路 ----
        // ---- 5. 网络往返（与 macOS 端同一段，跨端可比） ----
        val t0 = System.nanoTime()
        val netOk = runCatching { Link.apiOrThrow().contacts() }.isSuccess
        val netMs = (System.nanoTime() - t0) / 1_000_000.0
        if (netOk) {
            out += ""
            out += "[网络]  /api/v1/contacts 往返 ${String.format("%.0fms", netMs)}"
        } else {
            out += ""
            out += "[网络]  未连接或网关不可达，跳过"
        }

        out += ""
        out += "[链路]  ${Link.state.value}"
        Diagnostics.summary()?.let { out += "  $it" }

        val total = (System.currentTimeMillis() - started).toDouble()
        out += ""
        out += "总耗时 ${String.format("%.1fms", total)}"
        out += "口径：本机所有段落之和，含仅本平台测量的项（DB 读整段、链路）。"
        out += "七项统一指标见文件开头；「平台特有」的段落不参与跨端比较。"

        // ---- 统一指标块：两端同名字段，tools/check_perf_fields.py 直接校验 ----
        val mem = android.os.Debug.MemoryInfo().also { android.os.Debug.getMemoryInfo(it) }
        fun f1(v: Double) = String.format(java.util.Locale.US, "%.1f", v)
        val header = listOf(
            "platform=android version=${BuildConfig.VERSION_NAME}(${BuildConfig.VERSION_CODE})",
            "scale convs=${convs.size} msgs=$totalRows bytes=${dbPath.length()}",
            "grouping_ms=${f1(groupingMs)} n=$largestCount",
            "timeparse_ms=${f1(timeParseMs)} n=2000",
            "store_ms=${f1(storeMs)} n=${minOf(200, largestCount)}",
            "net_ms=${f1(netMs)} n=1",
            "firstpaint_ms=${f1(firstPaintMs)} n=${minOf(200, largestCount)}",
            "rss_mb=${f1(mem.totalPss / 1024.0)}",
        )
        out.addAll(1, header)

        // ---- 落盘 + 进诊断日志 ----
        val dir = File(ctx.filesDir, "perf").apply { mkdirs() }
        // 与 mac 同一个文件名格式：perf-<ISO8601>.log（两端放到一起就能按时间排序）。
        val iso = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
            .withZone(java.time.ZoneOffset.UTC).format(java.time.Instant.now())
        val file = File(dir, "perf-$iso.log")
        runCatching { file.writeText(out.joinToString("\n") + "\n") }
        out.forEach { DebugLog.add("perf", it) }
        return Result(out, file.absolutePath)
    }
}
