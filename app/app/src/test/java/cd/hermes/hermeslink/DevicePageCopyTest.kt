package cd.hermes.hermeslink

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

/** A-4：#43 裸异常不进 UI；#44 token 时代的 Save & test 连同校验路径已移除。 */
class DevicePageCopyTest {

    private val raw = "IllegalArgumentException: Expected URL scheme 'http' or 'https' but no colon was found"
    private val fail = "Could not read the device list"
    private val needs = "Configure the server address first"

    @Test
    fun `unconfigured shows guidance, never the raw exception`() {
        val shown = deviceLoadErrorCopy(raw, configured = false, loadFailed = fail, needsServer = needs)
        assertEquals(needs, shown)
        assertFalse(shown.contains("Exception"))
        assertFalse(shown.contains("scheme"))
    }

    @Test
    fun `configured-but-failing still never prints the raw exception`() {
        val shown = deviceLoadErrorCopy(raw, configured = true, loadFailed = fail, needsServer = needs)
        assertEquals(fail, shown)
        assertFalse(shown.contains("Exception"))
    }

    @Test
    fun `blank failure falls back to the localized sentence`() {
        assertEquals(fail, deviceLoadErrorCopy(null, configured = false, loadFailed = fail, needsServer = needs))
        assertEquals(fail, deviceLoadErrorCopy("  ", configured = true, loadFailed = fail, needsServer = needs))
    }

    @Test
    fun `token era save-and-test button and validation are gone`() {
        for (p in listOf("src/main/res/values/strings.xml", "src/main/res/values-zh-rCN/strings.xml")) {
            val xml = File(p).readText()
            assertFalse("$p: save_and_test", xml.contains("save_and_test"))
            assertFalse("$p: both_fields_required", xml.contains("both_fields_required"))
        }
        val screen = File("src/main/java/cd/hermes/hermeslink/SettingsScreen.kt").readText()
        assertFalse("Save & test is back", screen.contains("save_and_test"))
        assertFalse("token-era probe is back", screen.contains("Link.probe("))
    }
}
