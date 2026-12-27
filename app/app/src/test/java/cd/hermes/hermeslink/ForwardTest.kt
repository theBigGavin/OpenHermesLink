package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * §13-① B: what a forward puts on the wire.
 *
 * The original text has to arrive untouched — a "forwarded" message that silently reformatted the
 * content would be indistinguishable from a paraphrase — and the marker has to be its own line, so
 * a reader can see where the words came from before reading them.
 */
class ForwardTest {

    private val marker = "Forwarded from %1\$s"

    @Test
    fun `the original text is sent verbatim under one marker line`() {
        val original = "line one\nline two, with *markdown* and `code`"
        val out = forwardedText(original, "alice", marker)
        assertEquals("Forwarded from alice\n$original", out)
        assertTrue("the body must survive whole", out.endsWith(original))
    }

    @Test
    fun `an empty original sends the marker alone`() {
        // A blank message with a trailing newline would be dropped by the gateway as empty.
        assertEquals("Forwarded from alice", forwardedText("", "alice", marker))
        assertEquals("Forwarded from alice", forwardedText("   \n\n", "alice", marker))
    }

    @Test
    fun `trailing whitespace is trimmed but leading indentation is kept`() {
        val original = "  keep this indent\nand this\n\n"
        assertEquals("Forwarded from alice\n  keep this indent\nand this", forwardedText(original, "alice", marker))
    }

    @Test
    fun `a long multi-paragraph answer stays one message`() {
        val original = (1..40).joinToString("\n") { "paragraph $it" }
        val out = forwardedText(original, "alice", marker)
        assertEquals(41, out.split("\n").size)
        assertEquals("Forwarded from alice", out.lines().first())
    }

    @Test
    fun `forwarding never targets the chat it came from`() {
        val contacts = listOf(
            Contact(node = "n1", profile = "alice", online = true, preview = "", lastSeq = 1),
            Contact(node = "n1", profile = "bob", online = false, preview = "", lastSeq = 2),
            Contact(node = "n2", profile = "carol", online = true, preview = "", lastSeq = 3),
        )
        val targets = forwardTargets(contacts, "n1", "alice")
        assertEquals(listOf("bob", "carol"), targets.map { it.profile })
    }

    @Test
    fun `a single-contact list leaves nowhere to forward to`() {
        val contacts = listOf(
            Contact(node = "n1", profile = "alice", online = true, preview = "", lastSeq = 1),
        )
        assertTrue(forwardTargets(contacts, "n1", "alice").isEmpty())
    }
}
