package cd.hermes.hermeslink.ui

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.time.format.TextStyle
import java.util.Locale

/**
 * v0.4 UI-1.1 / UI-1.2：会话里的"这一天"和"这一组"。
 *
 * 纯函数，不碰 Compose——分组规则是可测的（`ChatGroupingTest`），界面只是把结果画出来。上一版
 * 每条气泡都带时间戳、也没有跨天标记，一条 200 行的会话读起来是连续的一段，看不出"这是昨天"。
 *
 * 两条规则，与原型（`design/prototype-v0.4.html` 方案 A）一致：
 *  1. 日期变化（含第一条）→ 画日期头：今天 / 昨天 / "星期三 · 10月26日"；
 *  2. 时间戳只在**一组之末**出现——发送者或日期变了，或后面没有消息了。
 *     组内其余气泡不画时间，那正是 Telegram/微信 的做法，也是本迭代拍板的口径。
 */
data class ChatRowInput(val atMs: Long, val direction: String)

data class ChatRowDecoration(
    /** 非空时在这条消息上方画日期头。 */
    val dayLabel: String?,
    /** 这条消息是否显示时间戳（组末才 true）。 */
    val showStamp: Boolean,
)

object ChatGrouping {

    fun decorate(
        rows: List<ChatRowInput>,
        zone: ZoneId = ZoneId.systemDefault(),
        locale: Locale = Locale.getDefault(),
        today: LocalDate = LocalDate.now(zone),
        todayLabel: String = "今天",
        yesterdayLabel: String = "昨天",
    ): List<ChatRowDecoration> {
        val dates = rows.map { dateOf(it.atMs, zone) }
        return rows.mapIndexed { i, row ->
            val next = rows.getOrNull(i + 1)
            val groupEnds = next == null ||
                next.direction != row.direction ||
                dates[i + 1] != dates[i]
            ChatRowDecoration(
                dayLabel = if (i == 0 || dates[i] != dates[i - 1]) {
                    dayLabel(dates[i], locale, today, todayLabel, yesterdayLabel)
                } else null,
                showStamp = groupEnds,
            )
        }
    }

    /**
     * 「今天」「昨天」用调用方传进来的本地化文案；更早的日期是「星期三 · 10月26日」
     * （跨年时带上年份），星期与日期都按 locale 格式化，不手写中文。
     */
    fun dayLabel(
        date: LocalDate,
        locale: Locale,
        today: LocalDate,
        todayLabel: String,
        yesterdayLabel: String,
    ): String = when {
        date == today -> todayLabel
        date == today.minusDays(1) -> yesterdayLabel
        else -> {
            val weekday = date.dayOfWeek.getDisplayName(TextStyle.FULL, locale)
            val pattern = if (date.year == today.year) "M月d日" else "yyyy年M月d日"
            val day = date.format(DateTimeFormatter.ofPattern(pattern, locale))
            "$weekday · $day"
        }
    }

    private fun dateOf(atMs: Long, zone: ZoneId): LocalDate =
        Instant.ofEpochMilli(atMs).atZone(zone).toLocalDate()
}
