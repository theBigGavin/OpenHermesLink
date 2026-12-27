package cd.hermes.hermeslink

import cd.hermes.hermeslink.ui.ChatRowDecoration

/**
 * 一行气泡要用的两份索引：装饰（日期头/时间戳）与"它回答的是哪条"。
 *
 * 为什么要包一层：Compose 把 `Map` 判为 unstable，只要 item lambda 捕获了它，这一行就永远不可跳过 ——
 * 结果每来一条消息，屏幕上每条气泡都重组一次。实测（0.7.26，`BubbleRenderProbe`）：85 秒里 650 次
 * 组合，其中 598 次内容完全没变（92%）；可见区每条气泡各被重画 14 次。
 *
 * 这两个类只读、字段不可变，标注 `@Immutable` 之后，内容没变的行就能被 Compose 跳过。
 */
@androidx.compose.runtime.Immutable
internal class DecorIndex(private val rows: Map<String, ChatRowDecoration>) {
    operator fun get(key: String): ChatRowDecoration? = rows[key]
}

@androidx.compose.runtime.Immutable
internal class QuoteIndex(private val rows: Map<String, Message?>) {
    operator fun get(key: String): Message? = rows[key]
}
