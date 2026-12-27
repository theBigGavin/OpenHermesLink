package cd.hermes.hermeslink

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.keyframes
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlin.math.cos
import kotlin.math.sin

/**
 * 收起的浮窗 = 一只小球（小宠物）。
 *
 * 为什么不用竖排手柄条（0.7.20）：一排胶囊只解决"能点回来"，看不出"还开着几个"，
 * 还占住侧边一条。一个球 + 角标数字信息一样全，占的地方一个 48dp 的圆。
 * 点开扇形展开子球，每个子球是一个会话 —— 一次点击看见全部。
 *
 * 视觉：深海军蓝描边 + 内阴影 + "中心深、边缘亮"的径向渐变（按参考图取色实测），
 * 白色竖向胶囊眼，略不对称。动态：呼吸、眨眼、按下回弹、展开时眼睛看向子球。
 */

/** 扇形布点的角度（度）：以 [inwardDeg] 为中心、总张角 [spreadDeg]，n 个点等分。 */
internal fun fanAngles(count: Int, inwardDeg: Float, spreadDeg: Float): List<Float> = when {
    count <= 0 -> emptyList()
    count == 1 -> listOf(inwardDeg)
    else -> List(count) { i -> inwardDeg - spreadDeg / 2f + spreadDeg * i / (count - 1).toFloat() }
}

/** 相对圆心的落点（px）。y 轴向下为正，和 Compose 的 offset 一致。 */
internal fun fanOffset(angleDeg: Float, radiusPx: Float): Offset {
    val r = Math.toRadians(angleDeg.toDouble())
    return Offset((radiusPx * cos(r)).toFloat(), (radiusPx * sin(r)).toFloat())
}

/**
 * 小宠物球本体。
 *
 * 角标必须画在**被裁成圆形的那层之外**：球本体用 CircleShape 裁过，角标挂在同一层里会被裁成
 * 一个白月牙（实测就是这样，数字还在但一半看不见）。所以外层只负责定位与手势，里层才是球。
 *
 * @param count 收起的会话数（角标数字）；0/1 时不显示角标
 * @param look  眼睛看向哪边（-1 左 / +1 右）：扇形展开时它看向子球，比静态更像"活的"
 */
