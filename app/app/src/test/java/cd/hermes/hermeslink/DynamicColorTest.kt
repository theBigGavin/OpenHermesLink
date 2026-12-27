package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** N7: Material You needs the Android 12 wallpaper palette; below 31 the switch stays hidden. */
class DynamicColorTest {

    @Test
    fun `dynamic colour is offered on android 12 and up`() {
        assertTrue(AppearanceState.dynamicAvailable(31))
        assertTrue(AppearanceState.dynamicAvailable(34))
    }

    @Test
    fun `dynamic colour is not offered before android 12`() {
        assertFalse(AppearanceState.dynamicAvailable(30))
        assertFalse(AppearanceState.dynamicAvailable(26))
    }
}
