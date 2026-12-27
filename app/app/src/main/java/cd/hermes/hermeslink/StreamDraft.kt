package cd.hermes.hermeslink

/**
 * In-progress agent text per profile — the typewriter bubble (§13-④).
 *
 * Ephemeral by the same contract as `typing` (§11.12): never Room, never a seq, never replayed.
 * The frames carry cumulative text; the persisted answer is the `op=message` row that replaces
 * this draft.
 *
 * `msgId` 是这条回答**最终那条消息**的 id（插件开流时铸好、网关转发）。有它草稿行与正式行
 * 才能是同一个 LazyColumn key —— 正式行到达时就地替换内容，而不是销毁重建（重建 = 图片重载、
 * 长文重排，即 owner 说的"整个气泡重新加载"）。旧插件不带这个字段，`null` 时退回 slot key。
 *
 * 从 `Link` 中抽出（`Link.kt` 3224 行上限）：这是纯数据，不依赖连接状态，放独立文件也好测。
 */
data class StreamDraft(
    val anchor: String?,
    val text: String,
    val updatedAtMs: Long,
    val msgId: String? = null,
)
