package cd.hermes.hermeslink

import java.io.File
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Every string the app can show must exist in Chinese too.
 *
 * The Chinese resources carry 226 of 231 keys, and the five that were missing were the ones added
 * with the last feature: on a Chinese phone the forward menu fell back to "Forward" — English in
 * the middle of a Chinese UI, which looks like a bug in the app rather than a missing translation.
 * Gradle does not fail on that (a missing key silently falls back to `values/`), so this test is
 * the gate: add a string to `values/strings.xml` without a zh translation and the build goes red.
 */
class StringLocalizationTest {

    private fun parse(path: String): Set<String> {
        val file = File(path)
        assertTrue("missing resource file: ${file.absolutePath}", file.isFile)
        val re = Regex("""<(?:string|plurals)\s+name="([^"]+)"""")
        return re.findAll(file.readText()).map { it.groupValues[1] }.toSet()
    }

    @Test
    fun `every default string has a Chinese translation`() {
        val base = "src/main/res"
        val en = parse("$base/values/strings.xml")
        val zh = parse("$base/values-zh-rCN/strings.xml")
        val missing = (en - zh).sorted()
        assertTrue("strings with no values-zh-rCN translation: $missing", missing.isEmpty())
    }

    @Test
    fun `no Chinese string lingers after its default was removed`() {
        val base = "src/main/res"
        val en = parse("$base/values/strings.xml")
        val zh = parse("$base/values-zh-rCN/strings.xml")
        val extra = (zh - en).sorted()
        assertTrue("strings removed from values/ but still in values-zh-rCN: $extra", extra.isEmpty())
    }
}
