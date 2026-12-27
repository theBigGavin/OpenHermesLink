package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 「在浏览器打开」必须给原域名。
 *
 * App 自己走的是 `*.d.example.com:50191` —— 那是给 App 的直连域名，证书自签、端口非标，
 * 浏览器打开只会得到证书警告页。这条规则值得用测试钉住，因为它只在点了按钮之后才看得见。
 */
class MiniAppBrowserUrlTest {

    @Test
    fun `直连域名还原成原域名并去掉端口`() {
        val app = MiniApp(
            slug = "ss",
            title = "股票",
            url = "https://ss.d.example.com:50191/",
            node = "node-1",
        )
        assertEquals("https://ss.example.com/", app.browserUrl)
    }

    @Test
    fun `已经是原域名就原样返回`() {
        val app = MiniApp(slug = "ss", title = "股票", url = "https://ss.example.com", node = "node-1")
        assertEquals("https://ss.example.com", app.browserUrl)
    }

    @Test
    fun `发布者声明了 public_url 就优先用它`() {
        val app = MiniApp(
            slug = "x",
            title = "x",
            url = "https://internal:8080/",
            node = "m1",
            publicUrl = "https://x.example.com",
        )
        assertEquals("https://x.example.com", app.browserUrl)
    }

    @Test
    fun `本地添加的普通网址不受影响`() {
        val app = MiniApp(slug = "local-1", title = "Example", url = "https://example.com", node = "本地")
        assertEquals("https://example.com", app.browserUrl)
    }
}
