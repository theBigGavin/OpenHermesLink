package cd.hermes.hermeslink.ui

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Typography
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * v0.2 design tokens — the single source of truth for every colour, size and radius the app draws with.
 *
 * Spec: `~/hermes_space/hermeslink-v0.2-UI设计系统-20261022.md` §1. The numbers below are copied from it
 * verbatim, and [TokenNumbersTest] fails if they drift: a design system that only exists in a document is
 * a design system nobody follows.
 *
 * R4 (承载重构, plan 2026-10-24) starts here on purpose: the components (AppBubble / StateChip /
 * EmptyState) are written against these names, and R1's queue UI is written against those components.
 */
object Tokens {
    // ---- colour, light / dark (ARGB as Long so the values are testable without Compose) -------------
    const val SURFACE_LIGHT = 0xFFFFFFFFL
    const val SURFACE_DARK = 0xFF111311L
    const val SURFACE_CONTAINER_LIGHT = 0xFFF4F6F3L
    const val SURFACE_CONTAINER_DARK = 0xFF1B1E1BL
    const val SURFACE_RAISED_LIGHT = 0xFFFFFFFFL
    const val SURFACE_RAISED_DARK = 0xFF232623L
    const val ON_SURFACE_LIGHT = 0xFF1A1C1AL
    const val ON_SURFACE_DARK = 0xFFE2E3E0L
    const val ON_SURFACE_VARIANT_LIGHT = 0xFF5C615CL
    const val ON_SURFACE_VARIANT_DARK = 0xFFC0C6BFL
    const val PRIMARY_LIGHT = 0xFF3E6B35L
    const val PRIMARY_DARK = 0xFFA6D38FL
    const val ON_PRIMARY_LIGHT = 0xFFFFFFFFL
    const val ON_PRIMARY_DARK = 0xFF1A2E14L
    const val PRIMARY_CONTAINER_LIGHT = 0xFFDFF5D2L
    const val PRIMARY_CONTAINER_DARK = 0xFF2C4A24L
    const val ATTENTION_LIGHT = 0xFFB35C00L
    const val ATTENTION_DARK = 0xFFFFB77CL
    const val DANGER_LIGHT = 0xFFB3261EL
    const val DANGER_DARK = 0xFFF2B8B5L
    const val LIVE_LIGHT = 0xFF2E6B5EL
    const val LIVE_DARK = 0xFF7BD8C4L
    const val OUTLINE_VARIANT_LIGHT = 0xFFDDE3DBL
    const val OUTLINE_VARIANT_DARK = 0xFF2E332EL

    // ---- type scale: size / line height / weight -------------------------------------------------
    const val DISPLAY_SP = 28f
    const val DISPLAY_LINE = 34f
    const val TITLE_LG_SP = 22f
    const val TITLE_LG_LINE = 28f
    const val TITLE_SP = 16f
    const val TITLE_LINE = 22f
    const val BODY_SP = 15f
    const val BODY_LINE = 22f
    const val BODY_SM_SP = 13f
    const val BODY_SM_LINE = 18f
    const val LABEL_SP = 12f
    const val LABEL_LINE = 16f
    const val CODE_SP = 13f
    const val CODE_LINE = 20f

    /** Chinese line height is 1.45× everywhere; the scale above already bakes it in. */
    const val CJK_LINE_FACTOR = 1.45f

    // ---- geometry ---------------------------------------------------------------------------------
    const val SPACE_2XS = 4
    const val SPACE_XS = 8
    const val SPACE_SM = 12
    const val SPACE_MD = 16
    const val SPACE_LG = 24
    const val SPACE_XL = 32

    /** Row height that keeps lists airy without wasting a phone screen (was `Spacing.rowMin`). */
    const val ROW_MIN = 64

    /**
     * 设置页两级目录的行高。
     *
     * 单行"标题 + 当前值 + 箭头"按紧凑档 48（iOS 设置行是 44，Material 单行是 56）：
     * 用 ROW_MIN(64) 再加两侧硬编码留白，
     * 一屏就只放得下 7 行，读起来是散的（实测每行 ~92dp、行间空白 ~35dp）。
     */
    const val ROW_COMPACT = 48

    const val RADIUS_CONTROL = 4
    const val RADIUS_FIELD = 8
    const val RADIUS_CARD = 12
    const val RADIUS_SHEET = 16
}

