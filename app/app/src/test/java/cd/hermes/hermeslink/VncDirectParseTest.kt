package cd.hermes.hermeslink

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * `/api/v1/vnc/url` 的解析：直连候选只保留"能连也能探"的条目。
 *
 * 为什么值得单测：这几个字段决定画面走不走 IPv6 直连。少解析一个字段的表现不是报错，
 * 而是**悄悄退回网关链路**——用户只觉得"还是那么慢"，没人会想到是解析丢了字段。
 */
class VncDirectParseTest {

    @Test
    fun `keeps a fully described entry`() {
        val body = JSONObject(
            """
            {"url":"https://gw/vnc/?t=t1&exp=1","direct":[
              {"device":"m1","ws":"wss://[2408::1]:8889/websockify",
               "health":"https://[2408::1]:8889/","pin":"pinA","age_s":7}
            ]}
            """.trimIndent(),
        )
        val alloc = parseVncAllocation(body)
        assertEquals("https://gw/vnc/?t=t1&exp=1", alloc.url)
        assertEquals(1, alloc.direct.size)
        val d = alloc.direct.first()
        assertEquals("m1", d.device)
        assertEquals("wss://[2408::1]:8889/websockify", d.ws)
        assertEquals("https://[2408::1]:8889/", d.health)
        assertEquals("pinA", d.pin)
        assertEquals(7, d.ageS)
    }

    @Test
    fun `drops entries missing ws or health`() {
        val body = JSONObject(
            """
            {"url":"https://gw/vnc/?t=t1","direct":[
              {"device":"a","health":"https://[2408::1]:8889/"},
              {"device":"b","ws":"wss://[2408::2]:8889/websockify"},
              {"device":"c","ws":"wss://[2408::3]:8889/websockify","health":"https://[2408::3]:8889/"}
            ]}
            """.trimIndent(),
        )
        val alloc = parseVncAllocation(body)
        assertEquals(listOf("c"), alloc.direct.map { it.device })
    }

    @Test
    fun `no direct key is the normal state`() {
        val alloc = parseVncAllocation(JSONObject("""{"url":"https://gw/vnc/?t=t1","direct":[]}"""))
        assertTrue(alloc.direct.isEmpty())
        assertEquals("https://gw/vnc/?t=t1", alloc.url)
    }

    @Test
    fun `old gateway without the key still yields the ticket`() {
        val alloc = parseVncAllocation(JSONObject("""{"url":"https://gw/vnc/?t=old","expires_in":300}"""))
        assertEquals("https://gw/vnc/?t=old", alloc.url)
        assertTrue(alloc.direct.isEmpty())
    }
}
