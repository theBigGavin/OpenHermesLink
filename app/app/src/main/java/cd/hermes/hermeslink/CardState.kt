package cd.hermes.hermeslink

import org.json.JSONObject

/**
 * Terminal-state rules for interactive cards (report P0-8).
 *
 * An approval/choice card becomes **resolved** exactly once, and that is final: the gateway
 * stamps `resolved_choice` / `resolved_value` into the stored row and every device shows the
 * outcome. Two bugs came from treating that like any other meta change:
 *
 *  1. `approval.resolved` only updated memory, so Room kept the unresolved row and the next
 *     hot re-entry re-seeded the card from cache — "I approved it, it came back";
 *  2. the merge rule replaced mutable rows in *both* directions (`meta != other.meta`), so that
 *     stale cached row overwrote the resolved one.
 *
 * These helpers are pure so the rule is testable without a device: resolution is a one-way door.
 */
internal object CardState {

    /** The chosen value on a resolved row, whichever field the platform used. */
    fun resolvedMarker(meta: JSONObject?): String? {
        if (meta == null) return null
        val value = Wire.nullable(meta.optString("resolved_value"))
            ?: Wire.nullable(meta.optString("resolved_choice"))
        return value
    }

    fun isResolved(meta: JSONObject?): Boolean = resolvedMarker(meta) != null

    /**
     * True when [incoming] would un-resolve a row that [existing] already resolved.
     *
     * This is the exact case a cold start produces: a cache row written before the tap arrives
     * after a replay/seed and must not win.
     */
    fun isResolvedDowngrade(existing: JSONObject?, incoming: JSONObject?): Boolean =
        isResolved(existing) && !isResolved(incoming)

    /**
     * A tap that loses the race (another device already answered) is not an error to show in red:
     * the correct rendering is "handled elsewhere". The gateway answers 409 `already resolved`.
     */
    fun isAlreadyResolvedError(message: String?): Boolean =
        message?.lowercase()?.contains("already resolved") == true
}
