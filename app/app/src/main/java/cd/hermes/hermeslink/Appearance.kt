package cd.hermes.hermeslink

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color

/**
 * Appearance preferences: light/dark mode and the accent colour.
 *
 * Stored in plain SharedPreferences, not [SecureStore] — a colour choice is not a secret and does
 * not belong behind the Keystore. Held in a Compose state object so flipping a chip in Settings
 * recomposes the whole tree immediately, without recreating the activity (unlike the language
 * switch, which has to go through AppCompatDelegate).
 */
enum class ThemeMode { SYSTEM, LIGHT, DARK }

/** An accent is just a seed colour; the palettes are derived from it in Theme.kt. */
data class Accent(val key: String, val seed: Color)

/**
 * Accent seeds. The FIRST one is the design system's brand colour, not the old mint.
 *
 * This list was written against the pre-token palette (mint #7FD1AE, a teal). After Theme.kt started
 * deriving everything from [Tokens], the default accent kept re-hueing the brand green toward teal:
 * the owner's own bubbles came out #D9E5E0 (a washed-out grey-green) instead of the spec's
 * primary-container #DFF5D2. A stored key of "mint" simply falls back to the first entry.
 */
val Accents = listOf(
    Accent("brand", Color(cd.hermes.hermeslink.ui.Tokens.PRIMARY_LIGHT)),  // 苔绿 #3E6B35
    Accent("blue", Color(0xFF8EA6D8)),
    Accent("violet", Color(0xFFB69BE0)),
    Accent("amber", Color(0xFFE2B15C)),
    Accent("rose", Color(0xFFE08CA6)),
)

object AppearanceState {
    var mode by mutableStateOf(ThemeMode.SYSTEM)
        private set
    var accentKey by mutableStateOf(Accents.first().key)
        private set
    /** N7: Material You dynamic colour. Off by default — the brand palette stays the identity. */
    var dynamicColor by mutableStateOf(false)
        private set

    val accent: Accent
        get() = Accents.firstOrNull { it.key == accentKey } ?: Accents.first()

    /** Dynamic colour needs the Android 12 wallpaper palette; below that the switch is hidden. */
    fun dynamicAvailable(sdkInt: Int): Boolean = sdkInt >= 31

    fun load(context: Context) {
        val prefs = prefs(context)
        mode = runCatching {
            ThemeMode.valueOf(prefs.getString(KEY_MODE, ThemeMode.SYSTEM.name)!!)
        }.getOrDefault(ThemeMode.SYSTEM)
        val saved = prefs.getString(KEY_ACCENT, null)
        accentKey = if (Accents.any { it.key == saved }) saved!! else Accents.first().key
        dynamicColor = prefs.getBoolean(KEY_DYNAMIC, false)
    }

    fun setMode(context: Context, value: ThemeMode) {
        mode = value
        prefs(context).edit().putString(KEY_MODE, value.name).apply()
    }

    fun setAccent(context: Context, key: String) {
        accentKey = key
        prefs(context).edit().putString(KEY_ACCENT, key).apply()
    }

    fun setDynamicColor(context: Context, value: Boolean) {
        dynamicColor = value
        prefs(context).edit().putBoolean(KEY_DYNAMIC, value).apply()
    }

    /** SYSTEM follows the phone; LIGHT/DARK are explicit overrides. */
    fun resolveDark(systemDark: Boolean): Boolean = when (mode) {
        ThemeMode.SYSTEM -> systemDark
        ThemeMode.LIGHT -> false
        ThemeMode.DARK -> true
    }

    private fun prefs(context: Context) =
        context.getSharedPreferences("hermeslink_appearance", Context.MODE_PRIVATE)

    private const val KEY_MODE = "mode"
    private const val KEY_ACCENT = "accent"
    private const val KEY_DYNAMIC = "dynamic_color"
}
