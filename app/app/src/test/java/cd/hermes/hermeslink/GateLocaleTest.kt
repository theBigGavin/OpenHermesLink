package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The gate-only `hl_locale` override resolves to a language tag for `LocaleListCompat`, or to
 * null so the app keeps its own language. The Android-only `forLanguageTags` call stays in
 * `MainActivity.applyGateLocale`; the pure mapping here is what the gate relies on.
 */
class GateLocaleTest {

    @Test
    fun `en maps to en`() {
        assertEquals("en", gateLocaleTag("en"))
    }

    @Test
    fun `zh maps to zh`() {
        assertEquals("zh", gateLocaleTag("zh"))
    }

    @Test
    fun `absent extra keeps the app language`() {
        assertNull(gateLocaleTag(null))
    }

    @Test
    fun `blank extra keeps the app language`() {
        assertNull(gateLocaleTag(""))
        assertNull(gateLocaleTag("   "))
    }

    @Test
    fun `surrounding whitespace is trimmed`() {
        assertEquals("en", gateLocaleTag("  en  "))
    }
}
