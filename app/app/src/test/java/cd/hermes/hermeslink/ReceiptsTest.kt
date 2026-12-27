package cd.hermes.hermeslink

import cd.hermes.hermeslink.ui.ReceiptState
import cd.hermes.hermeslink.ui.Receipts
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * v0.4 UI-1.3 的规则测试：三态怎么判。
 *
 * 现在**还没有**接到界面上：出站气泡的 ✓ / ✓✓ 需要节点侧回一个"agent 收到/读过"的 ack，而协议里
 * 目前只有 App 侧的 read 游标（`/api/v1/read`），没有节点侧的回执。规则先钉住，接上那天不用重想。
 */
class ReceiptsTest {

    @Test
    fun `no server identity yet means queued`() {
        assertEquals(ReceiptState.QUEUED, Receipts.stateOf(seq = 0, deliveredAt = null, agentReadAt = "2026-10-27T00:10:00+00:00"))
        assertEquals(ReceiptState.QUEUED, Receipts.stateOf(seq = 7, deliveredAt = null, agentReadAt = "2026-10-27T00:10:00+00:00"))
        assertEquals(ReceiptState.QUEUED, Receipts.stateOf(seq = 7, deliveredAt = "  ", agentReadAt = null))
    }

    @Test
    fun `stamped but not read yet is delivered`() {
        assertEquals(
            ReceiptState.DELIVERED,
            Receipts.stateOf(seq = 7, deliveredAt = "2026-10-27T00:10:00+00:00", agentReadAt = null),
        )
        assertEquals(
            ReceiptState.DELIVERED,
            Receipts.stateOf(seq = 7, deliveredAt = "2026-10-27T00:10:00+00:00", agentReadAt = null),
        )
    }

    @Test
    fun `cursor at or past the row means read`() {
        assertEquals(
            ReceiptState.READ,
            Receipts.stateOf(seq = 7, deliveredAt = "2026-10-27T00:10:00+00:00", agentReadAt = "2026-10-27T00:11:00+00:00"),
        )
        assertEquals(
            ReceiptState.READ,
            Receipts.stateOf(seq = 7, deliveredAt = "2026-10-27T00:10:00+00:00", agentReadAt = "2026-10-27T00:20:00+00:00"),
        )
    }

    @Test
    fun `read never outranks an unstamped row`() {
        // A cursor can be ahead of a row that never got a delivery stamp (e.g. it was stored while the
        // device was offline and the ack has not happened yet). Showing ✓✓ there would claim a
        // delivery that never happened.
        assertEquals(ReceiptState.QUEUED, Receipts.stateOf(seq = 3, deliveredAt = null, agentReadAt = "2026-10-27T00:20:00+00:00"))
    }
}
