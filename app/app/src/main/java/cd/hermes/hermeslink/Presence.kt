package cd.hermes.hermeslink

/**
 * A-364 — 节点在线态的**唯一合并规则**（#258 引入，取代 #109 的单调 OR）：以网关最新值为准。
 *
 * #109 把它写成 `current || incoming`，本意是挡一条迟到的 `presence{online:false}` 把 REST 的
 * online=true 翻回离线；但单调 OR 把「false 永远赢不了」焊死了：节点 23:38 断网、网关 23:58 广播
 * `presence{online:false}`，缓存里的 true OR 住 false，灯一直绿到下次重拉 `/api/v1/contacts`
 * （owner 报，实测）。本单把规则改成最新值优先 —— false 必须能落到 UI。
 *
 * [incomingNewer] 区分两种「新」：
 *  * presence 帧在一条有序 WebSocket 上按网关广播顺序到达 → 恒为此刻最新（默认 true）；
 *  * REST 兜底快照只有**在发请求之后没有更新的 presence 帧**时才算最新（见 [Link.refreshContacts]
 *    的 pullStartedAt）—— 否则 F5 的「节点在请求飞行途中上线」会被迟到的快照翻回离线。
 *
 * 纯函数，单测见 AppPresenceFallbackTest / NodeOnlineSourceTest。
 */
internal fun mergeOnline(current: Boolean, incoming: Boolean, incomingNewer: Boolean = true): Boolean =
    if (incomingNewer) incoming else current

/**
 * #109 — 节点在线态的**旧布尔派生**：只从 [contacts]（`Link.contacts`，即 `/api/v1/contacts`
 * 那份数据）取那一行的 `online` 字段。
 *
 * 返回 null = 这一行还没落地（冷启动/尚未同步），与 false（网关说离线）是两回事。
 *
 * A-364：这是**旧布尔**路径。四态灯与文案一律用 [nodePresence] —— 它读网关的 `node_state`，
 * 字段缺失走 unknown，而不是被这个默认 false 画成「离线」。
 */
internal fun contactOnlineOrNull(contacts: List<Contact>, node: String, profile: String): Boolean? =
    contacts.firstOrNull { it.node == node && it.profile == profile }?.online

/**
 * A-364 — 节点在线态的**四态**（单一派生，唯一的灯/文案来源）。
 *
 * `online` 实心彩点 / `stale` 空心描边彩点（链路在但心跳变稀，网关 G-363 判定 90–300s 无心跳）/
 * `offline` 实心灰点 / `unknown` 空心灰点（本地还没有这一行，或这一行是本地缓存兜底、网关的
 * `node_state` 还没到）。
 *
 * 关键：**字段缺失一律 unknown，不许退化成 offline，更不许编造在线**。旧 [Contact.online] 布尔只作
 * `online == (node_state == "online")` 的便利镜像，四态灯不读它 —— 否则网关尚未上线 `node_state`
 * 时 `online` 默认 false 会被画成「离线」，正是本单要消除的歧义。
 */
internal enum class NodePresence { ONLINE, STALE, OFFLINE, UNKNOWN }

/** 网关 `node_state` 原文 → 四态。未知/缺失/无法识别的取值一律 [NodePresence.UNKNOWN]。 */
internal fun parseNodePresence(raw: String?): NodePresence =
    when (raw?.trim()?.lowercase()) {
        "online" -> NodePresence.ONLINE
        "stale" -> NodePresence.STALE
        "offline" -> NodePresence.OFFLINE
        else -> NodePresence.UNKNOWN
    }

/**
 * A-364 — 四态取数（纯函数）。没有该 `(node, profile)` 行 = unknown；有行但 [Contact.nodeState]
 * 缺失 = unknown。两种「没有数据」都不等于「离线」。
 */
internal fun nodePresence(contacts: List<Contact>, node: String, profile: String): NodePresence {
    val row = contacts.firstOrNull { it.node == node && it.profile == profile }
        ?: return NodePresence.UNKNOWN
    return parseNodePresence(row.nodeState)
}

/**
 * [nodePresence] 的布尔便捷版：只回答「是否确定在线」。stale/offline/unknown 都是 false ——
 * 给那些只分「在/不在」的旧调用点（如 outbox 投递）。
 */
internal fun nodeOnline(contacts: List<Contact>, node: String, profile: String): Boolean =
    nodePresence(contacts, node, profile) == NodePresence.ONLINE

/** A-364 — 状态灯的纯样式映射：`filled` 实心 vs 空心，`colored` 彩 vs 灰。 */
internal data class PresenceDot(val filled: Boolean, val colored: Boolean)

/**
 * A-364 — 「stale 有环无芯」钉在这里：stale 必须**空心描边彩点**（colored=true, filled=false），
 * unknown 必须**空心灰点**（colored=false, filled=false），不许把 unknown 画成 offline，也不许
 * 为了好看把 stale 并进 online。纯函数，单测见 AppPresenceFallbackTest。
 */
internal fun presenceDot(presence: NodePresence): PresenceDot = when (presence) {
    NodePresence.ONLINE -> PresenceDot(filled = true, colored = true)
    NodePresence.STALE -> PresenceDot(filled = false, colored = true)
    NodePresence.OFFLINE -> PresenceDot(filled = true, colored = false)
    NodePresence.UNKNOWN -> PresenceDot(filled = false, colored = false)
}

/** A-364 — 只有「链路失联 / 离线」才补最后活跃时间；在线/未知不编时间。 */
internal fun presenceShowsLastActive(presence: NodePresence): Boolean =
    presence == NodePresence.STALE || presence == NodePresence.OFFLINE
