package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A-381：远程桌面断开的归因。
 *
 * 为什么值得单测：归因是给用户**自诊**用的（本机网络 vs 上游 vs 登录过期 vs 服务端拒绝），判错方向
 * 比不判更糟 —— 把上游断线说成「本机网络」，用户会去换 Wi-Fi、关代理，白折腾；反过来则会一直等 m1。
 * 所以四类必须严格按「本机有没有网 + 页面/WS 拿到的客观码」分开，且每一类都有据可依。
 */
class VncDisconnectReasonTest {

    private val closeFrames = listOf(1000, 1001, 4001, 4999)

    @Test
    fun `no local network wins over any close code`() {
        for (code in closeFrames + listOf<Int?>(1006, 1005, null)) {
            assertEquals(
                "offline + code=$code 必须归本机网络",
                VncDisconnectReason.LOCAL_NETWORK,
                vncDisconnectReason(online = false, closeCode = code),
            )
        }
    }

    @Test
    fun `no close frame while online is a local link break`() {
        for (code in listOf(1005, 1006)) {
            assertEquals(
                "online + code=$code（无关闭帧）必须归本机到网关的链路",
                VncDisconnectReason.LOCAL_LINK,
                vncDisconnectReason(online = true, closeCode = code),
            )
        }
    }

    @Test
    fun `a real close frame while online is upstream`() {
        for (code in closeFrames) {
            assertEquals(
                "online + code=$code（有关闭帧）必须归上游",
                VncDisconnectReason.UPSTREAM,
                vncDisconnectReason(online = true, closeCode = code),
            )
        }
    }

    @Test
    fun `an explicit server rejection is not upstream`() {
        for (code in listOf(1008, 1011, 1012, 1013, 1014)) {
            assertEquals(
                "online + code=$code 是服务端显式拒绝，不能混成上游",
                VncDisconnectReason.SERVER_REJECTED,
                vncDisconnectReason(online = true, closeCode = code),
            )
        }
    }

    @Test
    fun `an http auth rejection is auth expired even without a close code`() {
        for (status in listOf(401, 403)) {
            assertEquals(
                "httpStatus=$status 是登录过期的直接证据",
                VncDisconnectReason.AUTH_EXPIRED,
                vncDisconnectReason(online = true, closeCode = null, httpStatus = status),
            )
        }
    }

    @Test
    fun `auth expired outranks an offline network`() {
        // 凭据过期是页面自己明确给的；即使本机此刻也判定没网，先说"重新登录"更接近真相。
        assertEquals(
            VncDisconnectReason.AUTH_EXPIRED,
            vncDisconnectReason(online = false, closeCode = null, httpStatus = 401),
        )
    }

    @Test
    fun `missing close code is unknown, not upstream`() {
        assertEquals(VncDisconnectReason.UNKNOWN, vncDisconnectReason(online = true, closeCode = null))
    }

    @Test
    fun `one line per reason and all distinct`() {
        val texts = VncDisconnectReason.entries.map { vncDisconnectCopy(it) }
        assertTrue("每句话都不能为空", texts.all { it.isNotBlank() })
        assertEquals(
            "每一类都必须说一句不同的话",
            VncDisconnectReason.entries.size,
            texts.toSet().size,
        )
    }

    @Test
    fun `copies name the actual cause for self-diagnosis`() {
        assertTrue(vncDisconnectCopy(VncDisconnectReason.LOCAL_NETWORK).contains("本机网络"))
        assertTrue(vncDisconnectCopy(VncDisconnectReason.LOCAL_LINK).contains("网关"))
        assertTrue(vncDisconnectCopy(VncDisconnectReason.UPSTREAM).contains("上游"))
        assertTrue(vncDisconnectCopy(VncDisconnectReason.AUTH_EXPIRED).contains("登录"))
    }

    @Test
    fun `the old blanket message is gone`() {
        // 旧码只有一句「已断开（异常）」，分不清方向。归因后不许再出现这句。
        val old = "已断开（异常）"
        assertFalse(
            "旧的一刀切文案还在",
            VncDisconnectReason.entries.any { vncDisconnectCopy(it) == old },
        )
    }

    @Test
    fun `local network and upstream never collapse to the same line`() {
        assertNotEquals(
            vncDisconnectCopy(VncDisconnectReason.LOCAL_NETWORK),
            vncDisconnectCopy(VncDisconnectReason.UPSTREAM),
        )
    }
}