@Composable
fun MiniAppPet(
    count: Int,
    look: Float = 0f,
    onTap: () -> Unit,
    onLongPress: () -> Unit,
    onDrag: (Float, Float) -> Unit,
    onSnap: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val primary = MaterialTheme.colorScheme.primary
    val eyeWhite = Color.White

    val t = rememberInfiniteTransition(label = "pet-idle")
    // 眨眼：一条很短的关键帧，其余时间睁着。
    val lid by t.animateFloat(
        initialValue = 1f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            keyframes {
                durationMillis = 6400
                1f at 0
                1f at 5900
                0.12f at 6000
                1f at 6140
            },
        ),
        label = "blink",
    )
    // 呼吸：±1.5%，周期 2.8s。静止的圆是图标，会轻微起伏的才像"有气的小东西"。
    val breath by t.animateFloat(
        initialValue = 0.985f,
        targetValue = 1.015f,
        animationSpec = infiniteRepeatable(tween(2800, easing = LinearEasing), RepeatMode.Reverse),
        label = "breath",
    )
    // 眼睛看的方向：扇形展开时滑向子球那边（1.2dp 的位移就够读出来）。
    val gaze by animateFloatAsState(look, spring(stiffness = Spring.StiffnessMediumLow), label = "gaze")

    var pressed by remember { mutableStateOf(false) }
    val press by animateFloatAsState(if (pressed) 0.92f else 1f, spring(stiffness = Spring.StiffnessHigh), label = "press")

    // 外层：定位 + 手势，不裁剪（给角标留出边界）。
    Box(
        modifier = modifier
            .size(PET_SIZE)
            .semantics {
                contentDescription = if (count > 1) "浮窗小球，收起 $count 个" else "浮窗小球"
            }
            .pointerInput(Unit) {
                detectDragGestures(
                    onDragStart = { pressed = true },
                    onDragEnd = { pressed = false; onSnap() },
                    onDragCancel = { pressed = false; onSnap() },
                ) { change, drag ->
                    change.consume()
                    onDrag(drag.x, drag.y)
                }
            }
            .pointerInput(Unit) {
                detectTapGestures(
                    onPress = {
                        pressed = true
                        tryAwaitRelease()
                        pressed = false
                    },
                    onTap = { onTap() },
                    onLongPress = { onLongPress() },
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        Box(
            modifier = Modifier
                .size(PET_SIZE)
                .scale(breath * press),
            contentAlignment = Alignment.Center,
        ) {
            // 球体分两层：外圈描边 + 内层渐变脸。参考图的精致感来自这圈描边，
            // 单靠 shadow 会糊成一坨。
            val rim = Color(0xFF1A2432)
            Box(
                modifier = Modifier
                    .size(PET_SIZE)
                    .shadow(5.dp, CircleShape)
                    .clip(CircleShape)
                    .background(rim),
                contentAlignment = Alignment.Center,
            ) {
                Box(
                    modifier = Modifier
                        .size(PET_SIZE - RIM_THICKNESS * 2)
                        .clip(CircleShape)
                        // 参考图是"中心深、边缘亮"的径向渐变（取色实测：中心 #1B83FC、边缘 #63ABFF）。
                        .background(
                            Brush.radialGradient(
                                colorStops = arrayOf(
                                    0f to vivid(primary),
                                    0.62f to lighten(vivid(primary), 0.24f),
                                    1f to lighten(vivid(primary), 0.45f),
                                ),
                            )
                        ),
                )
                // 内阴影：只在贴边一圈压暗，边界就不会像剪纸。
                Box(
                    modifier = Modifier
                        .size(PET_SIZE - RIM_THICKNESS * 2)
                        .clip(CircleShape)
                        .background(
                            Brush.radialGradient(
                                colorStops = arrayOf(
                                    0.74f to Color.Transparent,
                                    1f to Color.Black.copy(alpha = 0.22f),
                                ),
                            )
                        ),
                )
            }

            // 眼睛：白色竖胶囊，参考图实测 0.12D × 0.20D。保留那点不对称
            // （右眼偏右、略高、略小），但幅度收到 60% —— 原比例在 48dp 上会显歪。
            Box(
                modifier = Modifier
                    .offset(x = (-5.8).dp + gaze.dp, y = (-8.2).dp)
                    .size(width = 6.6.dp, height = 10.4.dp)
                    .scale(scaleX = 1f, scaleY = lid)
                    .clip(RoundedCornerShape(percent = 50))
                    .background(eyeWhite),
            )
            Box(
                modifier = Modifier
                    .offset(x = 7.4.dp + gaze.dp, y = (-8.6).dp)
                    .size(width = 6.4.dp, height = 10.dp)
                    .scale(scaleX = 1f, scaleY = lid)
                    .clip(RoundedCornerShape(percent = 50))
                    .background(eyeWhite),
            )
        }

        if (count > 1) {
            // 角标挂在球外面一点，露出完整的圆和数字。
            Box(
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .offset(x = 5.dp, y = (-6).dp)
                    .size(20.dp)
                    .shadow(3.dp, CircleShape)
                    .clip(CircleShape)
                    // 白色隔离环：角标直接压在深色描边上会像贴纸，隔一层才对。
                    .background(MaterialTheme.colorScheme.surface)
                    .padding(1.5.dp)
                    .clip(CircleShape)
                    .background(MaterialTheme.colorScheme.surface)
                    .border(1.dp, primary.copy(alpha = 0.5f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = if (count > 9) "9+" else count.toString(),
                    color = primary,
                    fontWeight = FontWeight.SemiBold,
                    style = MaterialTheme.typography.labelSmall,
                )
            }
        }
    }
}

/**
 * 扇形展开出来的子球：一个会话一个。
 *
 * 比"白圆 + 边框"多做了三件事：球面有一层极淡的主题色晕（和主球同族，不是外部插件的感觉）；
 * 出现时按序号错开 45ms 弹入（一窝小球依次冒出来）；按下有回弹。
 */
@Composable
fun MiniAppPetOrb(
    app: MiniApp,
    index: Int,
    visible: Boolean,
    onClick: () -> Unit,
    onLongClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val primary = MaterialTheme.colorScheme.primary
    val appear = remember { Animatable(0f) }
    LaunchedEffect(visible) {
        if (visible) {
            delay(index * 45L)
            appear.animateTo(1f, spring(dampingRatio = 0.55f, stiffness = Spring.StiffnessMedium))
        } else {
            appear.snapTo(0f)
        }
    }
    var pressed by remember { mutableStateOf(false) }
    val press by animateFloatAsState(if (pressed) 0.9f else 1f, spring(stiffness = Spring.StiffnessHigh), label = "orb-press")

    Box(
        modifier = modifier
            .size(ORB_SIZE)
            .scale((0.55f + 0.45f * appear.value) * press)
            .alpha(appear.value)
            .shadow(6.dp, CircleShape)
            .clip(CircleShape)
            // 极淡的主题色晕：从球心向外淡出，比纯白更像"同一窝"
            .background(
                Brush.radialGradient(
                    colorStops = arrayOf(
                        0f to MaterialTheme.colorScheme.surface,
                        0.7f to MaterialTheme.colorScheme.surface,
                        1f to lighten(primary, 0.82f),
                    ),
                )
            )
            .border(1.2.dp, primary.copy(alpha = 0.35f), CircleShape)
            .semantics { contentDescription = "打开 ${app.title}" }
            .pointerInput(app.slug) {
                detectTapGestures(
                    onPress = {
                        pressed = true
                        tryAwaitRelease()
                        pressed = false
                    },
                    onTap = { onClick() },
                    onLongPress = { onLongClick() },
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        Text(
            handleGlyph(app),
            style = MaterialTheme.typography.titleSmall,
            color = primary,
        )
    }
}

/** 参考图的深色描边：0.06 × 直径（实测 147 px 圆里约 9 px）。 */
val RIM_THICKNESS = 2.5.dp

/**
 * 主题色 → "宠物绿"：提饱和 + 提亮。
 *
 * 直接用主题色当球心会把球画成一团橄榄绿（实测取色 R73 G116 B65），在缩放后的截图里
 * 读起来像"脏"。参考图的脸是干净的高饱和色（中心 #1B83FC），这里按同样的关系推导。
 */
internal fun vivid(color: Color, dS: Float = 0.24f, dV: Float = 0.14f): Color {
    val hsv = FloatArray(3)
    android.graphics.Color.colorToHSV(color.toArgb(), hsv)
    hsv[1] = (hsv[1] + dS).coerceAtMost(1f)
    hsv[2] = (hsv[2] + dV).coerceAtMost(1f)
    return Color(android.graphics.Color.HSVToColor(hsv))
}

/** 把主题色往白色方向提亮：参考图边缘比中心亮（中心 #1B83FC → 边缘 #63ABFF）。 */
internal fun lighten(color: Color, amount: Float): Color =
    lerp(color, Color.White, amount.coerceIn(0f, 1f))

/** 小球与子球的尺寸集中在这里：布局（MainActivity）和视觉必须用同一组数。 */
val PET_SIZE = 48.dp
val ORB_SIZE = 40.dp
/** 子球到球心的半径。 */
val PET_FAN_RADIUS = 92.dp
/** 扇形总张角。 */
const val PET_FAN_SPREAD_DEG = 96f
