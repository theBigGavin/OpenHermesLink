package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The catch-up poll must do nothing when it is already up to date.
 *
 * The old branch re-fetched and re-merged the newest 200 rows on every empty poll — visible in the
 * owner's diagnostics as `catchup from=5090 got=200 newest=5090` repeating every 10s. The heal it
 * exists for (a cursor ahead of the server) is still covered.
 */
class CatchUpFallbackTest {

    @Test
    fun upToDateIsANoOp() {
        // Server newest == our cursor: nothing newer exists, and re-merging the same page is the
        // storm this test exists to prevent.
        assertEquals(CatchUpFallback.NONE, catchUpFallback(cursor = 5090, serverNewest = 5090))
    }

    @Test
    fun serverAheadMergesOnlyTheNewRows() {
        assertEquals(CatchUpFallback.MERGE_NEWER, catchUpFallback(cursor = 5090, serverNewest = 5102))
    }

    @Test
    fun cursorAheadOfTheServerRewinds() {
        assertEquals(CatchUpFallback.REWIND, catchUpFallback(cursor = 9_999_999, serverNewest = 5090))
    }

    @Test
    fun noCursorMeansNoFallback() {
        assertEquals(CatchUpFallback.NONE, catchUpFallback(cursor = 0, serverNewest = 5090))
        assertEquals(CatchUpFallback.NONE, catchUpFallback(cursor = 0, serverNewest = 0))
    }
}
