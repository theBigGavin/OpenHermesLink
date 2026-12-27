package cd.hermes.hermeslink

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import cd.hermes.hermeslink.ui.Ux

/**
 * 小应用桌面：iOS 那种"长按→晃动→拖拽排序/点角标删除"的管理方式。
 *
 * 拖拽没有用第三方库：要动的东西只有一格网格，自己按 `LazyGridState.layoutInfo` 判断指针落在哪一格
 * 更可控，也不会为了一个手势引入一整个拖拽框架。关键点是**移动后立刻落盘**，否则进程被杀就等于没排过。
 */
@Composable
fun MiniAppGrid(
    apps: List<MiniApp>,
    editMode: Boolean,
    onOpen: (MiniApp) -> Unit,
    onToggleEdit: () -> Unit,
    onDelete: (MiniApp) -> Unit,
    onReorder: (from: MiniApp, to: MiniApp) -> Unit,
    onEdit: (MiniApp) -> Unit = {},
    onAdd: () -> Unit,
    hiddenCount: Int = 0,
    onRestore: () -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val gridState = rememberLazyGridState()
    var draggingKey by remember { mutableStateOf<String?>(null) }
    var dragDelta by remember { mutableStateOf(Offset.Zero) }

    LazyVerticalGrid(
        state = gridState,
        columns = GridCells.Adaptive(minSize = 132.dp),
        modifier = modifier.fillMaxSize(),
        contentPadding = PaddingValues(Ux.spaceMd),
        horizontalArrangement = Arrangement.spacedBy(Ux.spaceSm),
        verticalArrangement = Arrangement.spacedBy(Ux.spaceMd),
    ) {
        items(apps, key = { it.node + "/" + it.slug }) { app ->
            val key = app.node + "/" + app.slug
            val isDragging = draggingKey == key
            Box(
                Modifier.graphicsLayer {
                    if (isDragging) {
                        translationX = dragDelta.x
                        translationY = dragDelta.y
                        scaleX = 1.06f
                        scaleY = 1.06f
                        shadowElevation = 12f
                    }
                }
            ) {
                WigglyTile(
                    app = app,
                    editMode = editMode,
                    wiggling = editMode,
                    onDelete = { onDelete(app) },
                    // 编辑模式下点格子 = 改它（换图标/改名）；拖动仍归长按拖动那条手势。
                    onTapInEdit = { onEdit(app) },
                    modifier = Modifier.pointerInput(editMode, key, apps) {
                        if (!editMode) {
                            // 长按进编辑、单击打开 —— 两个判断必须在**同一个**手势检测器里。
                            // 之前把它们分成两层 pointerInput（外层判长按、内层判点击），内层先
                            // 消费手势，长按永远不触发，表现就是"长按直接打开了应用"（实测）。
                            detectTapGestures(
                                onTap = { onOpen(app) },
                                onLongPress = { onToggleEdit() },
                            )
                            return@pointerInput
                        }
                        detectDragGesturesAfterLongPress(
                            onDragStart = { draggingKey = key; dragDelta = Offset.Zero },
                            onDragEnd = { draggingKey = null; dragDelta = Offset.Zero },
                            onDragCancel = { draggingKey = null; dragDelta = Offset.Zero },
                            onDrag = { change, delta ->
                                change.consume()
                                dragDelta += delta
                                val target = targetUnderPointer(gridState, key, dragDelta) ?: return@detectDragGesturesAfterLongPress
                                val targetApp = apps.firstOrNull { it.node + "/" + it.slug == target }
                                if (targetApp != null && target != key) {
                                    onReorder(app, targetApp)
                                    dragDelta = Offset.Zero
                                    draggingKey = target
                                }
                            },
                        )
                    },
                )
            }
        }
        if (editMode) {
            item(key = "__add__") {
                AddTile(onClick = onAdd)
            }
            if (hiddenCount > 0) {
                item(key = "__restore__") { RestoreTile(hiddenCount, onRestore) }
            }
        }
    }
}

/** 指针（被拖格子的中心）落在哪一格里；返回该格的 key。 */
private fun targetUnderPointer(
    state: LazyGridState,
    selfKey: String,
    delta: Offset,
): String? {
    val info = state.layoutInfo
    val self = info.visibleItemsInfo.firstOrNull { it.key == selfKey } ?: return null
    val center = Offset(
        self.offset.x + self.size.width / 2f + delta.x,
        self.offset.y + self.size.height / 2f + delta.y,
    )
    return info.visibleItemsInfo.firstOrNull { item ->
        center.x >= item.offset.x && center.x <= item.offset.x + item.size.width &&
            center.y >= item.offset.y && center.y <= item.offset.y + item.size.height
    }?.key?.toString()
}

