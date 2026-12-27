package cd.hermes.hermeslink

/**
 * N10: the connection slot has four truths, and "the gateway is restarting" is not the same
 * sentence as "you are offline". A restart is expected, brief and self-healing; offline is not.
 *
 * The notice is a timestamp, not a flag: a gateway that never comes back must degrade to the
 * ordinary offline label after [TTL_MS], or the app would blame a restart forever. Pure so the
 * transitions are unit-tested without a device (the UI only reads the result).
 */
enum class ConnectionSlot { HIDDEN, CONNECTING, RESTARTING, OFFLINE }

object RestartNotice {
    /** Two minutes covers a slow systemd restart; after that the honest label is "offline". */
    const val TTL_MS = 120_000L

    fun slot(state: LinkState, noticeAtMs: Long, nowMs: Long): ConnectionSlot = when {
        // A live link is the strongest truth: the restart already healed.
        state == LinkState.LINKED -> ConnectionSlot.HIDDEN
        state == LinkState.UNCONFIGURED -> ConnectionSlot.HIDDEN
        // `nowMs - noticeAtMs` bounded below too: a clock step backwards must not look like a
        // fresh notice.
        noticeAtMs > 0 && nowMs - noticeAtMs in 0..TTL_MS -> ConnectionSlot.RESTARTING
        state == LinkState.CONNECTING -> ConnectionSlot.CONNECTING
        else -> ConnectionSlot.OFFLINE
    }
}