/** Compose-side accessors. Nothing here invents a number: every value comes from [Tokens]. */
object Ux {
    fun surface(dark: Boolean): Color = Color(if (dark) Tokens.SURFACE_DARK else Tokens.SURFACE_LIGHT)
    fun surfaceContainer(dark: Boolean): Color =
        Color(if (dark) Tokens.SURFACE_CONTAINER_DARK else Tokens.SURFACE_CONTAINER_LIGHT)
    fun surfaceRaised(dark: Boolean): Color =
        Color(if (dark) Tokens.SURFACE_RAISED_DARK else Tokens.SURFACE_RAISED_LIGHT)
    fun onSurface(dark: Boolean): Color = Color(if (dark) Tokens.ON_SURFACE_DARK else Tokens.ON_SURFACE_LIGHT)
    fun onSurfaceVariant(dark: Boolean): Color =
        Color(if (dark) Tokens.ON_SURFACE_VARIANT_DARK else Tokens.ON_SURFACE_VARIANT_LIGHT)
    fun primary(dark: Boolean): Color = Color(if (dark) Tokens.PRIMARY_DARK else Tokens.PRIMARY_LIGHT)
    fun onPrimary(dark: Boolean): Color = Color(if (dark) Tokens.ON_PRIMARY_DARK else Tokens.ON_PRIMARY_LIGHT)
    fun primaryContainer(dark: Boolean): Color =
        Color(if (dark) Tokens.PRIMARY_CONTAINER_DARK else Tokens.PRIMARY_CONTAINER_LIGHT)

    /** Pending / blocked. Orange on purpose: blocked is normal operation, not an error. */
    fun attention(dark: Boolean): Color = Color(if (dark) Tokens.ATTENTION_DARK else Tokens.ATTENTION_LIGHT)
    fun danger(dark: Boolean): Color = Color(if (dark) Tokens.DANGER_DARK else Tokens.DANGER_LIGHT)

    /** Online / streaming. */
    fun live(dark: Boolean): Color = Color(if (dark) Tokens.LIVE_DARK else Tokens.LIVE_LIGHT)
    fun outlineVariant(dark: Boolean): Color =
        Color(if (dark) Tokens.OUTLINE_VARIANT_DARK else Tokens.OUTLINE_VARIANT_LIGHT)

    val space2xs = Tokens.SPACE_2XS.dp
    val spaceXs = Tokens.SPACE_XS.dp
    val spaceSm = Tokens.SPACE_SM.dp
    val spaceMd = Tokens.SPACE_MD.dp
    val spaceLg = Tokens.SPACE_LG.dp
    val spaceXl = Tokens.SPACE_XL.dp

    /** Minimum height of a list row; same number the old `Spacing.rowMin` carried. */
    val rowMin = Tokens.ROW_MIN.dp

    /** 设置页目录行高（比列表行更紧，单行信息密度更高）。 */
    val rowCompact = Tokens.ROW_COMPACT.dp

    /** 1dp 分隔/描边线宽。卡片描边与列表分隔线共用，避免各处各写一个字面量。 */
    val hairline = androidx.compose.ui.unit.Dp(1f)

    val radiusControl = RoundedCornerShape(Tokens.RADIUS_CONTROL.dp)
    val radiusField = RoundedCornerShape(Tokens.RADIUS_FIELD.dp)
    val radiusCard = RoundedCornerShape(Tokens.RADIUS_CARD.dp)
    val radiusSheet = RoundedCornerShape(Tokens.RADIUS_SHEET.dp)

    private fun style(size: Float, line: Float, weight: Int, mono: Boolean = false) = TextStyle(
        fontSize = size.sp,
        lineHeight = line.sp,
        fontWeight = FontWeight(weight),
        fontFamily = if (mono) FontFamily.Monospace else FontFamily.Default,
    )

    val display = style(Tokens.DISPLAY_SP, Tokens.DISPLAY_LINE, 600)
    val titleLg = style(Tokens.TITLE_LG_SP, Tokens.TITLE_LG_LINE, 600)
    val title = style(Tokens.TITLE_SP, Tokens.TITLE_LINE, 600)
    val body = style(Tokens.BODY_SP, Tokens.BODY_LINE, 400)
    val bodySm = style(Tokens.BODY_SM_SP, Tokens.BODY_SM_LINE, 400)
    val label = style(Tokens.LABEL_SP, Tokens.LABEL_LINE, 500)
    val code = style(Tokens.CODE_SP, Tokens.CODE_LINE, 400, mono = true)

    val typography = Typography(
        displayLarge = display,
        titleLarge = titleLg,
        titleMedium = title,
        bodyLarge = body,
        bodyMedium = body,
        bodySmall = bodySm,
        labelLarge = label,
        labelMedium = label,
        labelSmall = label,
    )
}
