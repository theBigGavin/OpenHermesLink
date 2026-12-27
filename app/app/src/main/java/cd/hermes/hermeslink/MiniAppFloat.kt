package cd.hermes.hermeslink

import androidx.compose.foundation.background
import cd.hermes.hermeslink.ui.Ux
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView

/**
 * 应用内浮窗：远程桌面缩成小窗浮在聊天之上，**App 仍在前台**。
 *
 * 和系统画中画（PiP）的区别：PiP 浮在别的应用之上，HermesLink 一退到后台就点不动；
 * 这里是挂在导航之上的一层，聊天页照常在下面。
 *
 * 多会话（0.7.20）：这个文件只画**一个会话的展开窗**（[MiniAppFloat]）和它的**收起手柄**
 * （[MiniAppFloatHandle]）。手柄竖排成一列由宿主（MainActivity）负责摆位 —— 二级列表的
 * 顺序就是会话打开的顺序。
 *
 * 设计取舍（都是用户指出来的）：
 * - 标题栏压到 28dp、只用图标：浮窗面积本来就小，三个文字按钮一排就吃掉一大截高度；
 * - 画面区不叠任何控制条：远程桌面自己的抽屉够用，小窗里再叠一层只会挡画面；
 * - 收起态是贴边的圆角竖条（不是一块方板）：它长期挂在边上，要像"手柄"而不是"残窗"。
 */
@Composable
fun MiniAppFloat(
    entry: MiniAppSession.Entry,
    onRestore: () -> Unit,
    onClose: () -> Unit,
    onCollapse: () -> Unit,
    onDrag: (Float, Float) -> Unit,
) {
    val ctx = LocalContext.current
    val app = entry.app
    var showExpand by remember { mutableStateOf(false) }

    // 小窗里不该再有页面自己那套控制条（用户要求）：挂上就让页面切到 hl-float。
    LaunchedEffect(entry.slug) {
        if (!entry.bridged) {
            // 不该发生：浮窗总是从页面缩下来的。真发生了要能查，而不是看一块白板。
            Diagnostics.note("miniapp.float", "${app.slug}: webview not configured by page")
        }
        MiniAppSession.setFloatChrome(entry, true)
    }

    Surface(
        shape = RoundedCornerShape(10.dp),
        tonalElevation = 4.dp,
        shadowElevation = 10.dp,
    ) {
        Column(Modifier.fillMaxSize()) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .height(28.dp)
                    .pointerInput(entry.slug) {
                        detectDragGestures { change, drag ->
                            change.consume()
                            onDrag(drag.x, drag.y)
                        }
                    }
                    // 点标题栏 → 画面中间浮出放大按钮（复刻 YouTube 小窗：点一下出控件，点图标放大）。
                    // 不做在画面区：那里每一下都要给远程桌面。
                    .clickable { showExpand = !showExpand }
                    .padding(start = Ux.spaceXs, end = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = app.title,
                    style = MaterialTheme.typography.labelSmall,
                    maxLines = 1,
                    modifier = Modifier.weight(1f),
                )
                GlyphButton("▾", "收成侧边手柄") { onCollapse() }
                GlyphButton("⤢", "回到全屏") { onRestore() }
                GlyphButton("✕", "关闭浮窗") { onClose() }
            }
            androidx.compose.foundation.layout.Box(Modifier.fillMaxSize()) {
                AndroidView(
                    modifier = Modifier.fillMaxSize(),
                    factory = { view ->
                        val web = MiniAppSession.view(view, app)
                        // 全屏那一份可能还没被组合销毁，先从旧容器摘下来 —— 一个 View 两个 parent 会抛异常。
                        (web.parent as? android.view.ViewGroup)?.removeView(web)
                        web
                    },
                    onRelease = { },
                )
                if (showExpand) {
                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .background(androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.28f))
                            .clickable { showExpand = false },
                        contentAlignment = Alignment.Center,
                    ) {
                        Box(
                            modifier = Modifier
                                .size(56.dp)
                                .clip(RoundedCornerShape(28.dp))
                                .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.92f))
                                .semantics { contentDescription = "回到全屏" }
                                .clickable { onRestore() },
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                "⤢", style = MaterialTheme.typography.headlineSmall,
                                color = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                }
            }
        }
    }
}

/**
 * 收起态的手柄：36×56 的圆角胶囊，只留一个字形，贴边浮着。
 *
 * 多个会话时它们竖排成一列（二级列表），所以每个手柄必须**看得出是哪个小程序**：
 * 用发布者给的图标（单字形/emoji），没有就取标题首字。全用一个"▣"等于让人盲点。
 * 上一版做成了整条屏幕高 —— 用户的原话是"占住了整个左边，太长"。
 */
/** 手柄上的字形：图标本身就是一两个字符时直接用，否则退到标题首字。 */
internal fun handleGlyph(app: MiniApp): String {
    val icon = app.icon.trim()
    if (icon.isNotEmpty() && !icon.startsWith("http") && icon.codePointCount(0, icon.length) <= 2) {
        return icon
    }
    return app.title.trim().take(1).ifBlank { "▣" }
}

/**
 * 28dp 见方的图标按钮。用字形而不是 Material 矢量图标：少一个依赖、少一次资源查找，
 * 浮窗头部不该为三个图标拉进整套图标库（而且这几个符号在所有系统字体里都有）。
 */
@Composable
private fun GlyphButton(glyph: String, label: String, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .size(28.dp)
            .semantics { contentDescription = label }
            .clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = glyph,
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
