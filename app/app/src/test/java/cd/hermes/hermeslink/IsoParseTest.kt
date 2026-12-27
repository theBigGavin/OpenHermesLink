package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.OffsetDateTime

/**
 * Timestamp parsing for both wire shapes (owner-reported "bubble flashes and disappears").
 *
 * The WS frames carry ISO with a 'T'; the REST history carries Postgres' own rendering with a
 * space. Only the first used to parse, so every row loaded from history got a null timestamp and
 * sorted to 0 — i.e. to the top of the chat.
 */
class IsoParseTest {

    @Test
    fun parsesPostgresSpaceSeparatedTimestamps() {
        val ms = GatewayApi.isoToMillis("2026-10-22 08:35:10.334122+00:00")
        assertEquals(
            OffsetDateTime.parse("2026-10-22T08:35:10.334122+00:00").toInstant().toEpochMilli(),
            ms,
        )
    }

    @Test
    fun parsesIsoWithTSeparator() {
        val ms = GatewayApi.isoToMillis("2026-10-22T08:35:10.334122+00:00")
        assertEquals(
            OffsetDateTime.parse("2026-10-22T08:35:10.334122+00:00").toInstant().toEpochMilli(),
            ms,
        )
    }

    @Test
    fun parsesUtcZulu() {
        assertEquals(1792658110334L, GatewayApi.isoToMillis("2026-10-22T08:35:10.334Z"))
    }

    @Test
    fun blanksAreNull() {
        assertNull(GatewayApi.isoToMillis(null))
        assertNull(GatewayApi.isoToMillis(""))
        assertNull(GatewayApi.isoToMillis("not a timestamp"))
    }
}
