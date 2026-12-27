package cd.hermes.hermeslink

import java.io.File
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A-5 #216：点开远程桌面报"网关未签发门票"，但真因是客户端没拿到分配 ——
 * api 未就绪时 `api?.vncAllocation(target)` 整体是 null 而不是异常，`onFailure` 不触发，
 * 于是分配为空却一条痕迹都不留。这里钉两件事：空分配必须留痕、文案必须说真因。
 */
class VncAllocationTraceTest {

    @Test
    fun `an empty allocation with no api client still leaves a readable trace`() {
        val saved = Link.api
        try {
            Link.api = null
            val alloc = runBlocking { Link.vncAllocation("m1") }
            assertNull(alloc)
            val note = Diagnostics.opsSnapshot()["vnc.alloc"]
            assertNotNull("api 未就绪时分配为空也必须留痕（#216：静默的 null 无从查起）", note)
            assertTrue("痕迹要指向真因，实际: $note", note!!.contains("api not ready"))
        } finally {
            Link.api = saved
        }
    }

    @Test
    fun `the tile names the real cause instead of blaming an unsigned ticket`() {
        val screen = File("src/main/java/cd/hermes/hermeslink/MiniApps.kt").readText()
        assertFalse("误导文案还在：网关根本没被问到，不能怪它没签票", screen.contains("网关未签发门票"))
        assertTrue("文案要指向真因（没拿到分配）并给出诊断线索", screen.contains("未拿到网关分配"))
    }
}
