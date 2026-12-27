package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/** Pin ordering (report P1-4): pinned rows first, the rest keep the server's order. */
class ConversationOrderTest {

    private fun contact(profile: String, lastSeq: Long = 1, node: String = "n") =
        Contact(node = node, profile = profile, online = true, preview = "", lastSeq = lastSeq)

    @Test
    fun pinnedRowsMoveToTheTop() {
        val list = listOf(contact("a"), contact("b"), contact("c"))
        val ordered = orderConversations(list, setOf("n/c"))
        assertEquals(listOf("c", "a", "b"), ordered.map { it.profile })
    }

    @Test
    fun theRestKeepTheirOrder() {
        val list = listOf(contact("a", 90), contact("b", 80), contact("c", 70))
        val ordered = orderConversations(list, setOf("n/b"))
        assertEquals(listOf("b", "a", "c"), ordered.map { it.profile })
    }

    @Test
    fun noPinsMeansNoChange() {
        val list = listOf(contact("a"), contact("b"))
        assertEquals(list, orderConversations(list, emptySet()))
    }

    /**
     * Two nodes publish `default`; pinning one must not lift the other. The bare-profile key did
     * exactly that, and unpinning the pinned one left it looking pinned (owner, 2026-10-28).
     */
    @Test
    fun aPinIsScopedToItsNode() {
        val list = listOf(contact("default", node = "m1"), contact("default", node = "node-3"))
        val ordered = orderConversations(list, setOf("node-3/default"))
        assertEquals(listOf("node-3", "m1"), ordered.map { it.node })
    }
}
