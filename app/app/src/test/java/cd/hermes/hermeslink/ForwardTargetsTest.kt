package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #111: the source chat is a (node, profile) pair, not a profile name.
 *
 * Every swarm node publishes a `default`, so excluding by profile alone removed every node's
 * `default` from the forward sheet and left only profiles like `syslog`.
 */
class ForwardTargetsTest {

    private fun contact(node: String, profile: String) =
        Contact(node = node, profile = profile, online = true, preview = "", lastSeq = 1)

    private val contacts = listOf(
        contact("m4", "default"),
        contact("node-1", "default"),
        contact("m4", "syslog"),
    )

    @Test
    fun `another node's default is a valid forward target`() {
        val targets = forwardTargets(contacts, "m4", "default")
        assertTrue(
            "node-1/default must survive: excluding by profile name alone hid it",
            targets.any { it.node == "node-1" && it.profile == "default" },
        )
    }

    @Test
    fun `the source chat is never a target`() {
        val targets = forwardTargets(contacts, "m4", "default")
        assertFalse(
            "m4/default is the chat the forward came from",
            targets.any { it.node == "m4" && it.profile == "default" },
        )
    }

    @Test
    fun `syslog is still a target`() {
        val targets = forwardTargets(contacts, "m4", "default")
        assertTrue(targets.any { it.node == "m4" && it.profile == "syslog" })
    }

    @Test
    fun `an empty profile or a single contact does not crash`() {
        val single = listOf(contact("m4", ""))
        assertTrue(forwardTargets(single, "m4", "").isEmpty())
        assertEquals(1, forwardTargets(single, "other", "default").size)
    }
}
