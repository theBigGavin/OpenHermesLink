package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 远程桌面点开报"证书指纹不匹配"之后补的规矩：WebView 要接受小程序命名空间那张叶子**和**
 * App 当前正在用的直连 pin，而不是只钉死一张。
 *
 * 实测背景：短票地址按客户端 origin 签，App 走直连时 origin 是直连端点（叶子 CN=hermeslink-gw），
 * 只钉 *.d.example.com 会让请求在 TLS 阶段就被拒 —— 网关 access log 里一条 /vnc/ 都没有。
 */
class MiniAppPinsTest {

    private val wildcard = "50685lbXz7frApvfaiDf7XVwezeXSC5Qb6mSy504D2o="
    private val gatewayLeaf = "o1K47ShacMsKnoH04MuhDXzsh/lX4awYdpHP1jo44+Y="
    private val stranger = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="

    @Test
    fun `wildcard pin is always accepted`() {
        assertTrue(MiniAppPins.accepts(wildcard))
    }

    @Test
    fun `gateway leaf is accepted when it is the pin in use`() {
        assertFalse("直连 pin 不能变成无条件信任", MiniAppPins.accepts(gatewayLeaf))
        assertTrue(MiniAppPins.accepts(gatewayLeaf, gatewayLeaf))
    }

    @Test
    fun `a certificate nobody pinned is still refused`() {
        assertFalse(MiniAppPins.accepts(stranger, gatewayLeaf))
    }

    @Test
    fun `surrounding whitespace in the stored pin does not break the match`() {
        assertTrue(MiniAppPins.accepts(gatewayLeaf, "  $gatewayLeaf\n"))
    }
}
