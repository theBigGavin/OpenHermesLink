package cd.hermes.hermeslink

/**
 * 每条气泡被重新组合了多少次，以及其中几次"内容根本没变"。
 *
 * 为什么需要这个：owner 报的"聊着聊着气泡反复刷新"，在日志里只能看到列表合并（`list` 那几行），
 * 看不到某个气泡自身有没有被重画。2026-11-01 用列表探针判"干净"，被 owner 当场否掉（"两台手机
 * 都出现了"）—— 整表重排修掉之后，剩下的"刷新"是**单条气泡自己的重组**，那条判据看不见它。
 *
 * 口径（读数是累计值，不是瞬时窗口 —— 取样要能覆盖"发完诊断再切页"这几秒）：
 * - `total`     本次会话所有气泡的组合次数；
 * - `unchanged` 签名（seq|文本长度|时间|回执位）与上一次相同的组合次数 —— 用户视角就是"白闪一下"；
 * - `top`       次数最多的几条，`key×总次/没变次`。
 *
 * 会话切换时 [reset]：否则上一条会话的数字会冒充这一条（诊断面板已经踩过一次"幽灵行"）。
 */
object BubbleRenderProbe {
    private const val STALE_MS = 600_000L
    private const val MAX_KEYS = 512

    private class Hit(var total: Int, var unchanged: Int, var lastAt: Long, var sig: String)

    private val hits = LinkedHashMap<String, Hit>()
    private var since = System.currentTimeMillis()

    fun reset() {
        hits.clear()
        since = System.currentTimeMillis()
    }

    /** 组合一次就记一次；调用点在 MessageBubble 的第一行。 */
    fun tick(key: String, sig: String) {
        val now = System.currentTimeMillis()
        val hit = hits[key]
        if (hit == null) {
            if (hits.size >= MAX_KEYS) {
                hits.entries.minByOrNull { it.value.lastAt }?.let { hits.remove(it.key) }
            }
            hits[key] = Hit(total = 1, unchanged = 0, lastAt = now, sig = sig)
            return
        }
        hit.total++
        if (hit.sig == sig) hit.unchanged++ else hit.sig = sig
        hit.lastAt = now
    }

    /** (total, unchanged) —— 上报用的两个数；digest() 是给人看的字符串。 */
    fun totals(): Pair<Int, Int> =
        hits.values.sumOf { it.total } to hits.values.sumOf { it.unchanged }

    /** 一行读数，给诊断快照的 `features.bubbleRenders`。没有活动时返回 null。 */
    fun digest(): String? {
        val now = System.currentTimeMillis()
        hits.entries.removeAll { now - it.value.lastAt > STALE_MS }
        if (hits.isEmpty()) return null
        val total = hits.values.sumOf { it.total }
        val unchanged = hits.values.sumOf { it.unchanged }
        val top = hits.entries
            .sortedByDescending { it.value.unchanged * 1000 + it.value.total }
            .take(5)
            .joinToString(",") { (k, v) -> "$k x${v.total}/${v.unchanged}u" }
        return "since=${(now - since) / 1000}s total=$total unchanged=$unchanged top=$top"
    }
}
