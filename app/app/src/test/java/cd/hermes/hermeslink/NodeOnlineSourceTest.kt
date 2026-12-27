package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #109 — 节点在线态只有一个来源（`Link.contacts` = `/api/v1/contacts`）+ 一次合并（[mergeOnline]）。
 *
 * 现场（2026-11-09 04:00）：网关 REST 该行 online=true（`/api/v1/nodes` 也是 true、last_seen 即时），
 * 但会话副标题画「offline」、顶部浮层只有「Unknown」。根因不是"没合并"，而是 `presence` 帧那条路用
 * `copy(online = online)` **直接覆写**，而副标题/列表/资料卡又各读各的。本测试钉死的是**来源唯一 +
 * 派生唯一 + 缺行是"未知"而不是"离线"**。
 *
 * ⚠ #258 更新：当时把合并写成单调 OR（`current || incoming`）来挡"迟到的 presence=false 翻回 online"，
 * 但那条规则让 `false` 永远赢不了 —— 节点断网后灯一直绿（owner 报）。现在合并改为**最新值优先**，
 * 见 [mergeOnline] 与 AppPresenceFallbackTest；本文件 ⑤ 随即改写以反映新语义。
 */
class NodeOnlineSourceTest {

    private fun row(
        node: String = "node-1",
        profile: String = "default",
        online: Boolean,
        lastSeq: Long = 100,
    ) = Contact(
        node = node,
        profile = profile,
        online = online,
        // A-364: the four-state light reads node_state, so fixtures carry it too; the legacy
        // boolean alone would derive "unknown" and no longer mean "online".
        nodeState = if (online) "online" else "offline",
        preview = "hi",
        lastSeq = lastSeq,
        lastDirection = "node",
    )

    // ① 网关行 online=true、本地旧值 false → 合并后必须 online，不许被本地旧值翻回 false。
    @Test
    fun gatewayOnlineBeatsLocalFalse() {
        val local = row(online = false)
        val gateway = row(online = true)
        assertTrue(
            "网关说在线，本地旧值不许把它翻回离线",
            mergeContactRow(local, gateway).online,
        )
        // 同一口径用在 `presence` 帧那条路上。
        assertTrue(mergeOnline(current = false, incoming = true))
    }

    // ② 网关行 online=true、本地 true → 仍 online（幂等，不抖动）。
    @Test
    fun onlineMergeIsIdempotent() {
        val local = row(online = true)
        val gateway = row(online = true)
        assertTrue(mergeContactRow(local, gateway).online)
        assertTrue(mergeOnline(true, true))
        assertEquals(true, mergeContactRow(local, gateway).online)
    }

    // ③ 会话副标题 / 列表圆点 / 资料卡读的是**同一处派生**（同一个函数、同一份 Link.contacts）。
    @Test
    fun subtitleListAndProfileReadTheSameSource() {
        val contacts = listOf(row(node = "node-1", profile = "default", online = true))
        // 会话副标题（ChatScreen）与列表圆点（ContactsScreen 的 ContactRow）都走 nodeOnline。
        val list = nodeOnline(contacts, "node-1", "default")
        val subtitle = nodeOnline(contacts, "node-1", "default")
        // 资料卡（ProfileScreen 的 IdentityCard）走 contactOnlineOrNull —— 同一个来源。
        val profile = contactOnlineOrNull(contacts, "node-1", "default")
        assertTrue(list)
        assertEquals(list, subtitle)
        assertEquals(true, profile)
    }

    // ④ 资料卡不再读 /api/v1/nodes 的 detail.online（第二处来源已并掉）：
    //    函数签名里根本没有第二个源可传，网关行 online=true 时三处都必须 true。
    @Test
    fun secondSourceIsGone() {
        val contacts = listOf(row(online = true))
        assertEquals(true, contactOnlineOrNull(contacts, "node-1", "default"))
        assertTrue(nodeOnline(contacts, "node-1", "default"))
    }

    // ⑤ #258：presence=false 必须能把缓存里的 true 翻下来（#109 的单调 OR 让 false 永远赢不了，
    //    节点断网后灯一直绿到下次重拉）。合并规则已改为「以网关最新值为准」。
    @Test
    fun presenceFalseFlipsCachedOnline() {
        val contacts = mutableListOf(row(online = true))
        // presence 帧处理走 mergeOnline（Link.kt 的 "presence" 分支），presence 在有序 WebSocket 上
        // 到达即最新值。A-364：该分支同时更新 online 布尔与 nodeState（四态灯读后者），两者必须一起翻。
        contacts[0] = contacts[0].copy(
            online = mergeOnline(contacts[0].online, incoming = false),
            nodeState = "offline",
        )
        assertFalse("#258: presence=false 必须落到 UI", contacts[0].online)
        assertFalse(nodeOnline(contacts, "node-1", "default"))
    }

    // ⑥ 行还没落地 = "未知/加载"，不是"离线"：副标题不画 offline，资料卡显示 loading。
    @Test
    fun missingRowIsUnknownNotOffline() {
        val contacts = listOf(row(node = "m4", profile = "default", online = false))
        assertNull(contactOnlineOrNull(contacts, "node-1", "default"))
        assertFalse(nodeOnline(contacts, "node-1", "default"))
    }
}
