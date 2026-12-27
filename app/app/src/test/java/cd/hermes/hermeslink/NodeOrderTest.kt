package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The node chip order is a product rule the owner can now edit (drag + pin), so the two halves are
 * pinned here: what he arranged is obeyed exactly, and a node nobody arranged never displaces it.
 *
 * The second half matters because the device gates mint probe nodes by the dozen; before this
 * ordering existed, `card-probe-*` sorted in front of `node-1` purely by name.
 */
class NodeOrderTest {

    @Test
    fun `pinned nodes come first, then the arranged order`() {
        val got = orderNodes(
            all = listOf("m4", "node-1", "m1", "node-3"),
            order = listOf("node-3", "node-1", "m4", "m1"),
            pins = setOf("m1"),
            opened = emptySet(),
        )
        assertEquals(listOf("m1", "node-3", "node-1", "m4"), got)
    }

    @Test
    fun `a node nobody arranged lands after the arranged ones`() {
        val got = orderNodes(
            all = listOf("card-probe-1", "m1", "node-1"),
            order = listOf("node-1", "m1"),
            pins = emptySet(),
            opened = setOf("node-1", "m1"),
        )
        assertEquals(listOf("node-1", "m1", "card-probe-1"), got)
    }

    @Test
    fun `unarranged nodes you have opened beat unarranged ones you never opened`() {
        val got = orderNodes(
            all = listOf("shade-ro-1", "m4", "card-probe-2"),
            order = emptyList(),
            pins = emptySet(),
            opened = setOf("m4"),
        )
        assertEquals(listOf("m4", "card-probe-2", "shade-ro-1"), got)
    }

    @Test
    fun `an empty arrangement keeps the list stable and alphabetical`() {
        val got = orderNodes(
            all = listOf("node-3", "m1", "node-1"),
            order = emptyList(),
            pins = emptySet(),
            opened = emptySet(),
        )
        assertEquals(listOf("node-1", "m1", "node-3"), got)
    }
}
