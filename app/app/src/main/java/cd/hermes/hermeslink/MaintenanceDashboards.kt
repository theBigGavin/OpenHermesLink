package cd.hermes.hermeslink

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.res.stringResource
import cd.hermes.hermeslink.data.MetricEntity
import cd.hermes.hermeslink.ui.Ux
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.max

/*
 * 维护页的两张图，各自一张小卡。
 *
 * 为什么重排（owner："这个布局有点乱吧？"）：第一版把两张图和三个操作按钮塞进同一张卡，
 * "看数据"和"执行动作"成了同一层级；电池卡只有 1 个样本时只显示"样本还不够"，等于什么都没说；
 * 热力图的时间范围压在**图例下面**，读起来像"快"的解释。
 *
 * 现在的规矩：
 *  * 一张图一张卡，卡头是「标题 + 右侧读数/时间范围」，正文只有图，图例贴在图下方；
 *  * 电池卡永远先给**当前读数**（现在多少、在不在充电），曲线与斜率是第二层信息；
 *  * 空状态只在**真没有数据**时出现。
 *
 * 两条数据规矩没变：x 轴按时间排（断采的窗口留空，不把两侧连成直线），"没有采样"从不画成 0。
 */

private const val SLOTS_PER_DAY = 96
private const val HEATMAP_DAYS = 7
private val LATENCY_STEPS = listOf(50, 150, 400, 1000)

/** 卡壳：统一圆角、底色与内留白，两张图共用。 */
@Composable
private fun DashCard(header: String, trailing: String?, content: @Composable () -> Unit) {
    // 深色主题下 containerHighest 与页面底色只差一点点，两张卡会糊成一段文本流；
    // 加一道 hairline 边框把它们分开（owner 反馈"图表卡不独立"）。
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainerHighest,
        shape = RoundedCornerShape(Ux.spaceSm),
        border = BorderStroke(Ux.hairline, MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.6f)),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.fillMaxWidth().padding(Ux.spaceSm)) {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(header, style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                trailing?.let {
                    Text(it, style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.8f))
                }
            }
            content()
        }
    }
}

@Composable
internal fun BatteryChartCard(rows: List<MetricEntity>, header: String) {
    val points = rows.filter { it.batteryPct != null }.sortedBy { it.bucketMs }
    val latest = points.lastOrNull()
    // 右侧先回答"现在多少"——打开这一页的人第一个问题不是"七天前多少"。
    val now = latest?.let { p ->
        val state = if (p.charging) stringResource(R.string.dash_charging)
        else stringResource(R.string.dash_discharging)
        "${p.batteryPct}% · $state"
    }
    DashCard(header, now) {
        if (points.isEmpty()) {
            Text(
                stringResource(R.string.dash_battery_empty),
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = Ux.space2xs),
            )
            return@DashCard
        }
        if (points.size < 2) {
            Text(
                stringResource(R.string.dash_battery_one_point),
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = Ux.space2xs),
            )
            return@DashCard
        }
        val line = MaterialTheme.colorScheme.primary
        val grid = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.15f)
        val first = points.first().bucketMs
        val span = max(1L, points.last().bucketMs - first)
        Canvas(
            Modifier
                .fillMaxWidth()
                .height(Ux.spaceXl * 2)
                .padding(top = Ux.space2xs),
        ) {
            // 三条参考线（0/50/100%）：没有刻度时"100 掉到 20"和"60 掉到 40"一样陡。
            for (i in 0..2) {
                val y = size.height * i / 2f
                drawLine(grid, Offset(0f, y), Offset(size.width, y), strokeWidth = 1f)
            }
            val path = Path()
            var started = false
            for (p in points) {
                val x = ((p.bucketMs - first).toFloat() / span) * size.width
                val y = size.height * (1f - (p.batteryPct ?: 0) / 100f)
                if (!started) { path.moveTo(x, y); started = true } else path.lineTo(x, y)
            }
            drawPath(path, line, style = Stroke(width = 3f))
        }
        // 斜率比曲线更能回答"2.5 小时耗尽算不算异常"。
        val hours = (points.last().bucketMs - points.first().bucketMs) / 3_600_000f
        val drop = (points.first().batteryPct ?: 0) - (points.last().batteryPct ?: 0)
        if (hours > 0.2f) {
            Text(
                stringResource(R.string.dash_battery_slope, drop / hours),
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = Ux.space2xs),
            )
        }
    }
}

