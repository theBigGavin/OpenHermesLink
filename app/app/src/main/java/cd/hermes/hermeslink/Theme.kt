package cd.hermes.hermeslink

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cd.hermes.hermeslink.ui.Ux

/**
 * Design tokens for the app.
 *
 * The UI felt flat not because a richer library was missing but because spacing, radii and type
 * were ad-hoc per screen (12/16 here, 8/20 there, hardcoded colours everywhere). Everything is
 * declared once here and consumed through [MaterialTheme] plus [LocalSpacing]; screens should
 * never spell out a raw `dp` for gaps or corners again.
 *
 * Deliberately no third-party theming library: Material 3's colour scheme, shapes, typography and
 * surface containers cover this, and they are already on the classpath.
 */


/**
 * Shapes come from the design tokens (owner, 2026-10-25: token 是否一致 → it wasn't).
 *
 * There used to be two systems: this file carried its own `AppShapes`/`AppTypography`/palette, and
 * `ui/DesignTokens.kt` carried the spec'd [Tokens]/[Ux]. Screens picked whichever they found first,
 * so the same "sm" meant 8dp in one file and 12dp in another. Tokens is the single source now.
 */
val AppShapes = androidx.compose.material3.Shapes(
    extraSmall = Ux.radiusControl,
    small = Ux.radiusField,
    medium = Ux.radiusCard,
    large = Ux.radiusSheet,
    extraLarge = Ux.radiusSheet,
)

/**
 * Type scale with tightened tracking (default Material spacing looks loose on phones) and
 * line heights around 1.35–1.4, which reads better for mixed Chinese/Latin text.
 */
val AppTypography = Ux.typography.copy(
    // Slots the design system does not name: derived from its own sizes, not invented.
    titleSmall = Ux.body.copy(fontWeight = FontWeight.Medium),
    labelMedium = Ux.label,
    displayLarge = Ux.display,
)

/**
 * Both schemes are BUILT FROM [Tokens] — this file owns no colour numbers of its own any more.
 *
 * The old pair here was a second palette (mint-teal 0xFF7FD1AE / 0xFF1F6B4F) that had drifted from
 * the design system's greens; a screen using `Ux.primary(dark)` and one using
 * `MaterialTheme.colorScheme.primary` showed two different brands side by side.
 */
private fun schemeFromTokens(dark: Boolean): ColorScheme = if (dark) {
    darkColorScheme(
        primary = Ux.primary(true),
        onPrimary = Ux.onPrimary(true),
        primaryContainer = Ux.primaryContainer(true),
        onPrimaryContainer = Ux.onSurface(true),
        secondary = Ux.live(true),
        secondaryContainer = Ux.surfaceRaised(true),
        onSecondaryContainer = Ux.onSurface(true),
        background = Ux.surface(true),
        onBackground = Ux.onSurface(true),
        surface = Ux.surface(true),
        onSurface = Ux.onSurface(true),
        surfaceVariant = Ux.surfaceContainer(true),
        onSurfaceVariant = Ux.onSurfaceVariant(true),
        surfaceContainerLowest = Ux.surface(true),
        surfaceContainerLow = Ux.surface(true),
        surfaceContainer = Ux.surfaceContainer(true),
        surfaceContainerHigh = Ux.surfaceRaised(true),
        surfaceContainerHighest = Ux.surfaceRaised(true),
        outline = Ux.onSurfaceVariant(true),
        outlineVariant = Ux.outlineVariant(true),
        error = Ux.danger(true),
    )
} else {
    lightColorScheme(
        primary = Ux.primary(false),
        onPrimary = Ux.onPrimary(false),
        primaryContainer = Ux.primaryContainer(false),
        onPrimaryContainer = Ux.onSurface(false),
        secondary = Ux.live(false),
        secondaryContainer = Ux.surfaceContainer(false),
        onSecondaryContainer = Ux.onSurface(false),
        background = Ux.surface(false),
        onBackground = Ux.onSurface(false),
        surface = Ux.surface(false),
        onSurface = Ux.onSurface(false),
        surfaceVariant = Ux.surfaceContainer(false),
        onSurfaceVariant = Ux.onSurfaceVariant(false),
        surfaceContainerLowest = Ux.surface(false),
        surfaceContainerLow = Ux.surface(false),
        surfaceContainer = Ux.surfaceContainer(false),
        surfaceContainerHigh = Ux.surfaceRaised(false),
        surfaceContainerHighest = Ux.surfaceRaised(false),
        outline = Ux.onSurfaceVariant(false),
        outlineVariant = Ux.outlineVariant(false),
        error = Ux.danger(false),
    )
}

