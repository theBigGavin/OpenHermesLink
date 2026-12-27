package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #258 — presence=false 必须能覆盖缓存里的 true（App 侧在线态兜底）。
 *
 * 现场：网关 #254 修好后（`presence{online:false}` 会广播），App 上的灯**仍然是绿的**，因为
 * [mergeOnline] 写的是 `current || incoming`（#109 的单调 OR）：节点 23:38 断网，网关 23:58 广播
 * `presence{online:false}`，缓存里的 true OR 住 false，灯一直绿到下次重拉 `/api/v1/contacts`。
 *
 * 本测试钉三条边界：
 *   a. 缓存 true + `presence{online:false}` → UI 读到 false；
 *   b. 缓存 true + 兜底拉取回来 false → false；
 *   c. 从没有任何信息 → 不显示在线（不许默认绿，也不许"删掉 merge"式地一律画离线）。
 *
 * 合并规则见 Link.kt 的 [mergeOnline]；兜底拉取周期见 [PRESENCE_FALLBACK_INTERVAL_MS]。
 */
class AppPresenceFallbackTest {

    private fun row(
        node: String = "m1",
        profile: String = "default",
        online: Boolean,
        lastSeq: Long = 100,
    ) = Contact(
        node = node,
        profile = profile,
        online = online,
        preview = "hi",
        lastSeq = lastSeq,
        lastDirection = "node",
    )

    // a. 缓存有该节点 true + 收到 presence{online:false} → UI 读到的 online 变 false。
    @Test
    fun presenceFalseFlipsCachedTrue() {
        assertFalse(
            "presence=false 必须把缓存里的 true 翻到 UI",
            mergeOnline(current = true, incoming = false),
        )
    }

    // b. 缓存 true + 兜底拉取回来 false → 变 false（拉取是唯一真源，presence 只作加速）。
    @Test
    fun fallbackPullFalseOverridesCachedTrue() {
        val merged = mergeContactRow(local = row(online = true), incoming = row(online = false))
        assertFalse("兜底拉取回 false 必须落到 UI", merged.online)
        assertFalse(nodeOnline(listOf(merged), "m1", "default"))
    }

    // c. 从没有任何信息 → 不显示在线（新节点默认不亮绿，未知≠在线）。
    @Test
    fun neverHeardNodeIsNotOnline() {
        val contacts = emptyList<Contact>()
        assertNull("没有该节点的行 = 未知，不是在线", contactOnlineOrNull(contacts, "m1", "default"))
        assertFalse("未知绝不能画成在线", nodeOnline(contacts, "m1", "default"))
    }

    // 反向锚：拉取回 true 也必须能点亮缓存里离线的那一行（不是只让 false 单向赢）。
    @Test
    fun fallbackPullTrueLightsCachedOfflineRow() {
        val merged = mergeContactRow(local = row(online = false), incoming = row(online = true))
        assertTrue(merged.online)
        assertEquals(true, contactOnlineOrNull(listOf(merged), "m1", "default"))
    }

    // F5 边界：拉取发起之后才到的 presence 比快照新，迟到的快照 false 不许把它翻回离线。
    // （只让"新到"赢，不是无条件让 false 赢 —— 否则又变成另一种失真。）
    @Test
    fun newerPresenceIsNotRolledBackByStalePullSnapshot() {
        assertTrue(
            "拉取发起后到的 presence=true 比快照新，不许被快照 false 覆盖",
            mergeOnline(current = true, incoming = false, incomingNewer = false),
        )
    }

    private fun stateRow(nodeState: String?, online: Boolean = nodeState == "online") = Contact(
        node = "m1",
        profile = "default",
        online = online,
        nodeState = nodeState,
        preview = "hi",
        lastSeq = 100,
        lastDirection = "node",
    )

