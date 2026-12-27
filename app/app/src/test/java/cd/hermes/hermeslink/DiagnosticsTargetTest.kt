package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * 诊断的收件人规则。
 *
 * 这些断言对应三次真实事故：诊断落进不相干的聊天（"诊断日志是乱发的"）、多节点同名时按
 * profile 串台、以及"猜不到收件人也要硬发一条"。规则改成纯函数就是为了让它们可以被钉住。
 */
class DiagnosticsTargetTest {

    private fun c(node: String, profile: String, online: Boolean = true) =
        Contact(node = node, profile = profile, online = online, preview = "", lastSeq = 0)

    @Test
    fun `maintenance agent wins over the chat on screen`() {
        val contacts = listOf(c("node-1", "default"), c("m1", "default"))
        val target = diagnosticsTarget(
            contacts = contacts,
            maintenanceNode = "node-1",
            openNode = "m1", openProfile = "default",
            lastChatNode = "m1", lastChatProfile = "default",
        )
        assertEquals("node-1" to "default", target)
    }

    @Test
    fun `maintenance agent offline still wins - diagnostics must not go elsewhere`() {
        val contacts = listOf(c("node-1", "default", online = false), c("m1", "default"))
        val target = diagnosticsTarget(
            contacts = contacts,
            maintenanceNode = "node-1",
            openNode = "m1", openProfile = "default",
            lastChatNode = "m1", lastChatProfile = "default",
        )
        assertEquals("node-1" to "default", target)
    }

    @Test
    fun `without a declared agent the last opened pair is used - node and profile together`() {
        val contacts = listOf(c("m1", "default"), c("m4", "default"))
        val target = diagnosticsTarget(
            contacts = contacts,
            maintenanceNode = "",
            openNode = null, openProfile = null,
            lastChatNode = "m4", lastChatProfile = "default",
        )
        assertEquals("m4" to "default", target)
    }

    @Test
    fun `an unknown pair is never replaced by another node with the same profile`() {
        val contacts = listOf(c("m1", "default"), c("m4", "default"))
        val target = diagnosticsTarget(
            contacts = contacts,
            maintenanceNode = "",
            openNode = null, openProfile = null,
            lastChatNode = "gone-node", lastChatProfile = "default",
        )
        assertNull(target)
    }

    @Test
    fun `nothing declared and nothing opened means nothing is sent`() {
        assertNull(
            diagnosticsTarget(
                contacts = listOf(c("m1", "default")),
                maintenanceNode = "",
                openNode = null, openProfile = null,
                lastChatNode = null, lastChatProfile = null,
            )
        )
    }
}
