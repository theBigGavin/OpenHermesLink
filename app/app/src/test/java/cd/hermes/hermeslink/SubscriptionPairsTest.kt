package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 订阅集合的唯一真源（A-285）。
 *
 * 触发这组用例的真机读数：`device_model_badge` FAIL —— 服务端状态里模型是 `model-b`，App 徽标
 * 却是 `Unknown — send /model to see`。根因是 App 第一条 `hello` 的 `profiles` 只看 `contacts`
 * （15 秒刷一次），而深链打开的会话只落在 `extraPairs` 里；socket 一连上就没订阅这一对，网关按
 * (node, profile) 扇出的 `runtime` 帧被过滤掉，徽标读到空。
 *
 * 断言钉住：一个把 `contacts` 与 `extraPairs` 合起来的纯函数，**打开着但联系人里还没有的对
 * 必须在里面**，且两路去重。把 `extraPairs` 从合并里拿掉，第一条用例就红。
 */
class SubscriptionPairsTest {

    @Test
    fun openPairNotYetInContactsIsIncluded() {
        val contacts = listOf("m4" to "default", "m1" to "work")
        val open = setOf("probe-node" to "probe-profile")
        val pairs = subscriptionPairs(contacts, open)
        assertTrue(
            "深链打开的会话必须在 hello 的订阅集合里（否则 runtime 帧被扇出规则过滤）",
            ("probe-node" to "probe-profile") in pairs,
        )
        assertEquals(3, pairs.size)
    }

    @Test
    fun pairInBothSourcesIsNotDuplicated() {
        val contacts = listOf("m4" to "default")
        val open = setOf("m4" to "default")
        val pairs = subscriptionPairs(contacts, open)
        assertEquals(listOf("m4" to "default"), pairs)
    }

    @Test
    fun emptyExtrasKeepsContactsUnchanged() {
        val contacts = listOf("m4" to "default", "m1" to "work")
        assertEquals(contacts, subscriptionPairs(contacts, emptyList()))
    }

    /** 顺序稳定：contacts 在前、随后是新增的 extra，便于与上一次推送比较（short-circuit）。 */
    @Test
    fun contactsComeFirstThenExtras() {
        val contacts = listOf("m4" to "default")
        val open = setOf("probe" to "p")
        assertEquals(listOf("m4" to "default", "probe" to "p"), subscriptionPairs(contacts, open))
    }

    // ── chunkSubscriptions（M-812 / device_client_at_order）───────────────────────────────
    // 触发读数：staging 有 1752 个会话（contacts=840 KB），App 把整张订阅表塞进一帧
    // `hello`/`subscribe`，超过网关 /app 的 MAX_TEXT_LEN(65536) → 服务端 1009 关链 → 每 2~10s
    // 重连又发同一帧，永远连不上，连发的消息只到了前 3 条（`visible=[0,1,2]`）。
    // 断言钉住：任何 (node,profile) 集合都被切成不超过预算的若干块，且**一块不丢、顺序不变**。

    @Test
    fun smallSetIsASingleChunk() {
        val pairs = listOf("m4" to "default", "m1" to "work")
        assertEquals(listOf(pairs), chunkSubscriptions(pairs))
    }

    @Test
    fun emptySetProducesNoFrame() {
        assertTrue(chunkSubscriptions(emptyList()).isEmpty())
    }

    @Test
    fun largeSetSplitsIntoSeveralBoundedChunksWithoutLoss() {
        // 1752 对、名字长度与现场一致：不切块时单帧 ≈ 100 KB，远超 64 KiB 上限。
        val pairs = (0 until 1752).map { "cd-node-$it" to "cd-$it" }
        val chunks = chunkSubscriptions(pairs)
        assertTrue("1752 对必须切成多块（一帧装不下）", chunks.size > 1)
        assertEquals("切块不许丢/改任何一对，顺序保持", pairs, chunks.flatten())
        for (chunk in chunks) {
            val frameBytes = chunk.sumOf { it.first.length + it.second.length + 32 }
            assertTrue("每块都要在预算内（实际 $frameBytes > ${SUBSCRIBE_FRAME_MAX_BYTES}）",
                frameBytes <= SUBSCRIBE_FRAME_MAX_BYTES)
        }
    }
}
