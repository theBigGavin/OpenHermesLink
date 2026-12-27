package cd.hermes.hermeslink

/**
 * 小程序清单的刷新（HO-8 第一刀）。
 *
 * 为什么先切这一块：它是 Link.kt 里**最独立**的一段 —— 只读 `api`、只写 `miniApps` / `reason`，
 * 不碰 socket、不碰合并、不碰通知。把"怎么切"这件事先在一个小地方验证过（成员 → 扩展函数、
 * 调用点不变），后面切更大的块（handoff / 设备）才有参照。
 *
 * 调用点仍然是 `Link.refreshMiniApps()`：object 的扩展函数与成员调用写法完全一致。
 */
internal suspend fun Link.refreshMiniApps() {
    val client = api ?: return
    try {
        val fresh = client.manifest()
        // 维护 agent 跟着同一次刷新落盘：它是交付事实，客户端不能自己猜收件人。
        runCatching { client.maintenanceNode() }
            .onFailure { Diagnostics.note("manifest.maintenance", it.message ?: "unreadable") }
            .getOrNull()
            ?.takeIf { it.isNotBlank() }
            ?.let { node -> rememberMaintenanceNode(node) }
        // 收藏夹坐标也落盘（A-502）：冷启动第一帧要判这条会话是不是本地收藏夹，不能等联系人 REST。
        runCatching { client.favoritesSession() }
            .onFailure { Diagnostics.note("manifest.favorites", it.message ?: "unreadable") }
            .getOrNull()
            ?.let { fav -> rememberFavoritesSession(fav.node, fav.profile, fav.title) }
        onMain {
            miniApps.clear()
            miniApps.addAll(fresh)
        }
        OpFailures.clear(OpFailures.MINIAPPS_MANIFEST)
    } catch (e: Exception) {
        val message = e.message ?: e::class.java.simpleName
        // 非链路失败：内联在小程序页，不进 reason（A-272）。
        OpFailures.note(OpFailures.MINIAPPS_MANIFEST, message)
    }
}

/** 远程桌面的短票（失败返回空串：调用方据此显示原因，不静默开一个白页）。 */
internal suspend fun Link.vncTicket(): String =
    runCatching { api?.vncUrl().orEmpty() }.getOrDefault("")

/**
 * 远程桌面的一次分配 = 网关短票 + 直连候选。失败返回 null。
 *
 * 单独一个入口而不是把字段塞进 `vncTicket()`：选哪条链路要看**实测结果**，
 * 调用方拿到分配之后才能决定（见 `VncDirectRoute.pick`）。
 */
internal suspend fun Link.vncAllocation(target: String = "m1"): VncAllocation? {
    // api 未就绪时 `api?.vncAllocation` 整体是 null 而不是异常：runCatching 抓不到、
    // onFailure 不触发 —— 不在这里留痕就回到 #216 的"静默 null + 误导文案"。
    val client = api ?: run {
        Diagnostics.note("vnc.alloc", "allocation empty: api not ready (not linked)")
        return null
    }
    return runCatching { client.vncAllocation(target) }
        // 失败要留痕：静默的 getOrNull 会让"远程桌面为什么没直连"无从查起（审计 S3）。
        .onFailure { Diagnostics.note("vnc.alloc", "allocation failed: ${it.message}") }
        .getOrNull()
}

/**
 * 不是网关清单条目、但当前要打开的小程序（远程桌面就是这一类：它的 URL 是按设备签的短票，
 * 每次都不同，不能进静态清单）。
 *
 * 为什么需要：导航只带 slug，`MiniAppScreen` 按 slug 从清单里找条目；找不到就 popBackStack，
 * 表现是"点了没反应/黑屏"。这里放一次性条目，路由解析时作为兜底。
 */
internal object EphemeralMiniApps {
    val map: MutableMap<String, MiniApp> = androidx.compose.runtime.mutableStateMapOf()
}
