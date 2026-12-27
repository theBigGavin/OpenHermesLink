package cd.hermes.hermeslink

import org.json.JSONObject
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Terminal-state rules for interactive cards (report P0-8).
 *
 * The bug these lock down: a resolved card came back after a hot re-entry because a stale cached
 * row (no resolution) was allowed to replace a resolved one.
 */
class CardStateTest {

    private fun meta(vararg pairs: Pair<String, String>): JSONObject =
        JSONObject().apply { pairs.forEach { (k, v) -> put(k, v) } }

    @Test
    fun resolvedMarkerReadsBothPlatformFields() {
        assertTrue(CardState.isResolved(meta("resolved_choice" to "once")))
        assertTrue(CardState.isResolved(meta("resolved_value" to "q_lqai_cn|deepseek-pro")))
        assertFalse(CardState.isResolved(meta("command" to "ls")))
        assertFalse(CardState.isResolved(null))
    }

    @Test
    fun staleCopyMayNotUnResolveACard() {
        val resolved = meta("resolved_choice" to "once")
        val stale = meta("command" to "ls")
        assertTrue(CardState.isResolvedDowngrade(resolved, stale))
    }

    @Test
    fun newerResolutionIsNotADowngrade() {
        val unresolved = meta("command" to "ls")
        val resolved = meta("resolved_choice" to "deny")
        assertFalse(CardState.isResolvedDowngrade(unresolved, resolved))
        assertFalse(CardState.isResolvedDowngrade(resolved, resolved))
    }

    @Test
    fun lostRaceIsRecognisedAsHandledElsewhere() {
        assertTrue(CardState.isAlreadyResolvedError("already resolved"))
        assertTrue(CardState.isAlreadyResolvedError("HTTP 409: Already Resolved"))
        assertFalse(CardState.isAlreadyResolvedError("node offline"))
        assertFalse(CardState.isAlreadyResolvedError(null))
    }
}
