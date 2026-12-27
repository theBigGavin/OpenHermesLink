package cd.hermes.hermeslink

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * One picker, one merge rule, shared by the phone and the Mac.
 *
 * Both clients used to decide with "first candidate that answers", which quietly locks a device onto
 * whatever happens to be first — including a Tailscale relay that answers in 533 ms while the same
 * gateway answers in 23 ms (measured 2026-10-26). The phone additionally knew exactly one address,
 * frozen at pairing.
 */
class EndpointPolicyTest {

    @Test
    fun `the preferred route wins while it is close to the best`() {
        val probes = listOf(
            "https://203.0.113.10:50191" to 80L,
            "https://127.0.0.1:50191" to 70L,
            "https://10.0.0.1:50191" to 68L,
        )
        assertEquals("https://203.0.113.10:50191", EndpointPolicy.pickPreferred(probes))
    }

    @Test
    fun `a clearly faster route beats the preferred one`() {
        assertEquals(
            "https://127.0.0.1:50191",
            EndpointPolicy.pickPreferred(
                listOf("https://203.0.113.10:50191" to 533L, "https://127.0.0.1:50191" to 9L),
            ),
        )
    }

    @Test
    fun `an unreachable preferred route falls back to the fastest that answered`() {
        assertEquals(
            "https://10.0.0.1:50191",
            EndpointPolicy.pickPreferred(
                listOf("https://203.0.113.10:50191" to null, "https://10.0.0.1:50191" to 40L),
            ),
        )
        assertNull(EndpointPolicy.pickPreferred(listOf("https://203.0.113.10:50191" to null)))
    }

    @Test
    fun `a refreshed list is adopted once, and never replaced by an empty answer`() {
        val stored = listOf("https://127.0.0.1:50191")
        val fresh = listOf("https://203.0.113.10:50191/", "https://127.0.0.1:50191")
        assertEquals(listOf("https://203.0.113.10:50191", "https://127.0.0.1:50191"), EndpointPolicy.mergeDirectList(stored, fresh))
        // Same list, trailing slash and all: no write.
        assertNull(EndpointPolicy.mergeDirectList(stored, listOf("https://127.0.0.1:50191/")))
        // "The server said nothing" must not empty a working client.
        assertNull(EndpointPolicy.mergeDirectList(stored, emptyList()))
        assertNull(EndpointPolicy.mergeDirectList(stored, listOf("  ")))
        // …but a successful /endpoints that answers "no direct port" is an instruction, not silence:
        // the old table must go (measured 2026-11-04: a gateway change left production's addresses
        // in place because the refresh put them straight back).
        assertEquals(emptyList<String>(), EndpointPolicy.mergeDirectList(stored, emptyList(), authoritative = true))
        // Nothing to clear, nothing to write.
        assertNull(EndpointPolicy.mergeDirectList(emptyList(), emptyList(), authoritative = true))
    }

    private val tunnel = "https://staging.example.com"
    private val direct = "https://staging.example.com:50191"

    @Test
    fun `a) a cached tunnel is replaced when the direct address answers`() {
        // Probes are in preference order: manual direct, advertised direct, tunnel.
        assertEquals(
            direct,
            EndpointPolicy.chooseNext(
                cached = tunnel,
                probes = listOf(direct to 24L, tunnel to 90L),
            ),
        )
    }

    @Test
    fun `b) an unreachable direct address never displaces the working tunnel`() {
        assertEquals(
            tunnel,
            EndpointPolicy.chooseNext(
                cached = tunnel,
                probes = listOf(direct to null, tunnel to 90L),
            ),
        )
    }

    @Test
    fun `c) two handshake timeouts repick, one does not`() {
        assertEquals(false, EndpointPolicy.shouldRepick(consecutiveHandshakeTimeouts = 1, linkEndsInWindow = 0))
        assertEquals(true, EndpointPolicy.shouldRepick(consecutiveHandshakeTimeouts = 2, linkEndsInWindow = 0))
    }

