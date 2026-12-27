package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * 小程序会话的状态机：浮窗那一串 bug 都出在这里，所以把它钉成可重跑的用例。
 *
 * 钉住的是这几次真实故障 + 多会话（0.7.20）之后必须成立的不变式：
 * - 会话里没有 app → 点浮窗什么也不出现（shrinkToFloat 空转）；
 * - 进页面时形态没写回 Full → 浮窗和页面同时挂着同一个 WebView（崩溃）；
 * - close 之后没清干净 → 下次打开显示上一个页面；
 * - 多会话：**打开第二个小程序不能把第一个会话冲掉**；
 * - 多会话：任何时刻最多一个 entry 不是收起的（这条挡着"两个容器挂同一个实例"）。
 */
class MiniAppSessionTest {

    private fun app(slug: String, title: String = slug, icon: String = "") =
        MiniApp(
            slug = slug, title = title, url = "https://x/$slug",
            node = "", icon = icon, runtime = "web", publicUrl = "",
        )

    @Before
    fun reset() {
        // 单例跨用例存活：不重置的话用例之间互相污染（并行跑时就是随机翻车）。
        MiniAppSession.closeAll()
    }

    private fun expanded(): List<String> =
        MiniAppSession.entries.filter { !it.collapsed }.map { it.slug }

    @Test
    fun `enter registers the app and makes it full`() {
        MiniAppSession.enter(app("rd"))
        assertEquals("rd", MiniAppSession.active?.slug)
        assertEquals(MiniAppSession.Mode.Full, MiniAppSession.mode)
        assertEquals(listOf("rd"), MiniAppSession.entries.map { it.slug })
    }

    @Test
    fun `shrink to float keeps the app`() {
        MiniAppSession.enter(app("rd"))
        MiniAppSession.shrinkToFloat()
        assertEquals(MiniAppSession.Mode.Float, MiniAppSession.mode)
        assertEquals("rd", MiniAppSession.active?.slug)
        assertFalse(MiniAppSession.active!!.collapsed)
    }

    @Test
    fun `collapse keeps the session and the handle restores it`() {
        MiniAppSession.enter(app("rd"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.collapse()
        assertEquals("rd", MiniAppSession.find("rd")?.slug)   // 会话还在
        assertNull(MiniAppSession.active)                     // 没有展开的窗，只剩手柄
        MiniAppSession.activate("rd")
        assertEquals(MiniAppSession.Mode.Float, MiniAppSession.mode)
        assertEquals("rd", MiniAppSession.active?.slug)
        assertFalse(MiniAppSession.active!!.collapsed)
    }

    @Test
    fun `close drops only that session and the last one closes the mode`() {
        MiniAppSession.enter(app("a"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.enter(app("b"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.close("a")
        assertEquals(listOf("b"), MiniAppSession.entries.map { it.slug })
        assertEquals(MiniAppSession.Mode.Float, MiniAppSession.mode)
        MiniAppSession.close("b")
        assertNull(MiniAppSession.active)
        assertEquals(MiniAppSession.Mode.Closed, MiniAppSession.mode)
        assertTrue(MiniAppSession.entries.isEmpty())
    }

    @Test
    fun `re-entering the page forces full so two hosts never mount the same webview`() {
        MiniAppSession.enter(app("rd"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.enter(app("rd"))
        assertEquals(MiniAppSession.Mode.Full, MiniAppSession.mode)
        assertEquals(listOf("rd"), expanded())
    }

    @Test
    fun `opening a second app keeps the first session alive`() {
        MiniAppSession.enter(app("a"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.enter(app("b"))
        // 第一个会话必须还在：多会话的全部意义就在这里（之前 enter 会把它顶掉）。
        assertEquals(listOf("a", "b"), MiniAppSession.entries.map { it.slug })
        assertEquals("b", MiniAppSession.active?.slug)
        assertEquals(MiniAppSession.Mode.Full, MiniAppSession.mode)
    }

    @Test
    fun `shrinking the second app leaves the first one as a handle`() {
        MiniAppSession.enter(app("a"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.enter(app("b"))
        MiniAppSession.shrinkToFloat()
        assertEquals("b", MiniAppSession.active?.slug)
        assertEquals(listOf("b"), expanded())
        assertTrue(MiniAppSession.find("a")!!.collapsed)
    }

    @Test
    fun `activating a handle swaps the expanded window and re-collapses the other`() {
        MiniAppSession.enter(app("a"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.enter(app("b"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.activate("a")
        assertEquals("a", MiniAppSession.active?.slug)
        assertEquals(listOf("a"), expanded())
        assertTrue(MiniAppSession.find("b")!!.collapsed)
    }

    @Test
    fun `entries keep their own float position across switches`() {
        MiniAppSession.enter(app("a"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.find("a")!!.floatX = 100f
        MiniAppSession.find("a")!!.floatY = 200f
        MiniAppSession.enter(app("b"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.find("b")!!.floatX = 7f
        MiniAppSession.activate("a")
        assertEquals(100f, MiniAppSession.find("a")!!.floatX, 0.001f)
        assertEquals(7f, MiniAppSession.find("b")!!.floatX, 0.001f)  // 各自的窗不被别人挪
    }

    @Test
    fun `ensure reuses the entry instead of creating a second session`() {
        val first = MiniAppSession.ensure(app("a"))
        val again = MiniAppSession.ensure(app("a"))
        assertSame(first, again)
        assertEquals(1, MiniAppSession.entries.size)
    }

    @Test
    fun `the cap refuses a new session instead of dropping an open one`() {
        // 每个会话一个 WebView：不设上限就是 OOM；但"偷偷销毁最早的那个"等于替用户丢会话。
        listOf("a", "b", "c", "d").forEach {
            assertTrue(MiniAppSession.enter(app(it)))
            MiniAppSession.shrinkToFloat()
        }
        assertEquals(MiniAppSession.MAX_ENTRIES, MiniAppSession.entries.size)
        assertFalse(MiniAppSession.enter(app("e")))     // 拒绝登记
        assertEquals(listOf("a", "b", "c", "d"), MiniAppSession.entries.map { it.slug })
        // 已经开着的那个仍然可以再进（重开页面不该被上限挡住）。
        assertTrue(MiniAppSession.enter(app("c")))
        assertEquals("c", MiniAppSession.active?.slug)
    }

    @Test
    fun `entering a second app leaves exactly one expanded`() {
        MiniAppSession.enter(app("a"))
        MiniAppSession.shrinkToFloat()
        MiniAppSession.enter(app("b"))
        // 不变式：不管从哪条路进来，未收起的只能有一个（否则手柄列 = entries - active 就自相矛盾）。
        assertEquals(listOf("b"), expanded())
        assertEquals(MiniAppSession.Mode.Full, MiniAppSession.mode)
    }

    @Test
    fun `handle glyph tells the sessions apart`() {
        // 图标是单字形时用它；是 URL 或没有图标时退到标题首字 —— 一列手柄不能全是"▣"。
        assertEquals("🖥", handleGlyph(app("rd", icon = "🖥")))
        assertEquals("远", handleGlyph(app("rd", title = "远程桌面", icon = "https://x/i.png")))
        assertEquals("远", handleGlyph(app("rd", title = "远程桌面", icon = "")))
    }
}
