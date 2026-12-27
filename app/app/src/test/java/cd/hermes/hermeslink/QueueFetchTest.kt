package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.json.JSONObject

/**
 * 队列页自愈的判据（A-279）。
 *
 * 触发这组用例的真机读数：`device_queue_nav` 连跑 4 次都是 `6/8 passed`，两条 FAIL 的页面读数
 * 逐字相同 —— 顶栏计数说有待决（`Link.pendingTotal > 0`），队列页却停在 `Loading the queue`
 * （`Link.pendingCards` 为空）。行只由**一次**抓取填（hello.ack / 聊天列表组合时），那一次没落地
 * 就永远空着；页面认出了这个矛盾却什么也不做。
 *
 * 断言钉住这条矛盾判断：只有"徽标说有待决 + 页面没有行"才要求重抓；其余三种都不该重抓
 * （重抓一次就够，不需要把 REST 敲成噪音）。
 */
class QueueFetchTest {

    @Test
    fun behindWithNoRowsNeedsFetch() {
        assertTrue(
            "徽标说有待决、队列却没有行 —— 这就是那次抓取没落地，必须继续重抓",
            queueRowsMissing(behind = true, rowCount = 0),
        )
    }

    @Test
    fun behindWithRowsDoesNotNeedFetch() {
        assertFalse(
            "行已经在了，徽标与页面一致，不该再敲 REST",
            queueRowsMissing(behind = true, rowCount = 3),
        )
    }

    @Test
    fun nothingWaitingWithNoRowsDoesNotNeedFetch() {
        assertFalse(
            "真没有待决（徽标为 0）时的空列表是事实，不是失败，不该重抓",
            queueRowsMissing(behind = false, rowCount = 0),
        )
    }

    @Test
    fun nothingWaitingWithRowsDoesNotNeedFetch() {
        assertFalse(
            "徽标为 0 却有行：以服务端返回为准，不触发重抓循环",
            queueRowsMissing(behind = false, rowCount = 2),
        )
    }

    // --- A-279b：本地缓存也是队列的一个来源 —— 抓取停摆时不能把页面清空 ---

    private fun now() = 1_700_000_000_000L

    @Test
    fun unresolvedUnexpiredCardIsPending() {
        assertTrue(
            "未答复、期限未到的审批卡就是待决（与服务端同一个 predicate）",
            cachedCardIsPending(
                "approval",
                JSONObject().put("expires_at_ms", now() + 60_000),
                now(),
            ),
        )
    }

    @Test
    fun noDeadlineCardIsPending() {
        assertTrue(
            "chooser 卡没有节点给的期限，服务端一直算待决，客户端也不能提前丢",
            cachedCardIsPending("card", JSONObject(), now()),
        )
    }

    @Test
    fun resolvedCardIsNotPending() {
        assertFalse(
            "已答复的卡不再待决（resolution 是单向门），不能因为缓存在盘上就复活",
            cachedCardIsPending(
                "approval",
                JSONObject().put("resolved_choice", "timeout").put("expires_at_ms", now() + 60_000),
                now(),
            ),
        )
    }

    @Test
    fun expiredCardIsNotPending() {
        assertFalse(
            "节点给的期限已过：与服务端一致地排除，旧夹具才不会永远挂在队列里",
            cachedCardIsPending("approval", JSONObject().put("expires_at_ms", now() - 1), now()),
        )
    }

    @Test
    fun nonCardKindIsNotPending() {
        assertFalse(
            "普通消息不是卡片，哪怕形状像",
            cachedCardIsPending("message", JSONObject().put("expires_at_ms", now() + 60_000), now()),
        )
    }

    private fun item(seq: Long, text: String) = GatewayApi.PendingItem(
        seq = seq, node = "n", profile = "p", kind = "approval", text = text,
        labels = emptyList(), createdAt = null,
    )

    // --- A-279c：socket 的 replay 行也要进队列（首装首跑时卡只沿这条路到达） ---

    @Test
    fun pendingItemForReplayedApprovalIsQueued() {
        val item = pendingItemFor(
            seq = 42L, node = "n", profile = "p", kind = "approval", text = "run?",
            meta = JSONObject().put("expires_at_ms", now() + 60_000), nowMs = now(),
        )
        assertEquals("回放的待决审批卡必须成为一行队列行", 42L, item?.seq)
        assertEquals("approval", item?.kind)
    }

    @Test
    fun pendingItemForReplayedExpiredCardIsNull() {
        val item = pendingItemFor(
            seq = 42L, node = "n", profile = "p", kind = "approval", text = "old",
            meta = JSONObject().put("expires_at_ms", now() - 1), nowMs = now(),
        )
        assertTrue("期限已过的回放卡不该进队列（与服务端同一 predicate）", item == null)
    }

    @Test
    fun pendingItemForReplayedPlainMessageIsNull() {
        val item = pendingItemFor(
            seq = 42L, node = "n", profile = "p", kind = "message", text = "hi",
            meta = JSONObject(), nowMs = now(),
        )
        assertTrue("回放的普通消息不是卡片，不该进队列", item == null)
    }

    @Test
    fun mergeKeepsCacheRowsWhileServerIsEmpty() {
        val merged = mergePendingItems(fromServer = null, fromCache = listOf(item(7, "cached")))
        assertEquals(
            "抓取没落地（null）时，缓存里的行必须还在 —— 这正是 Loading the queue 的修法",
            listOf(7L), merged.map { it.seq },
        )
    }

    @Test
    fun mergePrefersServerAndOrdersNewestFirst() {
        val merged = mergePendingItems(
            fromServer = listOf(item(9, "server"), item(5, "shared")),
            fromCache = listOf(item(5, "cache"), item(3, "cache-only")),
        )
        assertEquals("并集按 seq 倒序", listOf(9L, 5L, 3L), merged.map { it.seq })
        assertEquals("同一 seq 以服务端为准", "server", merged.first { it.seq == 9L }.text)
        assertEquals("重复 seq 的服务端行覆盖缓存行", "shared", merged.first { it.seq == 5L }.text)
    }
}
