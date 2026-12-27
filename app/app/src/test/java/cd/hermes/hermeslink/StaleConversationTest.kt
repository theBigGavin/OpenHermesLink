package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Chat-list reconciliation must key on the (node, profile) PAIR.
 *
 * Owner-reported bug: two chats both titled `syslog`. A probe node had registered itself under the
 * real profile name, so the list held `node-1/syslog` (real) and `card-probe-1792874598/syslog`
 * (fixture). The prune compared profile names, found `syslog` in the server answer, and kept both —
 * the impostor came back on every refresh and cold start.
 */
class StaleConversationTest {

    private fun row(node: String, profile: String) = Contact(
        node = node,
        profile = profile,
        online = true,
        preview = "x",
        lastSeq = 1,
    )

    @Test
    fun impostorOnAnotherNodeIsStaleEvenWhenTheNameStillExists() {
        val real = row("node-1", "syslog")
        val impostor = row("card-probe-1792874598", "syslog")
        val stale = staleConversations(listOf(real, impostor), listOf(real))
        assertEquals(1, stale.size)
        assertEquals("card-probe-1792874598", stale.single().node)
    }

    @Test
    fun aSurvivingChatIsNeverPruned() {
        val real = row("node-1", "syslog")
        assertTrue(staleConversations(listOf(real), listOf(real)).isEmpty())
    }

    @Test
    fun sameNameOnASecondRealNodeIsASeparateConversation() {
        val a = row("node-1", "default")
        val b = row("devbox", "default")
        val stale = staleConversations(listOf(a, b), listOf(a))
        assertEquals(listOf("devbox"), stale.map { it.node })
    }

    @Test
    fun everythingIsStaleWhenTheServerListsNothing() {
        val local = listOf(row("a", "default"), row("b", "syslog"))
        assertEquals(2, staleConversations(local, emptyList()).size)
        assertTrue(staleConversations(emptyList(), emptyList()).isEmpty())
    }
}
