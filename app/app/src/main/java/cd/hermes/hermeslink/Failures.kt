package cd.hermes.hermeslink

/**
 * Turning raw failure text into something a person can act on (report P1-7).
 *
 * The App used to print whatever the transport said — `Connect timed out`,
 * `HTTP 401: unauthorized`, `locked:300` — straight onto a Chinese screen. Those strings are
 * diagnostics, not messages: the user needs to know *what to do* (check the token, check the
 * network, wait N seconds), and the raw text belongs in the log.
 *
 * The mapping is a pure function so it is unit-tested without a device; the caller supplies the
 * localized strings, which keeps this file free of Android resources.
 */
enum class FailureKind {
    /** 401/403 — the token the app holds is not accepted. */
    UNAUTHORIZED,

    /** No route to the server at all: DNS, TLS, timeout, connection refused. */
    UNREACHABLE,

    /** The server answered but failed (5xx). */
    SERVER_ERROR,

    /** PIN cooldown, with the remaining whole seconds. */
    PIN_LOCKED,

    /** Wrong PIN, with the number of attempts left. */
    PIN_WRONG,

    /** Anything else — show the generic line, keep the detail in the log. */
    UNKNOWN,
}

/** A classified failure plus the numbers the localized sentence may need. */
data class Failure(val kind: FailureKind, val number: Int? = null)

object Failures {

    /**
     * Localized sentence for a raw failure, or null when there is nothing to show.
     *
     * Takes a Context (not a composable) so call sites inside `onFailure` lambdas can use it too.
     * The raw text is not discarded: callers keep [Link.reason] for the log and for bug reports.
     */
    fun text(ctx: android.content.Context, raw: String?): String? {
        if (raw.isNullOrBlank()) return null
        val failure = classify(raw)
        return when (failure.kind) {
            FailureKind.UNAUTHORIZED -> ctx.getString(R.string.err_unauthorized)
            FailureKind.UNREACHABLE -> ctx.getString(R.string.err_unreachable)
            FailureKind.SERVER_ERROR -> ctx.getString(R.string.err_server)
            FailureKind.PIN_LOCKED -> ctx.getString(R.string.err_pin_locked, failure.number ?: 0)
            FailureKind.PIN_WRONG -> ctx.getString(R.string.err_pin_wrong, failure.number ?: 0)
            FailureKind.UNKNOWN -> ctx.getString(R.string.err_generic)
        }
    }

    /**
     * Classify a failure message.
     *
     * Order matters: a 401 that also mentions a timeout is still an auth problem, and the PIN
     * codes (`locked:300`, `wrong pin (2 left)`) must be recognised before the generic network
     * patterns, because they are ours.
     */
    fun classify(raw: String?): Failure {
        val text = raw?.trim().orEmpty()
        if (text.isEmpty()) return Failure(FailureKind.UNKNOWN)

        Regex("""locked:\s*(\d+)""").find(text)?.let { m ->
            return Failure(FailureKind.PIN_LOCKED, m.groupValues[1].toIntOrNull())
        }
        Regex("""wrong pin\s*\((\d+)\s*left\)""", RegexOption.IGNORE_CASE).find(text)?.let { m ->
            return Failure(FailureKind.PIN_WRONG, m.groupValues[1].toIntOrNull())
        }

        val lower = text.lowercase()
        if (lower.contains("401") || lower.contains("403") || lower.contains("unauthorized") ||
            lower.contains("forbidden")
        ) {
            return Failure(FailureKind.UNAUTHORIZED)
        }
        if (Regex("""\b5\d\d\b""").containsMatchIn(text) ||
            lower.contains("server error") || lower.contains("bad gateway")
        ) {
            return Failure(FailureKind.SERVER_ERROR)
        }
        if (lower.contains("connect") || lower.contains("timeout") || lower.contains("timed out") ||
            lower.contains("unreachable") || lower.contains("refused") ||
            lower.contains("unknownhost") || lower.contains("ssl") || lower.contains("failed to")
        ) {
            return Failure(FailureKind.UNREACHABLE)
        }
        return Failure(FailureKind.UNKNOWN)
    }
}
