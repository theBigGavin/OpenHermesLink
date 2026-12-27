package cd.hermes.hermeslink

import android.content.Context

/**
 * 记住每个会话"上次看到哪里"。
 *
 * 之前每次点进对话都会重建时间线并跳到**未读起点或末尾**，用户往上翻过的内容全丢，
 * 退出再进就得重新翻一遍（owner 报的"记不住已读位置"）。这里按 (node, profile) 存两个数：
 *
 *   - [anchor]：上次首个可见行的 seq。重进时滚到这条，而不是滚到末尾；
 *   - [atTail]：上次是否就贴在末尾。贴末尾意味着用户是在看最新消息，重进回末尾最自然。
 *
 * 只存 seq，不存列表下标：消息会新增/被删除，下标第二天就漂了，seq 不会。
 */
object ScrollMemory {
    private const val PREFS = "chat-scroll"

    data class Anchor(val seq: Long, val atTail: Boolean)

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun key(node: String, profile: String) = "$node/$profile"

    fun save(ctx: Context, node: String, profile: String, seq: Long, atTail: Boolean) {
        if (seq <= 0L) return
        prefs(ctx).edit()
            .putLong(key(node, profile) + ".seq", seq)
            .putBoolean(key(node, profile) + ".tail", atTail)
            .apply()
    }

    fun load(ctx: Context, node: String, profile: String): Anchor? {
        val p = prefs(ctx)
        val k = key(node, profile)
        val seq = p.getLong("$k.seq", 0L)
        if (seq <= 0L) return null
        return Anchor(seq, p.getBoolean("$k.tail", false))
    }

    fun clear(ctx: Context, node: String, profile: String) {
        val k = key(node, profile)
        prefs(ctx).edit().remove("$k.seq").remove("$k.tail").apply()
    }
}
