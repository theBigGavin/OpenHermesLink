package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * #111/#112: a chat's identity is the **(node, profile) pair**, never the profile name alone.
 *
 * Every swarm node publishes a `default`, so any code that keys, filters or prunes by the bare
 * profile name either hides the other nodes' chats or lets one node's chat overwrite another's.
 * These three tests pin the three resolution points the identity_keys_test gate waits on:
 * forward-target filtering, contact resolution, and key construction.
 */
class IdentityKeysTest {

    private fun contact(node: String, profile: String) =
        Contact(node = node, profile = profile, online = true, preview = "", lastSeq = 1)

    /** ① Forward target filtering: the source pair is dropped, another node's same name is kept. */
    @Test
    fun `forward targets keep another node's same-named profile`() {
        val contacts = listOf(
            contact("m4", "default"),
            contact("node-1", "default"),
            contact("m4", "syslog"),
        )
        val targets = forwardTargets(contacts, "m4", "default")
        assertTrue(
            "node-1/default is a different chat and must stay a target",
            targets.any { it.node == "node-1" && it.profile == "default" },
        )
        assertFalse(
            "the source chat m4/default must be excluded",
            targets.any { it.node == "m4" && it.profile == "default" },
        )
        assertEquals("only the source pair is dropped", 2, targets.size)
    }

    /** ② Contact resolution: same profile on two nodes = two conversations, not one overwritten row. */
    @Test
    fun `contact resolution keys by pair so same profiles do not overwrite`() {
        val m4 = contact("m4", "default")
        val vps = contact("node-1", "default")
        val local = listOf(m4, vps)
        assertTrue(
            "both nodes' default is on the server: neither row is pruned",
            staleConversations(local, listOf(m4, vps)).isEmpty(),
        )
        // The server drops one node's chat. A profile-name key would still see `default` present
        // and keep BOTH rows forever; the pair key prunes exactly the vanished one.
        val pruned = staleConversations(local, listOf(m4))
        assertEquals("exactly the vanished pair is pruned", 1, pruned.size)
        assertEquals("node-1", pruned.single().node)
    }

    /** ③ Key construction: both parts travel in the key, so same profile on other nodes differ. */
    @Test
    fun `the chat key carries both node and profile`() {
        val key = chatKey("m4", "default")
        assertEquals("m4/default", key)
        assertTrue("the node is part of the key", key.contains("m4"))
        assertTrue("the profile is part of the key", key.contains("default"))
        assertNotEquals(
            "same profile on another node must not alias the key",
            chatKey("m4", "default"),
            chatKey("node-1", "default"),
        )
    }
}