@Composable
internal fun ConnectivityHeatmapCard(rows: List<MetricEntity>, header: String, emptyLabel: String) {
    val byBucket = rows.associateBy { Metrics.bucketOf(it.bucketMs) }
    val nowBucket = Metrics.bucketOf(System.currentTimeMillis())
    val startBucket = nowBucket - (HEATMAP_DAYS * SLOTS_PER_DAY - 1) * Metrics.BUCKET_MS
    val endBucket = startBucket + (HEATMAP_DAYS * SLOTS_PER_DAY - 1) * Metrics.BUCKET_MS
    val strong = MaterialTheme.colorScheme.primary
    val faint = MaterialTheme.colorScheme.primary.copy(alpha = 0.16f)
    val missing = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.22f)
    // 画布 lambda 不是 composable 上下文，主题色先在组合期取出来。
    val marker = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f)
    val fmt = SimpleDateFormat("MM-dd", Locale.getDefault())
    // 时间范围属于这张卡：放卡头右侧，不再压在图例下面。
    val range = "${fmt.format(Date(startBucket))} → ${fmt.format(Date(endBucket))}"
    val anyData = rows.any { it.pingP50Ms != null || it.reconnects > 0 }

    DashCard(header, range) {
        Canvas(
            Modifier
                .fillMaxWidth()
                .height(Ux.spaceXl * 1.6f)
                .padding(top = Ux.space2xs),
        ) {
            val gap = 1f
            val rowH = size.height / HEATMAP_DAYS - gap
            val cell = size.width / SLOTS_PER_DAY - gap
            for (day in 0 until HEATMAP_DAYS) {
                for (slot in 0 until SLOTS_PER_DAY) {
                    val bucket = startBucket + (day * SLOTS_PER_DAY + slot) * Metrics.BUCKET_MS
                    val row = byBucket[bucket]
                    val p50 = row?.pingP50Ms
                    val color = when {
                        row == null -> missing
                        p50 == null && row.reconnects == 0 -> missing
                        // 有断但没有一次成功往返 = "连不上"，必须明显区别于"很慢"。
                        p50 == null -> strong
                        else -> {
                            val step = LATENCY_STEPS.indexOfFirst { p50 <= it }
                            val depth = if (step < 0) LATENCY_STEPS.size - 1 else step
                            faint.copy(alpha = 0.16f + 0.21f * depth)
                        }
                    }
                    drawRect(color, Offset(slot * (cell + gap), day * (rowH + gap)), Size(cell, rowH))
                }
            }
            // 最右一列 = 现在。
            drawLine(marker, Offset(size.width - cell, 0f), Offset(size.width - cell, size.height), strokeWidth = 2f)
        }
        if (!anyData) {
            Text(
                stringResource(R.string.dash_heatmap_empty),
                style = Ux.bodySm,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = Ux.space2xs),
            )
        }
        Row(
            Modifier.fillMaxWidth().padding(top = Ux.space2xs),
            horizontalArrangement = Arrangement.spacedBy(Ux.spaceSm),
        ) {
            LegendItem(stringResource(R.string.dash_heatmap_legend_fast), faint.copy(alpha = 0.37f))
            LegendItem(stringResource(R.string.dash_heatmap_legend_slow), strong)
            LegendItem(emptyLabel, missing)
        }
    }
}

@Composable
private fun LegendItem(text: String, color: Color) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(Ux.space2xs),
    ) {
        Canvas(Modifier.size(Ux.spaceXs)) { drawRect(color) }
        Text(text, style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
