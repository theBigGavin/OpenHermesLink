package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Chat-list ordering (report P0-3).
 *
 * A new message must bubble its chat to the top immediately — Telegram/WeChat muscle memory.
 * The index rule is "how many other rows are newer", which is exactly where the row goes once
 * it is taken out of the list.
 */
class ContactOrderTest {

    @Test
    fun newestMessageGoesToTheTop() {
        assertEquals(0, contactInsertIndex(100, listOf(9, 5, 3)))
    }

    @Test
    fun middleAndBottomStayPut() {
        assertEquals(1, contactInsertIndex(6, listOf(9, 5, 3)))
        assertEquals(3, contactInsertIndex(1, listOf(9, 5, 3)))
    }

    @Test
    fun tiesKeepTheirPlaceAboveEqualSeqs() {
        // Same seq (a replay of the row we already show) must not reshuffle the list.
        assertEquals(0, contactInsertIndex(5, listOf(5, 5)))
    }

    @Test
    fun emptyListIsAlwaysZero() {
        assertEquals(0, contactInsertIndex(1, emptyList()))
    }
}
