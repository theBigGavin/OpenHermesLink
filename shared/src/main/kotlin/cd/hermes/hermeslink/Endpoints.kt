package cd.hermes.hermeslink

/**
 * Which address to talk to, and how a refreshed endpoint table is folded in.
 *
 * Both clients had their own copy of "first candidate that answers", which is wrong in a way that is
 * invisible until measured: a Tailscale relay answers `/healthz` too, just 20× slower (533 ms vs
 * 23 ms on the same gateway, measured 2026-10-26), so an ordered list locks a device onto the worst
 * path while every log line looks normal. Latency decides; the owner's preferred address only wins
 * while it is not clearly worse.
 */
object EndpointPolicy {

    /**
     * How much slower the preferred route may be before another one takes over.
     *
     * The preference is worth honouring — it is the address the owner can reason about — but not at
     * any price: "preferred" must never mean "24× slower".
     */
    const val PREFERRED_MARGIN_MS = 50L

    /**
     * The route to use: the first candidate in [probes] (the preferred one) while it answered and is
     * within [marginMs] of the best; otherwise the fastest that answered; null when none did.
     *
     * Ties keep the caller's order, so the ordering is the preference and the measurement is a veto.
     */
    fun pickPreferred(probes: List<Pair<String, Long?>>, marginMs: Long = PREFERRED_MARGIN_MS): String? {
        val reachable = probes.filter { it.second != null }
        val best = reachable.minByOrNull { it.second!! } ?: return null
        val preferred = probes.firstOrNull { it.second != null }
        return if (preferred != null && preferred.second!! - best.second!! <= marginMs) preferred.first else best.first
    }

    /**
     * Fold a freshly fetched address list into the stored one.
     *
     * Returns null when nothing moved — the caller then writes nothing. A blank answer must never
     * erase a working list: "the server said nothing" and "the server says use nothing" are
     * different, and only the second one should ever empty a client.
     *
     * [authoritative] is how the caller says which of the two it has. It belongs only on a call
     * that follows a successful `/api/v1/endpoints` parse — there an empty list IS an instruction
     * ("this gateway has no direct port"), and honouring it is what stops a device from keeping an
     * old gateway's address table after being pointed somewhere else. Measured 2026-11-04: staging
     * advertised production's direct addresses from a copied env file, the phone kept dialling
     * them, and clearing the stored table at pair time was not enough because the next refresh put
     * them straight back.
     */
    fun mergeDirectList(
        stored: List<String>,
        fresh: List<String>,
        authoritative: Boolean = false,
    ): List<String>? {
        val clean = fresh.map { it.trim().trimEnd('/') }.filter { it.isNotBlank() }
        val before = stored.map { it.trim().trimEnd('/') }.filter { it.isNotBlank() }
        if (clean.isEmpty()) {
            if (!authoritative || before.isEmpty()) return null
            return emptyList()
        }
        return if (clean == before) null else clean
    }

    /**
     * The fingerprints a `/api/v1/endpoints` response actually broadcasts.
     *
     * The gateway used to publish exactly one `cert_pin`; since the direct entry moved behind a
     * real CA certificate it publishes a `cert_pins` ARRAY (the Let's Encrypt leaf and the
     * self-signed one it is migrating between) and a client that reads only the single value
     * calls every non-self-signed entry "unreachable" (measured 2026-11-10 on staging: the probe
     * rejected `sha256/9Iez…` while the response listed it in `cert_pins`).
     *
     * The array wins whenever it carries anything: blanks and duplicates are filtered, order is
     * kept, and the single `cert_pin` is only a fallback for a server that predates the array.
     */
    fun normalizePins(broadcast: List<String>, single: String?): List<String> {
        val fromArray = broadcast.map { it.trim() }.filter { it.isNotBlank() }.distinct()
        if (fromArray.isNotEmpty()) return fromArray
        val only = single?.trim().orEmpty()
        return if (only.isNotBlank()) listOf(only) else emptyList()
    }

    /**
     * The stored pin set for an install that once knew exactly one legacy single value.
     *
     * Storage gained a list without dropping the old single value: reads fold the legacy value in
     * (first, it is the one that has been working) so an upgrade keeps trusting the certificate it
     * already trusted, and an old client's write is not silently lost on next read.
     */
    fun mergeStoredPins(stored: List<String>, legacySingle: String): List<String> {
        val out = LinkedHashSet<String>()
        val legacy = legacySingle.trim()
        if (legacy.isNotBlank()) out.add(legacy)
        stored.forEach { p -> if (p.isNotBlank()) out.add(p.trim()) }
        return out.toList()
    }

    /** Handshake timeouts in a row that mean "this address is not coming back". */
    const val HANDSHAKE_TIMEOUTS_BEFORE_REPICK = 2

    /** Link ends inside [LINK_ENDED_WINDOW_MS] that mean the same thing. */
    const val LINK_ENDS_BEFORE_REPICK = 3

    /** Window for [linkEndsInWindow]. */
    const val LINK_ENDED_WINDOW_MS = 60_000L

    /**
     * Is it time to drop the current address and re-probe?
     *
     * A socket that dies once is normal (proxy restart, Wi-Fi handover); one that keeps failing the
     * same way is an address problem, and waiting for the next app start leaves the phone on a dead
     * route for the whole session. Counts live in the caller; the thresholds live here so they can
     * be tested without a socket.
     */
    fun shouldRepick(consecutiveHandshakeTimeouts: Int, linkEndsInWindow: Int): Boolean =
        consecutiveHandshakeTimeouts >= HANDSHAKE_TIMEOUTS_BEFORE_REPICK ||
            linkEndsInWindow >= LINK_ENDS_BEFORE_REPICK

    /** How many of [timestamps] fall inside the window ending at [nowMs] (inclusive). */
    fun linkEndsInWindow(
        timestamps: List<Long>,
        nowMs: Long,
        windowMs: Long = LINK_ENDED_WINDOW_MS,
    ): Int = timestamps.count { it <= nowMs && nowMs - it <= windowMs }

    /**
     * Should the background re-pick spend a probe round even though [cached] is still advertised?
     *
     * The cache is enough while it is a direct address that the gateway still lists. But a cached
     * tunnel is not a *decision* — it is whatever the previous process happened to dial — so while
     * the gateway publishes a direct address, one probe decides whether the measurably faster path
     * is available. Without this the tunnel was kept forever (measured 2026-11-10: staging
     * advertised a direct endpoint and the app still logged `endpoint kept` on every start).
     */
    fun shouldProbeForNextStart(
        cached: String,
        advertised: List<String>,
        tunnel: String,
        directServers: List<String>,
    ): Boolean {
        val cachedBase = cached.trim().trimEnd('/')
        if (cachedBase.isBlank()) return true
        val tunnelBase = tunnel.trim().trimEnd('/')
        val hasDirect = directServers.any { it.trim().isNotBlank() }
        if (hasDirect && cachedBase == tunnelBase) return true
        return advertised.none { it.trim().trimEnd('/') == cachedBase }
    }

    /**
     * The address for the next start: the preferred probe while it is within [marginMs] of the
     * best, otherwise the fastest that answered, otherwise [cached].
     *
     * Falling back to the cache is the guard against "a probe round failed, therefore lose the only
     * address known to work". Ordering is the preference; an unreachable direct address can never
     * displace a working tunnel.
     */
    fun chooseNext(
        cached: String,
        probes: List<Pair<String, Long?>>,
        marginMs: Long = PREFERRED_MARGIN_MS,
    ): String? = pickPreferred(probes, marginMs) ?: cached.takeIf { it.isNotBlank() }
}
