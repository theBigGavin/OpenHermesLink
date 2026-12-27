package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * N10: the connection slot must tell "the gateway is restarting" from "you are offline" —
 * the first is expected and brief, the second is a problem. The notice is a timestamp that can
 * go stale; a gateway that never returns degrades to the ordinary offline label.
 */
class RestartNoticeTest {

    private val now = 1_800_000_000_000L

    @Test
    fun `linked hides everything, even a fresh notice`() {
        assertEquals(
            ConnectionSlot.HIDDEN,
            RestartNotice.slot(LinkState.LINKED, noticeAtMs = now - 1_000, nowMs = now),
        )
    }

    @Test
    fun `unconfigured never shows a connection state`() {
        assertEquals(
            ConnectionSlot.HIDDEN,
            RestartNotice.slot(LinkState.UNCONFIGURED, noticeAtMs = now - 1_000, nowMs = now),
        )
    }

    @Test
    fun `fresh notice plus dropped socket reads as restarting, not offline`() {
        assertEquals(
            ConnectionSlot.RESTARTING,
            RestartNotice.slot(LinkState.OFFLINE, noticeAtMs = now - 5_000, nowMs = now),
        )
    }

    @Test
    fun `fresh notice also covers the reconnecting seconds`() {
        assertEquals(
            ConnectionSlot.RESTARTING,
            RestartNotice.slot(LinkState.CONNECTING, noticeAtMs = now - 5_000, nowMs = now),
        )
    }

    @Test
    fun `stale notice degrades to the ordinary offline label`() {
        assertEquals(
            ConnectionSlot.OFFLINE,
            RestartNotice.slot(
                LinkState.OFFLINE,
                noticeAtMs = now - RestartNotice.TTL_MS - 1,
                nowMs = now,
            ),
        )
    }

    @Test
    fun `no notice is plain offline or connecting`() {
        assertEquals(ConnectionSlot.OFFLINE, RestartNotice.slot(LinkState.OFFLINE, 0, now))
        assertEquals(ConnectionSlot.CONNECTING, RestartNotice.slot(LinkState.CONNECTING, 0, now))
    }

    @Test
    fun `a notice in the future is clock skew, not a restart`() {
        assertEquals(
            ConnectionSlot.OFFLINE,
            RestartNotice.slot(LinkState.OFFLINE, noticeAtMs = now + 60_000, nowMs = now),
        )
    }

    @Test
    fun `notice at exactly the ttl boundary still reads as restarting`() {
        assertEquals(
            ConnectionSlot.RESTARTING,
            RestartNotice.slot(
                LinkState.OFFLINE,
                noticeAtMs = now - RestartNotice.TTL_MS,
                nowMs = now,
            ),
        )
    }
}