/**
 * 一格：图标 + 名称 + 域名 + 节点。编辑态下整体轻微左右摆动（相邻两格反相，像 iOS），
 * 左上角出现删除角标。
 */
@Composable
private fun WigglyTile(
    app: MiniApp,
    editMode: Boolean,
    wiggling: Boolean,
    onDelete: () -> Unit,
    onTapInEdit: () -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val transition = rememberInfiniteTransition(label = "wiggle")
    val phase by transition.animateFloat(
        initialValue = -1.4f,
        targetValue = 1.4f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 160, easing = LinearEasing),
            repeatMode = RepeatMode.Reverse,
        ),
        label = "angle",
    )
    // 相邻格反相摆动：同相看起来像整块屏在抖，反相才像每格各自被"拎起来"。
    val sign = if (app.slug.hashCode() and 1 == 0) 1f else -1f
    val density = LocalDensity.current

    Box(
        modifier = modifier.then(
            if (editMode) Modifier.pointerInput(app.slug) { detectTapGestures { onTapInEdit() } }
            else Modifier
        ),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .graphicsLayer { if (wiggling) rotationZ = phase * sign else rotationZ = 0f }
                .clip(RoundedCornerShape(14.dp))
                .padding(vertical = Ux.space2xs),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            MiniAppIconPublic(app)
            Text(
                text = app.title,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                textAlign = TextAlign.Center,
                modifier = Modifier.padding(top = Ux.spaceXs),
            )
            Text(
                // 与 MiniApps.kt 的格子共用同一份实现 —— 两张卡（m1/m4）的副标题
                // 曾经只在其中一份里被改过，另一份仍然印着 URL 的 host（"ticket"）。
                text = miniAppSubtitle(app),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                textAlign = TextAlign.Center,
            )
            if (app.node.isNotBlank()) {
                Text(
                    text = app.node,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
                    maxLines = 1,
                    overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                )
            }
        }
        if (editMode) {
            // 点击区域要比视觉大一圈：8dp 的圆点直接用手指点是点不中的。
            Box(
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .size(28.dp)
                    .pointerInput(app.slug) { detectTapGestures { onDelete() } },
                contentAlignment = Alignment.Center,
            ) {
                Box(
                    modifier = Modifier
                        .size(22.dp)
                        .clip(CircleShape)
                        .background(Color(0xFF3A3A3C)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        Icons.Filled.Close,
                        contentDescription = "删除",
                        tint = Color.White,
                        modifier = Modifier.size(14.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun RestoreTile(count: Int, onRestore: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth().pointerInput(count) { detectTapGestures { onRestore() } },
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            modifier = Modifier
                .size(56.dp)
                .clip(RoundedCornerShape(16.dp))
                .background(MaterialTheme.colorScheme.surfaceVariant),
            contentAlignment = Alignment.Center,
        ) { Text("还原", style = MaterialTheme.typography.labelLarge) }
        Text(
            "恢复 $count 个",
            style = MaterialTheme.typography.titleSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = Ux.spaceXs),
        )
    }
}

@Composable
private fun AddTile(onClick: () -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .pointerInput(Unit) { detectTapGestures { onClick() } },
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            modifier = Modifier
                .size(56.dp)
                .clip(RoundedCornerShape(16.dp))
                .border(1.5.dp, MaterialTheme.colorScheme.outline, RoundedCornerShape(16.dp)),
            contentAlignment = Alignment.Center,
        ) {
            Icon(Icons.Filled.Add, contentDescription = "添加小应用", tint = MaterialTheme.colorScheme.outline)
        }
        Text(
            "添加",
            style = MaterialTheme.typography.titleSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = Ux.spaceXs),
        )
    }
}

private fun hostOf(app: MiniApp): String =
    runCatching { android.net.Uri.parse(app.url).host.orEmpty() }.getOrDefault("")

/** 图标渲染与列表页共用一份实现（颜色按 slug 稳定对应，避免每次进来都换色）。 */
@Composable
internal fun MiniAppIconPublic(app: MiniApp) = MiniAppIconShared(app)

@Composable
internal fun MiniAppIconShared(app: MiniApp) = cd.hermes.hermeslink.MiniAppIcon(app)