    // A-364-1：四态取数 —— node_state 的三个网关取值各自映射到 ONLINE / STALE / OFFLINE。
    @Test
    fun nodeStateFieldMapsToFourStates() {
        assertEquals(NodePresence.ONLINE, nodePresence(listOf(stateRow("online")), "m1", "default"))
        assertEquals(NodePresence.STALE, nodePresence(listOf(stateRow("stale")), "m1", "default"))
        assertEquals(NodePresence.OFFLINE, nodePresence(listOf(stateRow("offline")), "m1", "default"))
    }

    // A-364-2（反向）：网关未上线 node_state → 字段缺失必须走 unknown，不许编造在线、也不许画成离线。
    // 这条就是"把 node_state 字段删掉"的反向锚：镜像旧 `online` 布尔（true/false 都试）也必须是 unknown。
    @Test
    fun missingNodeStateFieldIsUnknownNotOnlineNorOffline() {
        val onlineBoolOnly = stateRow(nodeState = null, online = true)
        val offlineBoolOnly = stateRow(nodeState = null, online = false)
        assertEquals(
            "字段缺失 + online=true 仍是未知，不许编造在线",
            NodePresence.UNKNOWN,
            nodePresence(listOf(onlineBoolOnly), "m1", "default"),
        )
        assertEquals(
            "字段缺失 + online=false 是未知，不是离线",
            NodePresence.UNKNOWN,
            nodePresence(listOf(offlineBoolOnly), "m1", "default"),
        )
        assertFalse("未知绝不能画成在线", nodeOnline(listOf(onlineBoolOnly), "m1", "default"))
    }

    // A-364-2b：本地没有该 (node, profile) 行 → unknown（与"网关说离线"区分）。
    @Test
    fun localMissingRowIsUnknown() {
        assertEquals(NodePresence.UNKNOWN, nodePresence(emptyList(), "m1", "default"))
        assertEquals(
            NodePresence.UNKNOWN,
            nodePresence(listOf(stateRow("online", online = true).copy(node = "m4")), "m1", "default"),
        )
    }

    // A-364-3：「stale 有环无芯」钉死在纯映射里 —— stale 必须空心描边彩点（colored 且非 filled）。
    // 同时钉死另外三态，防 unknown 被并进 offline、stale 被并进 online。
    @Test
    fun presenceDotMappingKeepsStaleHollowColored() {
        assertEquals("online 实心彩点", PresenceDot(filled = true, colored = true), presenceDot(NodePresence.ONLINE))
        assertEquals("stale 有环无芯", PresenceDot(filled = false, colored = true), presenceDot(NodePresence.STALE))
        assertEquals("offline 实心灰点", PresenceDot(filled = true, colored = false), presenceDot(NodePresence.OFFLINE))
        assertEquals("unknown 空心灰点", PresenceDot(filled = false, colored = false), presenceDot(NodePresence.UNKNOWN))
        assertFalse("stale 不许并进 online", presenceDot(NodePresence.STALE) == presenceDot(NodePresence.ONLINE))
        assertFalse("unknown 不许画成 offline", presenceDot(NodePresence.UNKNOWN) == presenceDot(NodePresence.OFFLINE))
    }

    // A-364-4：stale / offline 才补最后活跃时间；online / unknown 不编时间。
    @Test
    fun onlyStaleAndOfflineShowLastActive() {
        assertFalse(presenceShowsLastActive(NodePresence.ONLINE))
        assertTrue(presenceShowsLastActive(NodePresence.STALE))
        assertTrue(presenceShowsLastActive(NodePresence.OFFLINE))
        assertFalse(presenceShowsLastActive(NodePresence.UNKNOWN))
    }

    // A-364-5：stale 的布尔便捷版必须是 false（"链路在但心跳稀" ≠ "在线"）。
    @Test
    fun staleIsNotOnlineInBooleanConvenience() {
        assertFalse(nodeOnline(listOf(stateRow("stale")), "m1", "default"))
        assertTrue(nodeOnline(listOf(stateRow("online")), "m1", "default"))
    }
}
