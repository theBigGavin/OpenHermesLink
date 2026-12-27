package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The `subscribe` short-circuit rules, as pure logic (T-8).
 *
 * A new (node, profile) pair must invalidate the "already pushed" check — the bug that kept a
 * freshly-seeded chat deaf was exactly that a stale snapshot (pushed before `applyContactsDiff`)
 * made `pairs == pushed` and skipped the frame. These tests pin the ordering/short-circuit contract
 * without a socket or adb.
 */
class SubscriptionPushTest {

    @Test
    fun emptySetIsNeverPushedEvenForced() {
        assertFalse(shouldPushSubscriptions(emptySet(), emptySet(), force = false))
        assertFalse(shouldPushSubscriptions(emptySet(), setOf("a" to "b"), force = true))
    }

    @Test
    fun forcePushesEvenWhenUnchanged() {
        val p = setOf("a" to "b")
        assertTrue(shouldPushSubscriptions(p, p, force = true))
    }

    @Test
    fun aNewPairInvalidatesTheShortCircuit() {
        val pushed = setOf("a" to "b")
        val withNew = setOf("a" to "b", "c" to "d")
        assertTrue(shouldPushSubscriptions(withNew, pushed, force = false))
    }

    @Test
    fun unchangedSetIsSkippedWhenNotForced() {
        val p = setOf("a" to "b", "c" to "d")
        assertFalse(shouldPushSubscriptions(p, p, force = false))
    }

    @Test
    fun aRemovedPairAlsoInvalidatesTheShortCircuit() {
        val pushed = setOf("a" to "b", "c" to "d")
        val pruned = setOf("a" to "b")
        assertTrue(shouldPushSubscriptions(pruned, pushed, force = false))
    }
}
