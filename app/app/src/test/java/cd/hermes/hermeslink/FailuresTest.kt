package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Failure classification (report P1-7).
 *
 * These strings used to reach the screen verbatim. The mapping is what stops `locked:300` and
 * `HTTP 401: unauthorized` from being shown to a Chinese-speaking user as-is.
 */
class FailuresTest {

    @Test
    fun authFailuresWin() {
        assertEquals(FailureKind.UNAUTHORIZED, Failures.classify("HTTP 401: unauthorized").kind)
        assertEquals(FailureKind.UNAUTHORIZED, Failures.classify("403 forbidden").kind)
    }

    @Test
    fun transportFailuresAreUnreachable() {
        assertEquals(FailureKind.UNREACHABLE, Failures.classify("Connect timed out").kind)
        assertEquals(FailureKind.UNREACHABLE, Failures.classify("java.net.SocketTimeoutException: timeout").kind)
        assertEquals(FailureKind.UNREACHABLE, Failures.classify("Failed to connect to gateway.example.com").kind)
        assertEquals(FailureKind.UNREACHABLE, Failures.classify("SSL handshake aborted").kind)
    }

    @Test
    fun serverErrorsKeepTheirNumbers() {
        val f = Failures.classify("HTTP 503: service unavailable")
        assertEquals(FailureKind.SERVER_ERROR, f.kind)
    }

    @Test
    fun pinCodesCarryTheirCounts() {
        val locked = Failures.classify("locked:300")
        assertEquals(FailureKind.PIN_LOCKED, locked.kind)
        assertEquals(300, locked.number)

        val wrong = Failures.classify("wrong pin (2 left)")
        assertEquals(FailureKind.PIN_WRONG, wrong.kind)
        assertEquals(2, wrong.number)
    }

    @Test
    fun everythingElseIsUnknown() {
        assertEquals(FailureKind.UNKNOWN, Failures.classify("boom").kind)
        assertEquals(FailureKind.UNKNOWN, Failures.classify(null).kind)
        assertEquals(FailureKind.UNKNOWN, Failures.classify("  ").kind)
    }
}
