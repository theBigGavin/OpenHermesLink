package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 配对兑换的解析规则。
 *
 * 这一组存在的理由：网关从 v0.3 起**不再下发共享 app token**（那是不可吊销的 owner 凭据），
 * 只下发设备身份。客户端却曾经硬性要求 `token`，于是每一次新配对都以
 * "pairing returned no token" 失败，而服务端明明回了 200。
 *
 * 谁要是把判据改回"必须有 token"，这里会红。
 */
class PairingResponseTest {

    private val deviceOnly = """
        {"server":"https://hl.example","device_id":"d_abc","device_secret":"sekret",
         "direct":["https://10.0.0.1:50191"],"cert_pin":"p","cert_pins":["p"]}
    """.trimIndent()

    @Test
    fun `device credentials alone are a valid pairing`() {
        val r = parsePairingResponse(deviceOnly, "https://fallback")
        assertEquals("d_abc", r.deviceId)
        assertEquals("sekret", r.deviceSecret)
        assertEquals("https://hl.example", r.server)
        assertTrue("v0.3 网关不返回 token，这里必须为空", r.token.isBlank())
    }

    @Test
    fun `legacy response with only a token still works`() {
        val r = parsePairingResponse("""{"server":"https://old","token":"legacy"}""", "https://fallback")
        assertEquals("legacy", r.token)
        assertTrue(r.deviceId.isBlank())
    }

    @Test(expected = GatewayException::class)
    fun `a response with no credential at all is rejected`() {
        parsePairingResponse("""{"server":"https://x"}""", "https://fallback")
    }

    @Test(expected = GatewayException::class)
    fun `half a device identity is rejected`() {
        parsePairingResponse("""{"server":"https://x","device_id":"d_abc"}""", "https://fallback")
    }

    /**
     * 配对后 store.server 取哪个地址：调用方（投放 intent / 用户手输）给的**优先**，回显只兜底。
     *
     * 理由：回显是网关自报门牌（staging 是 Cloudflare 隧道），调用方给的是操作者特意选的直连腿。
     * 回显优先会把设备门禁从"直连腿 40ms"拽到"隧道 25s 超时/证书不受 pin → 无 hello.ack"
     * （2026-11-26 实测）。commit 2db9aa6 的本意就是这个，只是回显非空的分支被写反了。
     */
    @Test
    fun `the provided server wins over the gateway echo`() {
        assertEquals(
            "https://staging.example.com:50191",
            serverAfterPairing("https://staging.example.com:50191", "https://staging.example.com"),
        )
    }

    @Test
    fun `the echo is the fallback when no server was provided`() {
        assertEquals(
            "https://staging.example.com",
            serverAfterPairing("", "https://staging.example.com"),
        )
        assertEquals(
            "https://staging.example.com",
            serverAfterPairing("   ", "https://staging.example.com"),
        )
    }

    @Test
    fun `whichever side is present is trimmed`() {
        assertEquals("https://a.example", serverAfterPairing("  https://a.example  ", ""))
        assertEquals("https://b.example", serverAfterPairing("", "  https://b.example  "))
        assertEquals("", serverAfterPairing("", ""))
    }
}
