package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * R5 出口条件之一：装上这个包的人，看到的必须是「等你填地址」，不是「连到别人的服务器」。
 *
 * 这条测试读源码而不是读运行值：默认值写在 `prefs.getString(KEY_SERVER, <default>)` 里，跑在
 * 单元测试 JVM 上没有真实的 EncryptedSharedPreferences。源码扫描是能真正把这条约束钉住的方式——
 * 有人把默认地址加回来，测试立刻红。
 */
class PrivateDefaultsTest {

    private fun source(vararg candidates: String): String {
        val roots = listOf("", "app/", "../", "../../")
        for (prefix in roots) {
            for (c in candidates) {
                val f = File(prefix + c)
                if (f.isFile) return f.readText()
            }
        }
        throw AssertionError("source not found: ${candidates.joinToString()} from ${File(".").absolutePath}")
    }

    @Test
    fun `the store ships with no gateway address`() {
        val src = source("src/main/java/cd/hermes/hermeslink/SecureStore.kt",
                         "app/src/main/java/cd/hermes/hermeslink/SecureStore.kt")
        val serverDefault = Regex("""getString\(KEY_SERVER,\s*"([^"]*)"""")
            .find(src)?.groupValues?.get(1)
            ?: throw AssertionError("KEY_SERVER default not found — the parse is stale, fix the test")
        assertTrue(
            "a fresh install must start unconfigured, found default: '$serverDefault'",
            serverDefault.isBlank(),
        )
        // The owner's hostname must not appear anywhere in the file that holds connection defaults.
        assertFalse("SecureStore must not mention the owner's gateway", src.contains("example.com"))
    }

    @Test
    fun `the direct-address hint does not name a private host`() {
        // A hint is part of the product surface: "http://127.0.0.1:50191" tells every stranger which
        // box the owner runs, and tells them nothing about what to type in their own install.
        val english = source("src/main/res/values/strings.xml", "app/src/main/res/values/strings.xml")
        val chinese = source("src/main/res/values-zh-rCN/strings.xml",
                             "app/src/main/res/values-zh-rCN/strings.xml")
        listOf(english, chinese).forEach { xml ->
            val hint = Regex("""<string name="direct_url">([^<]*)</string>""")
                .find(xml)?.groupValues?.get(1)
                ?: throw AssertionError("direct_url string not found")
            assertFalse("hint leaks a private address: $hint", hint.contains("127.0.0.1"))
        }
    }
}
