package cd.hermes.hermeslink.ui

/**
 * v0.4 UI-1.3：出站气泡的回执状态。
 *
 * 三态的口径（2026-10-27 拍板）：`⏱ 排队`（还没进网关，只有本地 outbox 行）、`✓ 已送达`（网关已给
 * 这条消息盖上 `delivered_at`，即 App 确认收到了字节）、`✓✓ 已读`（对方读到的游标 ≥ 这条的 seq）。
 *
 * 为什么送达要单独一列、不用已读游标推：已读游标是**单向前进**的（max-wins），但它能被一台旧设备
 * 的迟到上报"冻结"，而送达是"这台设备确实拿到过"的一次性事实。两者混用会出现"已读但没送达"。
 */
enum class ReceiptState { QUEUED, DELIVERED, READ }

object Receipts {

    /**
     * @param seq 服务端序号；0 表示还没有服务端身份（本地 outbox 行）。
     * @param deliveredAt 服务端盖的送达时间（ISO），null = 未送达。
     * @param agentReadAt 节点回执「已交给 agent」（`messages.agent_read_at`），null = 还没读到。
     */
    fun stateOf(seq: Long, deliveredAt: String?, agentReadAt: String?): ReceiptState = when {
        seq <= 0L || deliveredAt.isNullOrBlank() -> ReceiptState.QUEUED
        agentReadAt.isNullOrBlank() -> ReceiptState.DELIVERED
        else -> ReceiptState.READ
    }
}