    @Test
    fun `c2) three link ends inside the window repick, stale ones do not count`() {
        val now = 1_000_000L
        val fresh = listOf(now - 1_000L, now - 30_000L, now - 59_000L)
        assertEquals(3, EndpointPolicy.linkEndsInWindow(fresh, now))
        assertEquals(true, EndpointPolicy.shouldRepick(0, EndpointPolicy.linkEndsInWindow(fresh, now)))

        val stale = listOf(now - 61_000L, now - 120_000L)
        assertEquals(0, EndpointPolicy.linkEndsInWindow(stale, now))
        assertEquals(false, EndpointPolicy.shouldRepick(0, EndpointPolicy.linkEndsInWindow(stale, now)))
    }

    @Test
    fun `d) direct wins inside the margin, loses when clearly slower`() {
        assertEquals(
            direct,
            EndpointPolicy.chooseNext(
                cached = tunnel,
                probes = listOf(direct to 80L, tunnel to 40L),
            ),
        )
        assertEquals(
            tunnel,
            EndpointPolicy.chooseNext(
                cached = tunnel,
                probes = listOf(direct to 540L, tunnel to 40L),
            ),
        )
    }

    private val selfSigned = "o1K47ShacMsKnoH04MuhDXzsh/lX4awYdpHP1jo44+Y="
    private val letsEncrypt = "9IezH/4xLO/ozsW3NyKl94nK8Xh0pvynxbimQTENbg4="

    @Test
    fun `pins a) a response carrying only cert_pin yields exactly that pin`() {
        assertEquals(
            listOf(selfSigned),
            EndpointPolicy.normalizePins(emptyList(), single = selfSigned),
        )
        // A blank single value is not a pin.
        assertEquals(emptyList<String>(), EndpointPolicy.normalizePins(emptyList(), single = "   "))
        assertEquals(emptyList<String>(), EndpointPolicy.normalizePins(emptyList(), single = null))
    }

    @Test
    fun `pins b) a cert_pins array wins over the single value, order kept, duplicates dropped`() {
        // The staging shape measured 2026-11-10: array lists both leaves, single names only one.
        assertEquals(
            listOf(selfSigned, letsEncrypt),
            EndpointPolicy.normalizePins(listOf(selfSigned, letsEncrypt), single = selfSigned),
        )
        assertEquals(
            listOf(letsEncrypt, selfSigned),
            EndpointPolicy.normalizePins(listOf(letsEncrypt, selfSigned, letsEncrypt), single = selfSigned),
        )
    }

    @Test
    fun `pins c) blank and duplicate entries are filtered and the right pin still matches`() {
        val pins = EndpointPolicy.normalizePins(
            listOf(letsEncrypt, "", "  ", letsEncrypt, selfSigned, "\t"),
            single = null,
        )
        assertEquals(listOf(letsEncrypt, selfSigned), pins)
        assertEquals(true, pins.contains(letsEncrypt))
        assertEquals(true, pins.contains(selfSigned))
    }

    @Test
    fun `pins d) a legacy single directPin survives the migration into the stored list`() {
        // An install that only ever wrote the old single value.
        assertEquals(listOf(selfSigned), EndpointPolicy.mergeStoredPins(emptyList(), legacySingle = selfSigned))
        // A refreshed broadcast lands next to it, not on top of it.
        assertEquals(
            listOf(selfSigned, letsEncrypt),
            EndpointPolicy.mergeStoredPins(listOf(letsEncrypt), legacySingle = selfSigned),
        )
        // Already present: no duplicate.
        assertEquals(listOf(selfSigned), EndpointPolicy.mergeStoredPins(listOf(selfSigned), legacySingle = selfSigned))
        assertEquals(listOf(letsEncrypt), EndpointPolicy.mergeStoredPins(listOf(letsEncrypt), legacySingle = "  "))
    }

    @Test
    fun `e) a cached tunnel is probed while a direct address is advertised`() {
        assertEquals(
            true,
            EndpointPolicy.shouldProbeForNextStart(
                cached = tunnel,
                advertised = listOf(direct, tunnel),
                tunnel = tunnel,
                directServers = listOf(direct),
            ),
        )
        // No direct advertised: the still-listed tunnel costs no probe.
        assertEquals(
            false,
            EndpointPolicy.shouldProbeForNextStart(
                cached = tunnel,
                advertised = listOf(tunnel),
                tunnel = tunnel,
                directServers = emptyList(),
            ),
        )
    }
}
