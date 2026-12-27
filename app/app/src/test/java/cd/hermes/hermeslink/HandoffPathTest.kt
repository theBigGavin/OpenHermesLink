package cd.hermes.hermeslink

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The `HANDOFF_READY` path guard: a stale document path must not rotate the session. */
class HandoffPathTest {

    @Test
    fun exactPathIsAccepted() {
        assertFalse(handoffPathMismatch("/home/user/hermes_space/x-HANDOFF-1.md", "/home/user/hermes_space/x-HANDOFF-1.md"))
    }

    @Test
    fun blankPathIsAccepted() {
        // The agent sometimes prints the marker alone; we know what we asked for.
        assertFalse(handoffPathMismatch("/a/x.md", ""))
    }

    @Test
    fun olderDocumentPathIsRejected() {
        assertTrue(handoffPathMismatch("/a/x-HANDOFF-1943.md", "/a/x-HANDOFF-1935.md"))
    }

    @Test
    fun nothingExpectedMeansNoGuard() {
        assertFalse(handoffPathMismatch(null, "/a/whatever.md"))
    }

    // ---- Bounds. Every one of these exists because 0.1.60 shipped the correction unbounded:
    // one stale path + a model repeating it = 104 messages in three minutes. ----

    @Test
    fun correctionsAreCappedAtTwo() {
        assertTrue(handoffCorrectionAllowed(1))
        assertTrue(handoffCorrectionAllowed(2))
        assertFalse(handoffCorrectionAllowed(3))
        assertFalse(handoffCorrectionAllowed(50))
    }

    @Test
    fun automatedSendsHaveABudget() {
        assertTrue(handoffSendAllowed(0))
        assertTrue(handoffSendAllowed(HANDOFF_MAX_AUTOMATED_SENDS - 1))
        assertFalse(handoffSendAllowed(HANDOFF_MAX_AUTOMATED_SENDS))
        assertFalse(handoffSendAllowed(104))
    }

    @Test
    fun rowKeyIsStablePerMessage() {
        assertTrue(handoffRowKey("abc-123", 42) == "abc-123")
        assertTrue(handoffRowKey("", 42) == "seq:42")
        assertTrue(handoffRowKey(null, 42) == "seq:42")
    }
}