private val DarkColors = schemeFromTokens(true)
private val LightColors = schemeFromTokens(false)

/** RGB (0..1 each) to HSL: hue in degrees, saturation and lightness in 0..1. */
private fun rgbToHsl(color: Color): Triple<Float, Float, Float> {
    val r = color.red
    val g = color.green
    val b = color.blue
    val max = maxOf(r, g, b)
    val min = minOf(r, g, b)
    val lightness = (max + min) / 2f
    if (max == min) return Triple(0f, 0f, lightness)
    val d = max - min
    val saturation = if (lightness > 0.5f) d / (2f - max - min) else d / (max + min)
    val hue = when (max) {
        r -> ((g - b) / d + if (g < b) 6f else 0f)
        g -> ((b - r) / d + 2f)
        else -> ((r - g) / d + 4f)
    } * 60f
    return Triple(hue, saturation, lightness)
}

/**
 * Re-hues one palette colour toward the accent.
 *
 * Keeping each role's own lightness is what makes five accents out of two hand-tuned palettes
 * without writing five more palettes by hand: surfaces stay exactly as they were, and only the
 * chromatic roles move. Near-neutral roles (outline, surfaces, on* text) keep their own colour —
 * a tinted outline is how "theme support" usually ends up looking muddy.
 */
private fun recolor(color: Color, accent: Accent): Color {
    val (_, saturation, lightness) = rgbToHsl(color)
    if (saturation < 0.10f) return color
    val (accentHue, accentSaturation, _) = rgbToHsl(accent.seed)
    // Blend so a muted base stays muted and a vivid accent stays vivid.
    val targetSaturation = (saturation * 0.45f + accentSaturation * 0.55f).coerceIn(0f, 1f)
    return Color.hsl(accentHue % 360f, targetSaturation, lightness)
}

private fun schemeWithAccent(base: ColorScheme, accent: Accent): ColorScheme = base.copy(
    primary = recolor(base.primary, accent),
    primaryContainer = recolor(base.primaryContainer, accent),
    onPrimaryContainer = recolor(base.onPrimaryContainer, accent),
    inversePrimary = recolor(base.inversePrimary, accent),
    secondary = recolor(base.secondary, accent),
    secondaryContainer = recolor(base.secondaryContainer, accent),
    onSecondaryContainer = recolor(base.onSecondaryContainer, accent),
    tertiary = recolor(base.tertiary, accent),
    tertiaryContainer = recolor(base.tertiaryContainer, accent),
    onTertiaryContainer = recolor(base.onTertiaryContainer, accent),
    // Used by tonal elevation on tinted surfaces.
    surfaceTint = recolor(base.primary, accent),
)

/**
 * One entry point so every screen gets the same tokens, the same light/dark behaviour and the same
 * accent. Dark mode and the accent come from Settings (see [AppearanceState]).
 */
@Composable
fun HermesLinkTheme(
    mode: ThemeMode = ThemeMode.SYSTEM,
    accent: Accent = Accents.first(),
    /** N7: follow the Android 12+ wallpaper palette instead of the brand accent. */
    dynamicColor: Boolean = false,
    content: @Composable () -> Unit,
) {
    val dark = when (mode) {
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
        ThemeMode.LIGHT -> false
        ThemeMode.DARK -> true
    }
    // Dynamic colour replaces the whole chromatic side of the palette — mixing it with the accent
    // recolour would double-tint. Shapes and typography stay ours either way.
    val dynamic = dynamicColor && AppearanceState.dynamicAvailable(android.os.Build.VERSION.SDK_INT)
    val context = androidx.compose.ui.platform.LocalContext.current
    val scheme = remember(mode, dark, accent.key, dynamic) {
        when {
            dynamic && dark -> androidx.compose.material3.dynamicDarkColorScheme(context)
            dynamic -> androidx.compose.material3.dynamicLightColorScheme(context)
            else -> schemeWithAccent(if (dark) DarkColors else LightColors, accent)
        }
    }

    MaterialTheme(
        colorScheme = scheme,
        typography = AppTypography,
        shapes = AppShapes,
        content = content,
    )
}

/** Hairline border for cards/rows: in a dark theme a 1dp outline reads better than shadow. */
val HairlineColor: Color
    @Composable get() = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.55f)
