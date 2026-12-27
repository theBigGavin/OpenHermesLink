package cd.hermes.hermeslink

/**
 * Wire-field sanitising.
 *
 * `JSONObject.optString` turns a JSON `null` into the four-character string **"null"**, which is
 * not blank — so `optString("msg_id").ifBlank { null }` happily produced the id "null" for every
 * row whose id was absent. That id then became a LazyColumn key (`"m:null"`), and the second such
 * row crashed the chat screen with "Key was already used" (measured on the emulator, 2026-10-22).
 */
object Wire {

    private val PLACEHOLDERS = setOf("null", "undefined", "nil")

    /** A real id, or null. Treats the JSON-null-as-string artefact as absent. */
    fun id(raw: String?): String? {
        val v = raw?.trim().orEmpty()
        if (v.isEmpty()) return null
        return if (v.lowercase() in PLACEHOLDERS) null else v
    }

    /** A real value, or null — the same JSON-null-as-string artefact hits non-id fields (media). */
    fun nullable(raw: String?): String? = id(raw)

    /**
     * A timestamp off the wire, or null.
     *
     * The gateway has sent two shapes for the same field. `isoformat()` gives
     * `2026-10-26T04:14:02.117813+00:00`; the older `json.dumps(..., default=str)` gave the same
     * thing with a **space** where the `T` belongs. `Instant.parse` and `OffsetDateTime.parse` both
     * reject the second, and a `getOrDefault("")` around them turns that into "no timestamp at all"
     * with no error anywhere — every bubble silently lost its time on the desktop while the phone,
     * which normalised early, looked fine. One parser, both shapes, in the shared layer.
     */
    fun instant(iso: String?): java.time.Instant? {
        val raw = id(iso) ?: return null
        val normalized = if (raw.length > 10 && raw[10] == ' ') raw.take(10) + "T" + raw.drop(11) else raw
        runCatching { return java.time.Instant.parse(normalized) }
        runCatching { return java.time.OffsetDateTime.parse(normalized).toInstant() }
        // Last resort: a naive timestamp with no offset at all — read it in the device's zone,
        // which is the only assumption left.
        runCatching {
            return java.time.LocalDateTime.parse(normalized.substringBefore('+').substringBefore('Z'))
                .atZone(java.time.ZoneId.systemDefault()).toInstant()
        }
        return null
    }

    /** [instant] as epoch millis — what both clients sort by. */
    fun millis(iso: String?): Long? = instant(iso)?.toEpochMilli()
}
