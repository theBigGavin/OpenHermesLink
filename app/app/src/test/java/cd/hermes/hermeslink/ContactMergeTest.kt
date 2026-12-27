package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * REST snapshot vs live socket frames (report F5).
 *
 * The snapshot is taken when the request starts; a message that arrives while it is in flight is
 * newer than the answer. Merging must not let the older copy win.
 */
class ContactMergeTest {

    private fun row(
        lastSeq: Long,
        preview: String,
        at: String? = null,
        online: Boolean = true,
        readSeq: Long = 0,
    ) = Contact(
        node = "n1",
        profile = "ada",
        online = online,
        preview = preview,
        lastSeq = lastSeq,
        lastMessageAt = at,
        lastDirection = "node",
        readSeq = readSeq,
    )

    @Test
    fun newerSocketRowBeatsTheSnapshot() {
        val local = row(105, "newest", at = "2026-10-22T10:00:00Z")
        val stale = row(100, "older", at = "2026-10-22T09:59:00Z")
        val merged = mergeContactRow(local, stale)
        assertEquals(105, merged.lastSeq)
        assertEquals("newest", merged.preview)
        assertEquals("2026-10-22T10:00:00Z", merged.lastMessageAt)
    }

    @Test
    fun snapshotWinsWhenItIsActuallyNewer() {
        val local = row(100, "older")
        val fresh = row(110, "newer")
        val merged = mergeContactRow(local, fresh)
        assertEquals(110, merged.lastSeq)
        assertEquals("newer", merged.preview)
    }

    @Test
    fun presenceAndReadCursorAreMaxWins() {
        val local = row(100, "x", online = false, readSeq = 90)
        val snapshot = row(100, "x", online = true, readSeq = 80)
        val merged = mergeContactRow(local, snapshot)
        // #258: online is latest-wins — here the snapshot is the newer reading (true). A snapshot
        // taken BEFORE a presence landed is guarded at the call site (incomingOnlineIsNewer).
        assertTrue("the newer snapshot says online", merged.online)
        assertEquals("a read on another device is never rolled back", 90, merged.readSeq)
    }

    @Test
    fun `the pending count always comes from the server`() {
        // The local row is a cache seed and knows nothing about cards; the snapshot recomputes the count.
        val local = Contact(node = "n", profile = "p", online = false, preview = "x", lastSeq = 9, pending = 0)
        val older = Contact(node = "n", profile = "p", online = true, preview = "x", lastSeq = 5, pending = 3)
        val newer = Contact(node = "n", profile = "p", online = true, preview = "y", lastSeq = 12, pending = 4)
        assertEquals("a stale snapshot still owns the count", 3, mergeContactRow(local, older).pending)
        assertEquals(4, mergeContactRow(local, newer).pending)
        assertEquals("a card resolved elsewhere must clear the badge", 0,
            mergeContactRow(newer, older.copy(lastSeq = 1, pending = 0)).pending)
    }
}
