package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 「本机有没有公网 IPv6」的判定。
 *
 * 这个判据直接决定页面上那句提示是对是错：把 ULA（Tailscale 的 fd7a::）当成公网地址，
 * 就会承诺"走直连"然后连不上；把蜂窝的 2408:: 当成不可用，又会白白劝退一次本来能直连的会话。
 */
class DeviceNetTest {

    @Test
    fun `global unicast counts`() {
        assertTrue(isGlobalV6("2408:8459:450:bd9:1c22:ddff:fe34:f049"))
        assertTrue(isGlobalV6("2400:cb00::1"))
        assertTrue(isGlobalV6("2a00:1450:4001:80f::200e"))
    }

    @Test
    fun `ula link-local loopback and v4-mapped do not count`() {
        assertFalse(isGlobalV6("fd7a:115c:a1e0::1"))   // Tailscale ULA
        assertFalse(isGlobalV6("fc00::1"))
        assertFalse(isGlobalV6("fe80::1"))
        assertFalse(isGlobalV6("::1"))
        assertFalse(isGlobalV6("::ffff:1.2.3.4"))
        // 2001:db8::/32 是文档保留段，但它在 2000::/3 内 —— 判据只看是否全球单播，不做白名单，
        // 否则真实前缀（2408::、2400::…）会被误杀。
        assertTrue(isGlobalV6("2001:db8::1"))
    }

    @Test
    fun `picks the first global and skips the rest`() {
        val picked = pickGlobalV6(
            listOf("fe80::1", "fd7a:115c:a1e0::c301:e7aa", "2408:8459:450:bd9::1c22", "2408:1:2:3::9"),
        )
        assertEquals("2408:8459:450:bd9::1c22", picked)
    }

    @Test
    fun `only local addresses means no direct leg`() {
        assertNull(pickGlobalV6(listOf("fe80::1", "fd7a:115c:a1e0::1")))
        assertNull(pickGlobalV6(emptyList()))
    }

    @Test
    fun `zone id is stripped before judging`() {
        assertEquals("fe80::1", "fe80::1%en0".substringBefore('%'))
        assertFalse(isGlobalV6("fe80::1%en0".substringBefore('%')))
        assertEquals("2408::1", pickGlobalV6(listOf("2408::1%rmnet1")))
    }

    @Test
    fun `device net reports the flag from the address`() {
        assertTrue(DeviceNet("2408::1", listOf("2408::1"), "10.0.0.2").hasGlobalV6)
        assertFalse(DeviceNet(null, listOf("fe80::1"), "10.0.0.2").hasGlobalV6)
    }
}
